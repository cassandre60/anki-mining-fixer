"""Anki-facing adapter: read the collection, execute an apply decision.

Only this module (and ``preview_dialog.py`` / ``__init__.py``) may touch
Anki or Qt. All decision logic lives in :mod:`mining_fixer.applier`, so
the safety rules stay testable without Anki installed.

Nothing here runs automatically: the dialog calls :func:`plan_preview` to
read, and :func:`apply_decision` only after the user accepted rows.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from aqt import mw

from .applier import (
    ApplyDecision,
    FieldWrite,
    NoteState,
    TagsWrite,
    build_run_log,
    decide,
    decide_undo,
    decision_subset,
    latest_run_log_in,
    merge_run_logs,
    run_log_records,
    verify_writes,
)
from .batch import default_ops, select
from .fieldconfig import MediaExistenceChecker
from .matching import DAY_MS, MAX_WINDOW_MS, NoteRecord
from .normalize import (
    MAX_EXPRESSION_CHARS,
    MorphToken,
    furigana_base,
    mask_furigana_literal_brackets,
    restore_furigana_literal_brackets,
)
from .plan import (
    ACTIONABLE_CATEGORIES,
    OP_ADD_TAGS,
    DetectionReport,
    Plan,
    PlannedWrite,
    PreparedSources,
    build_plan,
    detect_issues,
    expand_scope_with_definition_duplicates,
    expand_scope_with_neighbours,
    same_word_scene_sources,
    scope_from_selection,
)

__all__ = [
    "BatchResult",
    "DetectionPreview",
    "MiningApplyProgress",
    "Preview",
    "ReviewerCheck",
    "addon_name",
    "apply_decision",
    "apply_plan_to_fixpoint",
    "build_decision",
    "deck_records",
    "deck_records_between",
    "deck_records_matching_expressions",
    "detect_preview",
    "detect_preview_in_background",
    "latest_run_log",
    "load_config",
    "media_exists",
    "notify_collection_changed",
    "open_note_in_browser",
    "plan_preview",
    "plan_preview_in_background",
    "plan_reviewer_in_background",
    "plan_reviewer_preview",
    "read_state",
    "records_by_ids",
    "restore_from_log",
    "reviewer_check",
    "reviewer_check_in_background",
    "reviewer_neighbourhood_records",
    "write_detection_report",
    "write_run_log",
]

ADDON_MODULE = "mining_fixer"
UNDO_FOLDER = "mining_fixer"
#: Undo logs written before the add-on was renamed from Mining Backfill.
#: Runs logged by the old build stay undoable; this folder is only ever
#: read — new runs are logged under ``UNDO_FOLDER``.
LEGACY_UNDO_FOLDER = "mining_backfill"
DEFAULT_PREVIEW_LAST_N = 30


def _addon_name() -> str:
    try:
        return mw.addonManager.addon_from_module(__name__) or ADDON_MODULE
    except Exception:
        return ADDON_MODULE


def addon_name() -> str:
    """The Anki add-on folder name, used as the config namespace."""
    return _addon_name()


def load_config() -> dict:
    """The add-on config: packaged ``config.json`` defaults merged with edits."""
    try:
        return dict(mw.addonManager.getConfig(_addon_name()) or {})
    except Exception:
        return {}


@dataclass
class Preview:
    """Everything the dialog needs, already computed and read-only."""

    plan: Plan | None = None
    records_by_id: dict[int, NoteRecord] | None = None
    scope: tuple[int, ...] = ()
    scope_label: str = ""
    excluded: tuple[int, ...] = ()
    missing: tuple[int, ...] = ()
    #: Notes the run fixes only because they share the selected card's
    #: subtitle line (B12 scope propagation). Their rows carry the
    #: ``scene-neighbour`` badge.
    neighbours: tuple[int, ...] = ()
    #: Notes the run fixes only because they are another mined card of a
    #: selected word whose empty ``Definition`` a duplicate can fill
    #: (QUALITY Q-D18). Their rows carry the ``word-duplicate`` badge.
    word_duplicates: tuple[int, ...] = ()
    #: The raw records this plan was built from (deck load or caller snapshot),
    #: before scope expansion and target additions; empty on error.
    source_records: tuple[NoteRecord, ...] = ()
    #: Deck-wide structures derived from ``source_records``. A caller planning
    #: the same snapshot again (the Reviewer, one card at a time) passes this
    #: back in instead of paying the full derivation per card.
    sources: PreparedSources | None = None
    #: Explicit reference notes named for this run (Browser: fix selection
    #: using reference card). They are sources only — loaded regardless of
    #: the scene time window — and are never targets unless also selected.
    reference_note_ids: tuple[int, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class ReviewerCheck:
    """Result of the fast back-card quick check (QUALITY Q-A15, T86).

    Engine-free and local: only ``detect_issues`` over the current note and
    its same-subtitle-line neighbours, within one ``window_days`` band of
    the note (no ±2 bands, no word-mate fetch, no MeCab/furigana engines).
    ``self_flags`` and ``neighbour_flags`` hold only actionable categories;
    the click runs the real plan over the same neighbourhood.
    """

    scope: tuple[int, ...] = ()
    self_flags: tuple[str, ...] = ()
    neighbour_flags: dict[int, tuple[str, ...]] = field(default_factory=dict)
    error: str | None = None


@dataclass
class DetectionPreview:
    """Detection-only preview for the batch dialog (QUALITY Q-C13).

    ``report`` flags issues on the selected notes' own fields; solving
    (the full plan) runs only when the user agrees to Fix. ``neighbours``
    lists the same-line cards solving will also plan for (the scope
    expansion Fix runs), so the window can name them before the user
    agrees — owner report 2026-12-15: fixing blind is not acceptable.
    """

    report: DetectionReport | None = None
    records_by_id: dict[int, NoteRecord] = field(default_factory=dict)
    scope_label: str = ""
    excluded: int = 0
    missing: int = 0
    error: str | None = None
    neighbours: tuple[int, ...] = ()
    neighbour_records_by_id: dict[int, NoteRecord] = field(default_factory=dict)


def deck_records(col, deck_name: str, note_type_name: str) -> list[NoteRecord] | None:
    """Mining-note records for the configured deck and note type.

    Returns ``None`` when the deck or the note type does not exist, so the
    caller can say so instead of silently doing nothing.
    """
    deck_id = col.decks.id_for_name(deck_name)
    note_type_id = col.models.id_for_name(note_type_name)
    if deck_id is None or note_type_id is None:
        return None
    rows = col.db.execute(
        "select distinct n.id, n.mid, n.flds, n.tags, n.mod from cards c "
        "join notes n on n.id=c.nid where c.did=? and n.mid=?",
        deck_id,
        note_type_id,
    )
    return _records_for_rows(col, note_type_id, rows)


def _records_for_rows(
    col,
    note_type_id: int,
    rows: Iterable[tuple[int, int, str, str, int]],
) -> list[NoteRecord]:
    """Parse ``(id, mid, flds, tags, mod)`` rows from ``deck_records*`` queries."""
    field_order = [f["name"] for f in col.models.get(note_type_id)["flds"]]
    out: list[NoteRecord] = []
    for note_id, notetype_id, fields, tags, mod in rows:
        values = fields.split("\x1f")
        out.append(
            NoteRecord(
                note_id=note_id,
                notetype_id=notetype_id,
                fields=dict(zip(field_order, values, strict=False)),
                tags=frozenset(tags.split()),
                mod=int(mod or 0),
            )
        )
    return out


def deck_records_between(
    col,
    deck_name: str,
    note_type_name: str,
    low_note_id: int,
    high_note_id: int,
) -> list[NoteRecord] | None:
    """Mining-note records in one note-id range of the configured deck.

    Note ids are creation timestamps in milliseconds, so ``[low, high]`` is a
    time window. The Reviewer click plan uses this bounded read instead of
    loading the whole deck for a reviewed card (Q-A12/Q-P1).

    Returns ``None`` when the deck or the note type does not exist, matching
    :func:`deck_records`.
    """
    deck_id = col.decks.id_for_name(deck_name)
    note_type_id = col.models.id_for_name(note_type_name)
    if deck_id is None or note_type_id is None:
        return None
    rows = col.db.execute(
        "select distinct n.id, n.mid, n.flds, n.tags, n.mod from cards c "
        "join notes n on n.id=c.nid where c.did=? and n.mid=? "
        "and n.id between ? and ?",
        deck_id,
        note_type_id,
        int(low_note_id),
        int(high_note_id),
    )
    return _records_for_rows(col, note_type_id, rows)


def resolve_card_or_note_id(col, entered_id: int) -> int | None:
    """Resolve a user-entered Card ID to its note id, falling back to a Note ID.

    The Browser's reference prompt accepts either the Card ID shown in the
    Browser or the Note ID: card first (that is what the prompt asks for),
    then the entered value itself as a note id. ``None`` when neither
    resolves, so the caller can say so instead of planning against nothing.
    """
    entered = int(entered_id)
    try:
        card = col.get_card(entered)
        return int(card.nid)
    except Exception:
        pass
    try:
        return int(col.get_note(entered).id)
    except Exception:
        return None


def resolve_expression_reference(col, expression: str, cfg: dict) -> tuple[int | None, str | None]:
    """The note whose first field is exactly ``expression``, when unambiguous.

    Scoped to the configured note type and matched against the note type's
    first field (``Expression`` in the shipped note type), exact after
    trimming. Zero matches or several matches are reported, never guessed:
    the caller gets ``(None, message)`` and no reference is planned.
    """
    note_type_name = str(cfg.get("note_type_name", ""))
    note_type_id = col.models.id_for_name(note_type_name)
    if not note_type_id:
        return None, f"Mining Fixer: note type “{note_type_name}” not found."
    pattern = f"{_escape_like(expression)}\x1f%"
    rows = col.db.execute(
        "select n.id, n.flds from notes n where n.mid=? and n.flds like ? escape '\\'",
        note_type_id,
        pattern,
    )
    matches: list[int] = []
    for note_id, packed in rows:
        if packed.split("\x1f", 1)[0] == expression:
            matches.append(int(note_id))
    if not matches:
        return (
            None,
            f"Mining Fixer: no “{note_type_name}” note has the first field “{expression}”.",
        )
    if len(matches) > 1:
        shown = ", ".join(str(nid) for nid in sorted(matches)[:5])
        return (
            None,
            f"Mining Fixer: “{expression}” matches {len(matches)} notes ({shown}) — "
            "enter the Card ID to choose one.",
        )
    return matches[0], None


def resolve_reference_note_id(col, entered, cfg: dict) -> tuple[int | None, str | None]:
    """Resolve the Browser reference prompt: Card ID, Note ID, or first-field text.

    Numeric input resolves as a Card ID then a Note ID. Anything else is
    looked up as an exact first-field value (``Expression``) of the
    configured note type and accepted only when exactly one note matches.
    """
    text = str(entered).strip()
    numeric = text.replace(",", "").replace(" ", "")
    if numeric.isdigit():
        note_id = resolve_card_or_note_id(col, int(numeric))
        if note_id is not None:
            return note_id, None
        return None, f"Mining Fixer: no card or note with ID {numeric} exists."
    return resolve_expression_reference(col, text, cfg)


def records_by_ids(
    col,
    note_ids: Iterable[int],
    progress: Callable[[str, int, int], None] | None = None,
) -> list[NoteRecord]:
    """Records for exactly these note ids, any note type, chunked by 500.

    The detection preview reads only the selection (QUALITY Q-C13):
    selected notes of another note type are returned too so the caller
    can report them as excluded; ids that no longer exist are simply
    absent. Field order is resolved per note type from the live models.
    """
    ids = list(dict.fromkeys(int(n) for n in note_ids))
    total = len(ids)
    grouped: dict[int, list[tuple[int, int, str, str, int]]] = {}
    for start in range(0, total, 500):
        chunk = ids[start : start + 500]
        placeholders = ",".join("?" * len(chunk))
        sql = (
            f"select n.id, n.mid, n.flds, n.tags, n.mod from notes n where n.id in ({placeholders})"
        )
        rows = col.db.execute(sql, *chunk)
        for row in rows:
            grouped.setdefault(int(row[1]), []).append(row)
        if progress is not None:
            progress("Reading selection", min(start + len(chunk), total), total)
    out: list[NoteRecord] = []
    for mid, mid_rows in grouped.items():
        try:
            out.extend(_records_for_rows(col, mid, mid_rows))
        except Exception:
            continue  # note type deleted since the Browser rendered
    return out


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def deck_records_matching_expressions(
    col,
    deck_name: str,
    note_type_name: str,
    expressions: Iterable[str],
) -> list[NoteRecord] | None:
    """Deck records whose packed fields contain any of ``expressions``.

    A targeted superset fetch (one SQL query): every returned record is
    then subject to the solver's exact checks, so substring false
    positives are harmless — only recall matters, and a true word-mate
    always carries its Expression text verbatim somewhere in ``flds``
    (residual edge: markup splitting the word in the stored field).
    Returns ``None`` when the deck or note type does not exist.
    """
    deck_id = col.decks.id_for_name(deck_name)
    note_type_id = col.models.id_for_name(note_type_name)
    if deck_id is None or note_type_id is None:
        return None
    wanted = [e for e in dict.fromkeys(expressions) if e]
    if not wanted:
        return []
    terms = " or ".join("n.flds like ? escape '\\'" for _ in wanted)
    rows = col.db.execute(
        "select distinct n.id, n.mid, n.flds, n.tags, n.mod from cards c "
        f"join notes n on n.id=c.nid where c.did=? and n.mid=? and ({terms})",
        deck_id,
        note_type_id,
        *[f"%{_escape_like(e)}%" for e in wanted],
    )
    return _records_for_rows(col, note_type_id, rows)


def _band_intervals(ids: Iterable[int], margin: int) -> list[tuple[int, int]]:
    """Merged ``[id - margin, id + margin]`` intervals for ``ids``, sorted.

    Cards are mined seconds-to-minutes apart, so roots from one selection
    almost always merge into one interval; word-mates mined months apart
    stay separate small intervals instead of one giant min-to-max span
    (owner report 2026-12-29: a Nov→Mar scope loaded 172 days / 9,197
    notes through the span form).
    """
    return _merge_intervals([(int(i) - margin, int(i) + margin) for i in ids])


def _merge_intervals(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping ``[lo, hi]`` intervals into sorted disjoint ones."""
    merged: list[tuple[int, int]] = []
    for lo, hi in sorted(intervals):
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    return merged


