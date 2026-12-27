"""Apply engine: turn a checked plan into writes, atomically per note.

Pure module: no anki/aqt imports, so every safety rule is unit-testable
without Anki. The collection adapter supplies the live values through
``read_state`` and performs the returned writes.

Rules enforced here:

- **Per-note atomicity.** If any checked row of a note no longer matches the
  collection, *no* row of that note is written. A half-applied card — full
  scene sentence copied but the bold repair skipped, or tags added without
  the fills — is worse than an untouched card.
- **Already-applied rows are recognised**, never double-written, so running
  the same plan twice is a no-op instead of an error.
- **The tag operation only ever adds.** A note that gained tags since the
  preview keeps them; the op is applied as a union.
- **Undo is exact**: it restores the values this run replaced and removes
  exactly the tags this run added, with the same atomicity rule.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .fieldconfig import image_files, sound_files
from .plan import OP_ADD_TAGS, Plan, PlannedWrite

__all__ = [
    "OP_RESTORE",
    "ApplyDecision",
    "FieldWrite",
    "NoteState",
    "SelectionKey",
    "SkippedNote",
    "TagsWrite",
    "build_run_log",
    "decide",
    "decide_undo",
    "decision_subset",
    "latest_run_log_in",
    "merge_run_logs",
    "run_log_records",
    "run_after_editor_saved",
    "verify_writes",
]

#: Op label for writes that put a previous value back during an undo.
OP_RESTORE = "restore"

#: ``(note_id, field)`` — identifies one preview row / one checkbox.
SelectionKey = tuple[int, str]

#: Reads the live state of a note from whatever backend is in use.
StateReader = Callable[[int], "NoteState"]


@dataclass(frozen=True)
class NoteState:
    """One note as the apply step sees it: field values and tags."""

    fields: Mapping[str, str]
    tags: frozenset[str]


@dataclass(frozen=True)
class FieldWrite:
    note_id: int
    field: str
    op: str
    old_value: str
    new_value: str


@dataclass(frozen=True)
class TagsWrite:
    note_id: int
    op: str
    old_tags: tuple[str, ...]
    new_tags: tuple[str, ...]


@dataclass(frozen=True)
class SkippedNote:
    """A note the plan wanted to touch but the apply step declined to."""

    note_id: int
    reason: str
    rows: tuple[str, ...]


@dataclass
class ApplyDecision:
    field_writes: list[FieldWrite] = field(default_factory=list)
    tags_writes: list[TagsWrite] = field(default_factory=list)
    skipped: list[SkippedNote] = field(default_factory=list)

    @property
    def touched_notes(self) -> list[int]:
        return sorted(
            {w.note_id for w in self.field_writes} | {w.note_id for w in self.tags_writes}
        )

    def row_count(self) -> int:
        return len(self.field_writes) + len(self.tags_writes)


def _row_label(write: PlannedWrite) -> str:
    return f"{write.field}:{write.op}"


def _tag_key(tags: Iterable[str]) -> frozenset[str]:
    """Tags compare case-insensitively, like Anki's own tag matching."""
    return frozenset(tag.lower() for tag in tags)


def _merge_tags(base: Iterable[str], extra: Iterable[str]) -> set[str]:
    """Union of tags keeping the first spelling seen for each (case-folded) tag."""
    merged: dict[str, str] = {}
    for tag in base:
        merged.setdefault(tag.lower(), tag)
    for tag in extra:
        merged.setdefault(tag.lower(), tag)
    return set(merged.values())


def _already_applied(write: PlannedWrite, state: NoteState) -> bool:
    if write.op == OP_ADD_TAGS:
        return _tag_key(write.new_value.split()) <= _tag_key(state.tags)
    return state.fields.get(write.field, "") == write.new_value


def _is_stale(write: PlannedWrite, state: NoteState) -> bool:
    if write.op == OP_ADD_TAGS:
        # Adding is safe as long as the note still carries the tags the
        # preview assumed; tags gained since then are kept, not removed.
        return not _tag_key(write.old_value.split()) <= _tag_key(state.tags)
    return state.fields.get(write.field, "") != write.old_value