def _fetch_band_records(
    col,
    deck_name: str,
    note_type_name: str,
    intervals: list[tuple[int, int]],
) -> list[NoteRecord] | None:
    """Records in each ``[lo, hi]`` id interval, deduplicated by note id.

    ``None`` when a range read reports the deck/note type missing.
    """
    loaded: list[NoteRecord] = []
    present: set[int] = set()
    for lo, hi in intervals:
        part = deck_records_between(col, deck_name, note_type_name, lo, hi)
        if part is None:
            return None
        for record in part:
            if record.note_id not in present:
                present.add(record.note_id)
                loaded.append(record)
    return loaded


def _mate_terms(records: Iterable[NoteRecord], ids: set[int]) -> set[str]:
    """Word-mate fetch terms for the records in ``ids``.

    Each card contributes both its mined ``Expression`` and the base its
    ``furigana`` records: this run may repair the former into the latter
    (Q-D12), and word-mates mined under the dictionary form carry only the
    base — fetching by the mined spelling alone would leave them invisible
    until a second probe after the repair (Q-A2; card 1726252908976,
    2026-12-29). Superset fetch; exact checks filter downstream.
    """
    terms: set[str] = set()
    for record in records:
        if record.note_id not in ids:
            continue
        if expr := record.get("Expression"):
            terms.add(expr)
        if (base := furigana_base(record.get("furigana"))) and len(base) <= MAX_EXPRESSION_CHARS:
            terms.add(base)
    return terms


def _within_mate_term_cap(terms: AbstractSet[str]) -> bool:
    """Whether the targeted word-mate fetch accepts this term set."""
    return 0 < len(terms) <= 300


def _bounded_scope_records(
    col,
    cfg: dict,
    deck_name: str,
    note_type_name: str,
    scope_note_ids: Iterable[int],
) -> list[NoteRecord] | None:
    """Records a scoped plan needs: time bands around the selection plus
    targeted word-mates (QUALITY Q-P1 item 8, Q-C13).

    Bands are per-root intervals (``_band_intervals``): scene sources are
    hard-capped to ±``window_days`` (Q-C2), so a ±2-band interval around
    each root covers its scene parents and neighbours' parent search
    exactly without reading the months between far-apart roots. Word
    siblings can be mined at any time, so for small selections their
    records are fetched by Expression substring instead of loading the
    whole deck; a whole-deck selection's intervals cover everything
    anyway and the fetch is skipped by the term cap.

    The fetch is closure-aware: it alternates scope closure over the
    fetched snapshot with targeted fetches (word-mates of newly joined
    cards, bands around scope members whose band was never fetched —
    e.g. neighbours of a far-away duplicate) until a round adds nothing,
    so the snapshot handed to the planner already contains every card
    the closure can reach. Returns ``None`` when the deck/note type is
    missing.
    """
    window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
    margin = REVIEWER_WINDOW_FACTOR * window_ms
    ids = [int(n) for n in scope_note_ids]
    intervals = _band_intervals(ids, margin)
    loaded = _fetch_band_records(col, deck_name, note_type_name, intervals)
    if loaded is None:
        return None
    checker = MediaExistenceChecker(_media_dir_of(col))
    try:
        tok = japanese_support_morph_tokenizer(col)
    except Exception:
        tok = None
    present = {r.note_id for r in loaded}
    for _round in range(3):
        sources = PreparedSources.build(loaded, cfg, checker.exists, morph_tokenizer=tok)
        scope_now, _neighbours, _duplicates = _expand_scope_closure(
            loaded,
            cfg,
            list(ids),
            expand_neighbours=True,
            expand_definition_duplicates=True,
            sources=sources,
            morph_tokenizer=tok,
        )
        additions: list[NoteRecord] = []
        terms = _mate_terms(loaded, set(scope_now))
        if _within_mate_term_cap(terms):
            mates = deck_records_matching_expressions(col, deck_name, note_type_name, terms)
            for record in mates or []:
                if record.note_id not in present:
                    present.add(record.note_id)
                    additions.append(record)
        uncovered = [nid for nid in scope_now if not any(lo <= nid <= hi for lo, hi in intervals)]
        if uncovered:
            extra_intervals = _band_intervals(uncovered, margin)
            extra = _fetch_band_records(col, deck_name, note_type_name, extra_intervals)
            if extra is None:
                break
            intervals = _merge_intervals([*intervals, *extra_intervals])
            for record in extra:
                if record.note_id not in present:
                    present.add(record.note_id)
                    additions.append(record)
        if not additions:
            break
        loaded.extend(additions)
    return loaded


def _media_dir_of(col) -> str | None:
    """The collection's media folder, or ``None`` when there is no collection."""
    try:
        return col.media.dir() if col is not None and hasattr(col, "media") else None
    except Exception:
        return None


def media_exists(col, filename: str) -> bool:
    # A missing answer must never drop a fill (MediaExistenceChecker(None) is all-True).
    return MediaExistenceChecker(_media_dir_of(col)).exists(filename)


_media_exists = media_exists


def _record_for_note(note) -> NoteRecord:
    """One live note as a :class:`NoteRecord` (used for selections outside the deck)."""
    return NoteRecord(
        note_id=note.id,
        notetype_id=note.mid,
        fields=dict(note.items()),
        tags=frozenset(note.tags),
        mod=int(getattr(note, "mod", 0) or 0),
    )


def _japanese_support_mecab():
    """The installed Japanese Support controller, or ``None``.

    The add-on package's ``__init__`` imports ``reading`` as a submodule and
    the controller lives *there*: ``reading.py`` ends with
    ``mecab = MecabController()``. The package itself has no ``mecab``
    attribute, so looking only at the package always returned ``None`` — the
    furigana dimension silently reported itself unavailable, and a sentence
    completion that needed a rebuilt ruby shipped unchecked (the 正道 card
    kept its two-line fragment for exactly this reason). Guarded: any failure
    means ``None``, so the caller reports the dimension unavailable rather
    than guessing.
    """
    package = sys.modules.get("3918629684")
    reading = sys.modules.get("3918629684.reading")
    if reading is None and package is not None:
        reading = getattr(package, "reading", None)
    if reading is None:
        try:
            reading = __import__("3918629684.reading", fromlist=["mecab"])
        except Exception:
            reading = None
    for module in (reading, package):
        mecab = getattr(module, "mecab", None) if module is not None else None
        if mecab is not None and hasattr(mecab, "reading"):
            return mecab
    return None


def japanese_support_furigana_generator(col):
    """The reading engine of the installed Japanese Support add-on, or None.

    Bulk-fix dimension 3's bridge: returns ``sentence -> furigana`` backed
    by the add-on's own MeCab/Kakasi subprocesses — the collection's oracle
    for ruby, never a home-grown generator. Lazy and guarded: the add-on
    module only exists inside a running Anki, so headless tooling and the
    test suite get ``None`` and the planner reports the dimension as
    unavailable instead of writing anything. Entry points re-verified
    2026-11-15 against the installed source (`reading.mecab.reading` is
    the string function `regenerateReading` itself uses; the add-on's own
    public entry refuses non-empty destination fields).
    """
    mecab = _japanese_support_mecab()
    if mecab is None:
        return None
    media_strip = col.media.strip
    # Per-plan memo keyed by the exact sentence (Q-P1): scene siblings share
    # sentences, and the engine is deterministic per input, so a repeated
    # sentence never pays a second MeCab+KaKasi round-trip. Only successful
    # results are cached — a failure retries on the next card, exactly as
    # an uncached call would.
    cache: dict[str, str] = {}

    def generate(sentence: str) -> str | None:
        cached = cache.get(sentence)
        if cached is not None:
            return cached
        try:
            masked, literals = mask_furigana_literal_brackets(media_strip(sentence or ""))
            out = mecab.reading(masked)
        except Exception:
            return None
        if out:
            out = restore_furigana_literal_brackets(out, literals)
            cache[sentence] = out
            return out
        return None

    return generate


def _japanese_support_support_dir() -> str | None:
    reading = sys.modules.get("3918629684.reading")
    if reading is not None and hasattr(reading, "supportDir"):
        return reading.supportDir
    package = sys.modules.get("3918629684")
    if package is not None and hasattr(package, "reading"):
        r = package.reading
        if hasattr(r, "supportDir"):
            return r.supportDir
    try:
        if mw is not None and hasattr(mw, "addonManager"):
            cand = os.path.join(mw.addonManager.addonsFolder(), "3918629684", "support")
            if os.path.isdir(cand):
                return cand
    except Exception:
        pass
    for cand in (
        os.path.expanduser("~/.local/share/Anki2/addons21/3918629684/support"),
        os.path.expanduser("~/Library/Application Support/Anki2/addons21/3918629684/support"),
        os.path.expanduser("~/AppData/Roaming/Anki2/addons21/3918629684/support"),
    ):
        if os.path.isdir(cand):
            return cand
    return None


class JapaneseSupportMorphTokenizer:
    """Offline MeCab tokenizer using Japanese Support's bundled binary & dictionary."""

    def __init__(self, support_dir: str) -> None:
        self.support_dir = support_dir
        self.proc: subprocess.Popen | None = None

    def _ensure_proc(self) -> subprocess.Popen | None:
        if self.proc is not None and self.proc.poll() is None:
            return self.proc
        try:
            exe_name = (
                "mecab.exe"
                if sys.platform == "win32"
                else ("mecab" if sys.platform == "darwin" else "mecab.lin")
            )
            exe_path = os.path.join(self.support_dir, exe_name)
            if not os.path.isfile(exe_path):
                return None
            cmd = [
                exe_path,
                "--node-format=%m\t%f[0]\t%f[6]\t%f[7]\n",
                "--unk-format=%m\tUNK\t%m\t\n",
                "--eos-format=EOS\n",
                "-d",
                self.support_dir,
                "-r",
                os.path.join(self.support_dir, "mecabrc"),
                "-u",
                os.path.join(self.support_dir, "user_dic.dic"),
            ]
            env = dict(os.environ)
            env["LD_LIBRARY_PATH"] = self.support_dir
            env["DYLD_LIBRARY_PATH"] = self.support_dir
            if sys.platform != "win32":
                with contextlib.suppress(Exception):
                    os.chmod(exe_path, 0o755)
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            return self.proc
        except Exception:
            return None

    def tokenize(self, text: str) -> list[MorphToken]:
        proc = self._ensure_proc()
        if proc is None or proc.stdin is None or proc.stdout is None:
            return []
        try:
            clean = text.replace("\n", " ").strip()
            if not clean:
                return []
            proc.stdin.write(clean.encode("utf-8") + b"\n")
            proc.stdin.flush()
            tokens: list[MorphToken] = []
            while True:
                line = proc.stdout.readline().decode("utf-8", "replace").rstrip("\r\n")
                if not line or line == "EOS":
                    break
                parts = line.split("\t")
                if len(parts) >= 4:
                    tokens.append(MorphToken(parts[0], parts[1], parts[2], parts[3]))
                elif len(parts) >= 2:
                    tokens.append(MorphToken(parts[0], parts[1], parts[0], ""))
            return tokens
        except Exception:
            return []


#: One MeCab pipe per Japanese Support directory. Reused across plans so a
#: per-card status check does not leak a subprocess for every card.
_MORPH_TOKENIZERS: dict[str, JapaneseSupportMorphTokenizer] = {}
_MORPH_TOKENIZER_LOCK = threading.Lock()


def japanese_support_morph_tokenizer(col) -> Callable[[str], Sequence[MorphToken]] | None:
    """Morphological tokenizer backed by Japanese Support's MeCab, or None.

    The tokenizer is cached per support directory and its pipe is guarded by
    one lock. The Reviewer control plans one card at a time, so a fresh
    ``JapaneseSupportMorphTokenizer`` per plan would spawn a MeCab subprocess
    for every reviewed card and never terminate it; reusing one also keeps
    concurrent plans from interleaving reads on the same pipe.
    """
    support_dir = _japanese_support_support_dir()
    if support_dir is None:
        return None
    with _MORPH_TOKENIZER_LOCK:
        tok = _MORPH_TOKENIZERS.get(support_dir)
        if tok is None:
            tok = JapaneseSupportMorphTokenizer(support_dir)
            _MORPH_TOKENIZERS[support_dir] = tok
    media_strip = col.media.strip if col is not None and hasattr(col, "media") else (lambda s: s)
    # Per-plan memo keyed by the stripped text (Q-P1), same reasoning as the
    # furigana generator cache: scene siblings repeat spans and sentences.
    # Only non-empty results are cached, so a failed tokenization (empty
    # return) retries on the next call instead of pinning the failure.
    cache: dict[str, tuple[MorphToken, ...]] = {}

    def tokenize(text: str) -> Sequence[MorphToken]:
        with _MORPH_TOKENIZER_LOCK:
            stripped = media_strip(text or "")
            cached = cache.get(stripped)
            if cached is not None:
                return list(cached)
            tokens = tok.tokenize(stripped)
            if tokens:
                cache[stripped] = tuple(tokens)
            return tokens

    return tokenize


def _expand_scope_closure(
    records,
    cfg: dict,
    selection_scope: list[int],
    *,
    expand_neighbours: bool,
    expand_definition_duplicates: bool,
    sources: PreparedSources | None,
    progress=None,
    exclude: AbstractSet[int] = frozenset(),
    morph_tokenizer=None,
) -> tuple[list[int], list[int], list[int]]:
    """Grow a selection to its closure under both scope expansions.

    Alternates neighbour and same-word-duplicate expansion over the growing
    target set until a round adds nothing, so a duplicate pulled in from
    outside the scene window brings its own same-line neighbours with it
    (and a neighbour brings its fillable duplicates). The result is a
    fixpoint of the two expansions: re-probing the preview from any member
    of the closed scope expands to a subset of it, which is what makes
    one Apply the whole fix across roots (QUALITY Q-C12, Q-A2; card
    1729105678019, 2026-12-26). Both expansions only ever add records that
    are already in the snapshot, and each round either adds at least one
    new id or stops, so the loop terminates over any finite snapshot.
    ``exclude`` ids (named references the user did not select) are never
    targets and never roots. Provenance follows the first expansion that
    added a card: neighbours win over duplicates, matching the chip's
    counting in ``reviewer_status``.
    """
    scope = list(selection_scope)
    in_scope = set(scope)
    neighbour_ids: set[int] = set()
    duplicate_ids: set[int] = set()
    do_neighbours = expand_neighbours and bool(cfg.get("fix_neighbours", True))
    while True:
        grew = False
        if do_neighbours:
            expanded = expand_scope_with_neighbours(
                records, cfg, scope, sources=sources, progress=progress
            )
            for nid in expanded:
                if nid not in in_scope and nid not in exclude:
                    scope.append(nid)
                    in_scope.add(nid)
                    neighbour_ids.add(nid)
                    grew = True
        if expand_definition_duplicates:
            expanded = expand_scope_with_definition_duplicates(
                records,
                cfg,
                scope,
                sources=sources,
                progress=progress,
                morph_tokenizer=morph_tokenizer,
            )
            for nid in expanded:
                if nid not in in_scope and nid not in exclude:
                    scope.append(nid)
                    in_scope.add(nid)
                    if nid not in neighbour_ids:
                        duplicate_ids.add(nid)
                    grew = True
        if not grew:
            break
    neighbours = [nid for nid in scope if nid in neighbour_ids]
    word_duplicates = [nid for nid in scope if nid in duplicate_ids]
    return scope, neighbours, word_duplicates