def run_after_editor_saved(
    browser, run: Callable[[], None], schedule: Callable[[Callable[[], None]], None] | None = None
) -> None:
    """Run ``run`` only after the host's note editor has saved pending changes.

    Anki's Browser editor saves asynchronously: ``editor.call_after_note_saved``
    queues a save and invokes the callback afterwards. Writing the collection
    while such a save is in flight lets a stale editor save overwrite what we
    just wrote, and it interleaves our writes with Anki's own save/close
    machinery — the known legacy-editor teardown crash
    (``editor_legacy.cleanup`` → ``set_note(None)`` → ``widget.hide()`` on an
    already-deleted widget, reported from Anki's own frames).

    Duck-typed and headless: any object exposing ``call_after_note_saved`` is
    treated as an editor. If there is no editor, the method is missing, or the
    flush raises, ``run`` happens immediately — the user pressed Apply, so a
    best-effort write beats a silent no-op.

    Anki delivers the save callback through an async webview eval, so a torn
    down editor can drop it. ``schedule`` (e.g. ``QTimer.singleShot``) lets the
    caller arm a safety net: ``run`` executes at most once, whichever path
    arrives first.
    """
    finished = False

    def once() -> None:
        nonlocal finished
        if finished:
            return
        finished = True
        run()

    try:
        editor = getattr(browser, "editor", None) if browser is not None else None
        flush = getattr(editor, "call_after_note_saved", None)
    except Exception:
        # A closed Browser's deleted Qt wrapper raises RuntimeError on
        # attribute access rather than lacking the attribute; a stale
        # reference is still "no editor" for a best-effort flush.
        editor = None
        flush = None
    if callable(flush):
        try:
            flush(once)
        except Exception as exc:
            print(f"Mining Fixer: could not flush the editor first: {exc}")
            once()
            return
        if schedule is not None:
            with contextlib.suppress(Exception):
                schedule(once)
        return
    once()


def decide(
    plan: Plan,
    checked: Iterable[SelectionKey],
    read_state: StateReader,
    applied_tag: str | None = None,
) -> ApplyDecision:
    """Decide what to write for the checked rows of ``plan``.

    ``checked`` holds the ``(note_id, field)`` rows the user accepted;
    ``applied_tag`` (config ``applied_tag``) is added to every note this run
    writes, so a filled card is recognisable later.
    """
    wanted = set(checked)
    rows_by_note: dict[int, list[PlannedWrite]] = {}
    for write in plan.writes:
        if (write.note_id, write.field) in wanted:
            rows_by_note.setdefault(write.note_id, []).append(write)

    decision = ApplyDecision()
    for note_id in sorted(rows_by_note):
        rows = rows_by_note[note_id]
        state = read_state(note_id)

        # A row that already holds its target value is a repeat, not a
        # conflict — that is what makes re-running a plan a no-op.
        pending: list[PlannedWrite] = []
        stale: list[str] = []
        for write in rows:
            if _already_applied(write, state):
                continue
            if _is_stale(write, state):
                stale.append(_row_label(write))
            else:
                pending.append(write)

        if stale:
            decision.skipped.append(SkippedNote(note_id, "changed since preview", tuple(stale)))
            continue

        if not pending:
            decision.skipped.append(
                SkippedNote(note_id, "already applied", tuple(_row_label(w) for w in rows))
            )
            continue

        for write in pending:
            if write.op == OP_ADD_TAGS:
                continue  # folded into the single tag write below
            decision.field_writes.append(
                FieldWrite(
                    note_id=note_id,
                    field=write.field,
                    op=write.op,
                    old_value=write.old_value,
                    new_value=write.new_value,
                )
            )

        final_tags = set(state.tags)
        for write in pending:
            if write.op == OP_ADD_TAGS:
                final_tags = _merge_tags(final_tags, write.new_value.split())
        if applied_tag:
            final_tags = _merge_tags(final_tags, [applied_tag])
        if _tag_key(final_tags) != _tag_key(state.tags):
            decision.tags_writes.append(
                TagsWrite(
                    note_id=note_id,
                    op=OP_ADD_TAGS,
                    old_tags=tuple(sorted(state.tags)),
                    new_tags=tuple(sorted(final_tags)),
                )
            )
    return decision


def decision_subset(decision: ApplyDecision, note_ids: Iterable[int]) -> ApplyDecision:
    """The part of a decision that touches ``note_ids`` (for chunked writes)."""
    wanted = set(note_ids)
    return ApplyDecision(
        field_writes=[w for w in decision.field_writes if w.note_id in wanted],
        tags_writes=[w for w in decision.tags_writes if w.note_id in wanted],
        skipped=[s for s in decision.skipped if s.note_id in wanted],
    )