def plan_preview(
    col,
    cfg: dict,
    scope_note_ids=None,
    records: Sequence[NoteRecord] | None = None,
    *,
    expand_neighbours: bool = True,
    expand_definition_duplicates: bool = True,
    media_checker: MediaExistenceChecker | None = None,
    sources: PreparedSources | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    reference_note_ids: Iterable[int] | None = None,
    furigana_generator=None,
    morph_tokenizer=None,
) -> Preview:
    """Build the plan for a Browser selection, or for the newest notes.

    With ``scope_note_ids`` (the notes selected in the Browser) only those
    notes are *targets*. Sources come from a bounded read: the time bands
    around the selection (scene sources are window-capped, Q-C2, so this
    is exact for the scene dimension) plus targeted word-mate fetches for
    small selections (Q-P1 item 8) — a few selected cards no longer load
    the whole deck. A whole-deck selection's span covers everything
    anyway. Selected notes from another note type are reported, not
    silently dropped, and selected notes outside the configured deck are
    loaded as targets too.

    Unless ``expand_neighbours`` is false or ``fix_neighbours`` is off, the
    target set grows to the selected cards' **same-subtitle-line neighbours**
    (``plan.expand_scope_with_neighbours``): cards sharing the scene's
    ``Sentence Audio`` file, unenriched fragments contained in a selected
    scene block, and the audio-bearing parents of a selected fragment. A
    neighbour is badged ``scene-neighbour`` and named in the scope label, so
    the preview still shows every write before it happens (QUALITY Q-C4).

    Unless ``expand_definition_duplicates`` is false, the target set also
    grows to the selected cards' **same-word duplicates with an empty plain
    ``Definition``** when another duplicate can fill it
    (``plan.expand_scope_with_definition_duplicates``, QUALITY Q-D18). That
    is why selecting any card of the word fixes its broken duplicate in the
    same Apply; the added cards are badged ``word-duplicate`` and named in the
    scope label. For an explicit selection the two expansions alternate
    over the growing target set until it is closed under both
    (:func:`_expand_scope_closure`, QUALITY Q-C12): a duplicate pulled in
    from outside the scene window brings its own same-line neighbours, and
    a neighbour brings its fillable duplicates, so re-probing the preview
    from any member expands to a subset of the previewed scope (Q-A2;
    card 1729105678019, 2026-12-26). The newest-notes preview (no explicit
    selection) keeps the one-step expansions of the selection itself.
    Later passes of one Apply re-plan the *same* (closed) scope with both
    expansions switched off, so the target set never drifts while the user
    is applying.

    ``reference_note_ids`` names explicit reference notes (the Browser's
    "fix selection using reference card" entry): each is loaded by id
    whatever its distance in time or deck band, validated against the
    configured note type, and passed to :func:`plan.build_plan` as a
    window-bypassing preferred source. A reference is never added as a
    target by the neighbour/duplicate expansions (QUALITY Q-C6 exception:
    the user named it as a source, not a target).

    ``media_checker`` lets one Apply share a single media-existence cache
    across its re-plans; a standalone preview builds its own.

    ``progress`` is forwarded to :func:`plan.build_plan`: a whole-deck plan
    can take tens of seconds, and the dialog shows ``done/total`` instead of
    an endless "Planning…" (Q-P1). It may be invoked from a background
    thread (see :func:`plan_preview_in_background`).
    """
    deck_name = str(cfg.get("deck_name") or "")
    note_type_name = str(cfg.get("note_type_name") or "")
    reference_ids: tuple[int, ...] = ()
    if reference_note_ids:
        reference_ids = tuple(dict.fromkeys(int(nid) for nid in reference_note_ids))
    if records is None:
        if progress is not None:
            progress("Reading deck", 0, 1)
        if scope_note_ids:
            # Scoped plan: read only the time bands around the selection
            # plus targeted word-mates, not the whole deck (Q-P1 item 8).
            # Scene semantics are exact (sources are window-capped, Q-C2);
            # an empty result is not an error here — selected notes from
            # other decks are appended by the scope resolution below.
            loaded = _bounded_scope_records(col, cfg, deck_name, note_type_name, scope_note_ids)
            if loaded is None:
                return Preview(
                    error=f"Deck “{deck_name}” or note type “{note_type_name}” not found."
                )
            records = loaded
        else:
            loaded = deck_records(col, deck_name, note_type_name)
            if loaded is None:
                return Preview(
                    error=f"Deck “{deck_name}” or note type “{note_type_name}” not found."
                )
            if not loaded:
                return Preview(
                    error=f"No notes in deck “{deck_name}” use note type “{note_type_name}”."
                )
            records = loaded
        if reference_ids:
            # Named references ride along whatever their age or deck band:
            # one targeted read by id, never a wider scan.
            absent_refs = sorted(set(reference_ids).difference(r.note_id for r in records))
            if absent_refs:
                records.extend(records_by_ids(col, absent_refs, progress=progress))
        if progress is not None:
            progress("Reading deck", 1, 1)
    else:
        records = list(records)
    # Snapshot before scope expansion mutates `records`; a per-epoch caller can
    # re-plan later cards from this without re-querying the deck.
    source_records = tuple(records)
    note_type_id = col.models.id_for_name(note_type_name)
    by_id = {r.note_id: r for r in records}

    excluded: list[int] = []
    missing: list[int] = []
    if scope_note_ids is None:
        records.sort(key=lambda r: r.note_id, reverse=True)
        last_n = int(cfg.get("preview_last_n") or DEFAULT_PREVIEW_LAST_N)
        scope = [r.note_id for r in records[:last_n]]
        noun = "note" if len(scope) == 1 else "notes"
        scope_label = f"newest {len(scope)} {noun} in “{deck_name}”"
    else:
        wanted = list(dict.fromkeys(int(nid) for nid in scope_note_ids))
        for note_id in wanted:
            if note_id in by_id:
                continue
            try:
                note = col.get_note(note_id)
            except Exception:
                missing.append(note_id)  # deleted since the Browser rendered
                continue
            if note.mid != note_type_id:
                excluded.append(note_id)
                continue
            record = _record_for_note(note)
            records.append(record)
            by_id[note_id] = record
        scope, _unknown = scope_from_selection(wanted, by_id)
        if not scope:
            return Preview(
                error=(f"The selection uses a different note type (“{note_type_name}”)."),
                excluded=tuple(excluded),
                missing=tuple(missing),
                scope_label=f"selection ({len(wanted)} selected)",
            )
        noun = "note" if len(scope) == 1 else "notes"
        scope_label = f"selection ({len(scope)} {noun})"
        if missing:
            scope_label += f" · {len(missing)} selected notes no longer exist"

    if reference_ids:
        for reference_id in reference_ids:
            reference = by_id.get(reference_id)
            if reference is None:
                return Preview(
                    error=f"Reference note {reference_id} was not found.",
                    excluded=tuple(excluded),
                    missing=tuple(missing),
                    scope_label=scope_label,
                    reference_note_ids=reference_ids,
                )
            if reference.notetype_id != note_type_id:
                return Preview(
                    error=(
                        f"Reference note {reference_id} uses a different note type "
                        f"(“{note_type_name}” required)."
                    ),
                    excluded=tuple(excluded),
                    missing=tuple(missing),
                    scope_label=scope_label,
                    reference_note_ids=reference_ids,
                )
            scope_label += f" · reference note {reference_id}"

    # One engine pair per preview/Apply: the factories memoize successful
    # results per input, so sharing the pair across an Apply's passes pays
    # each distinct sentence's engine round-trip once instead of per plan.
    generator = (
        furigana_generator
        if furigana_generator is not None
        else japanese_support_furigana_generator(col)
    )
    tokenizer = (
        morph_tokenizer if morph_tokenizer is not None else japanese_support_morph_tokenizer(col)
    )
    checker = media_checker or MediaExistenceChecker(_media_dir_of(col))
    if sources is not None and (
        not all(nid in sources.by_id for nid in scope)
        or not all(nid in sources.by_id for nid in reference_ids)
    ):
        # A caller-supplied cache must cover every target. A selection note
        # from outside the deck is appended to `records` above, so rebuild.
        sources = None
    if sources is None:
        sources = PreparedSources.build(
            records, cfg, checker.exists, progress=progress, morph_tokenizer=tokenizer
        )

    selection_scope = list(scope)
    # A named reference is a source, never a target the expansions pull in —
    # unless the user also selected it outright.
    sticky_references = set(reference_ids) - set(selection_scope)
    if scope_note_ids is not None:
        # An explicit selection (Reviewer card, Browser selection, batch
        # scope) grows to its expansion closure: neighbours of added
        # duplicates and duplicates of added neighbours are targets too,
        # until a round adds nothing (QUALITY Q-C12, Q-A2). Without the
        # closure, fixing twin A would leave twin B's neighbour for a second
        # run when B itself is reviewed next (card 1729105678019,
        # 2026-12-26). The newest-N preview (no explicit selection) keeps
        # the one-step expansions: it is a sampling preview, not a fix
        # promise for an arbitrary later root.
        scope, neighbours, word_duplicates = _expand_scope_closure(
            records,
            cfg,
            selection_scope,
            expand_neighbours=expand_neighbours,
            expand_definition_duplicates=expand_definition_duplicates,
            sources=sources,
            progress=progress,
            exclude=sticky_references,
            morph_tokenizer=tokenizer,
        )
    else:
        neighbours = []
        word_duplicates = []
        if expand_neighbours and bool(cfg.get("fix_neighbours", True)):
            expanded = expand_scope_with_neighbours(
                records, cfg, selection_scope, sources=sources, progress=progress
            )
            neighbours = [
                nid
                for nid in expanded
                if nid not in selection_scope and nid not in sticky_references
            ]
        if expand_definition_duplicates:
            expanded = expand_scope_with_definition_duplicates(
                records,
                cfg,
                selection_scope,
                sources=sources,
                progress=progress,
                morph_tokenizer=tokenizer,
            )
            word_duplicates = [
                nid
                for nid in expanded
                if nid not in selection_scope and nid not in sticky_references
            ]
        scope = list(selection_scope)
        for note_id in (*neighbours, *word_duplicates):
            if note_id not in scope:
                scope.append(note_id)
    if neighbours:
        scope_label += f" · {len(neighbours)} neighbour(s) added from the same subtitle line"
    if word_duplicates:
        scope_label += (
            f" · {len(word_duplicates)} same-word duplicate(s) added to fill an empty Definition"
        )

    plan = build_plan(
        records,
        cfg,
        scope_note_ids=scope,
        media_exists=checker.exists,
        furigana_generator=generator,
        morph_tokenizer=tokenizer,
        neighbour_note_ids=neighbours,
        word_duplicate_note_ids=word_duplicates,
        sources=sources,
        progress=progress,
        reference_note_ids=reference_ids,
    )
    return Preview(
        plan=plan,
        records_by_id=by_id,
        scope=tuple(scope),
        scope_label=scope_label,
        excluded=tuple(excluded),
        missing=tuple(missing),
        neighbours=tuple(neighbours),
        word_duplicates=tuple(word_duplicates),
        source_records=source_records,
        sources=sources,
        reference_note_ids=reference_ids,
    )


def plan_preview_in_background(
    parent,
    cfg: dict,
    scope_note_ids,
    records: Sequence[NoteRecord] | None,
    on_success: Callable[[Preview], None],
    on_failure: Callable[[Exception], None],
    *,
    sources: PreparedSources | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    reference_note_ids: Iterable[int] | None = None,
) -> bool:
    """Run :func:`plan_preview` off the UI thread; ``False`` when unavailable.

    ``QueryOp`` serialises collection reads with other collection work, so the
    worker may read models/media/notes safely while the dialog stays
    responsive. The record snapshot is copied before the worker starts; the
    caller keeps ownership of the original.

    ``progress`` is invoked from the worker thread with
    ``(label, done, total)``; it must be thread-safe and must not touch Qt.
    The batch dialog enqueues the updates and polls them onto its label.

    Returns ``False`` (without raising) when Anki's task manager is not
    available, so the caller can fall back to a synchronous plan — the add-on
    keeps working, just without the responsive path.
    """
    try:
        from aqt.operations import QueryOp

        if mw is None or getattr(mw, "col", None) is None:
            return False
        snapshot = (
            list(records)
            if records is not None
            else (list(sources.records) if sources is not None else None)
        )
        # The layered-call shape _replan uses: the reference kwarg is only
        # passed when a reference was actually named, so a plan_preview that
        # predates it keeps working untouched.
        reference_ids = tuple(reference_note_ids) if reference_note_ids else ()

        def run(col):
            if reference_ids:
                return plan_preview(
                    col,
                    cfg,
                    scope_note_ids,
                    records=snapshot,
                    sources=sources,
                    progress=progress,
                    reference_note_ids=reference_ids,
                )
            return plan_preview(
                col, cfg, scope_note_ids, records=snapshot, sources=sources, progress=progress
            )

        QueryOp(parent=parent, op=run, success=on_success).failure(on_failure).run_in_background()
        return True
    except Exception as exc:
        print(f"Mining Fixer: background planning unavailable: {exc}")
        return False


def detect_preview(
    col,
    cfg: dict,
    scope_note_ids,
    progress: Callable[[str, int, int], None] | None = None,
) -> DetectionPreview:
    """Detect issues on the selected notes (batch dialog preview).

    Reads exactly the selected records (chunked by id) and runs the pure,
    engine-free :func:`plan.detect_issues` over them; the bounded window
    around the selection supplies context for the slice-layout candidate
    and the same-line neighbour list only — no solving, no engines
    (QUALITY Q-C13). Selected notes of another note type are counted as
    excluded; ids that no longer exist as missing.
    """
    note_type_name = str(cfg.get("note_type_name") or "")
    note_type_id = col.models.id_for_name(note_type_name)
    if note_type_id is None:
        return DetectionPreview(error=f"Note type “{note_type_name}” not found.")
    ids = list(dict.fromkeys(int(n) for n in (scope_note_ids or [])))
    records = records_by_ids(col, ids, progress=progress)
    targets: list[NoteRecord] = []
    by_id: dict[int, NoteRecord] = {}
    excluded = 0
    for record in records:
        if record.notetype_id == note_type_id:
            targets.append(record)
            by_id[record.note_id] = record
        else:
            excluded += 1
    missing = len(ids) - len(records)
    noun = "note" if len(targets) == 1 else "notes"
    scope_label = f"selection ({len(targets)} {noun})"
    if excluded:
        scope_label += f" · {excluded} selected note(s) use a different note type"
    if missing:
        scope_label += f" · {missing} selected note(s) no longer exist"
    neighbours: tuple[int, ...] = ()
    neighbour_records_by_id: dict[int, NoteRecord] = {}
    context_records: list[NoteRecord] = list(targets)
    deck_name = str(cfg.get("deck_name") or "")
    needs_context = bool(cfg.get("fix_neighbours", True)) or bool(
        cfg.get("batch_scene_propagation", True)
    )
    if targets and deck_name and needs_context:
        # Load the bounded window around the selection (the reviewer's
        # shape) once, for both the same-line neighbour list and the
        # slice-layout candidate check: pure record logic, no engines, so
        # detection stays engine-free (Q-C13, T73).
        window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
        margin = REVIEWER_WINDOW_FACTOR * window_ms
        target_ids = [t.note_id for t in targets]
        bounded = deck_records_between(
            col, deck_name, note_type_name, min(target_ids) - margin, max(target_ids) + margin
        )
        if bounded is not None:
            expand_records = list(bounded)
            present = {r.note_id for r in expand_records}
            # A selected note outside the configured deck is planned by
            # solving from its own record; include it here too.
            expand_records.extend(t for t in targets if t.note_id not in present)
            context_records = expand_records
            if bool(cfg.get("fix_neighbours", True)):
                expanded = expand_scope_with_neighbours(
                    expand_records, cfg, target_ids, progress=progress
                )
                selected_ids = set(target_ids)
                neighbours = tuple(nid for nid in expanded if nid not in selected_ids)
                expand_by_id = {r.note_id: r for r in expand_records}
                neighbour_records_by_id = {
                    nid: expand_by_id[nid] for nid in neighbours if nid in expand_by_id
                }
    report = detect_issues(targets, cfg, context_records=context_records, progress=progress)
    return DetectionPreview(
        report=report,
        records_by_id=by_id,
        scope_label=scope_label,
        excluded=excluded,
        missing=missing,
        neighbours=neighbours,
        neighbour_records_by_id=neighbour_records_by_id,
    )


def detect_preview_in_background(
    parent,
    cfg: dict,
    scope_note_ids,
    on_success: Callable[[DetectionPreview], None],
    on_failure: Callable[[Exception], None],
    *,
    progress: Callable[[str, int, int], None] | None = None,
) -> bool:
    """Run :func:`detect_preview` off the UI thread; ``False`` when unavailable.

    Same ``QueryOp`` contract as :func:`plan_preview_in_background`:
    ``progress`` may be invoked from the worker thread and must be
    thread-safe without touching Qt.
    """
    try:
        from aqt.operations import QueryOp

        if mw is None or getattr(mw, "col", None) is None:
            return False
        QueryOp(
            parent=parent,
            op=lambda col: detect_preview(col, cfg, scope_note_ids, progress=progress),
            success=on_success,
        ).failure(on_failure).run_in_background()
        return True
    except Exception as exc:
        print(f"Mining Fixer: background detection unavailable: {exc}")
        return False


#: Kept for the batch detection context window and fixpoint growth; the
#: Reviewer path itself reads one ``window_days`` band only (T86).
REVIEWER_WINDOW_FACTOR = 2


def reviewer_neighbourhood_records(col, cfg: dict, note_id: int) -> list[NoteRecord] | None:
    """The current card and its same-subtitle-line neighbours, nothing else.

    One ``window_days`` band around the note (note ids are creation
    timestamps; ±3 days at the shipped default) fetched with one SQL read,
    then the pure neighbour expansion. No ±2-band margin (that was only for
    neighbours' own parent search), no word-mate fetch across the deck, no
    engines. Returns only the expanded scope records, so the click plan's
    ``PreparedSources`` indexes this line (~5–15 notes) rather than a whole
    window of unrelated cards. ``None`` when deck/note type is missing;
    an empty list when the reviewed note is gone or another note type.
    """
    deck_name = str(cfg.get("deck_name") or "")
    note_type_name = str(cfg.get("note_type_name") or "")
    nid = int(note_id)
    window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
    loaded = deck_records_between(col, deck_name, note_type_name, nid - window_ms, nid + window_ms)
    if loaded is None:
        return None
    by_id = {r.note_id: r for r in loaded}
    if nid not in by_id:
        note_type_id = col.models.id_for_name(note_type_name)
        for record in records_by_ids(col, [nid]):
            if note_type_id is not None and record.notetype_id == note_type_id:
                loaded.append(record)
                by_id[nid] = record
    if nid not in by_id:
        return []
    if bool(cfg.get("fix_neighbours", True)):
        scope_ids = expand_scope_with_neighbours(loaded, cfg, [nid])
    else:
        scope_ids = [nid]
    records = [by_id[i] for i in scope_ids if i in by_id]
    target = by_id.get(nid)
    if target is not None:
        present = {record.note_id for record in records}
        for source in same_word_scene_sources(target, loaded, cfg):
            if source.note_id not in present:
                records.append(source)
                present.add(source.note_id)
    return records


def reviewer_check(col, cfg: dict, note_id: int) -> ReviewerCheck:
    """Fast, engine-free quick check for the back-card control (Q-A15/T86).

    Reads the current note + its same-line neighbours (one narrow band) and
    runs :func:`plan.detect_issues` over just those records — no MeCab, no
    furigana generation, no word-mate fetch, no ±2-band read. Flags are the
    planner's actionable own-field categories; the click runs the real plan
    over the same limited neighbourhood.
    """
    deck_name = str(cfg.get("deck_name") or "")
    note_type_name = str(cfg.get("note_type_name") or "")
    records = reviewer_neighbourhood_records(col, cfg, note_id)
    if records is None:
        return ReviewerCheck(error=f"Deck “{deck_name}” or note type “{note_type_name}” not found.")
    nid = int(note_id)
    if not records or nid not in {r.note_id for r in records}:
        return ReviewerCheck(error="the reviewed card is not in the configured deck/note type.")
    report = detect_issues(records, cfg, context_records=records)
    actionable = frozenset(ACTIONABLE_CATEGORIES)
    scope = tuple(r.note_id for r in records)
    flagged = {
        rid: tuple(flag for flag in report.flags_by_note.get(rid, ()) if flag in actionable)
        for rid in scope
    }
    return ReviewerCheck(
        scope=scope,
        self_flags=flagged.get(nid, ()),
        neighbour_flags={rid: flags for rid, flags in flagged.items() if rid != nid and flags},
    )


def reviewer_check_in_background(
    parent,
    cfg: dict,
    note_id: int,
    on_success: Callable[[ReviewerCheck], None],
    on_failure: Callable[[Exception], None],
) -> bool:
    """Run :func:`reviewer_check` off the UI thread; ``False`` if unavailable.

    Still the one collection worker (the read needs the collection), but the
    operation is tiny: one band by note id plus pure field checks. The
    control shows ``Checking…`` while it runs.
    """
    try:
        from aqt.operations import QueryOp

        if mw is None or getattr(mw, "col", None) is None:
            return False
        QueryOp(
            parent=parent,
            op=lambda col: reviewer_check(col, cfg, note_id),
            success=on_success,
        ).failure(on_failure).run_in_background()
        return True
    except Exception as exc:
        print(f"Mining Fixer: reviewer quick check unavailable: {exc}")
        return False


def plan_reviewer_preview(col, cfg: dict, note_id: int) -> Preview:
    """Plan the reviewed card and its same-line neighbours only.

    Uses :func:`reviewer_neighbourhood_records` (one ``window_days`` band,
    no ±2 margin, no word-mate fetch) and disables the same-word duplicate
    expansion so one click fixes exactly the cards the back-card quick check
    looked at (owner decision 2026-12-30, T86). A card outside the configured
    deck is still planned through the same read (its own record is appended).
    """
    deck_name = str(cfg.get("deck_name") or "")
    note_type_name = str(cfg.get("note_type_name") or "")
    note_id = int(note_id)
    records = reviewer_neighbourhood_records(col, cfg, note_id)
    if records is None:
        return Preview(error=f"Deck “{deck_name}” or note type “{note_type_name}” not found.")
    if not records:
        return Preview(error=f"Note {note_id} is not in the configured deck/note type.")
    return plan_preview(col, cfg, [note_id], records=records, expand_definition_duplicates=False)


def plan_reviewer_in_background(
    parent,
    cfg: dict,
    note_id: int,
    on_success: Callable[[Preview], None],
    on_failure: Callable[[Exception], None],
) -> bool:
    """Run :func:`plan_reviewer_preview` off the UI thread; ``False`` if unavailable.

    ``QueryOp`` serialises collection reads with other collection work. Only
    the current card and its same-line neighbours are read, so the click's
    plan never queues a whole-deck plan behind the next card's render.
    Returns ``False`` (without raising) when Anki's task manager is
    unavailable, so the caller can fall back to a synchronous bounded plan.
    """
    try:
        from aqt.operations import QueryOp

        if mw is None or getattr(mw, "col", None) is None:
            return False
        QueryOp(
            parent=parent,
            op=lambda col: plan_reviewer_preview(col, cfg, note_id),
            success=on_success,
        ).failure(on_failure).run_in_background()
        return True
    except Exception as exc:
        print(f"Mining Fixer: reviewer background planning unavailable: {exc}")
        return False


def _note_state(note) -> NoteState:
    return NoteState(
        fields=dict(note.items()),
        tags=frozenset(note.tags),
    )


def read_state(col, note_id: int) -> NoteState:
    return _note_state(col.get_note(note_id))