def verify_writes(decision: ApplyDecision, read_state: StateReader, media_exists=None) -> list[str]:
    """Re-read the collection and prove every write landed *and* is sane.

    A bulk run needs proof, not faith: the caller applies, then asks the
    collection what it actually holds. Beyond the verbatim check — did the
    value land? — the fields this run wrote are checked for the semantic
    defects the author found by hand: more than one bold item, a ruby that no
    longer describes its sentence, and media references whose files do not
    exist (``media_exists`` is optional; pass a checker to enable that one).

    Only fields this Apply wrote are inspected. A pre-existing quirk elsewhere
    on the note (say, a picture that was already missing from the media folder)
    is not this run's work and is not reported as a failed check: the user
    asked "was my card fixed?", and an unrelated defect would only make that
    answer look like a failure. Empty list means every write landed and every
    field this run touched is coherent.
    """
    problems: list[str] = []
    by_note: dict[int, list[FieldWrite]] = {}
    for write in decision.field_writes:
        by_note.setdefault(write.note_id, []).append(write)
    tags_by_note = {write.note_id: write for write in decision.tags_writes}
    for note_id in sorted(set(by_note) | set(tags_by_note)):
        state = read_state(note_id)
        note_writes = by_note.get(note_id, [])
        for write in note_writes:
            actual = state.fields.get(write.field, "")
            if actual != write.new_value:
                problems.append(f"note {note_id} field {write.field}: value did not land")
        tags_write = tags_by_note.get(note_id)
        if tags_write is not None and _tag_key(state.tags) != _tag_key(tags_write.new_tags):
            problems.append(
                f"note {note_id} tags: {sorted(state.tags)} != {sorted(tags_write.new_tags)}"
            )
        written_fields = frozenset(write.field for write in note_writes)
        problems.extend(_semantic_problems(note_id, state.fields, media_exists, written_fields))
    return problems


_BOLD_RE = re.compile(r"<b>(.*?)</b>", re.DOTALL)


def _semantic_problems(
    note_id: int, fields: Mapping[str, str], media_exists, written_fields: frozenset[str]
) -> list[str]:
    """Defects a verbatim write can still leave behind, in the fields it wrote.

    ``written_fields`` is what this Apply actually changed on the note. The
    checks below are scoped to them so a card's pre-existing problems are never
    reported as this run's failures.
    """
    from .normalize import furigana_base_matches

    problems: list[str] = []
    sentence = fields.get("Sentence") or ""
    if "Sentence" in written_fields:
        spans = _BOLD_RE.findall(sentence)
        if len(spans) > 1:
            problems.append(f"note {note_id} Sentence: {len(spans)} bold items {spans[:2]}")
    # A Sentence write can make an existing ruby stale, so either field having
    # been written brings the sentence/ruby pair into scope.
    if written_fields & {"Sentence", "Sentence (furigana)"}:
        ruby = fields.get("Sentence (furigana)") or ""
        if ruby.strip() and sentence.strip() and not furigana_base_matches(ruby, sentence):
            problems.append(f"note {note_id} Sentence (furigana): ruby does not match the sentence")
    if media_exists is not None:
        refs: list[str] = []
        for field_name in sorted(written_fields):
            value = fields.get(field_name) or ""
            refs += sound_files(value)
            refs += image_files(value)
        missing = sorted({ref for ref in refs if not media_exists(ref)})
        if missing:
            problems.append(f"note {note_id}: media file(s) missing {missing[:3]}")
    return problems


def merge_run_logs(paths: list[Path]) -> None:
    """Fold the per-pass undo logs of one Apply into a single log.

    Each pass logs that pass's ``prior`` -> ``applied`` per field. Keeping the
    first pass's ``prior`` and the last pass's ``applied`` restores the whole
    Apply exactly, and only fields still holding the final value (Q-A3). The
    earlier pass logs are removed so Undo sees one run, not its fragments.
    """
    paths = [path for path in paths if path is not None]
    if len(paths) <= 1:
        return
    merged: dict[int, dict] = {}
    header: dict = {}
    for path in paths:
        try:
            log = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not header:
            header = {k: v for k, v in log.items() if k != "records"}
        for record in run_log_records(log):
            note_id = record["note_id"]
            entry = merged.get(note_id)
            if entry is None:
                # The first record of a note is the true "before" of the whole
                # Apply for fields. A record with no tag write logs empty tag
                # lists; the first later tag write supplies the real tag prior.
                merged[note_id] = {
                    "note_id": note_id,
                    "fields": [dict(change) for change in record.get("fields", [])],
                    "tags_applied": list(record.get("tags_applied") or []),
                    "tags_prior": list(record.get("tags_prior") or []),
                }
                continue
            by_field = {change["field"]: change for change in entry["fields"]}
            for change in record.get("fields", []):
                if change["field"] in by_field:
                    by_field[change["field"]]["applied"] = change["applied"]
                else:
                    added = dict(change)
                    entry["fields"].append(added)
                    by_field[added["field"]] = added
            # Only a pass that actually wrote tags contributes them: a later
            # field-only pass logs empty tag lists and must not erase an
            # earlier tag write. The first tag write supplies the pre-Apply
            # tags; the last tag write leaves the tags the user ends with.
            incoming_applied = list(record.get("tags_applied") or [])
            if incoming_applied:
                if not entry["tags_applied"]:
                    entry["tags_prior"] = list(record.get("tags_prior") or [])
                entry["tags_applied"] = incoming_applied
    merged_log = {**header, "records": [merged[nid] for nid in sorted(merged)]}
    target = paths[-1]
    target.write_text(json.dumps(merged_log, ensure_ascii=False, indent=2), encoding="utf-8")
    for path in paths[:-1]:
        with contextlib.suppress(OSError):
            path.unlink()