def build_decision(
    col,
    plan: Plan,
    checked,
    cfg: dict,
    *,
    applied_tag: str | None = None,
    note_cache: dict[int, object] | None = None,
) -> ApplyDecision:
    """Re-assert the checked rows against the live collection.

    ``applied_tag`` is left unset by default: the tag means "the add-on is
    finished with this card", so it is applied by
    :func:`apply_plan_to_fixpoint` once the card has no work left (B12).

    ``note_cache`` receives every note this decision read, so the write pass
    can reuse those objects instead of asking the collection again. Nothing
    writes between the two calls, so the cached note is current.
    """

    def read(note_id: int) -> NoteState:
        note = col.get_note(note_id)
        if note_cache is not None:
            note_cache[note_id] = note
        return _note_state(note)

    return decide(
        plan,
        checked,
        read_state=read,
        applied_tag=applied_tag,
    )


def build_batch_decision(
    col,
    plan: Plan,
    rows,
    cfg: dict,
    *,
    applied_tag: str | None = None,
    note_cache: dict[int, object] | None = None,
) -> ApplyDecision:
    """Re-assert a batch selection: one ``(note_id, field)`` key per row."""
    return build_decision(
        col,
        plan,
        [(w.note_id, w.field) for w in rows],
        cfg,
        applied_tag=applied_tag,
        note_cache=note_cache,
    )


def apply_decision(
    col,
    decision: ApplyDecision,
    notes: Mapping[int, Any] | None = None,
) -> int:
    """Perform the writes. Returns the number of notes modified.

    One ``update_note`` per note, so Anki's own undo entry stays meaningful.
    A note that vanished or refused the write is skipped with a printed
    warning instead of aborting the rest of the run — verification then
    reports whatever did not land, and the log still allows an exact undo.

    ``notes`` holds the objects :func:`build_decision` already read for this
    pass; reusing them saves one collection read per note. It is not trusted
    for verification: that pass re-reads the collection on purpose.
    """
    fields_by_note: dict[int, list] = {}
    for write in decision.field_writes:
        fields_by_note.setdefault(write.note_id, []).append(write)
    tags_by_note = {tw.note_id: tw for tw in decision.tags_writes}
    all_note_ids = list(dict.fromkeys(list(fields_by_note) + list(tags_by_note)))
    modified = 0
    for note_id in all_note_ids:
        try:
            note = notes.get(note_id) if notes is not None else None
            if note is None:
                note = col.get_note(note_id)
            for write in fields_by_note.get(note_id, []):
                note[write.field] = write.new_value
            tw = tags_by_note.get(note_id)
            if tw is not None:
                for tag in set(tw.new_tags) - set(tw.old_tags):
                    note.add_tag(tag)
                for tag in set(tw.old_tags) - set(tw.new_tags):
                    note.remove_tag(tag)
            col.update_note(note)
            modified += 1
        except Exception as exc:
            print(f"Mining Fixer: could not write note {note_id}: {exc}")
    return modified


def notify_collection_changed(
    browser=None, *, reset: bool = True, reload_reviewer: bool = True
) -> None:
    """Notify Anki and any open editors/views that collection data has changed.

    When notes are written to the database via col.update_note:
    1. If ``reload_reviewer`` is true, ``card.load()`` clears the reviewer's
       cached note so opening the browser from the reviewer cannot load stale
       field data.
    2. If ``reset`` is true, ``mw.reset()`` synthesizes OpChanges and fires
       ``gui_hooks.operation_did_execute``, ``gui_hooks.state_did_reset``, and
       ``mw.update_undo_actions``. This tells Anki's reviewer, deck browser,
       and any open webviews (Svelte/JS) to reload.
    3. If a Browser is open (or was passed in), its table model and current editor
       are refreshed with the newly written note data from the database.
       Crucially, if the browser editor is not refreshed, closing the browser or
       switching cards causes Anki's editor saveNow() to flush stale editor
       contents back to SQLite, silently overwriting and reverting the applied fix!
    4. If EditCurrent is open, its editor is refreshed as well.

    The reviewer card control passes ``reset=False, reload_reviewer=False``:
    it re-renders the current answer itself, so a full reset would re-fetch the
    study queue (flipping the answer back to the question) or replay audio.
    The Browser/EditCurrent refresh below still runs in that path.
    """
    if mw is None or getattr(mw, "col", None) is None:
        return

    # 1. Clear cached _note on reviewer card if reviewing
    if reload_reviewer:
        try:
            reviewer = getattr(mw, "reviewer", None)
            card = getattr(reviewer, "card", None)
            if card is not None and hasattr(card, "load"):
                card.load()
        except Exception as exc:
            print(f"Mining Fixer: reviewer card reload failed: {exc}")

    # 2. Global Anki reset (OpChanges, gui_hooks, undo actions)
    if reset:
        try:
            mw.reset()
        except Exception as exc:
            print(f"Mining Fixer: mw.reset failed: {exc}")

    # 3. Locate open browser if not provided
    if browser is None:
        try:
            from aqt import dialogs

            browser = dialogs.getInstance("Browser")
        except Exception:
            browser = None

    # 4. Refresh open browser editor and table
    if browser is not None and not getattr(browser, "_closeEventHasCleanedUp", True):
        try:
            table = getattr(browser, "table", None)
            editor = getattr(browser, "editor", None)
            card = None
            if table is not None:
                if hasattr(table, "get_single_selected_card"):
                    card = table.get_single_selected_card()
                if card is None and hasattr(table, "get_current_card"):
                    card = table.get_current_card()
            if card is None and editor is not None:
                card = getattr(editor, "card", None)
            if card is not None:
                if hasattr(card, "load"):
                    card.load()
                if editor is not None and hasattr(editor, "set_note"):
                    note = card.note(reload=True) if hasattr(card, "note") else None
                    if note is not None:
                        editor.set_note(note)
            if table is not None and hasattr(table, "redraw_cells"):
                table.redraw_cells()
        except Exception as exc:
            print(f"Mining Fixer: browser refresh failed: {exc}")

    # 5. Refresh open EditCurrent dialog if open
    try:
        from aqt import dialogs

        for name in ("EditCurrent", "NewEditCurrent"):
            ec = dialogs.getInstance(name)
            if ec is not None and getattr(ec, "editor", None) is not None:
                editor = ec.editor
                card = getattr(editor, "card", None) or getattr(
                    getattr(mw, "reviewer", None), "card", None
                )
                if card is not None:
                    if hasattr(card, "load"):
                        card.load()
                    note = card.note(reload=True) if hasattr(card, "note") else None
                    if note is not None and hasattr(editor, "set_note"):
                        editor.set_note(note)
    except Exception as exc:
        print(f"Mining Fixer: EditCurrent refresh failed: {exc}")


def open_note_in_browser(col, note_id: int):
    """Open Anki's Browser on ``note_id``'s first card; return the Browser.

    Read-only navigation — nothing is written to the collection. Goes
    through ``DialogManager.open`` (the entry point ``mw.onBrowse`` uses),
    so an open Browser is reused: it searches by note id and selects the
    card, which puts the note in its editor firsthand; a closed Browser is
    created on the same terms. Returns ``None`` when there is no main
    window, the note no longer exists, or the Browser cannot be opened —
    callers show that failure instead of raising.
    """
    if mw is None or col is None:
        return None
    try:
        nid = int(note_id)
    except (TypeError, ValueError):
        return None
    try:
        note = col.get_note(nid)
    except Exception:
        return None
    card = None
    for card_ids in (
        lambda: note.card_ids(),
        lambda: [existing.id for existing in note.cards()],
        lambda: col.card_ids_of_note(nid),
    ):
        try:
            ids = list(card_ids())
        except Exception:
            continue
        if ids:
            try:
                card = col.get_card(ids[0])
            except Exception:
                card = None
            break
    search_term: Any
    try:
        from anki.collection import SearchNode

        search_term = SearchNode(nids=SearchNode.IdList(ids=[nid]))
    except Exception:
        search_term = f"nid:{nid}"
    try:
        from aqt import dialogs

        browser = dialogs.open("Browser", mw, card=card, search=(search_term,))
    except Exception as exc:
        print(f"Mining Fixer: could not open the Browser at note {nid}: {exc}")
        return None
    return browser


def undo_folder() -> Path:
    path = Path(mw.pm.profileFolder()) / UNDO_FOLDER / "undo"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_run_log(decision: ApplyDecision, meta: dict) -> Path:
    """Persist the run's exact inverse next to the profile."""
    log = build_run_log(decision, meta)
    # Microseconds: two runs inside the same second must not overwrite each
    # other's undo log.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = undo_folder() / f"run-{stamp}.json"
    path.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def latest_run_log() -> tuple[Path, dict] | None:
    """The newest undo log, including runs logged by the pre-rename build."""
    return latest_run_log_in([undo_folder(), legacy_undo_folder()])


def legacy_undo_folder() -> Path:
    """Where the pre-rename build kept its undo logs; read only."""
    return Path(mw.pm.profileFolder()) / LEGACY_UNDO_FOLDER / "undo"


def restore_from_log(col, log: dict) -> ApplyDecision:
    """Decide how to undo a logged run against the live collection."""
    return decide_undo(
        run_log_records(log),
        read_state=lambda note_id: read_state(col, note_id),
    )


# --- batch runs -------------------------------------------------------

#: Notes written per backend pass. Keeps a bulk run responsive and means an
#: interruption leaves a partially applied, fully logged run instead of a
#: single half-finished transaction.
BATCH_CHUNK_NOTES = 100


@dataclass
class BatchResult:
    writes: int = 0
    modified: int = 0
    log_path: Path | None = None
    backup_created: bool | None = None
    problems: list[str] = field(default_factory=list)
    #: The user pressed Cancel during the run. The pass stopped between
    #: chunks: a partial but fully logged run (the log covers the whole
    #: decision, and Undo restores only the values actually written).
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems


class MiningApplyProgress:
    """Anki's ProgressManager as the Apply's progress bar and Cancel button.

    Synchronous bulk applies run on the UI thread, so Anki would look frozen
    for a whole-deck run with no feedback. Anki's ``ProgressManager`` pumps
    events while it is open, so wrapping the chunk loop in it keeps the window
    alive and offers its own Cancel. This is the *only* place the Apply touches
    Qt; the pure controller takes a tiny ``update``/``cancelled`` protocol, so
    the fixpoint stays testable headless. Every call is guarded: with no Anki
    (tests) it is a no-op and the run simply has no progress bar.
    """

    def __init__(self, parent=None) -> None:
        self._parent = parent
        self._started = False

    @staticmethod
    def _manager():
        if mw is None:
            return None
        return getattr(mw, "progress", None)

    def _ensure_started(self) -> None:
        if self._started:
            return
        manager = self._manager()
        if manager is None or not hasattr(manager, "start"):
            return
        try:
            manager.start(label="Mining Fixer: fixing cards…", max=0, parent=self._parent)
            self._started = True
        except Exception:
            self._started = False

    def update(self, label: str, value: int, maximum: int) -> None:
        self._ensure_started()
        manager = self._manager()
        if manager is None or not self._started or not hasattr(manager, "update"):
            return
        with contextlib.suppress(Exception):
            manager.update(label=label, value=value, max=maximum)
        # Anki's ProgressManager in this version does not pump the event loop
        # from update(), so a synchronous bulk write would leave the dialog
        # unrepainted and drop the Cancel click. Pumping here (the run is on the
        # UI thread and the dialog is application-modal) lets it paint and lets
        # want_cancel() see the click at the next chunk boundary.
        with contextlib.suppress(Exception):
            if mw is not None and hasattr(mw, "app"):
                mw.app.processEvents()

    @property
    def cancelled(self) -> bool:
        manager = self._manager()
        if manager is None or not hasattr(manager, "want_cancel"):
            return False
        try:
            return bool(manager.want_cancel())
        except Exception:
            return False

    def finish(self) -> None:
        manager = self._manager()
        if self._started and manager is not None and hasattr(manager, "finish"):
            with contextlib.suppress(Exception):
                manager.finish()
        self._started = False


def _take_backup(col) -> tuple[bool | None, str | None]:
    """Deliberate no-op, retained for call-site compatibility (Q-P1).

    Full collection backup archives (.colpkg) freeze the host on large
    profiles (5+ seconds on a 250MB collection) and overwrite unrelated
    review history if restored. The add-on's pre-write JSON inverse log
    (Q-A6) provides surgical, instant, and reliable undo. Never calls
    ``col.create_backup``; always returns ``(False, None)``.
    """
    return False, None


def preflight_fields(col, decision: ApplyDecision) -> list[str]:
    """Refuse a run whose field names do not exist on the target note type.

    The configured field list can drift from the collection (renamed note
    type, edited config). Writing an unknown field would raise halfway
    through a bulk run, so this is checked up front, before anything is
    touched.

    One note's schema is enough: every target is of the configured note type
    (``plan_preview`` excludes other types), so the field names are shared.
    Reading every note here was a third full pass over the selection.
    """
    problems: list[str] = []
    if not decision.field_writes:
        return problems
    names: set[str] | None = None
    for note_id in decision.touched_notes:
        try:
            names = set(col.get_note(note_id).keys())
            break
        except Exception:
            continue  # vanished notes are reported by verification instead
    if names is None:
        return problems
    for write in decision.field_writes:
        if write.field not in names:
            problems.append(f"note {write.note_id}: field “{write.field}” is not on its note type")
    return problems


def apply_batch(
    col,
    decision: ApplyDecision,
    meta: dict,
    *,
    take_backup: bool = True,
    media_exists: Callable[[str], bool] | None = None,
    notes: Mapping[int, object] | None = None,
    progress=None,
    progress_label: str = "Fixing cards…",
) -> BatchResult:
    """Write a bulk decision: preflight, log first, chunk, verify.

    The run log is written *before* the first write, so an interrupted or
    crashed run is still exactly reversible — undo only restores fields that
    still hold the value this run wrote. No full-collection backup is taken:
    ``_take_backup`` is a deliberate no-op (Q-P1) and never fails an Apply;
    the pre-write inverse log is the safety net.

    ``take_backup`` is retained for call-site compatibility (the fixpoint
    passes it only for its first pass); it has no effect while
    ``_take_backup`` remains a no-op.

    ``media_exists`` is the verification probe. The fixpoint passes its own
    cached checker so one Apply stats each media file at most once, instead
    of rebuilding a checker (and re-calling ``col.media.dir()``) per file.
    """
    result = BatchResult(writes=decision.row_count())
    if not decision.row_count():
        return result
    field_problems = preflight_fields(col, decision)
    if field_problems:
        result.problems.extend(field_problems)
        result.problems.append("nothing was written")
        return result
    if take_backup:
        created, error = _take_backup(col)
        result.backup_created = created
        if error is not None:
            result.problems.append(f"backup failed, nothing was written: {error}")
            return result
    result.log_path = write_run_log(decision, meta)
    note_ids = decision.touched_notes
    total = len(note_ids)
    if progress is not None:
        progress.update(progress_label, 0, total)
    written_rows = 0
    for start in range(0, total, BATCH_CHUNK_NOTES):
        chunk = note_ids[start : start + BATCH_CHUNK_NOTES]
        subset = decision_subset(decision, chunk)
        written_rows += subset.row_count()
        result.modified += apply_decision(col, subset, notes=notes)
        if progress is not None:
            progress.update(progress_label, min(start + len(chunk), total), total)
            if progress.cancelled:
                # Stop between chunks: the run log (written above, covering the
                # whole decision) still makes the partial run exactly reversible
                # — undo only restores fields that hold the value this run wrote.
                result.writes = written_rows
                result.cancelled = True
                return result
    result.problems.extend(
        verify_writes(
            decision,
            lambda nid: read_state(col, nid),
            media_exists=media_exists or (lambda name: _media_exists(col, name)),
        )
    )
    return result


#: One Apply may re-plan this many times to reach a fixpoint (QUALITY Q-A2).
#: A residual after this bound is a defect the scene audit's class F reports.
MAX_APPLY_PASSES = 4


def _replan(
    col,
    cfg: dict,
    scope,
    records_by_id: Mapping[int, NoteRecord] | None,
    media_checker: MediaExistenceChecker | None = None,
    reference_note_ids: Iterable[int] | None = None,
    furigana_generator=None,
    morph_tokenizer=None,
):
    """Re-plan one pass against the live state, preferring the in-memory records.

    Both scope expansions are switched off here: the target set was fixed
    when the user opened the preview (QUALITY Q-C4), so a pass must not
    grow it. Scope growth after identity-changing writes is handled once,
    by the caller's closure check between passes (QUALITY Q-A2), never by
    widening this re-plan. The layered calls keep the controller usable
    with the plain ``plan_preview(col, cfg, scope_note_ids=...)`` signature.

    ``media_checker`` carries one Apply's shared media cache into every pass,
    so re-planning does not re-stat the same files four times; the engine
    pair likewise carries its per-input memo caches across passes.
    """
    shared = {"media_checker": media_checker} if media_checker is not None else {}
    if furigana_generator is not None:
        shared = {**shared, "furigana_generator": furigana_generator}
    if morph_tokenizer is not None:
        shared = {**shared, "morph_tokenizer": morph_tokenizer}
    if reference_note_ids:
        # A named reference stays named for every pass of the fixpoint; the
        # snapshot it rides in on is refreshed per touched note by the caller.
        shared = {**shared, "reference_note_ids": tuple(reference_note_ids)}
    fixed_scope = {"expand_neighbours": False, "expand_definition_duplicates": False}
    attempts: list[dict] = []
    if records_by_id is not None:
        values = list(records_by_id.values())
        attempts.append({**shared, "records": values, **fixed_scope})
        # A plan_preview that predates the scope flags still gets the snapshot
        # and cannot grow the scope (the duplicate expansion did not exist).
        attempts.append({**shared, "records": values})
    attempts.append({**shared, **fixed_scope})
    attempts.append(dict(shared))
    for extra in attempts:
        try:
            return plan_preview(col, cfg, scope_note_ids=list(scope), **extra)
        except TypeError:
            continue
    if media_checker is not None:
        return plan_preview(col, cfg, scope_note_ids=list(scope), media_checker=media_checker)
    return plan_preview(col, cfg, scope_note_ids=list(scope))


def _fetch_growth_into(
    col,
    cfg: dict,
    grown_scope: list[int],
    added: list[int],
    records_by_id: dict[int, NoteRecord],
) -> None:
    """Merge records closure growth needs but the snapshot lacks.

    Fetches only the added cards' own ±2-band intervals and word-mates of
    the grown scope (one LIKE query) — never a min-to-max span read.
    Missing deck/type (``None`` reads) simply leaves the snapshot as-is;
    the grown cards themselves load by id in the next re-plan.
    """
    if col is None:
        return
    deck_name = str(cfg.get("deck_name") or "")
    note_type_name = str(cfg.get("note_type_name") or "")
    window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
    margin = REVIEWER_WINDOW_FACTOR * window_ms
    fetched = _fetch_band_records(col, deck_name, note_type_name, _band_intervals(added, margin))
    for record in fetched or []:
        records_by_id.setdefault(record.note_id, record)
    terms = _mate_terms(records_by_id.values(), set(grown_scope))
    if _within_mate_term_cap(terms):
        mates = deck_records_matching_expressions(col, deck_name, note_type_name, terms)
        for record in mates or []:
            records_by_id.setdefault(record.note_id, record)