def build_run_log(decision: ApplyDecision, meta: Mapping[str, object]) -> dict:
    """JSON-ready record of a run: enough to reverse exactly what it did."""
    by_note: dict[int, dict] = {}
    for write in decision.field_writes:
        record = by_note.setdefault(
            write.note_id,
            {"note_id": write.note_id, "fields": [], "tags_applied": [], "tags_prior": []},
        )
        record["fields"].append(
            {"field": write.field, "prior": write.old_value, "applied": write.new_value}
        )
    for write in decision.tags_writes:
        record = by_note.setdefault(
            write.note_id,
            {"note_id": write.note_id, "fields": [], "tags_applied": [], "tags_prior": []},
        )
        record["tags_prior"] = list(write.old_tags)
        record["tags_applied"] = list(write.new_tags)
    return {**meta, "records": [by_note[nid] for nid in sorted(by_note)]}


def run_log_records(log: Mapping[str, object]) -> list[dict]:
    """The per-note records of a run log, defensively typed."""
    records = log.get("records")
    if not isinstance(records, Sequence):
        return []
    return [r for r in records if isinstance(r, dict)]


def latest_run_log_in(folders: Sequence[Path]) -> tuple[Path, dict] | None:
    """The newest undo log across ``folders``, or ``None``.

    Runs are named ``run-<timestamp>.json``, so lexical order is age order.
    A missing folder simply contributes no logs. If the newest log cannot
    be read, there is no undo: exactly the behaviour before the fallback
    existed, never half an undo.
    """
    logs = sorted(
        path for folder in folders if folder.is_dir() for path in folder.glob("run-*.json")
    )
    logs.sort(key=lambda path: path.name)
    if not logs:
        return None
    path = logs[-1]
    try:
        return path, json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _string_list(value: object) -> list[str]:
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return [str(item) for item in value]
    return []


def decide_undo(records: Iterable[Mapping[str, object]], read_state: StateReader) -> ApplyDecision:
    """Decide how to reverse a run logged by :func:`build_run_log`.

    A note is restored only when every field it received still holds the
    value the run wrote; anything edited since is reported, not clobbered.
    Fields already back at their prior value are left alone, so an undo is
    idempotent too.
    """
    decision = ApplyDecision()
    for record in records:
        raw_nid = record.get("note_id")
        if not isinstance(raw_nid, (int, str)):
            continue
        note_id = int(raw_nid)
        state = read_state(note_id)
        raw_fields = record.get("fields", [])
        fields = (
            [f for f in raw_fields if isinstance(f, dict)]
            if isinstance(raw_fields, Sequence) and not isinstance(raw_fields, (str, bytes))
            else []
        )

        stale: list[str] = []
        restores: list[FieldWrite] = []
        for entry in fields:
            field_name = str(entry["field"])
            applied = str(entry["applied"])
            prior = str(entry["prior"])
            current = state.fields.get(field_name, "")
            if current == prior:
                continue  # already restored
            if current != applied:
                stale.append(f"{field_name}:edited-since-run")
                continue
            restores.append(FieldWrite(note_id, field_name, OP_RESTORE, applied, prior))

        to_remove = _tag_key(_string_list(record.get("tags_applied"))) - _tag_key(
            _string_list(record.get("tags_prior"))
        )
        remaining_tags = {tag for tag in state.tags if tag.lower() not in to_remove}

        if stale:
            decision.skipped.append(SkippedNote(note_id, "changed since the run", tuple(stale)))
            continue

        decision.field_writes.extend(restores)
        if _tag_key(remaining_tags) != _tag_key(state.tags):
            decision.tags_writes.append(
                TagsWrite(
                    note_id=note_id,
                    op=OP_RESTORE,
                    old_tags=tuple(sorted(state.tags)),
                    new_tags=tuple(sorted(remaining_tags)),
                )
            )
    return decision