def apply_plan_to_fixpoint(
    col,
    cfg: dict,
    scope,
    meta: dict,
    first_decision: ApplyDecision | None = None,
    *,
    take_backup: bool = True,
    excluded_keys: AbstractSet[tuple[int, str]] = frozenset(),
    initial_records: Mapping[int, NoteRecord] | None = None,
    progress=None,
    reference_note_ids: Iterable[int] | None = None,
) -> BatchResult:
    """One Apply is the whole fix (QUALITY Q-A2).

    A card completed by this pass becomes a scene source; a neighbour that
    needs its media would otherwise wait for the next Apply. So each pass
    re-plans on the *current* collection (real post-write state, never a
    simulation), selects the default rows (minus any ``excluded_keys`` the user
    explicitly unchecked in the preview dialog), decides and writes — and the
    loop stops when a pass has nothing to write. ``reference_note_ids`` are
    forwarded to every re-plan, so a fixpoint pass never loses the named
    reference the preview was built with. When ``take_backup`` is true,
    it backs up once before the first real pass. It reports a residual if the
    pass bound is hit, and merges the per-pass undo logs into one so Undo
    reverses the whole Apply.

    Termination is judged over the fetched snapshot, not only the frozen
    scope: when a pass writes nothing, scope closure is re-run over the
    in-memory records (refreshed for every touched note). A write in
    this Apply can join new cards to the scope (an identity cascade;
    card 1726252908976, 2026-12-29) — growth found there adopts the
    grown scope (fetching only the added cards' bands/mates) and the
    passes continue in the same run, so the next probe finds no new
    target (QUALITY Q-A2). The probe/preview snapshot is fetch-closed
    (``_bounded_scope_records`` fetches mates and bands until closure
    is stable), so this check is normally a no-op scan over records
    already in memory — no fresh plan, no wide re-read.
    """
    combined = BatchResult()
    log_paths: list[Path] = []
    decision = first_decision
    cleared = False
    backed_up = not take_backup
    records_by_id: dict[int, NoteRecord] | None = (
        dict(initial_records) if initial_records is not None else None
    )
    final_plan: Plan | None = None
    touched: set[int] = set()
    # The last write this Apply made for each field and tag set. Verification
    # reads the state *after the whole Apply*, so a problem an early pass
    # reported must not survive once a later pass has fixed it (Q-A2).
    expected_fields: dict[tuple[int, str], FieldWrite] = {}
    expected_tags: dict[int, TagsWrite] = {}
    # One media cache for the whole Apply: every pass and the settled
    # verification share it, so each referenced file is stat-ed at most once
    # (a media file cannot appear or vanish mid-Apply).
    media_checker = MediaExistenceChecker(_media_dir_of(col))
    # One engine pair for the whole Apply (see _replan): shared memo
    # caches mean each distinct sentence pays its engine round-trip once
    # per Apply, not once per pass.
    shared_generator = None
    shared_tokenizer = None
    if col is not None:
        with contextlib.suppress(Exception):
            shared_generator = japanese_support_furigana_generator(col)
        with contextlib.suppress(Exception):
            shared_tokenizer = japanese_support_morph_tokenizer(col)
    growth_rounds = 0
    pass_index = 0
    while pass_index < MAX_APPLY_PASSES:
        # Notes read while deciding this pass are current when it writes: no
        # write happens in between. Verification still re-reads on purpose.
        note_cache: dict[int, object] = {}
        if decision is None:
            if progress is not None:
                progress.update(f"Planning fixes — pass {pass_index + 1}", 0, 0)
            preview = _replan(
                col,
                cfg,
                scope,
                records_by_id,
                media_checker,
                reference_note_ids=reference_note_ids,
                furigana_generator=shared_generator,
                morph_tokenizer=shared_tokenizer,
            )
            if preview.plan is None or preview.error:
                combined.problems.append(preview.error or "could not rebuild the plan")
                break
            prev_by_id = getattr(preview, "records_by_id", None)
            if records_by_id is None and prev_by_id:
                records_by_id = dict(prev_by_id)
            selection = select(preview.plan, default_ops(cfg))
            rows = (
                [w for w in selection.rows if (w.note_id, w.field) not in excluded_keys]
                if excluded_keys
                else selection.rows
            )
            decision = build_batch_decision(col, preview.plan, rows, cfg, note_cache=note_cache)
            final_plan = preview.plan
        if not decision.row_count():
            # Termination check over the snapshot (see docstring): writes
            # in this Apply may have joined new cards to the scope. The
            # closure re-run is in-memory over records already fetched;
            # only genuinely new cards trigger targeted band/mate fetches.
            snapshot = records_by_id
            if snapshot is None:
                cleared = True
                break
            if not all(hasattr(record, "get") for record in snapshot.values()):
                cleared = True
                break
            grown_scope, _n, _d = _expand_scope_closure(
                list(snapshot.values()),
                cfg,
                list(scope),
                expand_neighbours=True,
                expand_definition_duplicates=True,
                sources=None,
                morph_tokenizer=shared_tokenizer,
                exclude=frozenset(reference_note_ids or ()),
            )
            added = [nid for nid in grown_scope if nid not in set(scope)]
            if not added:
                cleared = True
                break
            if growth_rounds >= MAX_APPLY_PASSES:
                combined.problems.append(
                    f"still {len(added)} card(s) joined the scope after "
                    f"{MAX_APPLY_PASSES} growth passes — press Apply again"
                )
                break
            growth_rounds += 1
            _fetch_growth_into(col, cfg, grown_scope, added, snapshot)
            scope = tuple(grown_scope)
            decision = None
            pass_index = 0
            continue
        touched.update(getattr(decision, "touched_notes", ()) or ())
        result = apply_batch(
            col,
            decision,
            meta,
            take_backup=not backed_up,
            media_exists=media_checker.exists,
            notes=note_cache,
            progress=progress,
            progress_label=f"Fixing cards — pass {pass_index + 1}/{MAX_APPLY_PASSES}",
        )
        backed_up = True  # at most one (no-op) backup attempt per Apply, before its first pass
        combined.writes += result.writes
        combined.modified += result.modified
        if result.cancelled:
            # The user stopped the run. Keep the partial run's log so Undo
            # reverses exactly what was written, and skip the residual check,
            # the settled verification and the clean-run tag (the plan they
            # would judge is stale).
            if result.log_path is not None:
                log_paths.append(result.log_path)
            combined.cancelled = True
            break
        if result.log_path is None:
            # The pass aborted before writing (a missing field, a failed
            # backup): its problems describe no written state, so keep them.
            combined.problems.extend(result.problems)
        else:
            # A write pass: remember the final expected value so the whole
            # Apply is verified once, against the settled collection.
            for write in getattr(decision, "field_writes", None) or ():
                expected_fields[(write.note_id, write.field)] = write
            for write in getattr(decision, "tags_writes", None) or ():
                expected_tags[write.note_id] = write
        if result.backup_created:
            combined.backup_created = True
        if result.log_path is not None:
            log_paths.append(result.log_path)
        # A problem on any card must not stop the fixpoint (Q-A2): re-plan on
        # the real post-write state so a card whose work only becomes possible
        # once the rest of the pass landed (furigana, scene fills) is finished
        # in this Apply. The pass bound still caps retries; problems are
        # reported, and a persistent residual is caught by the re-plan below.
        if records_by_id is not None and col is not None and hasattr(col, "get_note"):
            for nid in getattr(decision, "touched_notes", ()) or ():
                try:
                    note = col.get_note(nid)
                    records_by_id[nid] = _record_for_note(note)
                except Exception:
                    records_by_id.pop(nid, None)
        decision = None  # next pass plans again on the state this pass wrote
        pass_index += 1
    if combined.cancelled:
        # A cancelled Apply leaves a partial but fully logged run. Merge the
        # pass logs so one Undo reverses what was written, and stop here: the
        # residual check, the settled verification and the clean-run tag would
        # all judge a plan the cancel made stale.
        merge_run_logs(log_paths)
        if log_paths:
            combined.log_path = log_paths[-1]
        return combined
    if not cleared and not combined.problems:
        # The pass bound was hit while the last pass still wrote. Re-plan once
        # and say so; a silent residual would break Q-A2 without a trace.
        preview = _replan(
            col,
            cfg,
            scope,
            records_by_id,
            media_checker,
            reference_note_ids=reference_note_ids,
            furigana_generator=shared_generator,
            morph_tokenizer=shared_tokenizer,
        )
        if preview.plan is not None:
            final_plan = preview.plan
            remaining = select(preview.plan, default_ops(cfg))
            residual = (
                [w for w in remaining.rows if (w.note_id, w.field) not in excluded_keys]
                if excluded_keys
                else remaining.rows
            )
            if residual:
                combined.problems.append(
                    f"still {len(residual)} row(s) to write after "
                    f"{MAX_APPLY_PASSES} passes — press Apply again"
                )
    # Verify the *settled* collection once, not each pass's snapshot: re-read
    # every field and tag this Apply wrote and report only what is still wrong
    # now. An earlier pass's problem that a later pass fixed must not appear.
    if (expected_fields or expected_tags) and col is not None and hasattr(col, "get_note"):
        settled = ApplyDecision(
            field_writes=list(expected_fields.values()),
            tags_writes=list(expected_tags.values()),
        )
        combined.problems.extend(
            verify_writes(
                settled,
                lambda nid: read_state(col, nid),
                media_exists=media_checker.exists,
            )
        )
    # The `applied_tag` means "the add-on is finished with this card", so it is
    # written last, only for notes that ended the whole Apply with nothing left
    # to do (no residual row, no guarded row, no reported reason, no row the
    # user explicitly declined). A half-fixed card is never tagged (B12).
    tag_path = _tag_finished_clean_notes(col, cfg, final_plan, touched, excluded_keys=excluded_keys)
    if tag_path is not None:
        log_paths.append(tag_path)
    merge_run_logs(log_paths)
    if log_paths:
        combined.log_path = log_paths[-1]
    return combined


def _notes_finished_clean(
    plan: Plan,
    touched: Iterable[int],
    *,
    ops: frozenset[str] = frozenset(),
    excluded_keys: AbstractSet[tuple[int, str]] = frozenset(),
) -> list[int]:
    """Notes that end the Apply with no work and no guard left (B12).

    A note is *finished* when the final plan proposes no unchecked row of an
    enabled op for it, no selected row survived for it, it carries no reason,
    and the user did not decline any of its rows. A row whose tier the user
    switched off is excluded by policy, not owed (``select``'s rule), so it
    does not block the tag. Notes the run never touched are not candidates.
    """
    writes = getattr(plan, "writes", ())
    reasons = getattr(plan, "reasons", {})
    owed: set[int] = {w.note_id for w in writes if not w.default_checked and w.op in ops}
    residual = {w.note_id for w in select(plan, ops).rows}
    declined = {note_id for note_id, _field in excluded_keys}
    blocked = owed | residual | set(reasons) | declined
    return [note_id for note_id in sorted(set(touched)) if note_id not in blocked]


def _tag_finished_clean_notes(
    col,
    cfg: dict,
    plan: Plan | None,
    touched: Iterable[int],
    *,
    excluded_keys: AbstractSet[tuple[int, str]] = frozenset(),
) -> Path | None:
    """Write the ``applied_tag`` onto every note the Apply finished cleanly."""
    tag = str(cfg.get("applied_tag") or "")
    if not tag or not isinstance(plan, Plan) or col is None or not hasattr(col, "get_note"):
        return None
    clean = _notes_finished_clean(plan, touched, ops=default_ops(cfg), excluded_keys=excluded_keys)
    if not clean:
        return None
    rows: list[PlannedWrite] = []
    for note_id in clean:
        state = read_state(col, note_id)
        if tag.lower() in {existing.lower() for existing in state.tags}:
            continue
        rows.append(
            PlannedWrite(
                note_id=note_id,
                field="tags",
                op=OP_ADD_TAGS,
                old_value=" ".join(sorted(state.tags)),
                new_value=" ".join(sorted({*state.tags, tag})),
                default_checked=True,
                badges=("card-finished-clean",),
            )
        )
    if not rows:
        return None
    finished = Plan(writes=tuple(rows))
    decision = build_batch_decision(
        col,
        finished,
        rows,
        cfg,
        applied_tag=None,
    )
    if not decision.row_count():
        return None
    result = apply_batch(col, decision, {"kind": "finish-tag"}, take_backup=False)
    return result.log_path


def dry_run_folder() -> Path:
    path = Path(mw.pm.profileFolder()) / UNDO_FOLDER / "dry-runs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_dry_run(plan: Plan, records_by_id: dict[int, NoteRecord], selection, meta: dict) -> Path:
    """Write the readable preview for a batch the user did not apply."""
    from .report import render_batch_summary

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = dry_run_folder() / f"batch-{stamp}.md"
    path.write_text(render_batch_summary(plan, records_by_id, selection, meta), encoding="utf-8")
    return path


def write_detection_report(text: str) -> Path:
    """Write the batch dialog's detection summary for the record."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = dry_run_folder() / f"detection-{stamp}.md"
    path.write_text(text, encoding="utf-8")
    return path
