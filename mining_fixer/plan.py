"""Plan construction: the single source of truth for preview and apply.

Pure module: no anki/aqt imports.

A :class:`Plan` is a deterministic, versioned list of :class:`PlannedWrite`
plus per-candidate reasons for every note the add-on could not help. The
preview dialog and the applier consume the same plan, so what is shown is
exactly what is written.
"""

from __future__ import annotations

import bisect
import difflib
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace

from .fieldconfig import (
    FIELD_NEVER_COPY,
    eligible_source,
    image_files,
    is_blob_source,
    is_empty,
    sound_files,
)
from .matching import (
    DAY_MS,
    DEFAULT_SCENE_FILL_FIELDS,
    DEFAULT_SCENE_OPTIN_FIELDS,
    DEFAULT_SCENE_REPLACE_FIELDS,
    MAX_WINDOW_MS,
    MIN_FRAGMENT_CHARS,
    NoteRecord,
    SceneMatch,
    SceneParentIndex,
    WordSource,
    best_word_source,
    find_scene_parents,
    is_word_media,
    kana_spelling_candidates,
    rank_scene_parents,
    word_groups,
    word_source_winners,
)
from .normalize import (
    REPAIR_RULES,
    RUBY_EXCLUDED_RULES,
    MorphToken,
    contains_speaker_tag,
    detect_inline_readings,
    effective_word_key,
    extract_formatted_ruby_slice,
    extract_formatted_slice,
    furigana_base,
    furigana_base_matches,
    furigana_format_matches,
    gloss_adds_content_beyond,
    gloss_content_tokens,
    is_empty_glossary_shell,
    is_ordered_subsequence,
    kana_fold,
    layout_cleanliness,
    layout_strictly_cleaner,
    norm_reading,
    norm_sentence_match,
    override_furigana_reading,
    port_overlapping_slice,
    reading_from_furigana,
    repair_sentence,
    sentence_layout_key,
    slice_alignment_key,
    strip_furigana_annotation_space,
    strip_renderable,
    strip_slice_speaker_markers,
    strip_trailing_self_overlap,
    trim_definition_line_breaks,
)
from .normalize import completes_or_normalizes_expression as _completes_or_normalizes_expression
from .normalize import expression_is_word_like as _expression_is_word_like
from .normalize import morphological_lemma_normalization as _morphological_lemma_normalization

__all__ = [
    "ACTIONABLE_CATEGORIES",
    "DETECTION_CATEGORIES",
    "INFORMATIONAL_CATEGORIES",
    "OPS_TOUCHING_NONEMPTY",
    "PLAN_VERSION",
    "DetectionReport",
    "Plan",
    "PlannedWrite",
    "PreparedSources",
    "build_plan",
    "detect_issues",
    "expand_scope_with_neighbours",
    "is_listening_front",
    "same_word_scene_sources",
    "scope_from_selection",
]

PLAN_VERSION = 34

OP_FILL = "fill"
OP_REPLACE_SOURCE = "replace_source"
OP_EXPAND_SENTENCE = "expand_sentence"
# Markup-only repair: wrap the tested word in <b> (rendered text unchanged).
OP_BOLD_CLOZE_WORD = "bold_cloze_word"
# Subtitle-noise repair: line-tail continuation arrows (bulk-fix dimension
# 2; see QUALITY Q-D10 and normalize.repair_sentence).
OP_REPAIR_SENTENCE = "repair_sentence"
# Furigana regeneration (bulk-fix dimension 3): rebuild `Sentence
# (furigana)` from the note's own post-write Sentence through the installed
# Japanese Support add-on's reading engine (never a home-grown generator).
OP_REGENERATE_FURIGANA = "regenerate_furigana"
# Empty-glossary cleanup (QUALITY Q-D12, owner ask 2026-11-16): a definition
# field holding only empty container markup (the Youtan `<ol></ol>` shell)
# is cleared — the rendered text is empty either way.
OP_STRIP_EMPTY_GLOSSARY = "strip_empty_glossary"
# Definition edge-break cleanup (owner ask 2026-11-29): a Definition value that
# starts or ends with a line break (`<br>` variants or a literal newline)
# carries a stray blank line; that edge run is removed. Internal breaks stay.
OP_TRIM_DEFINITION_BREAKS = "trim_definition_breaks"
#: The field the edge-break trim targets. Owner decision 2026-11-29: the plain
#: `Definition` field only — `Extended definition` keeps its breaks.
DEFINITION_BREAK_FIELD = "Definition"
#: The only definition field a duplicate may fill (owner ask 2026-12-09).
#: `Extended definition` is deliberately out of scope.
DUPLICATE_DEFINITION_FIELD = "Definition"
#: The target's own full gloss. While the plain `Definition` is empty the
#: template renders this field as the primary meaning, so a duplicate fill
#: demotes it to the hidden detail section — only worth it when the donor
#: gloss adds content this field does not already carry (QUALITY Q-D18).
EXTENDED_DEFINITION_FIELD = "Extended definition"
# The ruby layer this op rebuilds (the deck's own field name convention).
FURIGANA_FIELD = "Sentence (furigana)"
# Expression spelling repair (bulk-fix dimension 4, self-oracled variant):
# rewrite a surface-form Expression to the dictionary form the note's own
# `furigana` field records (ひと握り under `一握[ひとにぎ]り` → 一握り).
OP_REPAIR_EXPRESSION = "repair_expression"
# Tag-set union from contributing sources; never removes a tag.
OP_ADD_TAGS = "add_tags"
OPS_TOUCHING_NONEMPTY = frozenset(
    {
        OP_REPLACE_SOURCE,
        OP_EXPAND_SENTENCE,
        OP_BOLD_CLOZE_WORD,
        OP_REPAIR_SENTENCE,
        OP_REGENERATE_FURIGANA,
        OP_REPAIR_EXPRESSION,
        OP_STRIP_EMPTY_GLOSSARY,
        OP_TRIM_DEFINITION_BREAKS,
        OP_ADD_TAGS,
    }
)


@dataclass(frozen=True)
class PlannedWrite:
    """One field change. ``old_value`` empty <=> OP_FILL.

    Nine ops may write a non-empty value, each guarded: the two approved
    replaces (blob Source — the blob URL is recorded in the audit log;
    fragment Sentence — the fragment survives in the scene text and in
    cloze-* on sentence-mined cards), the markup-only bold repair
    (``strip_renderable`` of both values must be equal), the subtitle-noise
    repair (only the configured noise classes change, QUALITY Q-D10), the
    furigana regeneration (the ruby layer must carry exactly the sentence's
    characters, QUALITY Q-D11), the Expression spelling repair (the new value
    is the note's own furigana base, QUALITY Q-D12), the empty-glossary
    cleanup (clears only a definition shell that renders as nothing,
    QUALITY Q-D13), the definition edge-break trim (markup-only: the rendered
    text is unchanged, QUALITY Q-D17), and the tags union (``new_value`` is a
    superset of ``old_value``). All carry badges.
    """

    note_id: int
    field: str
    op: str
    old_value: str
    new_value: str
    source_note_id: int | None = None
    default_checked: bool = False
    badges: tuple[str, ...] = ()
    window_ms: int | None = None
    group_id: str | None = None  # rows sharing a group are applied together


@dataclass
class Plan:
    version: int = PLAN_VERSION
    writes: tuple[PlannedWrite, ...] = ()
    reasons: dict[int, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def checked(self) -> tuple[PlannedWrite, ...]:
        return tuple(w for w in self.writes if w.default_checked)


def _fragment_recoverable(candidate: NoteRecord, cand_norm: str) -> bool:
    """True when cloze-* alone reconstructs the card's own Sentence.

    Only a badge label now: a completion keeps the fragment whether or not it
    is in cloze-* — the scene matcher guarantees the card's sentence is
    *contained* in the parent's, so replacing the Sentence with the parent's
    scene text never loses it (``fragment-kept-in-scene``). This predicate
    distinguishes the sentence-mined shape (cloze-* *is* the fragment,
    ``fragment-kept-in-cloze``) from the word-mined one.
    """
    parts = [
        strip_renderable(candidate.get("cloze-prefix")),
        strip_renderable(candidate.get("cloze-body")),
        strip_renderable(candidate.get("cloze-suffix")),
    ]
    if not any(parts):
        return False
    joined = norm_sentence_match("".join(parts))
    return bool(joined) and joined == cand_norm


def _effective_scene_key(
    record: NoteRecord,
    repair_rules: tuple[str, ...],
    strip_inline_enabled: bool,
    key_cache: dict[int, str],
) -> str:
    """Normalized scene matching key after cleaning repairable subtitle noise.

    Uncleaned noise like line-tail arrows (``➡``) must not make an older card
    look longer than an already-cleaned sibling. Pure.
    """
    cached = key_cache.get(record.note_id)
    if cached is not None:
        return cached
    sentence = record.get("Sentence") or ""
    if strip_inline_enabled and ("(" in sentence or "\uff08" in sentence):
        sentence, _ = detect_inline_readings(sentence)
    if repair_rules:
        sentence, _ = repair_sentence(sentence, repair_rules)
    key = norm_sentence_match(sentence)
    key_cache[record.note_id] = key
    return key


def _effective_layout_key(
    record: NoteRecord,
    repair_rules: tuple[str, ...],
    layout_cache: dict[int, str],
) -> str:
    """Layout key (breaks & speaker formatting, bold tags stripped) post-repair."""
    cached = layout_cache.get(record.note_id)
    if cached is not None:
        return cached
    sentence = record.get("Sentence") or ""
    if repair_rules:
        sentence, _ = repair_sentence(sentence, repair_rules)
    key = sentence_layout_key(sentence)
    layout_cache[record.note_id] = key
    return key


def _shared_audio_matches(
    candidate: NoteRecord,
    audio_parents: dict[str, list[NoteRecord]],
    *,
    window_ms: int,
    min_len: int,
    repair_rules: tuple[str, ...],
    strip_inline_enabled: bool,
    preferred_source_ids: AbstractSet[int],
    neighbour_set: AbstractSet[int],
    key_cache: dict[int, str],
    layout_cache: dict[int, str],
    reference_source_ids: AbstractSet[int] = frozenset(),
) -> list[SceneMatch]:
    """Scene matches among siblings sharing a non-word ``Sentence Audio`` file.

    Covers three shapes (QUALITY Q-D16 / Q-A2):
    1. Contiguous containment (``cand in parent`` — e.g. 飲食 / Issue #10).
    2. Ordered-subsequence extension (speaker tags or kana/kanji missed lines
       inserted in the middle of the sentence — e.g. 泳ぐ -> 沼, 泳ぐ ->
       増える; lone junk symbols/digits are refused).
    3. Identical normalized text with differing line breaks/layout when a
       selected source card is being ported to an added ``scene-neighbour``
       (e.g. 泳ぐ -> 疲れる).
    4. The same layout difference received by a selected card from a
       same-audio sibling (owner report 2026-12-23, cards 1741289345884 ->
       1741289433540): applying to the broken card itself must inherit the
       hand-corrected layout. The earliest-created sibling of the scene is
       its layout anchor (the first card mined from a scene holds its full
       formatting; note ids never change, so fixpoint passes cannot
       oscillate and outlier siblings cannot outvote the reference). A
       checked tier first: when every strictly newer sibling agrees on one
       layout different from the candidate's, that layout is offered
       (badged by the ``mod`` guard in ``_scene_writes_for`` when the
       candidate was edited after it). Otherwise the anchor layout is
       offered when it differs from the candidate's; a candidate that is
       itself the earliest-created card never receives in reverse. The
       anchor's port ships checked when its group is trusted and badged
       ``neighbour-modified-more-recently`` when the anchor is older
       (unchecked-row invisibility and the mod guard are why earlier
       attempts said "nothing to fix").
    """
    own_audio = sound_files(candidate.get("Sentence Audio"))
    if not own_audio:
        return []
    c_key = _effective_scene_key(candidate, repair_rules, strip_inline_enabled, key_cache)
    if len(c_key) < MIN_FRAGMENT_CHARS:
        return []
    c_layout: str | None = None
    seen: set[int] = set()
    matches: list[SceneMatch] = []
    deferred_marker_matches: list[SceneMatch] = []
    # Shape 4 collection: (parent, gap_ms, layout) for every same-text
    # sibling. Resolved after the loop into the checked tier (strictly newer
    # siblings agreeing on one layout) or the demoted tier (no newer sibling
    # and exactly one other layout among all siblings).
    sibling_layouts: list[tuple[NoteRecord, int, str]] = []
    receiving = (
        candidate.note_id in preferred_source_ids
        and candidate.note_id not in neighbour_set
        and candidate.mod > 0
    )
    if receiving:
        # The post-loop resolution compares against the candidate layout;
        # computing it here keeps that branch free of a sentinel check.
        c_layout = _effective_layout_key(candidate, repair_rules, layout_cache)
    for filename in own_audio:
        for parent in audio_parents.get(filename, ()):
            if parent.note_id == candidate.note_id or parent.note_id in seen:
                continue
            seen.add(parent.note_id)
            gap_ms = abs(parent.note_id - candidate.note_id)
            if gap_ms > window_ms and parent.note_id not in reference_source_ids:
                continue
            p_key = _effective_scene_key(parent, repair_rules, strip_inline_enabled, key_cache)
            if len(p_key) < min_len:
                continue
            if c_key != p_key:
                if c_key in p_key or is_ordered_subsequence(c_key, p_key):
                    marker_only_match = SceneMatch(
                        parent=parent,
                        tier_gap_ms=gap_ms,
                        exact_equal=False,
                        boundary_ok=True,
                        fillable=0,
                        fill_payload=(),
                        layout_differs=False,
                    )
                    if strip_slice_speaker_markers(c_key) == strip_slice_speaker_markers(
                        p_key
                    ) and layout_strictly_cleaner(
                        candidate.get("Sentence"),
                        parent.get("Sentence"),
                        repair_rules,
                    ):
                        # The parent only adds speaker markers while its layout
                        # is strictly dirtier. Hold it back; if no competing
                        # parent/layout exists it is dropped so a cleaned card
                        # cannot be pulled back onto a worse sibling (Q-A2).
                        deferred_marker_matches.append(marker_only_match)
                    else:
                        matches.append(marker_only_match)
            elif (
                parent.note_id in preferred_source_ids
                and candidate.note_id in neighbour_set
                and not (parent.mod > 0 and candidate.mod > 0 and parent.mod < candidate.mod)
            ) or receiving:
                if c_layout is None:
                    c_layout = _effective_layout_key(candidate, repair_rules, layout_cache)
                p_layout = _effective_layout_key(parent, repair_rules, layout_cache)
                if receiving:
                    # Shape 4 never appends directly: the post-loop resolution
                    # tiers by sibling layout agreement and recency.
                    sibling_layouts.append((parent, gap_ms, p_layout))
                elif c_layout != p_layout:
                    matches.append(
                        SceneMatch(
                            parent=parent,
                            tier_gap_ms=gap_ms,
                            exact_equal=True,
                            boundary_ok=True,
                            fillable=0,
                            fill_payload=(),
                            layout_differs=True,
                        )
                    )
    if matches or sibling_layouts:
        # A non-marker-only competing parent keeps the dirty marker-only ones
        # as candidates so divergent siblings still surface (never auto-checked
        # while they disagree). With no competitor, dropping them keeps the
        # already-clean card stable.
        matches.extend(deferred_marker_matches)
    if sibling_layouts:
        newer = [item for item in sibling_layouts if item[0].mod > candidate.mod]
        chosen: tuple[NoteRecord, int, str] | None = None
        if newer:
            layouts = {layout for _parent, _gap, layout in newer}
            if len(layouts) == 1:
                (only_layout,) = layouts
                if only_layout != c_layout:
                    chosen = min(
                        newer,
                        key=lambda item: (-item[0].mod, item[1], item[0].note_id),
                    )
        if chosen is None:
            # Anchor at the earliest-created sibling (first card mined from
            # the scene) unless the candidate is itself that card or already
            # holds a strictly cleaner layout: a hand-edited reference is never
            # overwritten in reverse, and the anchor is stable across fixpoint
            # passes. Outlier layouts on later siblings (an inconsistent dump)
            # cannot block it.
            earliest = min(sibling_layouts, key=lambda item: item[0].note_id)
            if (
                earliest[0].note_id < candidate.note_id
                and earliest[2] != c_layout
                and not layout_strictly_cleaner(
                    candidate.get("Sentence"), earliest[0].get("Sentence"), repair_rules
                )
            ):
                chosen = earliest
        if chosen is None:
            # Fallback: a sibling whose layout is strictly cleaner than the
            # candidate's (e.g. merged mid-clause breaks when mods tied)
            # ports cleanly and acyclically.
            cleaner = [
                item
                for item in sibling_layouts
                if layout_strictly_cleaner(
                    item[0].get("Sentence"), candidate.get("Sentence"), repair_rules
                )
            ]
            if cleaner:
                scored = [
                    (layout_cleanliness(item[0].get("Sentence"), repair_rules), item)
                    for item in cleaner
                ]
                best_score = min(score for score, _item in scored)
                cleanest = [item for score, item in scored if score == best_score]
                if len({item[2] for item in cleanest}) == 1:
                    chosen = max(cleanest, key=lambda item: item[0].mod)
        if chosen is not None:
            parent, gap_ms, _layout = chosen
            matches.append(
                SceneMatch(
                    parent=parent,
                    tier_gap_ms=gap_ms,
                    exact_equal=True,
                    boundary_ok=True,
                    fillable=0,
                    fill_payload=(),
                    layout_differs=True,
                )
            )
    return matches


def _shared_audio_parent(
    candidate: NoteRecord, audio_parents: dict[str, list[NoteRecord]]
) -> NoteRecord | None:
    """The sibling whose scene audio this card already carries.

    A card whose audio was filled from a sibling but whose Sentence was left
    as a fragment is the "skipped expansion" shape (the 飲食 card). Its audio
    file is byte-identical to that sibling's while its sentence is still a
    strict fragment of the sibling's full block. Such a card must stay
    expandable even though it now owns audio — otherwise a single skipped
    guarded row makes the card unfixable forever (QUALITY Q-A2).
    """
    own_audio = sound_files(candidate.get("Sentence Audio"))
    cand_norm = norm_sentence_match(candidate.get("Sentence"))
    if not own_audio or not cand_norm:
        return None
    seen: set[int] = set()
    for filename in own_audio:
        for parent in audio_parents.get(filename, ()):
            if parent.note_id == candidate.note_id or parent.note_id in seen:
                continue
            seen.add(parent.note_id)
            parent_norm = norm_sentence_match(parent.get("Sentence"))
            if parent_norm and parent_norm != cand_norm and cand_norm in parent_norm:
                return parent
    return None


def _unique_anchor(parent_value: str, cloze_body: str) -> bool:
    """The cloze body (the tested word) must occur exactly once in the new
    Sentence; otherwise the template's highlight would be ambiguous or lost."""
    if not cloze_body.strip():
        return False
    body = strip_renderable(cloze_body).strip()
    if not body:
        return False
    parent_plain = strip_renderable(parent_value)
    return parent_plain.count(body) == 1


_BOLD_RE = re.compile(r"<b>([^<]{1,80})</b>")


def _retarget_bold(parent_value: str, parent_body: str, child_body: str) -> tuple[str, str | None]:
    """Move the scene's bold markup from the parent's word to the child's.

    The deck convention bolds the mined word inside ``Sentence`` (e.g.
    ``先生は今 <b>診察</b>中ですので➡``). Copying a parent scene verbatim
    would leave the PARENT's word bolded on the child's card; the user's
    manual fix un-bolds the parent's word and bolds the child's cloze word
    instead. Both tags are formatting: no text is added or removed, and
    every change is logged with the old value.

    Returns ``(new_value, badge)``; badge is ``None`` when nothing changed,
    ``"stale-parent-bold"`` when the copy would keep the parent's word
    bolded, and the precise retarget badge otherwise.
    """
    parent_bold = _BOLD_RE.search(parent_value)
    value = parent_value
    unwrapped = False
    if parent_bold:
        pbody = parent_body.strip()
        if pbody and strip_renderable(parent_bold.group(1)) == strip_renderable(pbody).strip():
            value = parent_value.replace(parent_bold.group(0), parent_bold.group(1), 1)
            unwrapped = True
        elif (
            child_body.strip()
            and strip_renderable(parent_bold.group(1)) == strip_renderable(child_body).strip()
        ):
            # Bold already marks the child's word: keep the value as is.
            value = parent_value
        else:
            # Bold marks a different word: leave the parent value untouched
            # rather than guess which markup the card should carry.
            return parent_value, "stale-parent-bold"
    wrapped = False
    cbody = child_body.strip()
    if cbody and f"<b>{cbody}</b>" not in value and value.count(cbody) == 1:
        value = value.replace(cbody, f"<b>{cbody}</b>", 1)
        wrapped = True
    if value == parent_value:
        return parent_value, None
    if unwrapped and wrapped:
        return value, "bold-retargeted-to-cloze-word"
    return value, "parent-bold-removed" if unwrapped else "bold-added-to-cloze-word"


_KANJI_HINT_RE = re.compile(r"[㐀-\u4dbf\u4e00-\u9fff]")
# Kana (hiragana, katakana, long-vowel mark, middle dot) for spotting real
# inserted user context in ruby vs punctuation-only mining junk.
_KANA_HINT_RE = re.compile(r"[ぁ-ゖァ-ヶー・]")


def _mixed_form_candidates(expression: str, reading: str) -> list[str]:
    """Mixed-kana spellings of the headword: part kanji, part reading kana.

    Mined sentences often render part of the headword's kanji in kana —
    leading (鬱病 with reading うつびょう appears as うつ病) or trailing
    (後程 with reading のちほど appears as 後ほど; note 1743779171814).
    Per-kanji readings are unknown offline, so every split pairing a
    reading prefix/suffix with the complementary headword suffix/prefix is
    a candidate; the caller's sentence-occurrence oracle plus the
    uniqueness requirement filter the wrong ones out. Candidates must
    contain kanji: pure-kana strings would match unrelated common words.
    """
    hw = expression.strip()
    rd = kana_fold(reading.strip())
    if len(hw) < 2 or len(rd) < 2 or not _KANJI_HINT_RE.search(hw):
        return []
    out: list[str] = []
    for k in range(1, len(rd)):
        for m in range(1, len(hw)):
            for cand in (rd[:k] + hw[m:], hw[:m] + rd[k:]):
                if cand == hw or not _KANJI_HINT_RE.search(cand) or cand in out:
                    continue
                out.append(cand)
    return out


def _wrap_first_occurrence(sentence: str, word: str) -> str | None:
    """``word`` wrapped in ``<b>`` at its first **safe** occurrence, or None.

    Unsafe: no occurrence, or every occurrence sits inside an HTML tag (e.g.
    an attribute value). The first occurrence *in reading order* that is safely
    outside markup is chosen (Q-D3 owner rule for repeated words); the caller
    additionally verifies the wrapping is markup-only. Pure.
    """
    if not word:
        return None
    start = sentence.find(word)
    while start >= 0:
        if sentence.rfind("<", 0, start) <= sentence.rfind(">", 0, start):
            return f"{sentence[:start]}<b>{word}</b>{sentence[start + len(word) :]}"
        start = sentence.find(word, start + 1)
    return None


def _wrap_first_folded_occurrence(sentence: str, word: str) -> str | None:
    """``word`` wrapped in ``<b>`` at its first safe occurrence under folding.

    The Tier-1 candidate is render-folded (``strip_renderable`` maps ``…`` to
    ``...`` and ``。`` to ``.``), so a cloze-body carrying terminal punctuation
    never occurs verbatim in the raw sentence although the word does (note
    1787246517317: body ``押し殺して…``). Trim delimiter punctuation from the
    candidate's edges, locate the core in the width-folded sentence
    (:func:`_width_span_map`), and wrap the sentence's own characters at the
    first occurrence outside HTML markup — the same first-safe rule as
    :func:`_wrap_first_occurrence` (Q-D3). Pure.
    """
    core = word.strip()
    lead = _HTML_ENTITIES_LEAD_RE.match(core)
    if lead:
        core = core[lead.end() :]
    trail = _HTML_ENTITIES_TRAIL_RE.search(core)
    if trail:
        core = core[: trail.start()]
    if not core:
        return None
    folded, spans = _width_span_map(sentence)
    target = _fold(core)
    if not target:
        return None
    start = folded.find(target)
    while start >= 0:
        orig_start, orig_end = spans[start][0], spans[start + len(target) - 1][1]
        if sentence.rfind("<", 0, orig_start) <= sentence.rfind(">", 0, orig_start):
            return (
                f"{sentence[:orig_start]}<b>{sentence[orig_start:orig_end]}</b>"
                f"{sentence[orig_end:]}"
            )
        start = folded.find(target, start + 1)
    return None


def _repair_destroys_anchor(before: str, after: str, words: Sequence[str]) -> bool:
    """True when a rewrite removes an occurrence of a tested-word spelling.

    Width-folded rendered-text counts: dropping from one occurrence to zero
    (or any decrease) means the bold anchor the rewrite was about to carry
    is gone, however the new text reads. Pure.
    """
    before_plain = _fold(strip_renderable(before))
    after_plain = _fold(strip_renderable(after))
    for word in words:
        folded = _fold(strip_renderable(word).strip())
        if folded and after_plain.count(folded) < before_plain.count(folded):
            return True
    return False


def _guarded_sentence_repair(
    value: str, rules: Sequence[str], anchor_words: Sequence[str]
) -> tuple[str, tuple[str, ...]]:
    """``repair_sentence`` that refuses to destroy the tested-word anchor.

    Q-D3/Q-D10 (owner report 2026-12-21, note 1777325498863): an expansion
    placed ``<b>ナイト</b>`` and ``strip-inline-readings`` then deleted the
    whole ``(ナイト)`` parenthetical, shipping a checked sentence with no
    bold and no tested word. When the repair loses an anchor occurrence,
    retry without ``strip-inline-readings``; if another rule still loses
    it, keep the unrepaired (bolded) text. Pure.
    """
    repaired, applied = repair_sentence(value, tuple(rules))
    if not applied or not _repair_destroys_anchor(value, repaired, anchor_words):
        return repaired, applied
    retry_rules = tuple(rule for rule in rules if rule != "strip-inline-readings")
    if not retry_rules:
        return value, ()
    retried, applied_retry = repair_sentence(value, retry_rules)
    if applied_retry and not _repair_destroys_anchor(value, retried, anchor_words):
        return retried, applied_retry
    return value, ()


def _without_tested_word_annotations(
    annotations: Sequence[dict], candidates: Sequence[str]
) -> list[dict]:
    """Inline annotations whose payload *is* the tested word, removed.

    ``騎士(ナイト)`` for the card testing ナイト is not a reading of 騎士:
    the payload spells the tested word (kana-folded), so it must never be
    stripped from the sentence or moved into the ruby as a reading. Pure.
    """
    if not annotations:
        return []
    folded = {kana_fold(_fold(cand)) for cand in candidates if strip_renderable(cand).strip()}
    return [ann for ann in annotations if (ann.get("reading") or "") not in folded]


_BOLD_TAG_RE = re.compile(r"<(?:b(?:\s|>)|strong\b)", re.IGNORECASE)
_OPEN_BOLD_RE = re.compile(r"<(?:b|strong)\b[^>]*>", re.IGNORECASE)


def _has_complex_bold_markup(text: str) -> bool:
    """True when ``text`` contains bold markup outside simple ``<b>…</b>`` spans.

    ``_BOLD_RE`` only matches ``<b>([^<]{1,80})</b>``; if the sentence carries
    ``<strong>``, attributed ``<b …>``, or HTML nested inside ``<b>`` (such as
    ``<b>foo<br>bar</b>``), rewriting bold spans could wrap a second ``<b>``
    instead of replacing the existing one. Under rule 5 (never guess), leave
    non-simple bold markup alone. Pure.
    """
    return len(_OPEN_BOLD_RE.findall(text)) != len(_BOLD_RE.findall(text))


def is_listening_front(target: NoteRecord) -> bool:
    """The template's audio-only front — both paths (BULK_FIX.md).

    Verified against the card template 2026-11-16: the front removes the
    sentence views when (a) a ``listening`` tag token comes with usable
    audio (``Sentence Audio`` or ``Word Audio``), or (b) ``Definition``,
    ``Extended definition`` and ``Frequency`` are all empty while
    ``Sentence Audio`` is present (the legacy audio-only shape). Frequency
    without glosses is deliberately NOT listening — the template shows the
    normal sentence there.
    """
    tag = "listening" in {t.lower() for t in target.tags}
    sentence_audio = target.get("Sentence Audio")
    word_audio = target.get("Word Audio")
    if tag and not (is_empty(sentence_audio) and is_empty(word_audio)):
        return True
    def_val = target.get("Definition")
    ext_val = target.get("Extended definition")
    def_empty = is_empty(def_val) or is_empty_glossary_shell(def_val)
    ext_empty = is_empty(ext_val) or is_empty_glossary_shell(ext_val)
    return (
        def_empty
        and ext_empty
        and is_empty(target.get("Frequency"))
        and not is_empty(sentence_audio)
    )


#: Half-width katakana base characters (a subtitle dump frequently carries
#: them where the mined word / furigana is full-width).
_HALFWIDTH_KATAKANA = frozenset(
    chr(code) for code in range(0xFF61, 0xFFA0) if code not in (0xFF9E, 0xFF9F)
)
_HALFWIDTH_MARKS = "\uff9e\uff9f"


def _fold(text: str) -> str:
    """NFKC-fold for comparison (half-width katakana ↔ full-width).

    A subtitle dump can carry half-width katakana (``ｽﾍﾟｸﾄﾗﾑ``) while the
    mined word and its furigana are full-width (``スペクトラム``), so an exact
    substring search misses the tested word (author's 自閉症すぺくとらむ).
    Folding is used only to *compare*, never to rewrite: the sentence keeps
    its own characters. Pure.
    """
    return unicodedata.normalize("NFKC", text or "")


def _width_span_map(sentence: str) -> tuple[str, list[tuple[int, int]]]:
    """The NFKC-folded ``sentence`` plus, per folded character, its source span.

    A half-width katakana base and its voiced mark (``ﾎ`` + ``ﾟ``) fold to a
    single character, so the map is built a source cluster at a time: each
    folded character points at the original ``[start, end)`` it came from.
    Pure.
    """
    folded: list[str] = []
    spans: list[tuple[int, int]] = []
    index = 0
    length = len(sentence)
    while index < length:
        end = index + 1
        if (
            sentence[index] in _HALFWIDTH_KATAKANA
            and end < length
            and sentence[end] in _HALFWIDTH_MARKS
        ):
            end += 1
        piece = unicodedata.normalize("NFKC", sentence[index:end]) or sentence[index:end]
        for _ in piece:
            spans.append((index, end))
        folded.append(piece)
        index = end
    return "".join(folded), spans


def _word_span(sentence: str, word: str) -> tuple[int, int] | None:
    """The unique location of ``word`` in ``sentence`` under width folding.

    Returns the original ``[start, end)`` span, or ``None`` when the word does
    not occur or occurs more than once — ambiguity is never resolved by
    guessing. The span points at the sentence's *own* characters, so a bold
    inserted there keeps the rendered text byte-identical. Pure.
    """
    if not word:
        return None
    folded, spans = _width_span_map(sentence)
    target = _fold(word)
    if not target:
        return None
    first = folded.find(target)
    if first < 0 or folded.find(target, first + 1) >= 0:
        return None
    return spans[first][0], spans[first + len(target) - 1][1]


_BOLD_DELIM_CHARS = r"><\"'(),.!?:;~_\\/\-。、！？：；…―〜「」『』（）【】［］・➡⇒→\s"
_HTML_ENTITIES_LEAD_RE = re.compile(rf"^(?:&gt;|&lt;|&quot;|&amp;|&apos;|[{_BOLD_DELIM_CHARS}])+")
_HTML_ENTITIES_TRAIL_RE = re.compile(rf"(?:&gt;|&lt;|&quot;|&amp;|&apos;|[{_BOLD_DELIM_CHARS}])+$")


def _trim_bold_punctuation(sentence: str, wanted: set[str]) -> tuple[str, bool]:
    """Trim non-word punctuation and escaped entities out of <b>...</b> spans.

    When a subtitle dump or mining tool wraps the tested word plus a trailing or
    leading delimiter (e.g. ``<b>とんでもない></b>`` or ``<b>芸者&gt;</b>``),
    move those delimiters outside the bold tag so the bold wraps exactly the
    word. Preserves the exact occurrence the existing bold sits on even when
    the word occurs multiple times in the sentence. Markup-only:
    ``strip_renderable(new) == strip_renderable(old)``. Pure.
    """
    if not _BOLD_TAG_RE.search(sentence):
        return sentence, False
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal changed
        inner = match.group(1)
        if _fold(strip_renderable(inner).strip()) in wanted:
            return match.group(0)

        lead_match = _HTML_ENTITIES_LEAD_RE.match(inner)
        lead = lead_match.group(0) if lead_match else ""
        rest = inner[len(lead) :]
        trail_match = _HTML_ENTITIES_TRAIL_RE.search(rest)
        trail = trail_match.group(0) if trail_match else ""
        core = rest[: len(rest) - len(trail)] if trail else rest

        if core and _fold(strip_renderable(core).strip()) in wanted:
            changed = True
            return f"{lead}<b>{core}</b>{trail}"
        return match.group(0)

    trimmed = _BOLD_RE.sub(repl, sentence)
    return trimmed, changed


def _shares_kanji(a: str, b: str) -> bool:
    """True when two strings share at least one kanji character."""
    a_kanji = set(_KANJI_HINT_RE.findall(a or ""))
    b_kanji = set(_KANJI_HINT_RE.findall(b or ""))
    return bool(a_kanji and (a_kanji & b_kanji))


#: Lemmas that can only continue the preceding tested word as a grammatical
#: auxiliary — voice (れる/られる/せる/させる/得る), aspect (いる/ある/おく/
#: しまう/みる/くる/いく), and the contracted spellings of the aspectuals
#: (てる = て+いる, でる = て+ある, ちゃう = て+しまう), in both kana and
#: kanji dictionary forms. One inventory for every morph-tail consumer
#: (:func:`_morph_tail_is_auxiliary`): acceptance must not depend on which
#: helper asks, nor on whether MeCab tokenizes a progressive as one
#: contracted token (てる) or two (て+いる) — the asymmetry behind notes
#: 1737389630752 (#33, contracted) and 1746128230158 (uncontracted ていた).
_MORPH_AUXILIARY_TAIL_LEMMAS = frozenset(
    {
        "れる",
        "られる",
        "せる",
        "させる",
        "得る",
        "いる",
        "ある",
        "有る",
        "おく",
        "置く",
        "しまう",
        "仕舞う",
        "みる",
        "見る",
        "くる",
        "来る",
        "いく",
        "行く",
        "てる",
        "でる",
        "ちゃう",
    }
)


def _morph_first_token_matches(
    tok: MorphToken, expr: str, reading: str, furigana: str | None = None
) -> bool:
    """True when a token's lemma identifies ``tok`` as the card's word.

    The first-token test shared by :func:`_is_morph_match` (whole-span
    recognition) and the cloze-body over-extension guard (a body whose
    first token matches but which continues with content tokens runs past
    the tested word). Pure.
    """
    if tok.pos not in ("動詞", "形容詞", "名詞", "副詞", "連体詞"):
        return False
    target_reading = kana_fold(norm_reading(reading or ""))
    if len(target_reading) < 2 and furigana:
        target_reading = kana_fold(reading_from_furigana(furigana) or "")
    tok_lemma_norm = kana_fold(norm_reading(tok.lemma))
    expr_norm = kana_fold(norm_reading(expr))
    if tok.lemma == expr or tok_lemma_norm == expr_norm:
        return True
    if target_reading and len(target_reading) >= 2 and tok_lemma_norm == target_reading:
        return True
    return bool(
        target_reading
        and len(target_reading) >= 2
        and kana_fold(norm_reading(tok.reading)) == target_reading
        and _shares_kanji(tok.surface, expr)
    )


def _is_morph_match(
    span_text: str,
    expr: str,
    reading: str,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]],
    furigana: str | None = None,
) -> bool:
    """True when morphological analysis identifies ``span_text`` as the card's word.

    Recognizes inflected forms (淀む -> よどん) and alternate-kanji spellings
    (日差し -> 日射し) without guessing. Pure.
    """
    if not span_text or not expr:
        return False
    try:
        tokens = morph_tokenizer(span_text)
        if tokens and _morph_first_token_matches(tokens[0], expr, reading, furigana):
            return all(_morph_tail_is_auxiliary(t) for t in tokens[1:])
    except Exception:
        pass
    return False


def _tested_spellings(target: NoteRecord) -> list[str]:
    """Spellings of the tested word derived from its own fields — never the
    stored ``cloze-body``: the word-like Expression, its kana-mix and
    mixed-kana forms, and a long-enough reading. Empty when the Expression
    is not word-like (no oracle to judge a body against). Pure.
    """
    expr = strip_renderable(target.get("Expression")).strip()
    if not _expression_is_word_like(expr):
        return []
    reading = kana_fold(norm_reading(target.get("reading") or ""))
    if len(reading) < 3:
        furi_reading = kana_fold(reading_from_furigana(target.get("furigana")) or "")
        if len(furi_reading) > len(reading):
            reading = furi_reading
    out: list[str] = []
    for cand in (
        expr,
        *(
            cand
            for cand in kana_spelling_candidates(
                target.get("Expression") or "", target.get("furigana") or ""
            )
            if len(cand) >= 2
        ),
        *_mixed_form_candidates(target.get("Expression") or "", target.get("reading") or ""),
        *([reading] if len(reading) >= 3 else []),
    ):
        if cand and cand not in out:
            out.append(cand)
    return out


def _cloze_body_overextends(body: str, spellings: Sequence[str]) -> bool:
    """True when ``body`` strictly contains a tested spelling, or is
    strictly contained by one — the mined segment ran past (or stopped
    short of) the tested word, e.g. ``しかと引`` for 確と/しかと (note
    1778943771977: ``引`` belongs to ``引き受ける``). Comparison is
    width-folded; equality with a spelling is always trusted. Pure.
    """
    folded_body = _fold(body)
    if not folded_body:
        return False
    for cand in spellings:
        folded = _fold(strip_renderable(cand).strip())
        if folded and folded != folded_body and (folded in folded_body or folded_body in folded):
            return True
    return False


def _morph_tail_is_auxiliary(tok: MorphToken) -> bool:
    """True when ``tok`` can only continue the tested word grammatically.

    The single auxiliary-tail definition every morphological consumer
    shares — whole-span recognition (:func:`_is_morph_match`), Tier-5
    surface consumption, existing-bold and expansion anchoring, and the
    cloze-body over-extension guard — so a form accepted at one site is
    accepted at all of them: any 助動詞 inflection, the conjunctive
    て/で particle linking the stem to its auxiliary, the conditional
    ば (MeCab splits it off the stem as 助詞: 思え+ば for 思う, なけれ+ば
    in 行かなければ), a voice/aspect auxiliary verb
    (:data:`_MORPH_AUXILIARY_TAIL_LEMMAS`, contracted and uncontracted
    spellings alike), or a nominalizer suffix (さ/み/げ). A following
    content token (the 引 of しかと引, a new lexical verb) is not
    auxiliary and still fails. Pure.
    """
    return (
        tok.pos == "助動詞"
        or (tok.pos == "助詞" and tok.surface in ("て", "で", "ば"))
        or (tok.pos == "動詞" and tok.lemma in _MORPH_AUXILIARY_TAIL_LEMMAS)
        or (tok.pos == "名詞" and tok.surface in ("さ", "み", "げ"))
    )


def _cloze_body_morph_overextends(
    body: str,
    target: NoteRecord,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]],
) -> bool:
    """True when the tokenizer proves ``body`` runs past the tested word:
    its first token is the tested word and a later token is content, not
    an auxiliary tail (``しかと`` + ``引``). Inconclusive tokenizations —
    no match on the first token, compounds split internally
    (``響き渡る``), tokenizer failure — are trusted, never refused: this
    is deliberately not the token-count oracle rejected on 2026-11-21
    (QUALITY Q-D3). Pure.
    """
    expr = strip_renderable(target.get("Expression")).strip()
    if not expr:
        return False
    try:
        tokens = morph_tokenizer(body)
    except Exception:
        return False
    if not tokens:
        return False
    if not _morph_first_token_matches(
        tokens[0], expr, target.get("reading") or "", target.get("furigana")
    ):
        return False
    return any(not _morph_tail_is_auxiliary(tok) for tok in tokens[1:])


def _trusted_cloze_body(
    target: NoteRecord,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
    spellings: Sequence[str] | None = None,
) -> str:
    """The stored ``cloze-body`` when it can be trusted as the tested word,
    else ``""`` — callers fall through to the Expression/reading tiers
    instead of bolding a segment that runs past the word. A body is
    distrusted when it strictly contains (or is contained by) a tested
    spelling, or when morphological analysis proves it continues with a
    following content token. Pure.
    """
    body = strip_renderable(target.get("cloze-body")).strip()
    if not body:
        return ""
    if spellings is None:
        spellings = _tested_spellings(target)
    if _cloze_body_overextends(body, spellings):
        return ""
    # A body equal to a tested spelling needs no morphological verdict
    # (Q-P1: already-recognized spellings are never tokenized).
    if (
        morph_tokenizer is not None
        and not any(_fold(cand) == _fold(body) for cand in spellings)
        and _cloze_body_morph_overextends(body, target, morph_tokenizer)
    ):
        return ""
    return body


def _bold_normalized_sentence(
    sentence: str, candidates: list[str], body: str = ""
) -> tuple[str, str] | None:
    """Markup-only fix for a sentence whose bold is missing, foreign or doubled.

    The deck convention is exactly one bold item — the tested word. Cases
    seen on the author's cards: two bold items (校 and ぜひ), a block with no
    bold at all (the same-moment restore), and a bold on another word. The
    word is located under width folding (:func:`_word_span` — a subtitle dump
    may write half-width katakana, 自閉症すぺくとらむ), but the inserted bold
    wraps the sentence's own characters, so the rendered text is unchanged.
    Returns ``(new_value, chosen_word)``.
    """
    ordered = [c for c in (strip_renderable(cand).strip() for cand in candidates) if c]
    wanted = {_fold(c) for c in ordered}
    body_word = strip_renderable(body).strip()

    def locate(text: str) -> tuple[str, tuple[int, int]] | None:
        for candidate in ([body_word] if body_word else []) + ordered:
            span = _word_span(text, candidate)
            if span is not None:
                return candidate, span
        return None

    spans = _BOLD_RE.findall(sentence)
    if not spans:
        found = locate(sentence)
        if found is None:
            return None
        _word, (start, end) = found
        bolded = sentence[:start] + f"<b>{sentence[start:end]}</b>" + sentence[end:]
        return bolded, sentence[start:end]
    matching = [span for span in spans if _fold(strip_renderable(span).strip()) in wanted]
    if len(spans) > 1:
        if len(matching) != 1:
            return None
        keep = matching[0]
        seen = False

        def only_kept(match: re.Match) -> str:
            nonlocal seen
            if not seen and match.group(1) == keep:
                seen = True
                return match.group(0)
            return match.group(1)

        new_value = _BOLD_RE.sub(only_kept, sentence)
        return (new_value, keep) if new_value != sentence else None
    if matching:
        return None  # already one bold, on the tested word
    without_bold = _BOLD_RE.sub(lambda match: match.group(1), sentence)
    found = locate(without_bold)
    if found is None:
        return None
    _word, (start, end) = found
    new_value = without_bold[:start] + f"<b>{without_bold[start:end]}</b>" + without_bold[end:]
    return (new_value, without_bold[start:end]) if new_value != sentence else None


def _bold_repair_for(
    target: NoteRecord,
    rules: tuple[str, ...] = (),
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
    batch_bold_inflected: bool = True,
) -> tuple[PlannedWrite | None, str | None, str | None]:
    """Locate the tested word in a bold-less ``Sentence``; markup-only fix.

    The deck convention bolds the mined word inside ``Sentence``; the front
    template keys on it (accent highlight — and its cloze-fallback rebuilds
    the front from cloze-* exactly when no bold term exists). Cards whose
    cloze-* hold dictionary-entry text (mining bug) have no bold; the word
    may still occur as a different surface form. Listening cards (audio-only
    front) are skipped: nothing displays the sentence.

    Tier 1: the cloze body, when trusted (:func:`_trusted_cloze_body` — a
    body that runs past the tested word is skipped, never bolded, and
    reported as ``cloze-body-overextended`` when no lower tier places the
    bold). Tier 2: the Expression itself verbatim (the
    mined word is missing from cloze-*). Tier 3: a mixed-kana spelling
    derived from (Expression, reading) (鬱病 -> うつ病). Tier 4: the whole
    reading. Tier 5: an inflected / alternate-kanji form via morphological
    analysis. Tier precedence picks a *unique candidate word*; a repeated
    occurrence of that chosen candidate no longer blocks bold repair —
    **bold the first safe occurrence in reading order** after subtitle-noise
    repair, markup-only (Q-D3 owner rule); *several distinct candidates*
    remain ``cloze-word-ambiguous``, never a guess *which word*; an
    occurrence inside HTML markup is not an anchor; complex/non-simple bold
    markup is left alone. Expression-derived tiers require a word-like
    Expression (:func:`_expression_is_word_like`): a clause-like value such
    as 漢字は読めるようになりたいかな is reported
    (``expression-not-word-like``), never bolded.

    ``rules`` (the configured repair rules) are applied to the sentence
    *before* the word is located: the bold write replaces the field, so it
    must leave no subtitle arrows behind — otherwise the arrow cleaner, which
    defers to a queued bold write, would be skipped and the arrows would
    survive (author bug report: 手を出す-shaped cards).

    Returns ``(write, reason, detail)``: the write is markup-only
    (``strip_renderable`` equality is verified before it is returned);
    ``reason``/``detail`` explain a miss for the report.
    """
    sentence = target.get("Sentence")
    # The apply-time check compares against the field as it stands *now* (it
    # still carries the subtitle arrows); the word is located in the cleaned
    # text, so new_value strips them and old_value must not.
    raw_sentence = sentence
    # <br> must not read as a bold tag: match <b>/<b attrs>/<strong only.
    if is_empty(sentence):
        return None, None, None
    if _BOLD_TAG_RE.search(sentence):
        # Bold present: normally left alone — unless it is foreign or
        # duplicated, in which case normalise the markup only (rendered text
        # unchanged) so exactly the tested word carries the bold.
        if is_listening_front(target) or _has_complex_bold_markup(sentence):
            return None, None, None
        expr_raw = strip_renderable(target.get("Expression")).strip()
        word_like_expr = _expression_is_word_like(expr_raw)
        reading = kana_fold(norm_reading(target.get("reading") or ""))
        if len(reading) < 3:
            furi_reading = kana_fold(reading_from_furigana(target.get("furigana")) or "")
            if len(furi_reading) > len(reading):
                reading = furi_reading
        span_list = _BOLD_RE.findall(sentence)
        span_folded = _fold(strip_renderable(span_list[0]).strip()) if len(span_list) == 1 else ""
        cheap_wanted = {
            _fold(strip_renderable(cand).strip())
            for cand in ((expr_raw, reading) if word_like_expr else ())
            if cand
        }
        if len(span_list) == 1 and span_folded in cheap_wanted:
            # Q-P1: the Expression/reading already recognize the single bold
            # span; defer both the cloze-body trust check (which generates
            # kana-mix candidates) and the candidate generation below.
            return None, None, None
        trusted_body = _trusted_cloze_body(target, morph_tokenizer)
        recognized = [trusted_body] if trusted_body else []
        if word_like_expr:
            recognized.append(expr_raw)
            if reading:
                recognized.append(reading)
        wanted = {_fold(strip_renderable(cand).strip()) for cand in recognized if cand}
        if len(span_list) == 1 and _fold(strip_renderable(span_list[0]).strip()) in wanted:
            # Already exactly one bold, on a verbatim-recognized spelling:
            # done without generating the kana-mix / mixed-form candidates
            # (Q-P1 — they are only needed when the cheap spellings miss).
            return None, None, None
        if word_like_expr:
            recognized += kana_spelling_candidates(
                target.get("Expression") or "", target.get("furigana") or ""
            )
            recognized += _mixed_form_candidates(
                target.get("Expression") or "", target.get("reading") or ""
            )
            wanted.update(_fold(strip_renderable(cand).strip()) for cand in recognized if cand)
        if morph_tokenizer is not None:
            for span in span_list:
                clean_span = strip_renderable(span).strip()
                # Already recognized verbatim: morphological analysis would
                # only re-confirm it, at one MeCab call per card (Q-P1).
                if _fold(clean_span) in wanted:
                    continue
                if _is_morph_match(
                    clean_span,
                    expr_raw,
                    target.get("reading") or "",
                    morph_tokenizer,
                    target.get("furigana"),
                ):
                    wanted.add(_fold(clean_span))
        if len(span_list) == 1 and _fold(strip_renderable(span_list[0]).strip()) in wanted:
            # Already exactly one bold, and it wraps the tested word: done.
            return None, None, None
        trimmed_sentence, bold_trimmed = _trim_bold_punctuation(sentence, wanted)
        trimmed_spans = _BOLD_RE.findall(trimmed_sentence)
        if (
            bold_trimmed
            and len(trimmed_spans) == 1
            and _fold(strip_renderable(trimmed_spans[0]).strip()) in wanted
        ):
            work_sentence = trimmed_sentence
            noise_rules: tuple[str, ...] = ()
            cleaned = trimmed_sentence
            if rules:
                cleaned, noise_rules = repair_sentence(trimmed_sentence, rules)
                if noise_rules:
                    # Q-D3: noise repair must not delete the tested word.
                    if _repair_destroys_anchor(
                        trimmed_sentence, cleaned, _placeable_bold_candidates(target)
                    ):
                        noise_rules = ()
                    else:
                        work_sentence = cleaned
            expected_base = cleaned if noise_rules else raw_sentence
            if strip_renderable(work_sentence) == strip_renderable(expected_base):
                write = PlannedWrite(
                    note_id=target.note_id,
                    field="Sentence",
                    op=OP_BOLD_CLOZE_WORD,
                    old_value=raw_sentence,
                    new_value=work_sentence,
                    default_checked=True,
                    badges=("bold-trimmed-punctuation", *noise_rules),
                )
                return write, None, None

        placeable = _placeable_bold_candidates(target)
        work_sentence = trimmed_sentence if bold_trimmed else sentence
        noise_rules: tuple[str, ...] = ()
        if rules:
            cleaned, noise_rules = repair_sentence(work_sentence, rules)
            if noise_rules:
                if _repair_destroys_anchor(work_sentence, cleaned, placeable):
                    noise_rules = ()
                else:
                    work_sentence = cleaned
        normalised = _bold_normalized_sentence(
            work_sentence,
            placeable,
            trusted_body,
        )
        if normalised is None:
            return None, None, None
        new_value, _chosen = normalised
        if strip_renderable(new_value) != strip_renderable(work_sentence):
            return None, None, None
        badges = ["bold-normalized-to-one"]
        if bold_trimmed:
            badges.append("bold-trimmed-punctuation")
        badges.extend(noise_rules)
        write = PlannedWrite(
            note_id=target.note_id,
            field="Sentence",
            op=OP_BOLD_CLOZE_WORD,
            old_value=raw_sentence,
            new_value=new_value,
            default_checked=True,
            badges=tuple(badges),
        )
        return write, None, None
    if is_listening_front(target):
        return None, None, None
    noise_rules: tuple[str, ...] = ()
    if rules:
        cleaned, noise_rules = repair_sentence(sentence, rules)
        if noise_rules:
            # Q-D3: a cloze-less card anchors on its Expression spellings.
            if _repair_destroys_anchor(sentence, cleaned, _placeable_bold_candidates(target)):
                noise_rules = ()
            else:
                sentence = cleaned
    body = strip_renderable(target.get("cloze-body")).strip()
    # A stored cloze-body that runs past the tested word (しかと引 for
    # 確と/しかと) is reported at the end, never bolded: Tier 1 sees only
    # a trusted body, and the lower tiers place the bold instead.
    trusted_body = _trusted_cloze_body(target, morph_tokenizer)
    expr = strip_renderable(target.get("Expression")).strip()

    # Tier 1: the mined word (cloze body). A repeated candidate is not
    # ambiguous *which word* to bold (Q-D3 owner rule): bold the first safe
    # occurrence in reading order, markup-only; several distinct candidates
    # remain ambiguous; an occurrence with no anchor outside HTML markup is
    # refused. `count` includes raw occurrences; `_wrap_first_occurrence`
    # finds the first safe one.
    if trusted_body:
        count = sentence.count(trusted_body)
        if count >= 1:
            new_value = _wrap_first_occurrence(sentence, trusted_body)
            if new_value is not None and strip_renderable(new_value) == strip_renderable(sentence):
                write = PlannedWrite(
                    note_id=target.note_id,
                    field="Sentence",
                    op=OP_BOLD_CLOZE_WORD,
                    old_value=raw_sentence,
                    new_value=new_value,
                    default_checked=True,
                    badges=("bold-added-to-cloze-word", *noise_rules),
                )
                return write, None, None
            return (
                None,
                "cloze-word-not-in-sentence",
                f"cloze word '{trusted_body}' has no anchor outside HTML markup",
            )
        # The render-folded candidate (`…` -> `...`, `。` -> `.`) may not occur
        # verbatim although the word does: locate its delimiter-trimmed core
        # under width folding instead of giving up on Tier 1.
        folded_value = _wrap_first_folded_occurrence(sentence, trusted_body)
        if folded_value is not None and strip_renderable(folded_value) == strip_renderable(
            sentence
        ):
            write = PlannedWrite(
                note_id=target.note_id,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value=raw_sentence,
                new_value=folded_value,
                default_checked=True,
                badges=("bold-added-to-cloze-word", *noise_rules),
            )
            return write, None, None

    # Tiers 2–3 speak for the Expression and must never bold a clause.
    if not expr:
        return None, None, None
    if not _expression_is_word_like(expr):
        if sentence.count(expr) == 1:
            return (
                None,
                "expression-not-word-like",
                f"expression '{expr}' is not word-like enough to bold"
                " (a clause or over-long) — left alone",
            )
        return None, None, None

    # Tier 2: the Expression itself occurs verbatim. A repeated candidate is
    # not ambiguous *which word* to bold (Q-D3 owner rule): bold the first
    # safe occurrence in reading order, markup-only.
    verbatim = sentence.count(expr)
    if verbatim >= 1:
        new_value = _wrap_first_occurrence(sentence, expr)
        if new_value is not None and strip_renderable(new_value) == strip_renderable(sentence):
            write = PlannedWrite(
                note_id=target.note_id,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value=raw_sentence,
                new_value=new_value,
                default_checked=True,
                badges=("bold-added-to-expression", *noise_rules),
            )
            return write, None, None

    # Tier 3: reading-derived mixed-kana surface forms. A repeated occurrence
    # of the *same* candidate is not ambiguous *which word* to bold (Q-D3
    # owner rule): bold the first safe occurrence in reading order,
    # markup-only; *several distinct candidates* remain `cloze-word-ambiguous`.
    hits = [
        (cand, sentence.count(cand))
        for cand in _mixed_form_candidates(target.get("Expression"), target.get("reading"))
        if cand in sentence
    ]
    if len(hits) == 1:
        new_value = _wrap_first_occurrence(sentence, hits[0][0])
        if new_value is not None and strip_renderable(new_value) == strip_renderable(sentence):
            write = PlannedWrite(
                note_id=target.note_id,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value=raw_sentence,
                new_value=new_value,
                default_checked=True,
                badges=("bold-added-to-surface-form", *noise_rules),
            )
            return write, None, None
    if hits:
        listed = ", ".join(f"'{cand}' ×{n}" for cand, n in sorted(hits))
        return None, "cloze-word-ambiguous", f"surface-form candidates: {listed}"

    # Tier 4: the word written entirely in kana — the note's own reading is
    # the oracle (予て, reading かねて, appears as かねて in the sentence;
    # the author's own card). Only readings of three kana or more are used:
    # shorter readings (して, から) match too much to bold without a guess.
    # A repeated occurrence of the *same* reading is not ambiguous *which
    # word* to bold (Q-D3 owner rule): bold the first safe occurrence in
    # reading order, markup-only.
    reading = kana_fold(norm_reading(target.get("reading") or ""))
    if len(reading) < 3:
        reading = kana_fold(reading_from_furigana(target.get("furigana")) or "")
    if len(reading) >= 3:
        count = sentence.count(reading)
        if count >= 1:
            new_value = _wrap_first_occurrence(sentence, reading)
            if new_value is not None and strip_renderable(new_value) == strip_renderable(sentence):
                write = PlannedWrite(
                    note_id=target.note_id,
                    field="Sentence",
                    op=OP_BOLD_CLOZE_WORD,
                    old_value=raw_sentence,
                    new_value=new_value,
                    default_checked=True,
                    badges=("bold-added-to-reading-form", *noise_rules),
                )
                return write, None, None

    # Tier 3b: the note's own furigana, spelled with some kanji written in
    # kana (類い希 -> 類いまれ — the author's card). Every per-kanji mix is a
    # candidate; *several distinct candidates* remain `cloze-word-ambiguous`;
    # a repeated occurrence of the *same* candidate is not ambiguous *which
    # word* to bold (Q-D3 owner rule): bold the first safe occurrence in
    # reading order, markup-only.
    mix_hits: list[tuple[str, int]] = []
    for candidate in kana_spelling_candidates(
        target.get("Expression") or "", target.get("furigana") or ""
    ):
        if candidate == expr or len(candidate) < 2:
            continue
        count = sentence.count(candidate)
        if count >= 1:
            mix_hits.append((candidate, count))
    if len(mix_hits) == 1:
        new_value = _wrap_first_occurrence(sentence, mix_hits[0][0])
        if new_value is not None and strip_renderable(new_value) == strip_renderable(sentence):
            write = PlannedWrite(
                note_id=target.note_id,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value=raw_sentence,
                new_value=new_value,
                default_checked=True,
                badges=("bold-added-to-kana-mix", *noise_rules),
            )
            return write, None, None
    elif mix_hits:
        listed = ", ".join(f"'{cand}' ×{n}" for cand, n in sorted(mix_hits))
        return None, "cloze-word-ambiguous", f"spelling candidates: {listed}"

    # Tier 5: inflected / alternate-kanji matching via morphological analysis (B10, Issue #1).
    if (
        batch_bold_inflected
        and morph_tokenizer is not None
        and expr
        and _expression_is_word_like(expr)
    ):
        try:
            clean_sent = strip_renderable(sentence)
            tokens = morph_tokenizer(clean_sent)
            target_reading = kana_fold(norm_reading(target.get("reading") or ""))
            if len(target_reading) < 2:
                target_reading = kana_fold(reading_from_furigana(target.get("furigana")) or "")
            expr_norm = kana_fold(norm_reading(expr))
            content_matches: list[tuple[MorphToken, str]] = []
            for idx, tok in enumerate(tokens):
                if tok.pos not in ("動詞", "形容詞", "名詞", "副詞", "連体詞"):
                    continue
                tok_lemma_norm = kana_fold(norm_reading(tok.lemma))
                matches = (
                    tok.lemma == expr
                    or tok_lemma_norm == expr_norm
                    or (
                        bool(target_reading)
                        and len(target_reading) >= 2
                        and tok_lemma_norm == target_reading
                    )
                    or (
                        bool(target_reading)
                        and len(target_reading) >= 2
                        and kana_fold(norm_reading(tok.reading)) == target_reading
                        and _shares_kanji(tok.surface, expr)
                    )
                )
                if matches:
                    full_surface = tok.surface
                    next_idx = idx + 1
                    while next_idx < len(tokens):
                        ntok = tokens[next_idx]
                        if _morph_tail_is_auxiliary(ntok):
                            full_surface += ntok.surface
                            next_idx += 1
                        else:
                            break
                    content_matches.append((tok, full_surface))

            # Q-D3 owner rule: a repeated occurrence of the *same* inflected
            # candidate is not ambiguous *which word* to bold — bold the
            # first safe occurrence in reading order, markup-only; *several
            # distinct* inflected candidates remain `cloze-word-ambiguous`.
            distinct_surfaces = {surface for _tok, surface in content_matches}
            if len(distinct_surfaces) > 1:
                return (
                    None,
                    "cloze-word-ambiguous",
                    f"multiple inflected tokens for '{expr}' in sentence",
                )
            if content_matches:
                chosen_surface = content_matches[0][1]
                count = sentence.count(chosen_surface)
                if count >= 1:
                    new_value = _wrap_first_occurrence(sentence, chosen_surface)
                    if new_value is not None and strip_renderable(new_value) == strip_renderable(
                        sentence
                    ):
                        write = PlannedWrite(
                            note_id=target.note_id,
                            field="Sentence",
                            op=OP_BOLD_CLOZE_WORD,
                            old_value=raw_sentence,
                            new_value=new_value,
                            default_checked=True,
                            badges=("bold-added-to-inflected-form", *noise_rules),
                        )
                        return write, None, None
        except Exception:
            pass

    # Expression absent (inflected or a mis-mine): silent when nothing was
    # mined — the expected, documented class-C outcome (BULK_FIX slice 8) —
    # and a reported anomaly when the cloze body was present but junk.
    if not body:
        return None, None, None
    if not trusted_body:
        return (
            None,
            "cloze-body-overextended",
            f"cloze body '{body}' runs past the tested word — left alone, never bolded",
        )
    return (
        None,
        "cloze-word-not-in-sentence",
        f"cloze word '{body}' and its reading-derived forms never occur in it",
    )


def _sentence_repair_write(
    target: NoteRecord, rules: tuple[str, ...]
) -> tuple[PlannedWrite | None, str | None, str | None]:
    """Rewrite subtitle noise in the target's own ``Sentence``.

    Bulk-fix dimension 2: line-tail continuation arrows are the noise;
    bold markup, sound tags, images, brackets and every spoken character
    pass through untouched (:func:`normalize.repair_sentence`).

    Guards (QUALITY Q-D10):
    - no tested-word spelling may occur less often after the repair than
      before — the repair must not destroy the bold anchor (a cloze-less
      card anchors on its Expression spellings, Q-D3);
    - the caller must not already queue another ``Sentence`` write for this
      note — expansion and bold own the field first.

    Returns ``(write, reason, detail)``.
    """
    sentence = target.get("Sentence")
    if is_empty(sentence):
        return None, None, None
    new_value, applied = repair_sentence(sentence, rules)
    if new_value == sentence:
        return None, None, None
    body = strip_renderable(target.get("cloze-body")).strip()
    anchor_words = _placeable_bold_candidates(target)
    if _repair_destroys_anchor(sentence, new_value, anchor_words):
        label = body or (anchor_words[0] if anchor_words else "the tested word")
        return (
            None,
            "repair-anchor-risk",
            f"the repair would change how often '{label}' occurs in Sentence",
        )
    return (
        PlannedWrite(
            note_id=target.note_id,
            field="Sentence",
            op=OP_REPAIR_SENTENCE,
            old_value=sentence,
            new_value=new_value,
            default_checked=True,
            badges=applied,
        ),
        None,
        None,
    )


def _ruby_repair_rules(rules: tuple[str, ...]) -> tuple[str, ...]:
    """The rules that may rewrite the ruby ("Sentence (furigana)").

    Every call site that repairs the ruby passes this instead of ``rules``:
    ``strip-dash`` is Sentence-field-only — the owner asked that the stray
    bars be removed "only inside the sentence field, not everywhere", so the
    ruby keeps them (it is derived from the sentence and must describe the
    text the card ends up with — Q-D15).
    """
    return tuple(rule for rule in rules if rule not in RUBY_EXCLUDED_RULES)


def _ruby_repair_write(
    target: NoteRecord, rules: tuple[str, ...]
) -> tuple[PlannedWrite | None, str | None, str | None]:
    """Strip subtitle noise from the target's own ``Sentence (furigana)``.

    Owner bug report 2026-11-16: the arrows also sit in the ruby field — the
    card shows them even after the Sentence is cleaned. Same rule set, same
    determinism; the ruby's annotations pass through untouched (the arrow
    rule only removes line-tail arrows). The ``strip-dash`` rule is excluded
    — it is Sentence-field-only (``RUBY_EXCLUDED_RULES``).

    Guards: the field must be non-empty and actually change; a queued
    furigana regeneration or scene fill of the field wins (it replaces the
    whole value). The repair runs in ruby mode, so ``normalize-parens``
    restores the reading engine's token space inside a speaker tag
    (``（ 常磐[ときわ]）``) instead of stripping it as it does in the
    plain Sentence (owner report 2026-12-17, card 1785866845929).
    Returns ``(write, reason, detail)``.
    """
    value = target.get(FURIGANA_FIELD)
    if is_empty(value):
        return None, None, None
    new_value, applied = repair_sentence(value, _ruby_repair_rules(rules), for_ruby=True)
    # Bug 1: drop padding whitespace inside ``[...]`` readings (``[ TV]``).
    new_value = strip_furigana_annotation_space(new_value)
    if new_value == value:
        return None, None, None
    return (
        PlannedWrite(
            note_id=target.note_id,
            field=FURIGANA_FIELD,
            op=OP_REPAIR_SENTENCE,
            old_value=value,
            new_value=new_value,
            default_checked=True,
            badges=(*applied, "ruby"),
        ),
        None,
        None,
    )


def _has_inserted_user_context(norm_sent: str, norm_base: str) -> bool:
    """True when ruby base keeps every sentence char in order *plus* extra.

    ``norm_sent in norm_base`` only protects prefix/suffix enclosure. A
    user-authored hint/aside inserted *inside* the ruby (e.g. an extra
    ``んなっ…`` line between two sentence lines) leaves a non-empty
    ``Sentence (furigana)`` carrying real content the plan would silently
    delete. We protect that too, while still regenerating punctuation-only
    mining junk (``‐``/``-``, ``…``, ``【…】``, ``×`` …): the whole sentence
    must remain covered in order and the inserted text must contain kana or
    kanji, not only punctuation. Pure.
    """
    if not norm_sent or len(norm_base) <= len(norm_sent):
        return False
    matcher = difflib.SequenceMatcher(a=norm_sent, b=norm_base, autojunk=False)
    covered = 0
    inserted: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            covered += i2 - i1
        elif tag in ("insert", "replace"):
            inserted.append(norm_base[j1:j2])
    if covered != len(norm_sent):
        return False
    extra = "".join(inserted)
    return bool(extra) and bool(_KANJI_HINT_RE.search(extra) or _KANA_HINT_RE.search(extra))


def _furigana_write_for(
    target: NoteRecord,
    generator,
    target_writes: list[PlannedWrite],
    *,
    allow_override: bool = False,
) -> tuple[PlannedWrite | None, str | None, str | None]:
    """Rebuild the target's ``Sentence (furigana)`` from its own Sentence.

    Bulk-fix dimension 3: the ruby layer must describe the sentence the
    plan will leave behind, so the generator input is the *post-write*
    Sentence — a queued repair/expansion/bold write feeds its new value
    (the repair→furigana ordering rule of BULK_FIX.md, enforced in one
    plan). The value itself comes from the installed Japanese Support
    add-on's reading engine; this planner never generates ruby itself.

    Guards (QUALITY Q-D11):
    - the caller must not already queue another ``Sentence (furigana)``
      write for this note — a scene fill owns the field first;
    - the engine's output must be non-empty (an engine failure is a
      reason, never a guessed write);
    - the generated ruby's base text must carry exactly the sentence's
      characters (:func:`normalize.furigana_base_matches`).

    Returns ``(write, reason, detail)``.
    """
    sentence = target.get("Sentence")
    if is_empty(sentence):
        return None, None, None
    # The generator input must be the sentence that will actually be written,
    # so a *checked* Sentence write (repair/expansion/bold) feeds its new
    # value. A guarded (unchecked) expansion never applies: using it would
    # generate a ruby for a sentence the card does not end up with, and the
    # ruby would then be applied checked onto a different text (author's
    # 高鳴る: the scene block's ruby landed on the card's own sentence).
    pending = next(
        (w for w in target_writes if w.field == "Sentence" and w.default_checked),
        None,
    )
    if pending is not None:
        sentence = pending.new_value
    current = target.get(FURIGANA_FIELD) or ""
    # The engine-free guards run first (Q-P1): in a whole-deck plan most
    # cards already carry a correct ruby, and the reading engine costs a
    # MeCab+KaKasi round-trip per token — consulting it for a ruby that will
    # be kept anyway made whole-deck planning take minutes. The engine is
    # called only when regeneration can actually be needed: no usable ruby,
    # a stale one, an inline-reading override, or a queued expansion. Every
    # return below mirrors the post-generation guard it replaces, so the
    # planned writes are unchanged; a card whose ruby needs no regeneration
    # no longer collects a spurious engine-failure reason either.
    # A ruby that no longer describes its sentence (the mining junk
    # この‐たび【…】, or a block copied earlier) is stale: regenerate it in
    # place rather than leaving the mismatch (author report on 此の度).
    # Guard (owner report 2026-11-21): never overwrite user-authored ruby context
    # (speaker tags like （炭治郎）, hints, or asides) on existing unedited sentences.
    # A queued *own* small change to Sentence does not count as "edited" for
    # this guard: markup-only bold (``bold_cloze_word``) leaves the rendered
    # text unchanged, and subtitle-noise removal (``repair_sentence``) only
    # shrinks it; user context kept in ``Sentence (furigana)`` must survive
    # either way (owner report: trimmed Sentence + kept hints on the back).
    # A scene *expansion* (``expand_sentence``) genuinely rewrites Sentence,
    # so it keeps the old behaviour; and an inline-reading override
    # (Q-C10, ``allow_override``) must rebuild the ruby. ``sentence`` here is
    # already the post-write value when a checked Sentence write is queued.
    if (
        bool(current.strip())
        and not allow_override
        and (pending is None or pending.op != OP_EXPAND_SENTENCE)
    ):
        base = furigana_base(current)
        ruby_speaker = contains_speaker_tag(base)
        sent_speaker = contains_speaker_tag(sentence)
        norm_sent = norm_sentence_match(sentence)
        norm_base = norm_sentence_match(base)
        if (
            (ruby_speaker and not sent_speaker)
            or (len(norm_base) > len(norm_sent) and norm_sent in norm_base)
            or (not allow_override and _has_inserted_user_context(norm_sent, norm_base))
        ):
            return None, None, None

    stale = bool(current.strip()) and (
        not furigana_base_matches(current, sentence)
        or not furigana_format_matches(current, sentence)
    )
    # If the ruby already describes the sentence and carries real readings,
    # do not overwrite it — even when the engine would produce a different
    # reading. This preserves show-specific overrides (issue #9) and avoids
    # clobbering a valid ruby when only markup (bold) changed in the
    # sentence. Plain-text (bracket-less) ruby is always regenerated.
    # A formatting drift (messed-up line breaks) is *not* "only markup": the
    # ruby no longer mirrors the sentence's structure, so regeneration is
    # allowed even when the base text and readings already match.
    # When stripping inline readings (`allow_override=True`), allow regeneration
    # so the override can apply if the existing ruby still had dictionary readings.
    if not allow_override and not stale and current.strip() and ("[" in current and "]" in current):
        return None, None, None
    try:
        generated = generator(sentence)
    except Exception as exc:  # the engine subprocess is outside our control
        return None, "furigana-generation-failed", f"reading engine raised: {exc}"
    if not (generated or "").strip():
        return (
            None,
            "furigana-generation-failed",
            "the reading engine produced nothing for this sentence",
        )
    # Bug 1: Japanese Support pads token boundaries with spaces; strip padding
    # inside ``[...]`` readings (``[ TV]`` -> ``[TV]``). Base text unchanged.
    generated = strip_furigana_annotation_space(generated)
    if not allow_override and generated == current:
        return None, None, None
    if not furigana_base_matches(generated, sentence):
        return (
            None,
            "furigana-base-mismatch",
            "generated ruby does not carry the sentence's characters",
        )
    badges = ["furigana-regenerated"]
    if any(w.field == "Sentence" for w in target_writes):
        badges.append("after-sentence-write")
    return (
        PlannedWrite(
            note_id=target.note_id,
            field=FURIGANA_FIELD,
            op=OP_REGENERATE_FURIGANA,
            old_value=current,
            new_value=generated,
            default_checked=True,
            badges=tuple(badges),
        ),
        None,
        None,
    )


def _expression_repair_for(
    target: NoteRecord,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> tuple[PlannedWrite | None, str | None, str | None]:
    """Rewrite a surface-form ``Expression`` to its recorded dictionary form.

    Bulk-fix dimension 4 (FUTURE_FEATURES §F2): the mining keeps the
    subtitle's mixed-kana spelling (ひと握り) while the card's own
    ``furigana`` field records the dictionary form the Yomitan lookup
    resolved to (``一握[ひとにぎ]り``). The furigana base IS the oracle —
    no dictionary seam and no hand-written kana→kanji table.

    Also handles inflected surface forms (倍にして → 倍にする, 決まってる → 決まる):
    normalizes the Expression to the uninflected dictionary lemma recorded in
    furigana when the reading matches and the kanji stem is preserved.

    Guards (QUALITY Q-D12) — every failure is a reported reason, never a
    guess:

    - the furigana must be usable and ``reading_from_furigana(furigana)``
      must equal the note's normalized ``reading`` field: the furigana must
      describe *this* word, not another entry;
    - the base must differ from the Expression (the inert, common case),
      be word-like (the Q-D3 gate) and be a valid kanji completion or
      inflection normalization. Kanji shapes use
      ``_completes_or_normalizes_expression``; kana-only inflected verbs use
      ``_morphological_lemma_normalization``. Kana-preference (気付き → 気づき)
      and homophone (美味い → 上手い) classes remain refused;
    - the caller queues it only when no word-level write is queued for the
      note — those values come from the old spelling's word group and must
      not land in the same run as the rewrite (F2 risk 4).

    Returns ``(write, reason, detail)``; a missing or empty furigana is the
    silent no-op, not an anomaly.
    """
    raw_expression = target.get("Expression") or ""
    expression = strip_renderable(raw_expression).strip()
    furigana = target.get("furigana")
    base = furigana_base(furigana)
    if not expression or not base:
        return None, None, None
    if base == expression:
        # The furigana already describes the mined spelling. If the raw field
        # nevertheless carries HTML/markup noise (e.g. `<b><span …>思う</span></b>`),
        # a markup-only rewrite back to the rendered plain form is owed; it
        # cannot smuggle a kanji completion or lemma change past the guards
        # below. `strip_renderable(new) == strip_renderable(old)`.
        if (
            raw_expression != expression
            and _expression_is_word_like(expression)
            and strip_renderable(raw_expression) == strip_renderable(expression)
        ):
            return (
                PlannedWrite(
                    note_id=target.note_id,
                    field="Expression",
                    op=OP_REPAIR_EXPRESSION,
                    old_value=raw_expression,
                    new_value=expression,
                    default_checked=True,
                    badges=("expression-repaired-from-furigana", "expression-markup-removed"),
                ),
                None,
                None,
            )
        return None, None, None  # the furigana already describes the mined spelling
    derived = reading_from_furigana(furigana)
    reading = norm_reading(target.get("reading"))
    if derived is None or not reading or derived != reading:
        return (
            None,
            "expression-repair-reading-mismatch",
            f"furigana base '{base}' does not read as the note's reading '{target.get('reading')}'",
        )
    if not _expression_is_word_like(base):
        return (
            None,
            "expression-not-word-like",
            f"furigana base '{base}' is not word-like enough to become the Expression",
        )
    if _KANJI_HINT_RE.search(base):
        valid, kind = _completes_or_normalizes_expression(expression, base)
        if not valid:
            return (
                None,
                "expression-repair-not-a-kanji-completion",
                f"furigana base '{base}' does not complete or normalize Expression '{expression}'",
            )
    elif _morphological_lemma_normalization(expression, base, morph_tokenizer):
        kind = "normalization"
    else:
        return (
            None,
            "expression-repair-no-kanji-form",
            f"furigana base '{base}' has no kanji or verified kana lemma to rewrite to",
        )
    badges = (
        ("expression-repaired-from-furigana", "expression-normalized-to-lemma")
        if kind == "normalization"
        else ("expression-repaired-from-furigana",)
    )
    return (
        PlannedWrite(
            note_id=target.note_id,
            field="Expression",
            op=OP_REPAIR_EXPRESSION,
            old_value=target.get("Expression"),
            new_value=base,
            default_checked=True,
            badges=badges,
        ),
        None,
        None,
    )


def _expression_paren_repair_for(
    target: NoteRecord,
    repair_rules: tuple[str, ...],
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> tuple[PlannedWrite | None, str | None, str | None]:
    """Rewrite western speaker parens in a sentence-shaped ``Expression``.

    The expression-side twin of the ``normalize-parens`` sentence repair
    (Q-D12, first approved 2026-12-20 for card 1787959009852, whose whole
    sentence was mined into ``Expression`` as well as ``Sentence``): when
    the rule is configured and the Expression is *not* word-like — a
    sentence, not a single mined word — every speaker pair in a
    line-opening run converts to full-width and nothing else changes. No
    spelling change and no other repair rule ever rides along; the
    caller runs this only when the furigana-oracle paths above produced
    no write, so the two never combine in one write. The cloze-body
    occurrence count must not change (the Q-D10 anchor guard), else the
    refusal is reported, never written. Silent no-op outside its scope.
    """
    if "normalize-parens" not in repair_rules:
        return None, None, None
    raw_expression = target.get("Expression") or ""
    plain = strip_renderable(raw_expression).strip()
    if not plain or _expression_is_word_like(plain, morph_tokenizer):
        return None, None, None
    new_value, _applied = repair_sentence(raw_expression, ("normalize-parens",))
    if new_value == raw_expression:
        return None, None, None
    body = strip_renderable(target.get("cloze-body") or "").strip()
    if body and strip_renderable(raw_expression).count(body) != strip_renderable(new_value).count(
        body
    ):
        return (
            None,
            "expression-repair-anchor-risk",
            f"the paren repair would change how often '{body}' occurs in Expression",
        )
    return (
        PlannedWrite(
            note_id=target.note_id,
            field="Expression",
            op=OP_REPAIR_EXPRESSION,
            old_value=raw_expression,
            new_value=new_value,
            default_checked=True,
            badges=("normalize-parens", "expression"),
        ),
        None,
        None,
    )


def _empty_glossary_writes(
    target: NoteRecord, cfg: dict, filled_fields: set[str]
) -> list[PlannedWrite]:
    """Clear definition fields holding nothing but empty container markup.

    Owner ask 2026-11-16: `Definition` / `Extended definition` show shells
    like ``<div class="yomitan-glossary"><ol></ol></div>`` when the mined
    dictionary entry had no body. When a sibling value exists the *fill*
    handles the field in the same run (it writes through the shell); this op
    is the fallback for a shell with nothing to fill it with.

    The guard is pure and absolute
    (:func:`normalize.is_empty_glossary_shell`): any media or visible text
    means no write, so a real definition is never touched.
    """
    fields = tuple(cfg.get("definition_fields", ("Definition", "Extended definition")))
    out: list[PlannedWrite] = []
    for name in fields:
        if name in filled_fields:
            continue
        value = target.get(name)
        if not is_empty_glossary_shell(value):
            continue
        out.append(
            PlannedWrite(
                note_id=target.note_id,
                field=name,
                op=OP_STRIP_EMPTY_GLOSSARY,
                old_value=value,
                new_value="",
                default_checked=True,
                badges=("cleared-empty-glossary",),
            )
        )
    return out


def _definition_break_writes(target: NoteRecord, reserved_fields: set[str]) -> list[PlannedWrite]:
    """Trim leading/trailing line breaks from ``Definition`` (owner ask 2026-11-29).

    A definition that begins or ends with a line break (``<br>`` variants or a
    literal newline) shows a stray blank line on the card. Only the edge run is
    removed; a break between two visible lines is the definition's own
    structure and stays as mined (:func:`normalize.trim_definition_line_breaks`).

    The rewrite is markup-only and the guard is re-checked here before a write
    is offered: ``strip_renderable(new) == strip_renderable(old)``. A field
    already owned by another checked write (the empty-glossary clear, a word
    fill) is skipped so one field never carries two competing rows. The
    ``Extended definition`` field is deliberately out of scope (owner choice:
    plain ``Definition`` only).
    """
    if DEFINITION_BREAK_FIELD in reserved_fields:
        return []
    value = target.get(DEFINITION_BREAK_FIELD)
    if is_empty(value):
        return []
    new_value = trim_definition_line_breaks(value)
    if new_value == value:
        return []
    if strip_renderable(new_value) != strip_renderable(value):
        return []
    return [
        PlannedWrite(
            note_id=target.note_id,
            field=DEFINITION_BREAK_FIELD,
            op=OP_TRIM_DEFINITION_BREAKS,
            old_value=value,
            new_value=new_value,
            default_checked=True,
            badges=("trimmed-definition-line-breaks",),
        )
    ]


def _episode_key(source: str) -> str | None:
    """The episode a timestamped ``Source`` names, or None.

    ``Dr. Rintaro Episode 7 (1).mp4 (15m20s)`` -> ``Dr. Rintaro Episode
    7 (1).mp4``. A blob link names no episode (the video is opaque), so
    word-anchored recovery refuses those cards rather than guess.
    """
    text = (source or "").strip()
    if not text or "asbplayer" in text.lower():
        return None
    match = re.search(r"^(.*?\.(?:mp4|mkv|webm|srt|ass|m4a|mp3|wav|flac))\s*\(", text, re.I)
    if match:
        return match.group(1).strip()
    return None


def _cached_norm_sentence_match(record: NoteRecord, cache: dict[int, str] | None) -> str:
    if cache is None:
        return norm_sentence_match(record.get("Sentence"))
    cached = cache.get(record.note_id)
    if cached is None:
        cached = norm_sentence_match(record.get("Sentence"))
        cache[record.note_id] = cached
    return cached


def _word_present_in_sentence(
    target: NoteRecord,
    sentence: str,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> bool:
    """True when any spellable form of the target's word occurs in ``sentence``.

    Checks the placeable bold candidates (trusted cloze body, Expression and
    furigana/reading spellings), width/kana-folded like the sentence matcher,
    plus morphological lemmas when a tokenizer is supplied. Pure.
    """
    candidates = _placeable_bold_candidates(target)
    if not candidates:
        return False
    folded_sentence = kana_fold(norm_sentence_match(sentence))
    if any(_fold(cand) in folded_sentence for cand in candidates):
        return True
    if morph_tokenizer is None:
        return False
    try:
        tokens = morph_tokenizer(strip_renderable(sentence))
    except Exception:
        return False
    lemmas = {
        kana_fold(norm_sentence_match(tok.lemma)) for tok in tokens if getattr(tok, "lemma", "")
    }
    return any(kana_fold(norm_sentence_match(cand)) in lemmas for cand in candidates)


def _same_word_scene_matches(
    target: NoteRecord,
    group: Sequence[NoteRecord],
    *,
    window_ms: int,
    min_len: int,
    cache: dict[int, str] | None = None,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> list[SceneMatch]:
    """Same-word siblings whose fuller sentence recovers a mis-mined card.

    A card whose own ``Sentence`` contains none of the tested word's spellings
    (the mined subtitle block was wrong) can be recovered from a sibling of
    the same word within the scene window whose sentence contains the card's
    own sentence and carries the word, provided both name the same non-empty
    ``Source``. The sibling need not carry scene audio: containment in its
    sentence proves the same block. Pure.
    """
    sentence = target.get("Sentence") or ""
    if is_empty(sentence):
        return []
    source = (target.get("Source") or "").strip()
    if not source:
        return []
    if _word_present_in_sentence(target, sentence, morph_tokenizer):
        return []
    parents = {
        other.note_id: other
        for other in group
        if other.note_id != target.note_id
        and (other.get("Source") or "").strip() == source
        and _word_present_in_sentence(target, other.get("Sentence") or "", morph_tokenizer)
    }
    if not parents:
        return []
    return find_scene_parents(target, parents, window_ms, min_len, cache)


def same_word_scene_sources(
    target: NoteRecord,
    records: Sequence[NoteRecord],
    cfg: dict,
    *,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> list[NoteRecord]:
    """Same-word scene sources for a mis-mined card, from a bounded read.

    Used by the Reviewer's narrow plan so the same-word sibling whose fuller
    sentence recovers the reviewed card stays in the local record set without
    indexing the whole band (QUALITY Q-A15/T87). Pure.
    """
    key = effective_word_key(
        target.get("Expression"),
        target.get("reading"),
        target.get("furigana"),
        morph_tokenizer,
        repair_enabled=bool(cfg.get("batch_repair_expression", True)),
    )
    if key is None:
        return []
    window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
    min_len = int(cfg.get("min_sentence_len", 6))
    group = [
        record
        for record in records
        if record.note_id != target.note_id
        and effective_word_key(
            record.get("Expression"),
            record.get("reading"),
            record.get("furigana"),
            morph_tokenizer,
            repair_enabled=bool(cfg.get("batch_repair_expression", True)),
        )
        == key
    ]
    return [
        match.parent
        for match in _same_word_scene_matches(
            target,
            group,
            window_ms=window_ms,
            min_len=min_len,
            morph_tokenizer=morph_tokenizer,
        )
    ]


def _word_recovered_scene_writes(
    target: NoteRecord,
    episodes: dict[str, list[NoteRecord]],
    cfg: dict,
    cache: dict[int, str] | None = None,
    *,
    window_ms: int | None = None,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> tuple[list[PlannedWrite], str | None]:
    """Recover a scene by the *word* when the card's own sentence is wrong.

    The author's 類い希 card carries the wrong subtitle block and never
    matches a parent, yet its word (written 類いまれ) is plainly in the scene
    the same episode mined elsewhere. Recovery therefore anchors on the word,
    not on the card's sentence:

    - only when the card has a non-empty ``Sentence`` (intentionally empty
      kanji-only cards must never be converted into arbitrary scenes) and is
      still missing its ``Sentence Audio`` (QUALITY Q-D16);
    - when ``Source`` names no episode, only a bare blob link
      (:func:`matching.is_blob_source`) falls back to cross-episode search,
      bounded to ``±window_ms`` (QUALITY Q-C2) — never empty sources or
      unrelated book/web URLs;
    - every spelling of the word from its own furigana is tried
      (:func:`matching.kana_spelling_candidates`), plus the cloze body and
      the reading;
    - each candidate must occur **exactly once** in a same-episode,
      audio-bearing card's sentence (short pure-kana candidates under 4
      characters require a kanji or exact morphological token match so
      substrings like ``かたな`` inside ``しかたない`` never fire);
    - at least **two** such cards must agree on the sentence byte-identically
      or by nested clipping — one card alone is never an automatic write.

    Returns ``(writes, reason)``; writes are checked and carry
    ``recovered-sentence``.
    """
    replace_fields = tuple(cfg.get("scene_replace_fields", DEFAULT_SCENE_REPLACE_FIELDS))
    never_copy = FIELD_NEVER_COPY | frozenset(cfg.get("never_copy_fields", ()))
    sentence = target.get("Sentence") or ""
    if (
        is_empty(sentence)
        or "Sentence" not in replace_fields
        or "Sentence" in never_copy
        or not is_empty(target.get("Sentence Audio"))
    ):
        return [], "no-parent-that-fills"

    effective_window = (
        min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
        if window_ms is None
        else window_ms
    )
    episode = _episode_key(target.get("Source"))
    if episode is not None:
        pools = episodes.get(episode, [])
    elif is_blob_source(target.get("Source")):
        # The target is an opaque blob link with no episode name: allow
        # cross-episode recovery ONLY within the temporal window, and require
        # every matched candidate to agree on ONE episode themselves (此の度).
        pools = [
            record
            for group in episodes.values()
            for record in group
            if abs(record.note_id - target.note_id) <= effective_window
        ]
    else:
        return [], "no-parent-that-fills"

    candidates: list[str] = []
    for cand in kana_spelling_candidates(
        target.get("Expression") or "", target.get("furigana") or ""
    ):
        if cand and cand not in candidates:
            candidates.append(cand)
    body = _trusted_cloze_body(target, morph_tokenizer)
    if body and body not in candidates:
        candidates.append(body)
    reading = kana_fold(norm_reading(target.get("reading") or ""))
    if len(reading) >= 2 and reading not in candidates:
        candidates.append(reading)

    # Recovery is only for a *mis-mine*: the card's own sentence must not
    # already contain the word (including the exact Expression surface, e.g.
    # inflected 着なさい, or a morphological lemma match), or must be a
    # dictionary-entry line (此の度 — この‐たび【×此の度】).
    looks_like_dictionary = bool(re.search(r"[【】]|‐|〔|⦅", sentence))
    # kana-fold both sides: the Expression may be written すぺくとらむ while
    # the sentence has スペクトラム — the word IS present, so the sentence is
    # not a mis-mine and must not be replaced by some other scene that merely
    # mentions it (author's 自閉症すぺくとらむ).
    folded_sentence = kana_fold(norm_sentence_match(sentence))
    expr_plain = strip_renderable(target.get("Expression") or "").strip()
    present_checks = list(candidates)
    if expr_plain and expr_plain not in present_checks:
        present_checks.append(expr_plain)
    word_present = any(
        cand and kana_fold(norm_sentence_match(cand)) in folded_sentence for cand in present_checks
    )
    if not word_present and morph_tokenizer is not None and present_checks:
        try:
            tokens = morph_tokenizer(strip_renderable(sentence))
        except Exception:
            tokens = ()
        lemmas = {
            kana_fold(norm_sentence_match(tok.lemma)) for tok in tokens if getattr(tok, "lemma", "")
        }
        word_present = any(
            kana_fold(norm_sentence_match(cand)) in lemmas for cand in present_checks if cand
        )
    if not looks_like_dictionary and word_present:
        return [], "no-parent-that-fills"

    # Group by the spelling that matched, not by the whole sentence: the
    # same episode's blocks are clipped differently (診断 vs 今回), and the
    # tighter clip is the right one — nesting is the agreement signal.
    hits: dict[str, list[tuple[NoteRecord, str]]] = {}
    for other in pools:
        if other.note_id == target.note_id:
            continue
        other_sentence = other.get("Sentence") or ""
        for cand in candidates:
            if len(cand) < 2 or other_sentence.count(cand) != 1:
                continue
            # Short pure-kana strings (< 4 chars, no kanji) easily appear inside
            # unrelated words (かたな inside しかたない, なに inside みんなに).
            if not _KANJI_HINT_RE.search(cand) and len(cand) < 4:
                if morph_tokenizer is None:
                    continue
                try:
                    other_tokens = morph_tokenizer(strip_renderable(other_sentence))
                except Exception:
                    continue
                cand_folded = kana_fold(cand)
                if not any(
                    kana_fold(tok.surface) == cand_folded or kana_fold(tok.lemma) == cand_folded
                    for tok in other_tokens
                ):
                    continue
            hits.setdefault(cand, []).append((other, other_sentence))
            break
    if not hits:
        return [], "no-parent-that-fills"
    # Agreement is identity first, nested clips second: several cards that
    # mined the same subtitle block carry byte-identical Sentences (the
    # strong signal); cards that clipped the same block differently nest.
    # A word that also appears in a genuinely different scene is refused.
    best_cand: str | None = None
    members: list[tuple[NoteRecord, str]] = []
    for cand, cand_members in hits.items():
        by_text: dict[str, list[tuple[NoteRecord, str]]] = {}
        for record, sentence in cand_members:
            by_text.setdefault(_cached_norm_sentence_match(record, cache), []).append(
                (record, sentence)
            )
        for _text, same in by_text.items():
            if len(same) > len(members):
                best_cand, members = cand, same
    if best_cand is None or len(members) < 2:
        # No byte-identical pair: accept nested clips of one block instead.
        for cand, cand_members in hits.items():
            if len(cand_members) < 2:
                continue
            texts = [_cached_norm_sentence_match(record, cache) for record, _ in cand_members]
            if all(left in right or right in left for left in texts for right in texts):
                best_cand, members = cand, cand_members
                break
    if best_cand is None or len(members) < 2:
        return [], "no-parent-that-fills"
    # Every matched card must come from ONE identifiable episode; a word that
    # also occurs in another show's subtitles would otherwise pull the wrong
    # scene onto the card.
    member_episodes = {_episode_key(record.get("Source")) for record, _ in members}
    member_episodes.discard(None)
    if len(member_episodes) != 1:
        return [], "no-parent-that-fills"
    representative, best_sentence = min(members, key=lambda item: len(item[1]))
    written = best_cand
    repair_rules = tuple(
        rule for rule in cfg.get("sentence_repair_rules", ()) if rule in REPAIR_RULES
    )
    new_sentence, bold_badge = _retarget_bold(
        best_sentence, representative.get("cloze-body"), written
    )
    new_sentence = _single_bold(new_sentence, written, tuple(_placeable_bold_candidates(target)))
    applied_rules: tuple[str, ...] = ()
    if repair_rules:
        repaired, applied_rules = _guarded_sentence_repair(
            new_sentence, repair_rules, _placeable_bold_candidates(target)
        )
        if applied_rules:
            new_sentence = repaired
    current = target.get("Sentence")
    writes: list[PlannedWrite] = []
    if new_sentence != current:
        badges = [
            "recovered-sentence",
            "word-in-sentence",
            f"source-note:{representative.note_id}",
            f"{len(members)}-siblings-agree",
        ]
        if bold_badge:
            badges.append(bold_badge)
        badges.extend(f"expanded-{rule}" for rule in applied_rules)
        writes.append(
            PlannedWrite(
                note_id=target.note_id,
                field="Sentence",
                op=OP_EXPAND_SENTENCE,
                old_value=current,
                new_value=new_sentence,
                source_note_id=representative.note_id,
                default_checked=True,
                badges=tuple(badges),
            )
        )
    for field_name in tuple(cfg.get("scene_fill_fields", DEFAULT_SCENE_FILL_FIELDS)):
        if field_name == "Sentence" or field_name in never_copy:
            continue
        value = representative.get(field_name)
        current_value = target.get(field_name)
        stale_ruby = (
            field_name == FURIGANA_FIELD
            and not is_empty(value)
            and not is_empty(current_value)
            and not furigana_base_matches(current_value, new_sentence)
        )
        if not stale_ruby and (not is_empty(current_value) or is_empty(value)):
            continue
        if not eligible_source(field_name, value):
            continue
        if field_name in (FURIGANA_FIELD,) and repair_rules:
            value, _applied = repair_sentence(value, repair_rules)
        if field_name == "Sentence Audio":
            refs = sound_files(value)
            if not refs:
                continue
        default_checked = (
            bool(cfg.get("translation_autocheck", True)) if field_name == "Translation" else True
        )
        writes.append(
            PlannedWrite(
                note_id=target.note_id,
                field=field_name,
                op=OP_EXPAND_SENTENCE if stale_ruby else OP_FILL,
                old_value=current_value if stale_ruby else "",
                new_value=value,
                source_note_id=representative.note_id,
                default_checked=default_checked,
                badges=("recovered-sentence", f"source-note:{representative.note_id}"),
            )
        )
    source_value = representative.get("Source")
    if (
        "Source" in replace_fields
        and "Source" not in never_copy
        and is_blob_source(target.get("Source"))
        and not is_empty(source_value)
        and not is_blob_source(source_value)
    ):
        writes.append(
            PlannedWrite(
                note_id=target.note_id,
                field="Source",
                op=OP_REPLACE_SOURCE,
                old_value=target.get("Source"),
                new_value=source_value,
                source_note_id=representative.note_id,
                default_checked=bool(cfg.get("replaces_autocheck", True)),
                badges=("recovered-sentence", f"source-note:{representative.note_id}"),
            )
        )
    return writes, None


def _bold_candidates(target: NoteRecord) -> list[str]:
    """Spellings of a card's word: itself, its trusted cloze body, its
    reading, and every kanji/kana mix from its own furigana (類い希 ->
    類いまれ). A cloze-body that runs past the tested word is excluded —
    it must never recognize a bold span (scene audit class D) either."""
    out: list[str] = []
    for cand in (
        _trusted_cloze_body(target),
        strip_renderable(target.get("Expression")).strip(),
        kana_fold(norm_reading(target.get("reading") or "")),
        *kana_spelling_candidates(target.get("Expression") or "", target.get("furigana") or ""),
        # Reading-prefix spellings (鬱病 -> うつ病) — the same forms the bold
        # tier uses; without them a kana-prefix spelling cannot be bolded.
        *_mixed_form_candidates(target.get("Expression") or "", target.get("reading") or ""),
    ):
        if cand and cand not in out:
            out.append(cand)
    return sorted(out, key=len, reverse=True)


def _placeable_bold_candidates(target: NoteRecord) -> list[str]:
    """Spellings safe to *place* a new bold onto unbolded sentence text.

    Enforces the Q-D3 word-like gate on Expression-derived spellings and the
    >=3-kana minimum on reading-only fallbacks so short readings (し, する) and
    clauses are never bolded by guesswork. The stored cloze-body joins the
    list only when trusted (:func:`_trusted_cloze_body`). Pure.
    """
    out: list[str] = []
    spellings = _tested_spellings(target)
    body = _trusted_cloze_body(target, spellings=spellings)
    if body:
        out.append(body)
    for cand in spellings:
        if cand and cand not in out:
            out.append(cand)
    return sorted(out, key=len, reverse=True)


def _existing_bold_anchor(
    candidate: NoteRecord,
    parent_sentence: str,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> str:
    """Return ``candidate``'s single existing ``<b>`` span when it validly
    matches the card's own word and occurs uniquely in ``parent_sentence``.

    Keeps already-bolded conjugations like ``<b>増えて</b>`` intact when
    porting formatting/speakers from a sibling, rather than truncating ``て``
    to ``<b>増え</b>て``. Foreign bold spans are rejected. Pure.
    """
    sentence = candidate.get("Sentence") or ""
    if _has_complex_bold_markup(sentence):
        return ""
    spans = _BOLD_RE.findall(sentence)
    if len(spans) != 1:
        return ""
    span = strip_renderable(spans[0]).strip()
    if not span or not _unique_anchor(parent_sentence, span):
        return ""
    known = {_fold(c) for c in _placeable_bold_candidates(candidate)}
    if _fold(span) in known:
        return span
    if morph_tokenizer is not None:
        expr = strip_renderable(candidate.get("Expression")).strip()
        reading = candidate.get("reading") or ""
        furigana = candidate.get("furigana") or ""
        if expr:
            try:
                tokens = morph_tokenizer(span)
            except Exception:
                tokens = ()
            if tokens and tokens[0].pos in ("動詞", "形容詞", "名詞", "副詞", "連体詞"):
                tok = tokens[0]
                rest_ok = all(_morph_tail_is_auxiliary(t) for t in tokens[1:])
                if rest_ok:
                    target_reading = kana_fold(norm_reading(reading))
                    if len(target_reading) < 2 and furigana:
                        target_reading = kana_fold(reading_from_furigana(furigana) or "")
                    tok_lemma_norm = kana_fold(norm_reading(tok.lemma))
                    expr_norm = kana_fold(norm_reading(expr))
                    if (
                        tok.lemma == expr
                        or tok_lemma_norm == expr_norm
                        or (len(target_reading) >= 2 and tok_lemma_norm == target_reading)
                        # Alternate-kanji/kana spellings (日差し → 日射し,
                        # 後程 → 後ほど): the token's lemma is its own surface,
                        # so only its reading can match the card's reading —
                        # guarded by a shared kanji, mirroring _is_morph_match.
                        or (
                            len(target_reading) >= 2
                            and kana_fold(norm_reading(tok.reading)) == target_reading
                            and _shares_kanji(tok.surface, expr)
                        )
                    ):
                        return span
    return ""


def _expansion_anchor(
    candidate: NoteRecord,
    parent_sentence: str,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> str:
    """The word whose unique occurrence in the parent proves the card's spot.

    The scene matcher already proved the card's whole sentence is contained in
    the parent's; the anchor exists so the completion can retarget the card's
    own word into the parent's bold and ship the row checked. Preference
    order: the card's trusted ``cloze-body``, a valid single bold span already in
    ``Sentence``, its ``Expression``, then any placeable bold candidate
    (:func:`_placeable_bold_candidates` — the deck's word-mined cards store
    no ``cloze-*`` and bold the word inside ``Sentence`` instead). A word
    occurring more than once in the parent sentence is not an anchor. Pure.

    When no exact surface occurs (an inflected or nominalized form — 愚かしい
    vs the parent's 愚かしさ), a morphological fallback reuses the bold tier's
    matching to find the single inflected surface in the parent and anchor on
    it (issue #17). The suffix consumption mirrors Tier 5 so the full
    nominalized span anchors, not its bare stem.
    """
    body = _trusted_cloze_body(candidate, morph_tokenizer)
    if body and _unique_anchor(parent_sentence, body):
        return body
    existing = _existing_bold_anchor(candidate, parent_sentence, morph_tokenizer)
    if existing:
        return existing
    for name in (
        candidate.get("Expression"),
        *_placeable_bold_candidates(candidate),
    ):
        if name and _unique_anchor(parent_sentence, name):
            return name
    # Morphological fallback (issues #15, #17): the word may occur in the
    # parent only as an inflected / nominalized form. Use the parent token's
    # lemma directly (re-tokenizing each surface can fail for multi-char
    # surfaces).
    if morph_tokenizer is None:
        return ""
    parent_plain = strip_renderable(parent_sentence)
    try:
        tokens = morph_tokenizer(parent_plain)
    except Exception:
        return ""
    expr_text = strip_renderable(candidate.get("Expression") or "").strip()
    for name in (
        body,
        candidate.get("Expression"),
        *_placeable_bold_candidates(candidate),
    ):
        name = strip_renderable(name or "").strip()
        if not name:
            continue
        name_norm = kana_fold(norm_reading(name))
        surfaces: list[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            tok_lemma_norm = kana_fold(norm_reading(tok.lemma))
            # Alternate spellings (日差し → 日射し, 後程 → 後ほど): the token's
            # lemma is its own surface, so match its reading against a
            # reading candidate instead — guarded by a kanji shared with the
            # Expression, mirroring _is_morph_match (never reading-only).
            matches = tok.pos in ("動詞", "形容詞", "名詞", "副詞", "連体詞") and (
                tok.lemma == name
                or tok_lemma_norm == name_norm
                or (
                    bool(tok.reading)
                    and kana_fold(norm_reading(tok.reading)) == name_norm
                    and _shares_kanji(tok.surface, expr_text)
                )
            )
            if matches:
                full = tok.surface
                j = i + 1
                while j < len(tokens):
                    ntok = tokens[j]
                    if _morph_tail_is_auxiliary(ntok):
                        full += ntok.surface
                        j += 1
                    else:
                        break
                surfaces.append(full)
                i = j
            else:
                i += 1
        if len(surfaces) == 1:
            return surfaces[0]
    return ""


def _single_bold(
    value: str,
    body: str,
    extras: tuple[str, ...] = (),
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> str:
    """Exactly one bold span — around the tested word — in ``value``.

    The deck convention is one bold term. An expanded block can carry the
    scene's own bold (ぜひ's ``<b>ぜひ</b>``) and the child's word on top of
    it (two bold items, author report on 校), or no bold at all — both are
    fixed here, markup only. The word is located under width folding
    (:func:`_word_span`); the bold wraps the sentence's own characters.
    """
    if _BOLD_TAG_RE.search(value) and _has_complex_bold_markup(value):
        return value
    names = [c for c in (strip_renderable(body).strip(), *extras) if c]
    # Backstop for callers passing a raw stored cloze-body: a body that
    # strictly contains (or is contained by) a tested spelling must never
    # win the length-descending choice below (しかと引 over しかと).
    clean_body = strip_renderable(body).strip()
    if clean_body and _cloze_body_overextends(
        clean_body, [c for c in extras if strip_renderable(c).strip() != clean_body]
    ):
        names = [n for n in names if n != clean_body]
    known = {_fold(c) for c in names}
    value, _ = _trim_bold_punctuation(value, known)
    if morph_tokenizer is not None:
        expr = extras[0] if extras else body
        for span in _BOLD_RE.findall(value):
            clean_span = strip_renderable(span).strip()
            if _is_morph_match(clean_span, expr, "", morph_tokenizer):
                known.add(_fold(clean_span))
    chosen_span: tuple[int, int] | None = None
    chosen = ""
    for candidate in sorted(dict.fromkeys(names), key=len, reverse=True):
        span = _word_span(value, candidate)
        if span is not None:
            chosen_span = span
            chosen = value[span[0] : span[1]]
            break
    if chosen_span is None:
        # The word repeats in the block (校 in 校 and 医学校): keep the one
        # existing bold that wraps it and drop the others (ぜひ).
        spans = _BOLD_RE.findall(value)
        wanted = [span for span in spans if _fold(strip_renderable(span).strip()) in known]
        if len(spans) <= 1 or len(wanted) != 1:
            return value
        keep = wanted[0]
        seen = False

        def only_kept(match: re.Match) -> str:
            nonlocal seen
            if not seen and match.group(1) == keep:
                seen = True
                return match.group(0)
            return match.group(1)

        return _BOLD_RE.sub(only_kept, value)
    if not _BOLD_RE.search(value):
        # No bold at all: place it where the word is unambiguous.
        start, end = chosen_span
        return value[:start] + f"<b>{value[start:end]}</b>" + value[end:]

    def keep_wanted(match: re.Match) -> str:
        inner = match.group(1)
        return match.group(0) if _fold(strip_renderable(inner).strip()) in known else inner

    kept = _BOLD_RE.sub(keep_wanted, value)
    if _BOLD_RE.search(kept):
        return kept
    # Every bold was foreign (ぜひ next to 校): bold the word instead.
    without = _BOLD_RE.sub(lambda match: match.group(1), value)
    span = _word_span(without, chosen)
    if span is None:
        return kept
    start, end = span
    return without[:start] + f"<b>{without[start:end]}</b>" + without[end:]


def _projected_slice_key(key: str) -> str:
    """A target/candidate key for scene-slice discovery: no markers or tail."""
    return strip_trailing_self_overlap(strip_slice_speaker_markers(key))


def _slice_formatting_improves(
    target: NoteRecord, donor: NoteRecord, repair_rules: tuple[str, ...]
) -> bool:
    """True when ``donor``'s matching slice is a strictly cleaner layout.

    Shared by scope expansion, detection and the planner so a selected cleaned
    card pulls in only neighbours whose overlapping words would actually
    receive a formatting port. Covers both full containment and mutual
    partial overlap. Pure.
    """
    target_sentence = target.get("Sentence") or ""
    donor_sentence = donor.get("Sentence") or ""
    if detect_inline_readings(target_sentence)[1] or detect_inline_readings(donor_sentence)[1]:
        return False
    donor_slice = extract_formatted_slice(donor_sentence, target_sentence, repair_rules)
    if donor_slice is not None:
        return layout_strictly_cleaner(donor_slice, target_sentence, repair_rules)
    overlap = port_overlapping_slice(donor_sentence, target_sentence, repair_rules)
    if overlap is None:
        return False
    _new_target, target_overlap, donor_slice = overlap
    return layout_strictly_cleaner(donor_slice, target_overlap, repair_rules)


def _overlap_probe_matches(
    target: NoteRecord,
    index: SceneParentIndex,
    *,
    window_ms: int,
    min_len: int,
    repair_rules: tuple[str, ...],
) -> list[SceneMatch]:
    """Parents sharing a boundary overlap with a mutually overlapping clip.

    The containment index only finds a parent whose key contains the whole
    target key. A partially overlapping clip shares only the target's prefix
    or suffix, so probe the index with both ends of the target's marker-free
    alignment key, then let ``port_overlapping_slice`` validate the pair.
    Pure.
    """
    sentence = target.get("Sentence") or ""
    if not sentence.strip():
        return []
    key = _projected_slice_key(slice_alignment_key(sentence, repair_rules))
    probe_len = max(MIN_FRAGMENT_CHARS, min_len)
    if len(key) < probe_len:
        return []
    probes = tuple(dict.fromkeys((key[:probe_len], key[-probe_len:])))
    matches: list[SceneMatch] = []
    seen: set[int] = set()
    for probe in probes:
        synthetic = replace(target, fields={**target.fields, "Sentence": probe})
        for match in index.find(
            synthetic,
            window_ms=window_ms,
            min_len=min_len,
            cache=None,
        ):
            if match.parent.note_id in seen:
                continue
            seen.add(match.parent.note_id)
            matches.append(match)
    return matches


def _ruby_user_context_present(ruby: str, sentence: str) -> bool:
    """True when a ruby carries user-authored context that must survive."""
    base = furigana_base(ruby)
    if not base.strip():
        return False
    ruby_speaker = contains_speaker_tag(base)
    sent_speaker = contains_speaker_tag(sentence)
    norm_sent = norm_sentence_match(sentence)
    norm_base = norm_sentence_match(base)
    if ruby_speaker and not sent_speaker:
        return True
    if len(norm_base) > len(norm_sent) and norm_sent in norm_base:
        return True
    return _has_inserted_user_context(norm_sent, norm_base)


def _slice_formatting_writes_for(
    target: NoteRecord,
    parents_by_id: dict[int, NoteRecord],
    cfg: dict,
    *,
    window_ms: int,
    min_len: int,
    repair_rules: tuple[str, ...],
    cache: dict[int, str] | None,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None,
    parent_index: SceneParentIndex | None,
    preferred_source_ids: AbstractSet[int],
    ruby_regeneration_available: bool,
    slice_parent_index: SceneParentIndex | None = None,
    include_ids: AbstractSet[int] = frozenset(),
) -> tuple[list[PlannedWrite], str | None]:
    """Port the overlapping words' clean layout from a scene neighbour.

    A card that owns its own scene audio is never expanded onto a longer
    block (QUALITY Q-D16), but when a neighbour holds the card's words (after
    repair rules, once each, at a boundary) — or two clips partially overlap
    with different extra context on each side — in a strictly cleaner layout
    (fewer mid-clause breaks, fewer breaks, fewer padding spaces;
    :func:`normalize.layout_cleanliness`) the overlap inherits that layout,
    with this card's own bold placed on its tested word. The card's own
    audio, extra lines and other fields stay untouched. Ruby context authored
    by the user blocks the port; a valid ruby slice ships with the sentence,
    otherwise a stale-ruby guard applies. Ambiguous disagreeing donors are
    reported, never guessed. Pure.
    """
    sentence = target.get("Sentence") or ""
    if is_empty(sentence):
        return [], None
    own_audio = sound_files(target.get("Sentence Audio"))
    if not own_audio or is_word_media(target.get("Sentence Audio")):
        return [], None
    if detect_inline_readings(sentence)[1]:
        return [], None
    current_ruby = target.get(FURIGANA_FIELD) or ""
    if current_ruby.strip() and _ruby_user_context_present(current_ruby, sentence):
        return [], None
    if layout_cleanliness(sentence, repair_rules) == (0, 0, 0):
        return [], None
    matches = find_scene_parents(
        target,
        parents_by_id,
        window_ms,
        min_len,
        cache,
        index=parent_index,
        include_ids=include_ids,
    )
    donors_by_id: dict[int, NoteRecord] = {match.parent.note_id: match.parent for match in matches}
    if slice_parent_index is not None:
        projected_target = replace(
            target,
            fields={
                **target.fields,
                "Sentence": _projected_slice_key(norm_sentence_match(sentence)),
            },
        )
        for match in slice_parent_index.find(
            projected_target,
            window_ms=window_ms,
            min_len=min_len,
            cache=None,
            include_ids=include_ids,
        ):
            donor = parents_by_id.get(match.parent.note_id)
            if donor is not None:
                donors_by_id.setdefault(donor.note_id, donor)
        for match in _overlap_probe_matches(
            target,
            slice_parent_index,
            window_ms=window_ms,
            min_len=min_len,
            repair_rules=repair_rules,
        ):
            donor = parents_by_id.get(match.parent.note_id)
            if donor is not None:
                donors_by_id.setdefault(donor.note_id, donor)
    if not donors_by_id:
        return [], None
    ruby_rules = _ruby_repair_rules(repair_rules)
    placeable = tuple(_placeable_bold_candidates(target))
    groups: dict[tuple[str, str], list[tuple[NoteRecord, str]]] = {}
    for donor in (donors_by_id[nid] for nid in sorted(donors_by_id)):
        if donor.note_id == target.note_id or donor.notetype_id != target.notetype_id:
            continue
        donor_sentence = donor.get("Sentence") or ""
        if not donor_sentence.strip():
            continue
        if detect_inline_readings(donor_sentence)[1]:
            continue
        donor_slice = extract_formatted_slice(donor_sentence, sentence, repair_rules)
        overlap_port = None
        if donor_slice is not None:
            if not layout_strictly_cleaner(donor_slice, sentence, repair_rules):
                continue
            base_sentence = donor_slice
        else:
            overlap_port = port_overlapping_slice(donor_sentence, sentence, repair_rules)
            if overlap_port is None:
                continue
            base_sentence, target_overlap, donor_slice = overlap_port
            if not layout_strictly_cleaner(donor_slice, target_overlap, repair_rules):
                continue
        anchor = _existing_bold_anchor(target, base_sentence, morph_tokenizer)
        if anchor:
            new_sentence = _single_bold(base_sentence, anchor, (), morph_tokenizer)
        else:
            anchored_slice = _fragment_anchored_sentence(
                base_sentence, target, repair_rules
            ) or _bold_context_anchored_sentence(base_sentence, target, morph_tokenizer)
            if anchored_slice is not None:
                new_sentence = anchored_slice
            else:
                new_sentence = _single_bold(base_sentence, "", placeable, morph_tokenizer)
        if strip_renderable(new_sentence) != strip_renderable(base_sentence):
            continue
        if not _sentence_has_tested_bold(new_sentence, placeable, target, morph_tokenizer):
            continue
        new_ruby = ""
        if overlap_port is None:
            donor_ruby = donor.get(FURIGANA_FIELD) or ""
            if donor_ruby.strip():
                target_key = norm_sentence_match(donor_slice)
                ruby_slice = extract_formatted_ruby_slice(donor_ruby, target_key, ruby_rules)
                if (
                    ruby_slice is not None
                    and furigana_base_matches(ruby_slice, new_sentence)
                    and furigana_format_matches(ruby_slice, new_sentence)
                ):
                    new_ruby = ruby_slice
        groups.setdefault((new_sentence, new_ruby), []).append((donor, donor_slice))
    if not groups:
        return [], None
    preferred_groups = [
        key
        for key, members in groups.items()
        if any(donor.note_id in preferred_source_ids for donor, _ in members)
    ]
    if len(preferred_groups) == 1:
        chosen = preferred_groups[0]
    elif preferred_groups:
        return [], "scene slice layouts disagree — left alone"
    elif len(groups) == 1:
        chosen = next(iter(groups))
    else:
        corroborated = [key for key, members in groups.items() if len(members) >= 2]
        if len(corroborated) != 1:
            return [], "scene slice layouts disagree — left alone"
        chosen = corroborated[0]
    new_sentence, new_ruby = chosen
    members = groups[chosen]
    preferred_members = [item for item in members if item[0].note_id in preferred_source_ids]
    candidate_members = preferred_members or members
    donor, _donor_slice = min(
        candidate_members,
        key=lambda item: (abs(item[0].note_id - target.note_id), item[0].note_id),
    )
    gap_ms = abs(donor.note_id - target.note_id)
    context_badges = [
        f"source-note:{donor.note_id}",
        f"added-gap:{gap_ms / 3_600_000:.1f}h",
    ]
    badges = [
        "ports-scene-formatting",
        "slice-formatting-ported",
        "fragment-kept-in-scene",
        *context_badges,
    ]
    checked = True
    if not new_ruby and current_ruby.strip():
        if ruby_regeneration_available:
            badges.append("ruby-will-be-regenerated")
        else:
            checked = False
            badges.append("stale-fragment-furigana-risk")
    group_id = f"scene-{target.note_id}-{donor.note_id}"
    writes: list[PlannedWrite] = []
    if new_sentence != sentence:
        writes.append(
            PlannedWrite(
                note_id=target.note_id,
                field="Sentence",
                op=OP_EXPAND_SENTENCE,
                old_value=sentence,
                new_value=new_sentence,
                source_note_id=donor.note_id,
                default_checked=checked,
                badges=tuple(badges),
                window_ms=gap_ms,
                group_id=group_id,
            )
        )
    if new_ruby and new_ruby != current_ruby:
        ruby_op = OP_FILL if is_empty(current_ruby) else OP_EXPAND_SENTENCE
        ruby_badges = [
            "ports-scene-formatting",
            "slice-formatting-ported",
            *(["scene-furigana"] if ruby_op == OP_FILL else []),
            *context_badges,
        ]
        writes.append(
            PlannedWrite(
                note_id=target.note_id,
                field=FURIGANA_FIELD,
                op=ruby_op,
                old_value=current_ruby,
                new_value=new_ruby,
                source_note_id=donor.note_id,
                default_checked=checked,
                badges=tuple(ruby_badges),
                window_ms=gap_ms,
                group_id=group_id,
            )
        )
    return writes, None


def _all_word_spans(sentence: str, word: str) -> list[tuple[int, int]]:
    """Every safe ``[start, end)`` occurrence of ``word`` under width folding.

    Skips hits inside HTML tags (``<...>``). Pure.
    """
    target = _fold(word)
    if not target:
        return []
    folded, spans = _width_span_map(sentence)
    out: list[tuple[int, int]] = []
    for m in re.finditer(re.escape(target), folded):
        raw_start, raw_end = spans[m.start()][0], spans[m.end() - 1][1]
        if sentence.rfind("<", 0, raw_start) <= sentence.rfind(">", 0, raw_start):
            out.append((raw_start, raw_end))
    return out


def _bold_context_anchored_sentence(
    parent_sentence: str,
    candidate: NoteRecord,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> str | None:
    """Locate ``candidate``'s single valid ``<b>`` span inside ``parent_sentence``.

    Used when a word-mined card (empty ``cloze-*``) already bolds its tested
    word in ``Sentence`` and that word appears multiple times in the parent
    (e.g. ``前の<b>オーナー</b>の会社が…あの真中オーナーに``). Matches the
    speaker-marker-free text before and after ``<b>word</b>`` so only an
    unambiguous occurrence is bolded — never guessed. Pure.
    """
    cand_sentence = candidate.get("Sentence") or ""
    if _has_complex_bold_markup(cand_sentence):
        return None
    if _has_complex_bold_markup(parent_sentence):
        return None
    bold_matches = list(_BOLD_RE.finditer(cand_sentence))
    if len(bold_matches) != 1:
        return None
    match = bold_matches[0]
    bold_clean = strip_renderable(match.group(1)).strip()
    known = {_fold(c) for c in _placeable_bold_candidates(candidate)}
    expr = strip_renderable(candidate.get("Expression")).strip()
    is_tested = _fold(bold_clean) in known or (
        morph_tokenizer is not None
        and _is_morph_match(
            bold_clean,
            expr,
            candidate.get("reading"),
            morph_tokenizer,
            candidate.get("furigana"),
        )
    )
    if not is_tested:
        return None
    cb = strip_slice_speaker_markers(norm_sentence_match(cand_sentence[: match.start()]))
    ca = strip_slice_speaker_markers(norm_sentence_match(cand_sentence[match.end() :]))
    if not cb and not ca:
        return None
    parent_unbolded = _BOLD_RE.sub(lambda m: m.group(1), parent_sentence)
    spans = _all_word_spans(parent_unbolded, bold_clean)
    entries = [
        (
            start,
            end,
            strip_slice_speaker_markers(norm_sentence_match(parent_unbolded[:start])),
            strip_slice_speaker_markers(norm_sentence_match(parent_unbolded[end:])),
        )
        for start, end in spans
    ]
    contiguous = [
        (start, end) for start, end, pb, pa in entries if pb.endswith(cb) and pa.startswith(ca)
    ]
    if len(contiguous) == 1:
        start, end = contiguous[0]
        return (
            parent_unbolded[:start] + f"<b>{parent_unbolded[start:end]}</b>" + parent_unbolded[end:]
        )
    if len(cb) + len(ca) >= MIN_FRAGMENT_CHARS:
        subseq = [
            (start, end)
            for start, end, pb, pa in entries
            if (not cb or pb == cb or is_ordered_subsequence(cb, pb))
            and (not ca or pa == ca or is_ordered_subsequence(ca, pa))
        ]
        if len(subseq) == 1:
            start, end = subseq[0]
            return (
                parent_unbolded[:start]
                + f"<b>{parent_unbolded[start:end]}</b>"
                + parent_unbolded[end:]
            )
    return None


def _fragment_anchored_sentence(
    parent_sentence: str, candidate: NoteRecord, rules: tuple[str, ...] = ()
) -> str | None:
    """The parent's sentence with the word bolded inside the child's fragment.

    Used when the word itself occurs several times in the block (校 appears in
    校, 医学校, 精神医学校…): the child's own fragment — ``cloze-prefix + body
    + cloze-suffix`` — is unique by construction, so bolding the body inside
    that occurrence is unambiguous. Both sides get the configured repair
    rules first (the child's fragment carries the subtitle's tail arrow, the
    parent's may not), so one write fixes the sentence and the bold together.
    Returns ``None`` when the fragment is not found exactly once.

    A sibling may bold its *own* word inside this fragment (the 飲食 card's
    parent reads ``…<b>無銭</b>飲食で逮捕されました｡…``). Bold is markup, not
    text: strip it from the parent before matching so the cloze fragment is
    contiguous again. The caller's ``_single_bold`` then retargets the one
    highlight to this card's word.
    """
    prefix = candidate.get("cloze-prefix") or ""
    body = candidate.get("cloze-body") or ""
    suffix = candidate.get("cloze-suffix") or ""
    if not strip_renderable(body):
        return None
    parent = re.sub(r"</?b>", "", parent_sentence)
    if rules:
        parent, _applied = repair_sentence(parent, rules)
    fragment = prefix + body + suffix
    if rules:
        fragment, _applied = repair_sentence(fragment, rules)
    if not fragment or parent.count(fragment) != 1:
        return None
    bolded = prefix + f"<b>{body}</b>" + suffix
    if rules:
        bolded, _applied = repair_sentence(bolded, rules)
    return parent.replace(fragment, bolded, 1)


def _best_agreement_group(
    ranked: list[SceneMatch],
    groups: dict[tuple, list[SceneMatch]],
    preferred_source_ids: AbstractSet[int] = frozenset(),
) -> tuple[tuple, list[SceneMatch]]:
    """The best agreement group; preferred sources win, then size, then rank.

    ``list.index`` inside the comparison key made this O(groups x ranked):
    every group rescanned the whole ranking. ``ranked`` is a plain list of
    unique objects, so one identity map gives the same ordering in O(ranked).
    """
    position = {id(match): index for index, match in enumerate(ranked)}
    return max(
        groups.items(),
        key=lambda kv: (
            1 if any(m.parent.note_id in preferred_source_ids for m in kv[1]) else 0,
            len(kv[1]),
            -position[id(kv[1][0])],
        ),
    )


def _scene_writes_for(
    candidate: NoteRecord,
    matches: list[SceneMatch],
    cfg: dict,
    ruby_regeneration_available: bool = False,
    cache: dict[int, str] | None = None,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
    preferred_source_ids: AbstractSet[int] = frozenset(),
    neighbour_set: AbstractSet[int] = frozenset(),
    layout_cache: dict[int, str] | None = None,
    reference_source_ids: AbstractSet[int] = frozenset(),
) -> tuple[list[PlannedWrite], str | None]:
    """Emit scene-op writes for one candidate, or a reason string.

    ``ruby_regeneration_available`` is true when the furigana tier will run
    with a working reading engine this plan: a completion that would leave a
    stale fragment ruby may then ship checked, because that tier rebuilds the
    ruby from the completed sentence in the same plan.
    """
    # The repair rules apply to the text this function *copies* (the parent's
    # sentence and ruby carry the subtitle's tail arrows), so the fill loop
    # and the sentence block share one definition.
    repair_rules = tuple(
        rule for rule in cfg.get("sentence_repair_rules", ()) if rule in REPAIR_RULES
    )
    optin_fields = tuple(cfg.get("scene_optin_fields", DEFAULT_SCENE_OPTIN_FIELDS))
    fill_fields = tuple(cfg.get("scene_fill_fields", DEFAULT_SCENE_FILL_FIELDS))
    replace_fields = tuple(cfg.get("scene_replace_fields", DEFAULT_SCENE_REPLACE_FIELDS))
    never_copy = FIELD_NEVER_COPY | frozenset(cfg.get("never_copy_fields", ()))
    ranked = rank_scene_parents(
        matches,
        candidate,
        optin_fields=optin_fields,
        fill_fields=fill_fields,
        replace_fields=replace_fields,
        never_copy=never_copy,
        cache=cache,
        preferred_source_ids=preferred_source_ids,
    )
    if not ranked:
        return [], "no-parent-that-fills"
    lcache = layout_cache if layout_cache is not None else {}
    sentence_will_change = "Sentence" in replace_fields and "Sentence" not in never_copy
    groups: dict[tuple, list[SceneMatch]] = {}
    for m in ranked:
        layout_sig = (
            _effective_layout_key(m.parent, repair_rules, lcache) if sentence_will_change else ""
        )
        groups.setdefault((m.fill_payload, layout_sig), []).append(m)
    # Shape 4 (receiving): a selected candidate inheriting layout from a
    # same-audio sibling (owner report 2026-12-23). That sibling's group wins
    # over an older layout majority, exactly as an explicitly selected source
    # does for its neighbours. The demoted tier (parent edited before the
    # candidate) boosts the group choice the same way; only the checked tier
    # corroborates below.
    layout_receiving_sources = frozenset(
        m.parent.note_id
        for m in ranked
        if m.layout_differs
        and candidate.note_id in preferred_source_ids
        and candidate.note_id not in neighbour_set
        and candidate.mod > 0
    )
    boost_source_ids = preferred_source_ids | layout_receiving_sources
    # Preferred selected source wins; otherwise largest agreement group, then rank.
    best_payload, best_members = _best_agreement_group(ranked, groups, boost_source_ids)
    # Keep fill_payload as the pure tuple of fillable fields (strip layout_sig).
    fill_payload = best_payload[0]
    if boost_source_ids:
        preferred = [m for m in best_members if m.parent.note_id in boost_source_ids]
        if preferred:
            best_members = preferred + [
                m for m in best_members if m.parent.note_id not in boost_source_ids
            ]
    parent = best_members[0].parent
    agree = len(best_members)
    gap_ms = best_members[0].tier_gap_ms
    writes: list[PlannedWrite] = []
    group_id = f"scene-{candidate.note_id}-{parent.note_id}"
    gap_hours = gap_ms / 3_600_000
    # Confidence of the chosen source. A source that other parents disagree
    # with, or one far outside the mining session, stays visible but ships
    # unchecked — the child's fields would be wrong in a way no later check
    # could notice. Two exceptions, both from the author's own cards:
    # sentence-identical parents are self-verifying (distance does not
    # matter), and a group of **two or more parents writing byte-identical
    # payloads** is corroborated — refusing it left 自閉症-shaped cards
    # unfinished while the parent (自負) was plain to see. A divergent parent
    # therefore only demotes a *unique* source.
    corroborated = agree >= 2
    if (
        not corroborated
        and len(groups) > 1
        and parent.note_id in preferred_source_ids
        and candidate.note_id in neighbour_set
        and not any(
            m.parent.note_id in preferred_source_ids
            for payload_key, members in groups.items()
            if payload_key != best_payload
            for m in members
        )
    ):
        corroborated = True
    if (
        not corroborated
        and len(groups) > 1
        and parent.note_id in layout_receiving_sources
        and parent.mod > candidate.mod
        and not any(
            m.parent.note_id in layout_receiving_sources
            for payload_key, members in groups.items()
            if payload_key != best_payload
            for m in members
        )
    ):
        # The receiving source's layout is the unique layout among siblings
        # edited after this card (enforced in _shared_audio_matches); older
        # siblings disagreeing with it are the stale layouts being replaced,
        # not a divergent scene.
        corroborated = True
    if not corroborated and len(groups) > 1:
        # Same scene, different clip: the author's 自閉症 card has parents
        # 自負 and 類い希 whose sentences are the *same subtitle block*, one a
        # prefix of the other — a divergence of clipping, not of source. When
        # every competing group is nested with the chosen one, the tighter
        # (highest-ranked) pick is trusted; genuinely different scenes still
        # demote to unchecked. Two siblings with identical text but differing
        # line breaks are a layout disagreement, not nested clips.
        best_text = _cached_norm_sentence_match(parent, cache)
        best_layout = _effective_layout_key(parent, repair_rules, lcache)
        nested = True
        for payload_key, members in groups.items():
            if payload_key == best_payload:
                continue
            other_text = _cached_norm_sentence_match(members[0].parent, cache)
            other_layout = _effective_layout_key(members[0].parent, repair_rules, lcache)
            if best_text == other_text:
                if best_layout != other_layout:
                    nested = False
                    break
            elif not (best_text in other_text or other_text in best_text):
                nested = False
                break
        if nested:
            corroborated = True
    # An explicitly named reference resolves the choice the guards above
    # would otherwise refuse to guess: the user pointed at this exact card,
    # so distance and disagreement with unnamed parents no longer demote it.
    # Containment, fill-only and eligibility were already enforced to get
    # here; this only waives the distance/divergence trust checks.
    explicit_reference = parent.note_id in reference_source_ids
    if explicit_reference:
        corroborated = True
    divergent = len(groups) > 1 and not corroborated
    exact = best_members[0].exact_equal
    auto_gap_hours = float(cfg.get("scene_auto_gap_hours") or 6)
    far = gap_ms > auto_gap_hours * 3_600_000
    trusted = explicit_reference or (not divergent and (exact or not far))
    context_badges = [f"source-note:{parent.note_id}", f"added-gap:{gap_hours:.1f}h"]
    if explicit_reference:
        context_badges.append("explicit-reference")
    if agree > 1:
        context_badges.append(f"{agree}-siblings-agree")
        if len(groups) > 1:
            context_badges.append("corroborated-against-divergence")
    elif corroborated and len(groups) > 1:
        context_badges.append("same-scene-tighter-clip")
    if divergent:
        context_badges.append("divergent-parents")
    elif far and not exact and not explicit_reference:
        context_badges.append("far-from-source")
    if not best_members[0].boundary_ok:
        context_badges.append("interior-span")
    parent_len = len(_cached_norm_sentence_match(parent, cache))
    cand_len = len(_cached_norm_sentence_match(candidate, cache))
    if parent_len > 2 * cand_len:
        context_badges.append("scene-block-parent")

    # Translation correspondence (QUALITY Q-D19): a translation is text *of*
    # a sentence, so it may fill only when the parent's sentence is the
    # sentence the card ends up with. The comparison key is the effective
    # scene key — configured subtitle-noise repairs and inline readings
    # removed, then the matching normalization (width/paren style,
    # punctuation, bold markup and line breaks folded) — so a true neighbour
    # whose presentation is merely perturbed still matches, while any
    # difference in spoken words does not. The other way to correspond is a
    # checked expansion to this parent in the same plan (handled below);
    # otherwise the Translation row is dropped, never written, never
    # demoted: the fixpoint's next pass fills it once the sentences match.
    _scene_keys: dict[int, str] = {}
    _strip_inline = bool(cfg.get("batch_strip_inline_readings", True))
    translation_matches = _effective_scene_key(
        candidate, repair_rules, _strip_inline, _scene_keys
    ) == _effective_scene_key(parent, repair_rules, _strip_inline, _scene_keys)

    # Fill ops: only truly empty fields, only values the parent actually has.
    for fname, value in fill_payload:
        if fname == "Source":
            is_empty_src = is_empty(candidate.get("Source"))
            op = OP_FILL if is_empty_src else OP_REPLACE_SOURCE
            src_badge = "fills-empty-source" if is_empty_src else "replaces-blob-url"
            writes.append(
                PlannedWrite(
                    note_id=candidate.note_id,
                    field="Source",
                    op=op,
                    old_value=candidate.get("Source") or "",
                    new_value=value,
                    source_note_id=parent.note_id,
                    default_checked=bool(cfg.get("replaces_autocheck", True)) and trusted,
                    badges=tuple([src_badge, *context_badges]),
                    window_ms=gap_ms,
                    group_id=group_id,
                )
            )
            continue
        default_checked = trusted
        if fname in optin_fields:
            default_checked = trusted and bool(cfg.get("notes_autocheck", True))
        elif fname == "Translation":
            default_checked = trusted and bool(cfg.get("translation_autocheck", True))
        # Sentence fields get the same cleanup as the expansion's copy: the
        # parent's subtitle dump carries line-tail arrows, and writing them
        # means the next run has work (one run fixes a card). The sentence
        # block below owns the paired ruby; a plain fill here would be a
        # second row for one field.
        fill_value = value
        if fname in ("Sentence", "Sentence (furigana)"):
            if any(w.field == fname for w in writes):
                continue
            if repair_rules:
                field_rules = (
                    _ruby_repair_rules(repair_rules) if fname == FURIGANA_FIELD else repair_rules
                )
                if fname == FURIGANA_FIELD:
                    fill_value, _applied = repair_sentence(value, field_rules, for_ruby=True)
                else:
                    fill_value, _applied = _guarded_sentence_repair(
                        value, field_rules, _placeable_bold_candidates(candidate)
                    )
        writes.append(
            PlannedWrite(
                note_id=candidate.note_id,
                field=fname,
                op=OP_FILL,
                old_value="",
                new_value=fill_value,
                source_note_id=parent.note_id,
                default_checked=default_checked,
                badges=tuple(context_badges),
                window_ms=gap_ms,
                group_id=group_id,
            )
        )

    # Sentence completion: the card's mined fragment is a clip of the same
    # scene the parent holds, and the parent's `Sentence Audio` *is* that
    # scene's block — so a card about to receive the parent's audio must also
    # receive the parent's text, or it would play a nine-line clip under a
    # two-line sentence (author's 正道: 出来's 14.8 s scene clip under the
    # card's own two-line fragment). The scene matcher already proved the
    # fragment is contained in the parent's `Sentence`, so completing the text
    # never loses it: the "fragment survives" guard is satisfied by that
    # containment, not only by `cloze-*` (which holds just the tested word on
    # a word-mined card).
    #
    # Convergence (one run fixes a card, a second is a no-op): the completion
    # runs while the card is missing its scene audio, or while its audio is
    # byte-identical to this parent's but its sentence is still a fragment of
    # the parent's block (the "audio filled, sentence skipped" shape — Q-A2).
    # A card whose audio matches its *own* sentence is a scene unit in its own
    # right: no neighbour's block is forced onto it.
    cand_norm = norm_sentence_match(candidate.get("Sentence"))
    parent_sentence = parent.get("Sentence")
    parent_furigana = parent.get("Sentence (furigana)")
    shared_audio = bool(
        set(sound_files(candidate.get("Sentence Audio")))
        & set(sound_files(parent.get("Sentence Audio")))
    )
    if (
        (not is_empty(candidate.get("Sentence Audio")) and not shared_audio)
        or "Sentence" not in replace_fields
        or "Sentence" in never_copy
    ):
        # No expansion will ship, so a non-matching parent's translation
        # would describe a sentence (and clip) this card does not have.
        if not translation_matches:
            writes = [w for w in writes if w.field != "Translation"]
        return writes, None
    # Remaining guards: the expansion anchor must be placeable (once, or
    # inside the card's own fragment), and a stale fragment ruby must not be
    # left behind (atomic replacement, or regeneration when the engine is
    # here). Cards that store no ``cloze-*`` (word-mined style: the tested
    # word is bolded inside ``Sentence``) anchor on their own ``Expression``
    # when that word is unique in the parent.
    layout_differs = best_members[0].layout_differs
    if (cand_norm and cand_norm != norm_sentence_match(parent_sentence)) or layout_differs:
        anchor = _expansion_anchor(candidate, parent_sentence, morph_tokenizer)
        unique_anchor = bool(anchor)
        fragment_bold = (
            None
            if unique_anchor
            else _fragment_anchored_sentence(parent_sentence, candidate, repair_rules)
            or _bold_context_anchored_sentence(parent_sentence, candidate, morph_tokenizer)
        )
        if unique_anchor or fragment_bold is not None:
            checked = bool(cfg.get("replaces_autocheck", True)) and trusted
            kept_badge = (
                "fragment-kept-in-cloze"
                if _fragment_recoverable(candidate, cand_norm)
                else "fragment-kept-in-scene"
            )
            badges = ["expands-sentence", kept_badge, *context_badges]
            if layout_differs:
                badges.append("ports-scene-formatting")
                if parent.mod > 0 and candidate.mod > 0 and parent.mod < candidate.mod:
                    badges.append("neighbour-modified-more-recently")
                    # A receiving (shape 4) port ships checked despite the
                    # older source when its group is trusted: the candidate
                    # is the card the user pointed at, and every surface
                    # previews the exact write before applying (owner report
                    # 2026-12-23, third act — unchecked rows are invisible to
                    # the reviewer/batch paths and read as "nothing to fix").
                    # Neighbour ports (shape 3) keep the demotion.
                    if parent.note_id not in layout_receiving_sources:
                        checked = False
            if unique_anchor:
                child_body = anchor
                new_sentence, bold_badge = _retarget_bold(
                    parent_sentence,
                    parent.get("cloze-body"),
                    child_body,
                )
                new_sentence = _single_bold(
                    new_sentence,
                    child_body,
                    tuple(_placeable_bold_candidates(candidate)),
                )
                if not candidate.get("cloze-body") and anchor:
                    bold_badge = "bold-retargeted-to-expression"
            else:
                # The word occurs more than once in the block (校 in 精神医学
                # 校, 医学校, …): bold the occurrence inside the child's own
                # fragment, which is unique by definition.
                assert fragment_bold is not None
                new_sentence = _single_bold(
                    fragment_bold,
                    _trusted_cloze_body(candidate, morph_tokenizer),
                    tuple(_placeable_bold_candidates(candidate)),
                    morph_tokenizer,
                )
                bold_badge = (
                    "bold-added-to-cloze-word"
                    if candidate.get("cloze-body")
                    else "bold-retargeted-to-expression"
                )
            if bold_badge:
                badges.append(bold_badge)
            # Repair the text the expansion writes: the parent's subtitle dump
            # may carry line-tail arrows, and leaving them in means the very
            # next run has work to do — a card must be fixed in one run
            # (owner critique 2026-11-16). Same rules, same guard as the
            # in-place repair.
            if repair_rules:
                repaired, applied_rules = _guarded_sentence_repair(
                    new_sentence, repair_rules, _placeable_bold_candidates(candidate)
                )
                if applied_rules:
                    new_sentence = repaired
                    badges += tuple(f"expanded-{rule}" for rule in applied_rules)
            child_furigana = candidate.get("Sentence (furigana)")
            if not is_empty(child_furigana):
                if not is_empty(parent_furigana) and furigana_format_matches(
                    parent_furigana, new_sentence
                ):
                    badges += ("replaces-fragment-furigana",)
                elif ruby_regeneration_available:
                    # The parent carries no matching ruby, but the furigana tier
                    # will rebuild one from the completed sentence in this plan:
                    # the fragment ruby is replaced, so the completion is safe.
                    badges += ("ruby-will-be-regenerated",)
                else:
                    # Would leave fragment ruby under the full scene text and
                    # nothing in this plan can rebuild it.
                    checked = False
                    badges += ("stale-fragment-furigana-risk",)
            if new_sentence != (candidate.get("Sentence") or ""):
                writes.append(
                    PlannedWrite(
                        note_id=candidate.note_id,
                        field="Sentence",
                        op=OP_EXPAND_SENTENCE,
                        old_value=candidate.get("Sentence"),
                        new_value=new_sentence,
                        source_note_id=parent.note_id,
                        default_checked=checked,
                        badges=tuple(badges),
                        window_ms=gap_ms,
                        group_id=group_id,
                    )
                )
            # The copied ruby gets the same cleanup as the copied sentence: a
            # parent's dump carries arrows in both fields, and leaving them
            # means the next run has work to do (owner rule: one run fixes a
            # card). The arrow rule is deterministic and annotation-safe.
            parent_ruby = parent_furigana
            if repair_rules:
                parent_ruby, _applied_ruby = repair_sentence(
                    parent_furigana, _ruby_repair_rules(repair_rules), for_ruby=True
                )
            # The ruby must describe the sentence this card ends up with — the
            # parent's ruby belongs to the parent's line and is only usable
            # when its base text AND line-break layout match (author's どなた:
            # a parent's ruby was copied under a different sentence).
            effective_sentence = next(
                (w.new_value for w in writes if w.field == "Sentence"),
                candidate.get("Sentence") or "",
            )
            if parent_ruby.strip() and (
                not furigana_base_matches(parent_ruby, effective_sentence)
                or not furigana_format_matches(parent_ruby, effective_sentence)
            ):
                parent_ruby = ""
            already_queued = any(w.field == "Sentence (furigana)" for w in writes)
            if not already_queued and not is_empty(parent_ruby) and child_furigana != parent_ruby:
                if is_empty(child_furigana):
                    writes.append(
                        PlannedWrite(
                            note_id=candidate.note_id,
                            field="Sentence (furigana)",
                            op=OP_FILL,
                            old_value="",
                            new_value=parent_ruby,
                            source_note_id=parent.note_id,
                            default_checked=checked,
                            badges=tuple(["scene-furigana", *context_badges]),
                            window_ms=gap_ms,
                            group_id=group_id,
                        )
                    )
                else:
                    writes.append(
                        PlannedWrite(
                            note_id=candidate.note_id,
                            field="Sentence (furigana)",
                            op=OP_EXPAND_SENTENCE,
                            old_value=child_furigana,
                            new_value=parent_ruby,
                            source_note_id=parent.note_id,
                            default_checked=checked,
                            badges=tuple(["replaces-fragment-furigana", *context_badges]),
                            window_ms=gap_ms,
                            group_id=group_id,
                        )
                    )
        else:
            writes.append(
                PlannedWrite(
                    note_id=candidate.note_id,
                    field="Sentence",
                    op=OP_EXPAND_SENTENCE,
                    old_value=candidate.get("Sentence"),
                    new_value=parent_sentence,
                    source_note_id=parent.note_id,
                    default_checked=False,
                    badges=(
                        "expansion-guard",
                        "fragment-not-recoverable"
                        if not _fragment_recoverable(candidate, cand_norm)
                        else "cloze-anchor-not-unique",
                        *context_badges,
                    ),
                    window_ms=gap_ms,
                    group_id=group_id,
                )
            )

    # Invariant: the scene's text and its audio ship together. When the paired
    # Sentence expansion is guarded, neither the parent's whole-block clip nor
    # its full-scene ruby may land under the untouched fragment sentence —
    # playing a four-block clip under one block is exactly the mismatch Q-D16
    # forbids (issues #15, #17). Picture and Source stay independent (Q-C9).
    # Translation is not independent: it is text *of* the sentence, so when
    # the sentences do not already correspond it ships only together with a
    # checked expansion to this parent, and is dropped otherwise (Q-D19) —
    # a guarded expansion left unchecked leaves the fragment sentence in
    # place, and the parent's translation would describe lines the card
    # does not show. The fills may originate from the generic fill loop,
    # so pair them here.
    expansion = next(
        (w for w in writes if w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE), None
    )
    if not translation_matches and (expansion is None or not expansion.default_checked):
        writes = [w for w in writes if w.field != "Translation"]
    if expansion is not None and not expansion.default_checked:
        paired_fields = {FURIGANA_FIELD, "Sentence Audio"}
        writes = [
            w
            if not (
                w.field in paired_fields
                and w.op == OP_FILL
                and w.default_checked
                and w.source_note_id == expansion.source_note_id
            )
            else replace(w, default_checked=False, badges=(*w.badges, "paired-with-expansion"))
            for w in writes
        ]
    return writes, None


def _word_writes_for(
    candidate: NoteRecord,
    group: list[NoteRecord],
    cfg: dict,
    winners: dict[str, WordSource | None] | None = None,
) -> list[PlannedWrite]:
    """Fill empty word-level fields from best siblings.

    Definitions (``Definition``, ``Extended definition``) belong to
    :data:`FIELD_NEVER_COPY` and are never copied by this generic fill:
    ``Extended definition`` has no copy path at all, and the plain
    ``Definition`` is filled only by
    :func:`_duplicate_definition_write`, which has its own newest-duplicate
    rule. ``winners`` is the group-wide per-field result computed once by
    :func:`matching.word_source_winners`; without it the group is rescanned
    for every target and field.
    """
    writes: list[PlannedWrite] = []
    never_copy = FIELD_NEVER_COPY | frozenset(cfg.get("never_copy_fields", ()))
    for fname in cfg.get("word_fill_fields", ()):
        if fname in never_copy:
            continue
        current = candidate.get(fname)
        if not is_empty(current):
            continue
        if winners is not None:
            src = winners.get(fname)
        else:
            src = best_word_source(fname, candidate, group)
        if src is None:
            continue
        badges: list[str] = [f"source-note:{src.record.note_id}"]
        if fname in ("Pitch Accent", "Frequency"):
            badges.append("dictionary-version-may-differ")
        if src.provenance:
            badges.append("yomitan-gloss")
        elif src.consensus >= 2:
            badges.append(f"{src.consensus}-siblings-agree")
        else:
            badges.append("single-source-user-authored")
        default_checked = bool(cfg.get("replaces_autocheck", True))
        writes.append(
            PlannedWrite(
                note_id=candidate.note_id,
                field=fname,
                op=OP_FILL,
                old_value="",
                new_value=src.value,
                source_note_id=src.record.note_id,
                default_checked=default_checked,
                badges=tuple(badges),
            )
        )
    return writes


def _duplicate_definition_write(
    target: NoteRecord,
    group: list[NoteRecord],
    cfg: dict,
) -> PlannedWrite | None:
    """Fill an empty plain ``Definition`` from the newest same-word duplicate.

    Duplicate mines of one word can disagree: a card mined before the
    dictionary lookup landed has an empty ``Definition``, while another card
    for the same word holds the gloss. Plain ``Definition`` therefore has
    exactly one copy path, separate from the generic word fill:

    - only a raw-empty ``Definition`` is filled (QUALITY Q-D1); a non-empty
      value is never overwritten. An empty glossary shell is non-empty raw
      and is cleared first by ``strip_empty_glossary`` (Q-D13), so the Apply's
      next fixpoint pass fills the now-empty field;
    - the donor is a *duplicate*: same note type and the same
      ``(Expression, reading)`` word key. No scene, sentence or time window
      is consulted;
    - among donors with a usable ``Definition`` (``eligible_source`` rejects
      junk and shells), the most recently mined one wins: note ids are
      millisecond creation timestamps, so the highest id is the deterministic
      "newest" choice;
    - when the target's own ``Extended definition`` already carries a usable
      gloss, a donor whose gloss adds no content beyond it is skipped (the
      next donor is tried): filling the plain field would demote that
      Extended gloss from the card's primary meaning to its hidden detail
      section without adding anything (owner report: note 1732041617880,
      赤い — "I-adjective, is-red" against its Jitendex Extended gloss).
      Added content must be proven in a script the Extended gloss itself
      uses (:func:`gloss_adds_content_beyond`): an English gloss over a
      Japanese-only Extended gloss is skipped too, because Latin tokens
      absent from Japanese bigrams prove nothing (owner report
      2026-12-20: note 1741723764412, 去年 — "last year (colloquial)"
      over its Daijirin gloss);
    - the copied value is edge-trimmed (:func:`trim_definition_line_breaks`),
      so the next pass has no leftover trim to write (QUALITY Q-A2);
    - ``Extended definition`` is never copied.

    ``batch_copy_definition: false`` (the GUI setting) switches the rule
    off. A legacy ``Definition`` entry in ``never_copy_fields`` is ignored:
    stale user config must never silently disable a shipped default.
    """
    if not is_empty(target.get(DUPLICATE_DEFINITION_FIELD)):
        return None
    donor = _duplicate_definition_donor(target, group, cfg)
    if donor is None:
        return None
    return PlannedWrite(
        note_id=target.note_id,
        field=DUPLICATE_DEFINITION_FIELD,
        op=OP_FILL,
        old_value="",
        new_value=trim_definition_line_breaks(donor.get(DUPLICATE_DEFINITION_FIELD)),
        source_note_id=donor.note_id,
        default_checked=True,
        badges=(
            "definition-from-newest-duplicate",
            f"source-note:{donor.note_id}",
        ),
    )


def _target_extended_gloss_tokens(target: NoteRecord) -> frozenset[str] | None:
    """Content tokens of `target`'s own ``Extended definition`` gloss.

    ``None`` when the field holds no usable gloss (empty, shell or junk —
    the same :func:`eligible_source` gate donors pass), meaning the card
    truly has no gloss and a duplicate fill demotes nothing.
    """
    extended = target.get(EXTENDED_DEFINITION_FIELD)
    if not eligible_source(
        EXTENDED_DEFINITION_FIELD,
        extended,
        expression=target.get("Expression"),
        reading=target.get("reading"),
    ):
        return None
    return gloss_content_tokens(extended)


def _duplicate_definition_donor(
    target: NoteRecord,
    group: list[NoteRecord],
    cfg: dict,
) -> NoteRecord | None:
    """The newest duplicate that can supply `target`'s plain ``Definition``.

    Same note type, ``eligible_source`` value, edge-trimmed non-empty —
    the donor half of :func:`_duplicate_definition_write`, split out so
    scope expansion can ask the same question for a shell-`Definition`
    candidate whose fill only lands in the fixpoint pass after its shell
    clears (owner report 2026-12-16, QUALITY Q-D18). ``None`` when the
    GUI switch is off or no duplicate in the group is usable.

    A donor whose gloss adds no content beyond the target's own usable
    ``Extended definition`` gloss is not usable *for this target*
    (:func:`normalize.gloss_adds_content_beyond` over
    :func:`normalize.gloss_content_tokens`): the fill would demote that
    gloss from the primary meaning to the hidden detail section while
    adding nothing (note 1732041617880, 赤い), so the next-newest donor is
    tried instead. The comparison is script-aware: a token the Extended
    gloss lacks counts only when the Extended gloss uses that token's
    script, so a cross-script gloss (English over Japanese-only, or the
    reverse) never proves added content (note 1741723764412, 去年).
    """
    if not bool(cfg.get("batch_copy_definition", True)):
        return None
    extended_tokens = _target_extended_gloss_tokens(target)
    for donor in sorted(group, key=lambda record: record.note_id, reverse=True):
        if donor.note_id == target.note_id or donor.notetype_id != target.notetype_id:
            continue
        value = donor.get(DUPLICATE_DEFINITION_FIELD)
        if not eligible_source(
            DUPLICATE_DEFINITION_FIELD,
            value,
            expression=donor.get("Expression"),
            reading=donor.get("reading"),
        ):
            continue
        if is_empty(trim_definition_line_breaks(value)):
            continue
        if extended_tokens is not None and not gloss_adds_content_beyond(value, extended_tokens):
            continue
        return donor
    return None


def _self_reading_write(target: NoteRecord, cfg: dict) -> PlannedWrite | None:
    """Fill empty ``reading`` from the note's own ``furigana`` field (self-oracled).

    When a card has no sibling to fill ``reading`` from (e.g. solitary book
    mines or single-card scenes), but its own ``furigana`` contains well-formed
    bracket notation (``診察[しんさつ]``), the reading is unambiguously known.
    """
    if "reading" not in cfg.get("word_fill_fields", ()):
        return None
    if not is_empty(target.get("reading")):
        return None
    derived = reading_from_furigana(target.get("furigana") or "")
    if not derived:
        return None
    return PlannedWrite(
        note_id=target.note_id,
        field="reading",
        op=OP_FILL,
        old_value="",
        new_value=derived,
        source_note_id=None,
        default_checked=bool(cfg.get("replaces_autocheck", True)),
        badges=("reading-derived-from-furigana",),
    )


_ANKI_CONTROL_TAGS = frozenset({"marked", "leech"})


def _reserved_tags(cfg: dict) -> frozenset[str]:
    """Tags that must never propagate from a source card onto a target."""
    return frozenset(
        {
            *_ANKI_CONTROL_TAGS,
            cfg.get("optout_tag", "no-autofill"),
            cfg.get("applied_tag", "auto-filled"),
        }
    )


def _tags_write_for(
    target: NoteRecord,
    target_writes: list[PlannedWrite],
    records_by_id: dict[int, NoteRecord],
    cfg: dict,
) -> PlannedWrite | None:
    """Union the target's tags with every contributing source's tags.

    Only sources of default-checked writes contribute: a card the plan does
    not act on has not earned tag authority. Control tags (Anki's
    marked/leech and this tool's own optout/applied tags) never propagate.
    The op can only ADD: ``new_value`` is a superset of ``old_value`` —
    that is the badge's contract.
    """
    reserved = _reserved_tags(cfg)
    new_tags = set(target.tags)
    sources = sorted(
        {
            w.source_note_id
            for w in target_writes
            if w.default_checked and w.source_note_id is not None
        }
    )
    for source_id in sources:
        source = records_by_id.get(source_id)
        if source is not None:
            new_tags |= set(source.tags) - reserved
    if new_tags == set(target.tags):
        return None
    return PlannedWrite(
        note_id=target.note_id,
        field="tags",
        op=OP_ADD_TAGS,
        old_value=" ".join(sorted(target.tags)),
        new_value=" ".join(sorted(new_tags)),
        default_checked=True,
        badges=("tags-union-never-removes",),
    )


@dataclass
class PreparedSources:
    """Deck-wide structures one snapshot reuses across plans.

    The planner rebuilt these on every call: the id map, the audio-bearing
    parents, the episode/audio maps, and a ``word_key`` pass over every
    record. They depend only on the records (and the media gate), so a caller
    that plans the same snapshot repeatedly — the Reviewer per card, the Apply
    fixpoint per pass — builds them once and hands them in.

    Treat as immutable. ``cache`` is the shared normalized-sentence cache: it
    may grow as matching runs, but no record is ever mutated.
    """

    records: tuple[NoteRecord, ...]
    by_id: dict[int, NoteRecord]
    parents_by_id: dict[int, NoteRecord]
    episodes: dict[str, list[NoteRecord]]
    audio_parents: dict[str, list[NoteRecord]]
    groups: dict[tuple[str, str], list[NoteRecord]]
    cache: dict[int, str]
    sorted_ids: tuple[int, ...]
    # note_id -> (cleaned sentence, inline-reading annotations) for cards
    # whose Sentence carries a show-specific reading (issue #9). Computed
    # once here so build_plan need not re-run detect_inline_readings per
    # target (Q-P1); read-only afterwards.
    inline: dict[int, tuple[str, list[dict]]]

    @classmethod
    def build(
        cls,
        records: Iterable[NoteRecord],
        cfg: dict,
        media_exists=None,
        *,
        progress: Callable[[str, int, int], None] | None = None,
        morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
    ) -> PreparedSources:
        """Derive every deck-wide structure once.

        ``media_exists`` gates scene parents exactly as :func:`build_plan`
        does, so a plan built from these sources filters the same parents.
        ``progress`` (optional) reports ``("Indexing deck sources", done,
        total)`` so a whole-deck build is visible instead of silent (Q-P1).
        ``morph_tokenizer`` (optional) is the word-grouping oracle for
        kana-only lemma identities (``normalize.effective_word_key``).
        """
        snapshot = tuple(sorted(records, key=lambda r: r.note_id))
        total_records = len(snapshot)
        if progress is not None:
            progress("Indexing deck sources", 0, total_records)
        by_id = {r.note_id: r for r in snapshot}
        cache: dict[int, str] = {}
        inline: dict[int, tuple[str, list[dict]]] = {}
        if bool(cfg.get("batch_strip_inline_readings", True)):
            # A show-specific reading annotation is a reading aid, not spoken
            # text: the scene key must compare what the clip says. Without this
            # a card whose parent still carries 本町(ほんちゅう) is *not*
            # contained in that parent's block, so the whole scene is missed
            # (issue #20).
            for position, record in enumerate(snapshot, 1):
                if progress is not None and position % 5000 == 0:
                    progress("Indexing deck sources", position, total_records)
                sentence = record.get("Sentence") or ""
                if "(" not in sentence and "\uff08" not in sentence:
                    continue
                cleaned, annotations = detect_inline_readings(sentence)
                if annotations:
                    inline[record.note_id] = (cleaned, annotations)
                    if cleaned != sentence:
                        cache[record.note_id] = norm_sentence_match(cleaned)

        parents_by_id = {}
        for r in snapshot:
            audio_files = sound_files(r.get("Sentence Audio"))
            if (
                audio_files
                and r.get("Sentence Audio") is not None
                and not is_word_media(r.get("Sentence Audio"))
                and not is_word_media(r.get("Picture"))
                and (media_exists is None or all(media_exists(f) for f in audio_files))
            ):
                parents_by_id[r.note_id] = r
        # Audio-bearing cards grouped by the episode their timestamped Source
        # names — the fallback for a card whose own sentence is a mis-mine.
        episodes: dict[str, list[NoteRecord]] = {}
        audio_parents: dict[str, list[NoteRecord]] = {}
        for record in parents_by_id.values():
            key = _episode_key(record.get("Source"))
            if key is not None:
                episodes.setdefault(key, []).append(record)
            for filename in sound_files(record.get("Sentence Audio")):
                audio_parents.setdefault(filename, []).append(record)

        sources = cls(
            records=snapshot,
            by_id=by_id,
            parents_by_id=parents_by_id,
            episodes=episodes,
            audio_parents=audio_parents,
            groups=word_groups(
                list(snapshot),
                morph_tokenizer,
                repair_enabled=bool(cfg.get("batch_repair_expression", True)),
            ),
            cache=cache,
            sorted_ids=tuple(sorted(by_id)),
            inline=inline,
        )
        if progress is not None:
            progress("Indexing deck sources", total_records, total_records)
        return sources


def expand_scope_with_neighbours(
    records: Sequence[NoteRecord],
    cfg: dict,
    selected_ids: Iterable[int],
    *,
    sources: PreparedSources | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> list[int]:
    """Expand a selection to include same-subtitle-line neighbours (B12).

    Pure (QUALITY Q-S1). Neighbours are cards from the *same scene line* within
    ``±window_days`` (capped at ``MAX_WINDOW_MS``, Q-C2):

    - Cards sharing a non-word ``Sentence Audio`` filename with a selected card.
    - Unenriched child cards (empty ``Sentence Audio``) whose normalized
      ``Sentence`` is contained in a selected audio-bearing card's ``Sentence``.
    - Scene parents (and their audio/containment siblings) for a selected
      unenriched card whose normalized ``Sentence`` is contained in the parent's.
    - Unenriched identical-sentence siblings when both lack ``Sentence Audio``.

    Same-word and same-episode-only cards are deliberately excluded. Neighbours
    carrying ``optout_tag`` (``no-autofill``) are never added (Q-C5). Order of
    ``selected_ids`` is preserved (deduplicated); added neighbours follow in
    ascending ``note_id`` order.
    """
    by_id = {r.note_id: r for r in records} if sources is None else sources.by_id
    base_scope = list(dict.fromkeys(int(nid) for nid in selected_ids if int(nid) in by_id))
    if not base_scope:
        return []
    if len(base_scope) >= len(by_id):
        # The selection already covers every record: no neighbour can be
        # added, and scanning every card's window (~quadratic on a dense
        # deck) would only burn minutes (Q-P1).
        return base_scope

    window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
    min_len = int(cfg.get("min_sentence_len", 6))
    overlap_probe_len = max(MIN_FRAGMENT_CHARS, min_len)
    optout = cfg.get("optout_tag", "no-autofill")
    strip_inline_enabled = bool(cfg.get("batch_strip_inline_readings", True))
    repair_rules = tuple(
        rule
        for rule in tuple(cfg.get("sentence_repair_rules", ()))
        if rule in REPAIR_RULES and (strip_inline_enabled or rule != "strip-inline-readings")
    )

    if sources is None:
        sorted_records = tuple(sorted(records, key=lambda r: r.note_id))
        norm_cache: dict[int, str] = {}
    else:
        sorted_records = sources.records
        norm_cache = sources.cache
    audio_cache: dict[int, frozenset[str]] = {}

    def line_key(record: NoteRecord) -> str:
        cached = norm_cache.get(record.note_id)
        if cached is not None:
            return cached
        sent = record.get("Sentence") or ""
        cleaned, _anns = detect_inline_readings(sent)
        key = norm_sentence_match(cleaned or sent)
        norm_cache[record.note_id] = key
        return key

    def scene_audio_files(record: NoteRecord) -> frozenset[str]:
        # Records are immutable snapshots, so the regex parse is computed once
        # per note instead of once per (selected, candidate) pair.
        cached = audio_cache.get(record.note_id)
        if cached is not None:
            return cached
        val = record.get("Sentence Audio")
        if is_empty(val) or is_word_media(val) or is_word_media(record.get("Picture")):
            result: frozenset[str] = frozenset()
        else:
            result = frozenset(sound_files(val))
        audio_cache[record.note_id] = result
        return result

    seen = set(base_scope)
    added: set[int] = set()

    def consider(candidate: NoteRecord) -> None:
        nid = candidate.note_id
        if nid in seen or nid in added or optout in candidate.tags:
            return
        added.add(nid)

    # Candidate scans run over the *unselected* records only, and the parent
    # search over audio-bearing records only. Both preserve the added set
    # exactly: branches that only consider() candidates no-op on selected
    # ones, and the parent collection below still sees selected parents
    # (their siblings are added through them). For a near-whole-deck
    # selection this turns a quadratic window scan into work proportional
    # to the unselected remainder (Q-P1).
    candidate_records = tuple(r for r in sorted_records if r.note_id not in seen)
    candidate_ids: Sequence[int] = tuple(r.note_id for r in candidate_records)
    parent_records = tuple(r for r in sorted_records if scene_audio_files(r))
    parent_ids: Sequence[int] = tuple(r.note_id for r in parent_records)

    total_selected = len(base_scope)
    for position, sid in enumerate(base_scope, 1):
        if progress is not None and (
            position == 1 or position % 500 == 0 or position == total_selected
        ):
            progress("Finding same-line neighbours", position, total_selected)
        sel = by_id[sid]
        sel_audio = scene_audio_files(sel)
        sel_key = line_key(sel)

        if sel_audio:
            lo = bisect.bisect_left(candidate_ids, sid - window_ms)
            hi = bisect.bisect_right(candidate_ids, sid + window_ms)
            for r in candidate_records[lo:hi]:
                r_audio = scene_audio_files(r)
                if sel_audio & r_audio:
                    consider(r)
                    continue
                r_key = _projected_slice_key(line_key(r))
                sel_stripped_key = strip_slice_speaker_markers(sel_key)
                containment_port = (
                    MIN_FRAGMENT_CHARS <= len(r_key) < len(sel_stripped_key)
                    and r_key in sel_stripped_key
                )
                overlap_probe = (
                    r_key not in sel_stripped_key
                    and sel_stripped_key not in r_key
                    and (
                        r_key[:overlap_probe_len] in sel_stripped_key
                        or r_key[-overlap_probe_len:] in sel_stripped_key
                    )
                )
                if (
                    is_empty(r.get("Sentence Audio"))
                    and len(sel_stripped_key) >= min_len
                    and len(r_key) >= MIN_FRAGMENT_CHARS
                    and r_key in sel_stripped_key
                ) or (
                    r_audio
                    and len(sel_stripped_key) >= min_len
                    and len(r_key) >= MIN_FRAGMENT_CHARS
                    and (containment_port or overlap_probe)
                    and _slice_formatting_improves(r, sel, repair_rules)
                ):
                    consider(r)
        elif len(sel_key) >= MIN_FRAGMENT_CHARS:
            # Unenriched selected card: find audio-bearing parents of this line
            # inside the window, plus their same-line siblings (bounded to sid's window).
            matched_parents: list[NoteRecord] = []
            parent_audio: set[str] = set()
            lo = bisect.bisect_left(parent_ids, sid - window_ms)
            hi = bisect.bisect_right(parent_ids, sid + window_ms)
            for r in parent_records[lo:hi]:
                if r.note_id == sid:
                    continue
                r_key = line_key(r)
                if len(r_key) >= min_len and sel_key in r_key:
                    consider(r)
                    matched_parents.append(r)
                    parent_audio.update(scene_audio_files(r))
            lo = bisect.bisect_left(candidate_ids, sid - window_ms)
            hi = bisect.bisect_right(candidate_ids, sid + window_ms)
            window_candidates = candidate_records[lo:hi]
            if len(sel_key) >= min_len:
                for r in window_candidates:
                    if not scene_audio_files(r) and line_key(r) == sel_key:
                        consider(r)
            if matched_parents:
                for r in window_candidates:
                    r_audio = scene_audio_files(r)
                    if r_audio & parent_audio:
                        consider(r)
                    elif is_empty(r.get("Sentence Audio")):
                        r_key = line_key(r)
                        if len(r_key) >= MIN_FRAGMENT_CHARS and any(
                            r_key in line_key(p) for p in matched_parents
                        ):
                            consider(r)

    return base_scope + sorted(added)


def _effective_word_key(
    record: NoteRecord,
    cfg: dict,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> tuple[str, str] | None:
    """A record's post-repair word identity (see ``normalize.effective_word_key``)."""
    return effective_word_key(
        record.get("Expression"),
        record.get("reading"),
        record.get("furigana"),
        morph_tokenizer,
        repair_enabled=bool(cfg.get("batch_repair_expression", True)),
    )


def expand_scope_with_definition_duplicates(
    records: Sequence[NoteRecord],
    cfg: dict,
    selected_ids: Iterable[int],
    *,
    sources: PreparedSources | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> list[int]:
    """Add the same-word duplicates whose empty ``Definition`` this run fills.

    Q-D18 fills an empty ``Definition`` from the newest duplicate of the same
    word, but only for a note that is a *target*. Selecting any card of the
    word would otherwise leave its broken duplicate unfixed and need a second
    run on that card — the cross-run cascade QUALITY Q-A2 forbids. So a
    selection grows to the word's other cards of the same note type whose
    ``Definition`` is raw-empty **or an empty-glossary shell** and for which
    :func:`_duplicate_definition_donor` can actually name a donor: a shell
    duplicate is cleared in pass 1 and filled in the fixpoint pass 2, so it
    is fillable in this Apply exactly like a selected shell card (owner
    report 2026-12-16 — the raw-empty-only predicate left note
    1750435145095's shell `Definition` for a second Apply). Cards with a
    usable definition are never added; neither are opted-out cards (Q-C5)
    or cards of another note type. Grouping uses each card's effective
    (post-repair) word identity (:func:`_effective_word_key`), so a selected
    card whose own ``Expression`` this run repairs joins its dictionary-form
    duplicates in the same Apply instead of on re-probe (Q-A2; card
    1726252908976, 2026-12-29, and symmetrically for a duplicate that is
    itself the inflected spelling).

    The choice is deterministic and independent of the selection: a card is
    added when the rule would write it, never because it merely shares a word.
    Order of ``selected_ids`` is preserved (deduplicated); added cards follow in
    ascending ``note_id`` order, like :func:`expand_scope_with_neighbours`.
    With ``batch_copy_definition`` off the selection is returned unchanged.
    """
    by_id = {r.note_id: r for r in records} if sources is None else sources.by_id
    base_scope = list(dict.fromkeys(int(nid) for nid in selected_ids if int(nid) in by_id))
    if not base_scope or not bool(cfg.get("batch_copy_definition", True)):
        return base_scope
    if len(base_scope) >= len(by_id):
        return base_scope  # whole deck selected: no duplicate can be added
    snapshot = sources.records if sources is not None else tuple(records)
    groups = (
        sources.groups
        if sources is not None
        else word_groups(
            list(snapshot),
            morph_tokenizer,
            repair_enabled=bool(cfg.get("batch_repair_expression", True)),
        )
    )
    optout = cfg.get("optout_tag", "no-autofill")
    seen = set(base_scope)
    added: set[int] = set()
    total_selected = len(base_scope)
    for position, sid in enumerate(base_scope, 1):
        if progress is not None and (
            position == 1 or position % 500 == 0 or position == total_selected
        ):
            progress("Finding same-word duplicates", position, total_selected)
        selected = by_id[sid]
        key = _effective_word_key(selected, cfg, morph_tokenizer)
        if key is None:
            continue
        group = groups.get(key)
        if not group or len(group) < 2:
            continue
        for candidate in group:
            nid = candidate.note_id
            if nid in seen or nid in added:
                continue
            if candidate.notetype_id != selected.notetype_id:
                continue
            if optout in candidate.tags:
                continue
            definition = candidate.get(DUPLICATE_DEFINITION_FIELD)
            if not (is_empty(definition) or is_empty_glossary_shell(definition)):
                continue
            if _duplicate_definition_donor(candidate, group, cfg) is None:
                continue
            added.add(nid)
    return base_scope + sorted(added)


def scope_from_selection(
    selected: Sequence[int], available: Iterable[int]
) -> tuple[list[int], list[int]]:
    """Resolve a Browser selection to ``(scope, unknown)``, order preserved.

    Duplicates are dropped and the user's selection order is kept. Ids that
    are not in ``available`` are reported separately so the caller can explain
    them (deleted notes, another note type) instead of silently dropping them
    from the run.
    """
    known = set(available)
    seen: set[int] = set()
    scope: list[int] = []
    unknown: list[int] = []
    for note_id in selected:
        if note_id in seen:
            continue
        seen.add(note_id)
        if note_id in known:
            scope.append(note_id)
        else:
            unknown.append(note_id)
    return scope, unknown


# --- detection-only preview (batch dialog) -------------------------------
#
# The batch dialog previews by *detecting* issues on each selected card's
# own fields, not by solving them: solving (scene matching, word winners,
# engine calls) runs only after the user agrees to Fix (owner decision
# 2026-12-14; QUALITY Q-C13). The bounded preview adds one cross-card
# candidate — ``slice-layout`` — from pure record logic only. Detection flags are split: ACTIONABLE
# categories are conditions the solver acts on from the card's own fields
# alone (modulo finding a source, which the deck almost always has), and
# they alone drive the headline count and the Fix button. INFORMATIONAL
# categories depend on a sibling/source existing (a pitch-accent donor, a
# definition donor, a scene parent for a blob source): shown, but not
# counted as issues. Within the actionable set, detection is a superset:
# it may flag cards the solver then protects or refuses under its finer
# guards, but it must never miss a card whose own fields show a
# condition the solver can write. Cross-card-only conditions (a fragment
# under borrowed audio, tag-only unions) are discovered at solve time;
# detection never gates the solve scope — Fix always plans the whole
# selection. Calibrated 2026-12-14 against read-only deck samples: the
# first cut flagged ~100% of cards because Translation-empty (≈99% of
# the deck), morph-only-correct bolds and refused expression shapes
# counted as issues; v2 excludes Translation from missing-scene-field,
# mirrors the solver's ruby-protection guard, recognises stem-sharing
# inflected bolds, and only flags expression shapes the solver accepts
# without morphology.

DETECTION_CATEGORIES: tuple[str, ...] = (
    "missing-scene-field",
    "blob-or-missing-source",
    "word-audio-scene",
    "empty-word-field",
    "bold",
    "sentence-noise",
    "inline-reading",
    "slice-layout",
    "ruby-mismatch",
    "expression-mismatch",
    "definition-shell",
    "definition-breaks",
    "blank-definition",
)

#: Categories whose presence the solver acts on from the card's own fields
#: (given the usual deck sources). These drive the batch headline count.
ACTIONABLE_CATEGORIES: tuple[str, ...] = (
    "missing-scene-field",
    "bold",
    "sentence-noise",
    "inline-reading",
    "slice-layout",
    "ruby-mismatch",
    "expression-mismatch",
    "definition-shell",
    "definition-breaks",
)

#: Categories that are real gaps but fixable only when a sibling/source
#: happens to carry the value. Reported, never counted as issues.
INFORMATIONAL_CATEGORIES: tuple[str, ...] = (
    "blob-or-missing-source",
    "word-audio-scene",
    "empty-word-field",
    "blank-definition",
)


@dataclass(frozen=True)
class DetectionReport:
    """Per-note detected issue categories plus aggregate counts.

    ``cards_with_issues`` counts notes with at least one ACTIONABLE flag;
    ``any_flagged`` counts notes with any flag at all.
    """

    flags_by_note: dict[int, tuple[str, ...]]
    category_counts: dict[str, int]
    cards_with_issues: int
    total: int
    opted_out: int
    any_flagged: int = 0


def _bold_issue_detected(record: NoteRecord, sentence: str) -> bool:
    """True unless exactly one bold span already wraps a cheap candidate.

    Cheap candidates first (trusted cloze body, verbatim word-like Expression,
    long-enough reading); kana-mix/mixed-form spellings are generated
    only when the cheap set misses — the same deferral as the solver's
    bold-present path (Q-P1). Morphology-only spellings (inflected
    forms) are *not* recognized here, so a correctly inflected bold
    flags as an issue: a deliberate superset false positive.
    """
    if not sentence.strip() or is_listening_front(record):
        return False
    if _has_complex_bold_markup(sentence):
        return True
    spans = _BOLD_RE.findall(sentence)
    if len(spans) != 1:
        return True
    folded_span = _fold(strip_renderable(spans[0]).strip())
    expr = strip_renderable(record.get("Expression") or "").strip()
    word_like = _expression_is_word_like(expr)
    candidates = {_trusted_cloze_body(record)}
    if word_like:
        candidates.add(expr)
    reading = kana_fold(norm_reading(record.get("reading") or ""))
    if len(reading) < 3:
        reading = kana_fold(reading_from_furigana(record.get("furigana") or "") or "")
    if len(reading) >= 3:
        candidates.add(reading)
    wanted = {_fold(c) for c in candidates if c}
    if folded_span in wanted:
        return False
    if word_like:
        wanted.update(
            _fold(strip_renderable(c).strip())
            for c in kana_spelling_candidates(
                record.get("Expression") or "", record.get("furigana") or ""
            )
            + _mixed_form_candidates(record.get("Expression") or "", record.get("reading") or "")
            if c
        )
    if folded_span in wanted:
        return False
    # Inflected-but-correct spans (読む -> 読め) share a stem with the word.
    # Detection only counts — it never writes — so a shared stem counts as
    # recognized: a ≥2-char common prefix, or one shared leading kanji.
    # The solver still proves these with morphology at fix time.
    for cand in wanted:
        # A span that strictly extends a candidate (しかと引 over しかと)
        # is the over-extended segment, not an inflected stem: the shared
        # prefix must not excuse it — detection flags it for the solver.
        if folded_span.startswith(cand) and len(folded_span) > len(cand):
            continue
        prefix = 0
        for a, b in zip(folded_span, cand, strict=False):
            if a != b:
                break
            prefix += 1
        if prefix >= 2 or (prefix == 1 and _KANJI_HINT_RE.match(folded_span[:1])):
            return False
    return True


def _ruby_protected(ruby: str, sentence: str) -> bool:
    """User-authored ruby context the regeneration tier must not clobber.

    Mirrors the Q-D11 guard in :func:`_furigana_write_for` (speaker tags
    kept only in the ruby, enclosing/inserted user context) so detection
    does not flag protected rubies as mismatches.
    """
    base = furigana_base(ruby)
    ruby_speaker = contains_speaker_tag(base)
    sent_speaker = contains_speaker_tag(sentence)
    if ruby_speaker and not sent_speaker:
        return True
    norm_sent = norm_sentence_match(sentence)
    norm_base = norm_sentence_match(base)
    if len(norm_base) > len(norm_sent) and norm_sent in norm_base:
        return True
    return _has_inserted_user_context(norm_sent, norm_base)


def _expression_mismatch_detected(record: NoteRecord, *, paren_rules: tuple[str, ...] = ()) -> bool:
    """Solver-shaped expression issues, without morphology.

    Flags markup-only cleanup, kanji completion, kanji-sequence
    inflection normalization (the solver's non-morphology shapes, Q-D12),
    and a sentence-shaped Expression whose speaker parens the configured
    ``normalize-parens`` rule would rewrite. Refused shapes — kana
    preference (気付き → 気づき), different-kanji substitution — and
    morphology-only kana lemma cases are not flagged.
    """
    if _expression_paren_repair_for(record, paren_rules)[0] is not None:
        return True
    base = furigana_base(record.get("furigana") or "")
    if not base or not _expression_is_word_like(base):
        return False
    expr_raw = record.get("Expression") or ""
    rendered = strip_renderable(expr_raw).strip()
    if rendered == base:
        return expr_raw.strip() != rendered  # markup-only cleanup owed
    base_kanji = _KANJI_HINT_RE.findall(base)
    if not base_kanji:
        return False
    expr_kanji = _KANJI_HINT_RE.findall(rendered)
    if set(expr_kanji) < set(base_kanji):
        return True  # kanji completion owed
    return bool(expr_kanji) and base_kanji == expr_kanji  # inflection normalization


def _slice_layout_detected(
    record: NoteRecord,
    donors_by_id: dict[int, NoteRecord],
    index: SceneParentIndex,
    *,
    window_ms: int,
    min_len: int,
    repair_rules: tuple[str, ...],
) -> bool:
    """True when a bounded donor's matching slice is strictly cleaner.

    The preview half of ``_slice_formatting_writes_for``: the same pure
    guards reachable without engines (own scene audio, no inline readings,
    no user ruby context, a non-clean layout), then the projected index and
    ``_slice_formatting_improves``. Bold placement, donor agreement, and
    ruby availability are still decided by the full plan at Fix time.
    """
    sentence = record.get("Sentence") or ""
    if is_empty(sentence):
        return False
    if not sound_files(record.get("Sentence Audio")) or is_word_media(record.get("Sentence Audio")):
        return False
    if detect_inline_readings(sentence)[1]:
        return False
    ruby = record.get(FURIGANA_FIELD) or ""
    if ruby.strip() and _ruby_user_context_present(ruby, sentence):
        return False
    if layout_cleanliness(sentence, repair_rules) == (0, 0, 0):
        return False
    projected_target = replace(
        record,
        fields={
            **record.fields,
            "Sentence": _projected_slice_key(norm_sentence_match(sentence)),
        },
    )
    candidate_ids = [
        match.parent.note_id
        for match in index.find(projected_target, window_ms=window_ms, min_len=min_len)
    ]
    candidate_ids.extend(
        match.parent.note_id
        for match in _overlap_probe_matches(
            record,
            index,
            window_ms=window_ms,
            min_len=min_len,
            repair_rules=repair_rules,
        )
    )
    for donor_id in dict.fromkeys(candidate_ids):
        donor = donors_by_id.get(donor_id)
        if donor is None:
            continue
        if donor.note_id == record.note_id:
            continue
        if donor.notetype_id != record.notetype_id:
            continue
        if _slice_formatting_improves(record, donor, repair_rules):
            return True
    return False


def detect_issues(
    records: Sequence[NoteRecord],
    cfg: dict,
    *,
    context_records: Sequence[NoteRecord] | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> DetectionReport:
    """Flag every self-evident issue on each record's own fields.

    With ``context_records`` (the batch preview's bounded window), also flag
    ``slice-layout`` when a longer same-scene neighbour's slice is strictly
    cleaner under the Q-D16 guards reachable without engines. Pure and
    engine-free: no word winners, no furigana/morphology calls — the
    expensive solving runs only at apply time. See the section comment above
    for the superset contract. Opted-out notes are counted separately and
    never flagged.
    """
    optout = cfg.get("optout_tag", "no-autofill")
    # Translation is excluded: most of the deck legitimately has none and
    # the solver fills it only on sentence correspondence (Q-D19), so its
    # absence is not an actionable issue (measured ≈99% of cards).
    scene_fill_fields = tuple(
        f
        for f in tuple(cfg.get("scene_fill_fields", DEFAULT_SCENE_FILL_FIELDS))
        if f != "Translation"
    )
    word_fill_fields = tuple(cfg.get("word_fill_fields", ()))
    definition_fields = tuple(cfg.get("definition_fields", ("Definition", "Extended definition")))
    known_rules = tuple(
        rule for rule in tuple(cfg.get("sentence_repair_rules", ())) if rule in REPAIR_RULES
    )
    noise_rules = tuple(rule for rule in known_rules if rule != "strip-inline-readings")
    ruby_rules = _ruby_repair_rules(noise_rules)

    slice_index: SceneParentIndex | None = None
    slice_donors: dict[int, NoteRecord] = {}
    slice_window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
    slice_min_len = int(cfg.get("min_sentence_len", 6))
    replace_fields = tuple(cfg.get("scene_replace_fields", DEFAULT_SCENE_REPLACE_FIELDS))
    never_copy = FIELD_NEVER_COPY | frozenset(cfg.get("never_copy_fields", ()))
    slice_enabled = (
        bool(cfg.get("batch_scene_propagation", True))
        and "Sentence" in replace_fields
        and "Sentence" not in never_copy
    )
    if context_records and slice_enabled:
        projected: dict[int, NoteRecord] = {}
        for donor in context_records:
            donor_sentence = donor.get("Sentence") or ""
            if not donor_sentence.strip():
                continue
            if not sound_files(donor.get("Sentence Audio")):
                continue
            if is_word_media(donor.get("Sentence Audio")) or is_word_media(donor.get("Picture")):
                continue
            slice_donors[donor.note_id] = donor
            projected[donor.note_id] = replace(
                donor,
                fields={
                    **donor.fields,
                    "Sentence": strip_slice_speaker_markers(norm_sentence_match(donor_sentence)),
                },
            )
        if projected:
            slice_index = SceneParentIndex.from_parents(projected, None)

    flags_by_note: dict[int, tuple[str, ...]] = {}
    opted_out = 0
    total = len(records)
    for position, record in enumerate(records, 1):
        if progress is not None and (position == 1 or position % 5000 == 0 or position == total):
            progress("Detecting issues", position, total)
        if optout in record.tags:
            opted_out += 1
            continue
        found: set[str] = set()
        sentence = record.get("Sentence") or ""
        ruby = record.get(FURIGANA_FIELD) or ""
        if (
            is_empty(sentence)
            or is_empty(record.get("Sentence Audio"))
            or any(is_empty(record.get(f)) for f in scene_fill_fields)
        ):
            found.add("missing-scene-field")
        if is_word_media(record.get("Sentence Audio")):
            found.add("word-audio-scene")
        source = record.get("Source")
        if is_blob_source(source) or is_empty(source):
            found.add("blob-or-missing-source")
        if any(is_empty(record.get(f)) for f in word_fill_fields):
            found.add("empty-word-field")
        if _bold_issue_detected(record, sentence):
            found.add("bold")
        sentence_noisy = (
            bool(noise_rules)
            and bool(sentence)
            and repair_sentence(sentence, noise_rules)[0] != sentence
        )
        ruby_noisy = (
            bool(ruby_rules)
            and bool(ruby)
            and repair_sentence(ruby, ruby_rules, for_ruby=True)[0] != ruby
        )
        if sentence_noisy or ruby_noisy:
            found.add("sentence-noise")
        if "(" in sentence or "\uff08" in sentence:
            _cleaned, anns = detect_inline_readings(sentence)
            if anns:
                found.add("inline-reading")
        if (
            sentence.strip()
            and ruby.strip()
            and not _ruby_protected(ruby, sentence)
            and (
                ("[" not in ruby and bool(_KANJI_HINT_RE.search(sentence)))
                or not furigana_base_matches(ruby, sentence)
                or not furigana_format_matches(ruby, sentence)
            )
        ):
            found.add("ruby-mismatch")
        if _expression_mismatch_detected(record, paren_rules=noise_rules):
            found.add("expression-mismatch")
        if any(is_empty_glossary_shell(record.get(f) or "") for f in definition_fields):
            found.add("definition-shell")
        definition = record.get(DUPLICATE_DEFINITION_FIELD) or ""
        if definition and trim_definition_line_breaks(definition) != definition:
            found.add("definition-breaks")
        # A blank plain Definition is a gap only when Extended definition
        # renders nothing either: the template defaults the primary
        # definition to Extended when plain is empty (owner report
        # 2026-12-14, 本隊 card), so an Extended-carried gloss already
        # displays. The solver may still fill it when a duplicate gloss adds
        # content beyond that Extended gloss (Q-D18) — a cross-card
        # condition detection cannot see from the card's own fields.
        extended = record.get("Extended definition") or ""
        if is_empty(definition) and (is_empty(extended) or is_empty_glossary_shell(extended)):
            found.add("blank-definition")
        if slice_index is not None and _slice_layout_detected(
            record,
            slice_donors,
            slice_index,
            window_ms=slice_window_ms,
            min_len=slice_min_len,
            repair_rules=noise_rules,
        ):
            found.add("slice-layout")
        if found:
            flags_by_note[record.note_id] = tuple(c for c in DETECTION_CATEGORIES if c in found)
    category_counts = {
        category: count
        for category in DETECTION_CATEGORIES
        if (count := sum(1 for flags in flags_by_note.values() if category in flags))
    }
    actionable = frozenset(ACTIONABLE_CATEGORIES)
    return DetectionReport(
        flags_by_note=flags_by_note,
        category_counts=category_counts,
        cards_with_issues=sum(
            1 for flags in flags_by_note.values() if not actionable.isdisjoint(flags)
        ),
        total=total,
        opted_out=opted_out,
        any_flagged=len(flags_by_note),
    )


def _drop_rubies_that_do_not_describe_the_sentence(
    target: NoteRecord, writes: list[PlannedWrite]
) -> list[PlannedWrite]:
    """Drop a checked ruby write that does not describe the final Sentence.

    The ruby is *derived* from the sentence, so a value mined from another
    card's line must never land on a sentence it does not annotate. The
    generic payload fill copies a parent's ruby into an empty child ruby
    whenever the parent is the best source — but the parent's ruby belongs to
    the parent's line, and when this card's own sentence is a different
    (shorter) block it would annotate text the card does not show (author:
    どなた, 日取り). Only *checked* rows are dropped; a row already demoted to
    ``paired-with-expansion`` never applies, and removing the bad value here —
    before the regeneration tier decides — lets a correct ruby be generated
    in its place instead of being blocked by the bad one. Pure.
    """
    sentence = next(
        (w.new_value for w in writes if w.field == "Sentence" and w.default_checked),
        target.get("Sentence") or "",
    )
    if not sentence.strip():
        return writes
    return [
        w
        for w in writes
        if not (
            w.field == FURIGANA_FIELD
            and w.default_checked
            and w.new_value.strip()
            and not furigana_base_matches(w.new_value, sentence)
        )
    ]


def _demote_completion_with_stale_ruby(
    target: NoteRecord, writes: list[PlannedWrite]
) -> list[PlannedWrite]:
    """Demote a completion that would keep a ruby describing other text.

    A completion ships checked when the furigana tier *should* rebuild the
    card's ruby in the same plan (``ruby-will-be-regenerated``). If the engine
    is present but produces nothing, no ruby write is queued and the card's
    existing fragment ruby would annotate only part of the new sentence. The
    completion is demoted (unchecked) instead: the card keeps its own text
    until a run can rebuild the ruby. A checked ruby write that already
    describes the new sentence is fine. Pure.
    """
    completion = next(
        (
            w
            for w in writes
            if w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE and w.default_checked
        ),
        None,
    )
    if completion is None:
        return writes
    ruby_write = next((w for w in writes if w.field == FURIGANA_FIELD and w.default_checked), None)
    if ruby_write is not None and furigana_base_matches(ruby_write.new_value, completion.new_value):
        return writes
    current = target.get(FURIGANA_FIELD) or ""
    if not current.strip() or furigana_base_matches(current, completion.new_value):
        return writes
    is_recovered = "recovered-sentence" in completion.badges
    return [
        replace(w, default_checked=False, badges=(*w.badges, "stale-fragment-furigana-risk"))
        if w is completion
        or (is_recovered and "recovered-sentence" in w.badges and w.default_checked)
        else w
        for w in writes
    ]


def _sentence_has_tested_bold(
    text: str,
    candidates: Sequence[str],
    target: NoteRecord,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None,
) -> bool:
    """True when ``text`` carries exactly one bold span, on a tested spelling
    (or on a morphological match for the card's word). Pure."""
    spans = _BOLD_RE.findall(text)
    if len(spans) != 1:
        return False
    span = strip_renderable(spans[0]).strip()
    wanted = {_fold(strip_renderable(cand).strip()) for cand in candidates if cand}
    if _fold(span) in wanted:
        return True
    if morph_tokenizer is None:
        return False
    expr = strip_renderable(target.get("Expression")).strip()
    return _is_morph_match(
        span,
        expr,
        target.get("reading") or "",
        morph_tokenizer,
        target.get("furigana"),
    )


def _ensure_bold_survives_final_sentence(
    target: NoteRecord,
    writes: list[PlannedWrite],
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> tuple[list[PlannedWrite], str | None, str]:
    """Final-sentence invariant (Q-D3): no checked Sentence write leaves a
    provably boldable card without exactly one bold on its tested word.

    Runs last over one target's writes, whatever produced them. When the
    sentence the plan leaves behind still contains a tested-word spelling
    but no single bold on it, the bold is placed markup-only (onto the
    checked write, or as a new ``bold_cloze_word`` row). When a checked
    write deleted the tested word -- or its bold cannot be placed -- the
    write (and its paired audio/ruby from the same source) is held back
    unchecked with badge ``bold-anchor-lost`` instead of shipping a
    bold-less card; the card's own sentence is then re-checked. Listening
    fronts, complex bold markup, and cards whose word occurs nowhere are
    left exactly as they are. Pure.

    Returns ``(writes, held_reason, held_label)``: the reason is
    ``bold-anchor-lost`` when a write was held back, and the label names
    the card's Expression for the caller's warning.
    """
    held_reason: str | None = None
    held_label = "(sentence card)"
    for _ in range(2):
        fields = dict(target.fields)
        tags = set(target.tags)
        for write in writes:
            if not write.default_checked:
                continue
            if write.field == "tags":
                tags.update(write.new_value.split())
            else:
                fields[write.field] = write.new_value
        effective = NoteRecord(
            note_id=target.note_id,
            notetype_id=target.notetype_id,
            fields=fields,
            tags=frozenset(tags),
            mod=target.mod,
        )
        checked_sentence = next(
            (w for w in writes if w.field == "Sentence" and w.default_checked), None
        )
        sentence = (
            checked_sentence.new_value
            if checked_sentence is not None
            else (target.get("Sentence") or "")
        )
        if is_listening_front(effective) or not sentence.strip():
            return writes, held_reason, held_label
        if _has_complex_bold_markup(sentence):
            return writes, held_reason, held_label
        candidates = _placeable_bold_candidates(effective)
        if not candidates:
            return writes, held_reason, held_label
        if _sentence_has_tested_bold(sentence, candidates, effective, morph_tokenizer):
            return writes, held_reason, held_label
        corrected = _single_bold(sentence, candidates[0], tuple(candidates), morph_tokenizer)
        if (
            corrected != sentence
            and _sentence_has_tested_bold(corrected, candidates, effective, morph_tokenizer)
            and strip_renderable(corrected) == strip_renderable(sentence)
        ):
            if checked_sentence is not None:
                writes = [
                    replace(
                        w,
                        new_value=corrected,
                        badges=w.badges
                        if "bold-ensured" in w.badges
                        else (*w.badges, "bold-ensured"),
                    )
                    if w is checked_sentence
                    else w
                    for w in writes
                ]
            else:
                writes = [
                    *writes,
                    PlannedWrite(
                        note_id=target.note_id,
                        field="Sentence",
                        op=OP_BOLD_CLOZE_WORD,
                        old_value=target.get("Sentence") or "",
                        new_value=corrected,
                        default_checked=True,
                        badges=("bold-ensured",),
                    ),
                ]
            return writes, held_reason, held_label
        if checked_sentence is None:
            return writes, held_reason, held_label
        sentence_plain = _fold(strip_renderable(sentence))
        word_somewhere = _repair_destroys_anchor(
            target.get("Sentence") or "", sentence, candidates
        ) or any(
            folded and folded in sentence_plain
            for folded in (_fold(strip_renderable(cand).strip()) for cand in candidates)
        )
        if not word_somewhere:
            return writes, held_reason, held_label
        held_reason = "bold-anchor-lost"
        held_label = target.get("Expression") or "(sentence card)"
        held: list[PlannedWrite] = []
        for write in writes:
            if write.op == OP_REGENERATE_FURIGANA and write.default_checked:
                # Generated for the held-back sentence; keeping it would
                # strand a ruby describing text the card does not end up with.
                continue
            paired = (
                write.default_checked
                and checked_sentence.source_note_id is not None
                and write.source_note_id == checked_sentence.source_note_id
                and write.field in (FURIGANA_FIELD, "Sentence Audio")
            )
            if write is checked_sentence or paired:
                held.append(
                    replace(
                        write,
                        default_checked=False,
                        badges=write.badges
                        if "bold-anchor-lost" in write.badges
                        else (*write.badges, "bold-anchor-lost"),
                    )
                )
            else:
                held.append(write)
        writes = held
    return writes, held_reason, held_label


def _append_local_sentence_writes(
    target: NoteRecord,
    target_writes: list[PlannedWrite],
    repair_rules: tuple[str, ...],
    reasons: dict[int, str],
    warnings: list[str],
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
    batch_bold_inflected: bool = True,
    skip_bold: bool = False,
) -> None:
    """Append in-place bold and subtitle-noise repairs when Sentence is free."""
    bold_write, bold_reason, bold_detail = _bold_repair_for(
        target,
        repair_rules,
        morph_tokenizer=morph_tokenizer,
        batch_bold_inflected=batch_bold_inflected,
    )
    queued_expansion = any(
        w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE and w.default_checked
        for w in target_writes
    )
    if bold_write is not None and not queued_expansion and not skip_bold:
        target_writes.append(bold_write)
    elif bold_reason is not None and not skip_bold:
        suffix = " (Sentence is also queued for scene expansion)" if queued_expansion else ""
        expr = target.get("Expression") or "(sentence card)"
        warnings.append(
            f"note {target.note_id} ({expr}): no bold in Sentence — {bold_detail}{suffix}"
        )
        if not target_writes and (
            target.note_id not in reasons
            # A more specific verdict beats the generic scene reason: a
            # sentence that does not contain its own word is a mis-mine
            # the author must see (類い希-shaped cards).
            or (
                bold_reason in ("cloze-word-not-in-sentence", "cloze-word-ambiguous")
                and reasons.get(target.note_id) == "no-parent-that-fills"
            )
        ):
            reasons[target.note_id] = bold_reason
    # Subtitle-noise repair (dimension 2). Only when no *checked* other
    # Sentence write is queued for this note — expansion and bold own the
    # field first, and two applied writes to one field would fight. A
    # guarded row never applies, so it must not block the repair.
    if repair_rules and not any(w.field == "Sentence" and w.default_checked for w in target_writes):
        repair_write, repair_reason, repair_detail = _sentence_repair_write(target, repair_rules)
        if repair_write is not None:
            target_writes.append(repair_write)
        elif repair_reason is not None:
            expr = target.get("Expression") or "(sentence card)"
            warnings.append(
                f"note {target.note_id} ({expr}): sentence repair skipped — {repair_detail}"
            )


def build_plan(
    records: list[NoteRecord],
    cfg: dict,
    scope_note_ids: list[int] | None = None,
    media_exists=None,
    furigana_generator=None,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
    neighbour_note_ids: Iterable[int] | None = None,
    word_duplicate_note_ids: Iterable[int] | None = None,
    sources: PreparedSources | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    reference_note_ids: Iterable[int] | None = None,
) -> Plan:
    """Build the full plan.

    ``records``: all records in scope (the deck). ``scope_note_ids``: the
    notes to *fix* (targets); all records remain eligible as parents and
    word sources. ``media_exists(filename)``: optional gate — fills
    referencing missing media are dropped with a warning.
    ``furigana_generator(sentence) -> furigana | None``: optional bridge to
    the installed Japanese Support add-on's reading engine (dimension 3;
    ``None`` makes the tier report itself unavailable instead of writing).

    ``neighbour_note_ids`` and ``word_duplicate_note_ids`` are the targets a
    caller added past its selection (see
    :func:`expand_scope_with_neighbours` and
    :func:`expand_scope_with_definition_duplicates`); their rows are badged
    so the preview explains why a note outside the selection is written.

    ``sources``: prepared deck-wide structures (see
    :class:`PreparedSources`). Pass the same instance for every plan over one
    snapshot; when omitted they are derived here, which is what a one-off
    call wants.

    ``progress``: optional ``(label, done, total)`` callback for long
    whole-deck plans (Q-P1/Q-A13, the same no-op when absent). It may run on
    a background thread; the caller marshals it to the UI.

    ``reference_note_ids``: explicit reference cards the user named for this
    run (Browser: fix selection using reference card). A reference bypasses
    the scene time window and ranks as a preferred source, badged
    ``explicit-reference``; containment, fill-only, eligibility and the
    never-copy guards are unchanged. A reference is a source, never a
    target added by this parameter.
    """
    window_ms = min(int(cfg.get("window_days", 3)) * DAY_MS, MAX_WINDOW_MS)
    min_len = int(cfg.get("min_sentence_len", 6))
    if sources is None:
        sources = PreparedSources.build(
            records, cfg, media_exists, progress=progress, morph_tokenizer=morph_tokenizer
        )
    cache = sources.cache
    by_id = sources.by_id
    parents_by_id = sources.parents_by_id
    episodes = sources.episodes
    audio_parents = sources.audio_parents

    if scope_note_ids is None:
        scope = [r for r in sources.records if is_blob_source(r.get("Source"))]
    else:
        scope = [by_id[nid] for nid in scope_note_ids if nid in by_id]

    writes: list[PlannedWrite] = []
    reasons: dict[int, str] = {}
    warnings: list[str] = []
    warned: set[str] = set()
    optout = cfg.get("optout_tag", "no-autofill")

    raw_repair_rules = tuple(cfg.get("sentence_repair_rules", ()))
    unknown_rules = [rule for rule in raw_repair_rules if rule not in REPAIR_RULES]
    if unknown_rules:
        warnings.append(f"unknown sentence_repair_rules ignored: {', '.join(unknown_rules)}")
    strip_inline_enabled = bool(cfg.get("batch_strip_inline_readings", True))
    repair_rules = tuple(
        rule
        for rule in raw_repair_rules
        if rule in REPAIR_RULES and (strip_inline_enabled or rule != "strip-inline-readings")
    )
    non_inline_rules = tuple(rule for rule in repair_rules if rule != "strip-inline-readings")
    # Minimal test configs omit `batch_regenerate_furigana` when exercising
    # non-furigana tiers headless; the shipped `config.json` sets it to true.
    furigana_tier = bool(cfg.get("batch_regenerate_furigana", False))
    expression_tier = bool(cfg.get("batch_repair_expression", True))
    bold_inflected = bool(cfg.get("batch_bold_inflected", True))
    neighbour_set = frozenset(neighbour_note_ids) if neighbour_note_ids else frozenset()
    word_duplicate_set = (
        frozenset(word_duplicate_note_ids) if word_duplicate_note_ids else frozenset()
    )
    # Selected (non-neighbour) scope members are the explicit layout sources
    # for added neighbours (shape 3) and the receiving candidates of shape 4.
    # Both roles need the set even when no neighbours were added (e.g. the
    # reference and the broken card selected together).
    reference_set = (
        frozenset(int(nid) for nid in reference_note_ids) if reference_note_ids else frozenset()
    )
    preferred_source_ids = (
        frozenset(r.note_id for r in scope if r.note_id not in neighbour_set)
        if scope_note_ids is not None
        else frozenset()
    ) | reference_set
    key_cache: dict[int, str] = {}
    layout_cache: dict[int, str] = {}
    # Fields whose queued values come from the old spelling's word group;
    # the Expression rewrite must not land in the same run as them.
    word_fields = frozenset({*cfg.get("word_fill_fields", ()), "Expression"})

    # Computed once per target here and reused in the loop below (Q-P1).
    key_by_id: dict[int, tuple[str, str]] = {}
    for t in scope:
        word_key_value = effective_word_key(
            t.get("Expression"),
            t.get("reading"),
            t.get("furigana"),
            morph_tokenizer,
            repair_enabled=expression_tier,
        )
        if word_key_value is not None:
            key_by_id[t.note_id] = word_key_value
    target_keys: set[tuple[str, str]] = set(key_by_id.values())
    groups: dict[tuple[str, str], list[NoteRecord]] = {
        key: sources.groups[key] for key in target_keys if key in sources.groups
    }

    parent_usage: dict[int, int] = {}
    # Per-group word-field winners: computed the first time a target needs
    # that group, reused by every card of the same word.
    winners_by_key: dict[tuple[str, str], dict[str, WordSource | None]] = {}
    scene_dimension = bool(cfg.get("batch_scene_propagation", True))
    scene_fill_fields = tuple(cfg.get("scene_fill_fields", DEFAULT_SCENE_FILL_FIELDS))
    scene_replace_fields = tuple(cfg.get("scene_replace_fields", DEFAULT_SCENE_REPLACE_FIELDS))
    scene_never_copy = FIELD_NEVER_COPY | frozenset(cfg.get("never_copy_fields", ()))
    scene_replace_sentence = (
        "Sentence" in scene_replace_fields and "Sentence" not in scene_never_copy
    )

    parent_index = None
    slice_parent_index: SceneParentIndex | None = None
    if scene_dimension and parents_by_id:
        targets_with_gap = [
            t
            for t in scope
            if any(is_empty(t.get(f)) for f in scene_fill_fields)
            or (
                "Source" in scene_replace_fields
                and (is_blob_source(t.get("Source")) or is_empty(t.get("Source")))
            )
            or (scene_replace_sentence and bool((t.get("Sentence") or "").strip()))
        ]
        if targets_with_gap:
            sorted_pids = sorted(parents_by_id)
            candidate_pids: set[int] = set()
            for t in targets_with_gap:
                lo = bisect.bisect_left(sorted_pids, t.note_id - window_ms)
                hi = bisect.bisect_right(sorted_pids, t.note_id + window_ms)
                candidate_pids.update(sorted_pids[lo:hi])
            # Named references are indexed even when they sit outside every
            # target's window; the finder still requires containment.
            candidate_pids.update(reference_set & parents_by_id.keys())
            if progress is not None:
                progress("Indexing scene parents", 0, 1)
            if len(candidate_pids) < len(parents_by_id):
                index_parents = {pid: parents_by_id[pid] for pid in candidate_pids}
            else:
                index_parents = parents_by_id
            parent_index = SceneParentIndex.from_parents(index_parents, cache)
            has_slice_targets = scene_replace_sentence and any(
                (t.get("Sentence") or "").strip()
                and sound_files(t.get("Sentence Audio"))
                and not is_word_media(t.get("Sentence Audio"))
                for t in scope
            )
            if has_slice_targets:
                projected_parents = {
                    nid: replace(
                        parent,
                        fields={
                            **parent.fields,
                            "Sentence": strip_slice_speaker_markers(
                                norm_sentence_match(parent.get("Sentence"))
                            ),
                        },
                    )
                    for nid, parent in index_parents.items()
                }
                slice_parent_index = SceneParentIndex.from_parents(projected_parents, None)
            if progress is not None:
                progress("Indexing scene parents", 1, 1)

    total_targets = len(scope)
    for index, target in enumerate(scope, 1):
        if progress is not None and (index == 1 or index % 200 == 0 or index == total_targets):
            progress("Planning cards", index, total_targets)
        if optout in target.tags:
            reasons[target.note_id] = "opted-out"
            continue
        target_writes: list[PlannedWrite] = []
        # Inline subtitle readings (issue #9): show-specific reading in parens.
        # PreparedSources already detected them once (Q-P1); the fallback
        # recomputes for any record the snapshot scan did not store.
        if strip_inline_enabled:
            inline_cleaned, inline_anns = sources.inline.get(
                target.note_id
            ) or detect_inline_readings(target.get("Sentence") or "")
        else:
            inline_cleaned, inline_anns = target.get("Sentence") or "", []
        kept_anns = _without_tested_word_annotations(
            inline_anns, _placeable_bold_candidates(target)
        )
        if len(kept_anns) != len(inline_anns):
            # The tested word's own annotation stays in the sentence, so the
            # cleaned fallback text must keep it too (Q-D3).
            inline_cleaned = target.get("Sentence") or ""
        inline_anns = kept_anns
        scene_writes, reason = [], None
        # A shared-audio sibling whose full block still contains/extends this
        # card's sentence (or is the selected source with an updated layout)
        # still owes an expansion (QUALITY Q-A2 / Q-D16).
        shared_matches = (
            _shared_audio_matches(
                target,
                audio_parents,
                window_ms=window_ms,
                min_len=min_len,
                repair_rules=repair_rules,
                strip_inline_enabled=strip_inline_enabled,
                preferred_source_ids=preferred_source_ids,
                neighbour_set=neighbour_set,
                key_cache=key_cache,
                layout_cache=layout_cache,
                reference_source_ids=reference_set,
            )
            if scene_dimension
            else []
        )
        skipped_expansion = bool(shared_matches) or (
            _shared_audio_parent(target, audio_parents) is not None
        )
        has_scene_gap = scene_dimension and (
            any(is_empty(target.get(f)) for f in scene_fill_fields)
            or (
                "Source" in scene_replace_fields
                and (is_blob_source(target.get("Source")) or is_empty(target.get("Source")))
            )
            or skipped_expansion
        )
        # Incomplete cards (missing audio/picture/ruby/translation or blob Source)
        # and cards whose audio came from a sibling but whose sentence was
        # skipped find their scene parent in creation order (session clustering).
        # Other complete cards already have their own audio/sentence and are
        # anchors/sources: they are NEVER overwritten by another scene.
        if has_scene_gap:
            matches = find_scene_parents(
                target,
                parents_by_id,
                window_ms,
                min_len,
                cache,
                index=parent_index,
                include_ids=reference_set,
            )
            if shared_matches:
                by_parent = {m.parent.note_id: m for m in matches}
                for sm in shared_matches:
                    existing_m = by_parent.get(sm.parent.note_id)
                    if existing_m is None or sm.layout_differs:
                        by_parent[sm.parent.note_id] = sm
                matches = list(by_parent.values())
            scene_writes, reason = _scene_writes_for(
                target,
                matches,
                cfg,
                ruby_regeneration_available=furigana_tier and furigana_generator is not None,
                cache=cache,
                morph_tokenizer=morph_tokenizer,
                preferred_source_ids=preferred_source_ids,
                neighbour_set=neighbour_set,
                layout_cache=layout_cache,
                reference_source_ids=reference_set,
            )
            if not scene_writes and reason == "no-parent-that-fills":
                recovered, _recovered_reason = _word_recovered_scene_writes(
                    target,
                    episodes,
                    cfg,
                    cache=cache,
                    window_ms=window_ms,
                    morph_tokenizer=morph_tokenizer,
                )
                if recovered:
                    scene_writes, reason = recovered, None
                else:
                    target_key = key_by_id.get(target.note_id)
                    same_word_group = groups.get(target_key, []) if target_key is not None else []
                    same_word_matches = _same_word_scene_matches(
                        target,
                        same_word_group,
                        window_ms=window_ms,
                        min_len=min_len,
                        cache=cache,
                        morph_tokenizer=morph_tokenizer,
                    )
                    if same_word_matches:
                        scene_writes, reason = _scene_writes_for(
                            target,
                            same_word_matches,
                            cfg,
                            ruby_regeneration_available=furigana_tier
                            and furigana_generator is not None,
                            cache=cache,
                            morph_tokenizer=morph_tokenizer,
                            preferred_source_ids=preferred_source_ids,
                            neighbour_set=neighbour_set,
                            layout_cache=layout_cache,
                            reference_source_ids=reference_set,
                        )
            if reason:
                reasons[target.note_id] = reason
        if (
            scene_dimension
            and scene_replace_sentence
            and not any(w.field == "Sentence" and w.default_checked for w in scene_writes)
        ):
            slice_writes, slice_warning = _slice_formatting_writes_for(
                target,
                parents_by_id,
                cfg,
                window_ms=window_ms,
                min_len=min_len,
                repair_rules=repair_rules,
                cache=cache,
                morph_tokenizer=morph_tokenizer,
                parent_index=parent_index,
                preferred_source_ids=preferred_source_ids,
                ruby_regeneration_available=furigana_tier and furigana_generator is not None,
                slice_parent_index=slice_parent_index,
                include_ids=reference_set,
            )
            if slice_writes:
                scene_writes.extend(slice_writes)
            if slice_warning is not None:
                expr = target.get("Expression") or "(sentence card)"
                warnings.append(f"note {target.note_id} ({expr}): {slice_warning}")
        # Sentence Audio is fill-only (QUALITY Q-D1): a card that already has its
        # own audio is a scene unit and is never overwritten.
        for w in scene_writes:
            if w.source_note_id:
                parent_usage[w.source_note_id] = parent_usage.get(w.source_note_id, 0) + 1
            if media_exists is not None and w.op == OP_FILL:
                refs = [*sound_files(w.new_value), *image_files(w.new_value)]
                if refs and not all(media_exists(f) for f in refs):
                    warnings.append(
                        f"drop fill note:{w.note_id} field:{w.field} missing media {refs}"
                    )
                    continue
            target_writes.append(w)
        # Word-level fills apply to every scoped note with word gaps.
        scene_flags = {
            badge
            for w in target_writes
            for badge in w.badges
            if badge in ("divergent-parents", "far-from-source")
        }
        if scene_flags:
            expr = target.get("Expression") or "(sentence card)"
            why = (
                "scene sources disagree"
                if "divergent-parents" in scene_flags
                else "scene source is far away in time"
            )
            warnings.append(f"note {target.note_id} ({expr}): {why} — rows left unchecked")
        key = key_by_id.get(target.note_id)
        if key is not None:
            group = groups.get(key, [])
            if len(group) > 1:
                winners = winners_by_key.get(key)
                if winners is None:
                    winners = word_source_winners(group, cfg.get("word_fill_fields", ()))
                    winners_by_key[key] = winners
                target_writes.extend(_word_writes_for(target, group, cfg, winners))
                duplicate_definition = _duplicate_definition_write(target, group, cfg)
                if duplicate_definition is not None:
                    target_writes.append(duplicate_definition)
        if not any(w.field == "reading" for w in target_writes):
            self_reading = _self_reading_write(target, cfg)
            if self_reading is not None:
                target_writes.append(self_reading)
        # Empty-glossary shells (Yomitan `<ol></ol>`) render as nothing and are
        # cleared; the plain Definition field itself is filled only by the
        # duplicate rule above, never by the generic sibling fill.
        target_writes.extend(
            _empty_glossary_writes(
                target, cfg, {w.field for w in target_writes if w.default_checked}
            )
        )
        # Definition edge breaks (owner ask 2026-11-29): a stray blank line at
        # the start or end of Definition is markup-only noise. Runs after the
        # empty-glossary clear so a shell is cleared once, never trimmed too.
        target_writes.extend(
            _definition_break_writes(target, {w.field for w in target_writes if w.default_checked})
        )
        # Expression spelling repair (dimension 4, self-oracled). Deferred
        # while a word-level write is queued: those values come from the old
        # spelling's word group, and the rewrite must not land in the same
        # run as them (F2 risk 4).
        if expression_tier and not any(w.field in word_fields for w in target_writes):
            repair_expr_write, repair_expr_reason, repair_expr_detail = _expression_repair_for(
                target, morph_tokenizer
            )
            if repair_expr_write is not None:
                target_writes.append(repair_expr_write)
            else:
                # Sentence-shaped Expression (Q-D12): the furigana-oracle
                # paths own word-like expressions; when they produce no
                # write, the speaker-paren rewrite may still be owed.
                paren_write, paren_reason, paren_detail = _expression_paren_repair_for(
                    target, repair_rules, morph_tokenizer
                )
                if paren_write is not None:
                    target_writes.append(paren_write)
                else:
                    if repair_expr_reason is not None:
                        reason, detail = repair_expr_reason, repair_expr_detail
                    else:
                        reason, detail = paren_reason, paren_detail
                    if reason is not None:
                        expr_label = target.get("Expression") or "(sentence card)"
                        warnings.append(
                            f"note {target.note_id} ({expr_label}): expression repair"
                            f" skipped — {detail}"
                        )
                        if not target_writes and target.note_id not in reasons:
                            reasons[target.note_id] = reason
        # Markup-only bold repair and subtitle-noise repair when no checked
        # scene expansion already owns Sentence.
        can_override_ruby = furigana_tier and furigana_generator is not None
        target_repair_rules = repair_rules
        if inline_anns and can_override_ruby and "strip-inline-readings" not in target_repair_rules:
            target_repair_rules = target_repair_rules + ("strip-inline-readings",)
        elif not can_override_ruby:
            target_repair_rules = non_inline_rules
        _append_local_sentence_writes(
            target,
            target_writes,
            target_repair_rules,
            reasons,
            warnings,
            morph_tokenizer=morph_tokenizer,
            batch_bold_inflected=bold_inflected,
            skip_bold=False,
        )
        # The ruby must describe the Sentence this card ends up with: drop a
        # checked ruby copied from another card's line *before* the ruby
        # repair / regeneration steps, so the field is either cleaned or
        # correctly regenerated rather than carrying the wrong text.
        target_writes = _drop_rubies_that_do_not_describe_the_sentence(target, target_writes)
        exp_write = next(
            (
                w
                for w in target_writes
                if w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE and w.default_checked
            ),
            None,
        )
        had_checked_expansion = exp_write is not None
        effective_sentence = next(
            (w.new_value for w in target_writes if w.field == "Sentence" and w.default_checked),
            target.get("Sentence") or "",
        )
        # Determine active inline annotations for the post-write Sentence:
        # if a checked scene expansion copied & stripped a parent containing
        # inline readings, those parent annotations govern the ruby override.
        active_anns: list[dict] = []
        if exp_write is not None:
            if (
                strip_inline_enabled
                and "expanded-strip-inline-readings" in exp_write.badges
                and exp_write.source_note_id is not None
                and exp_write.source_note_id in by_id
            ):
                _parent_sentence = by_id[exp_write.source_note_id].get("Sentence") or ""
                _cleaned, active_anns = sources.inline.get(
                    exp_write.source_note_id
                ) or detect_inline_readings(_parent_sentence)
                active_anns = _without_tested_word_annotations(
                    active_anns, _placeable_bold_candidates(target)
                )
        else:
            active_anns = inline_anns

        sentence_changed = any(w.field == "Sentence" and w.default_checked for w in target_writes)
        # The ruby field carries the same subtitle arrows (owner report
        # 2026-11-16): clean it too, unless a checked write already targets it,
        # an inline-reading override needs regeneration, or a Sentence write
        # changed Sentence to text this ruby no longer describes.
        if (
            repair_rules
            and not active_anns
            and not any(w.field == FURIGANA_FIELD and w.default_checked for w in target_writes)
        ):
            ruby_write, _ruby_reason, _ruby_detail = _ruby_repair_write(target, repair_rules)
            if ruby_write is not None and (
                not sentence_changed
                or not effective_sentence.strip()
                or furigana_base_matches(ruby_write.new_value, effective_sentence)
            ):
                target_writes.append(ruby_write)
        # Inline subtitle readings (issue #9): strip the annotation when not
        # already stripped by bold/expansion, so the furigana tier generates
        # from the cleaned sentence.
        if inline_anns and exp_write is None:
            if not can_override_ruby:
                reasons[target.note_id] = "inline-reading-no-ruby"
            elif not any(w.field == "Sentence" and w.default_checked for w in target_writes):
                ir_write, _ir_reason, _ir_detail = _sentence_repair_write(
                    target, ("strip-inline-readings",)
                )
                if ir_write is not None:
                    target_writes.append(ir_write)

        # Furigana regeneration (dimension 3). Runs after any queued
        # Sentence write — the ruby layer must match the text the plan
        # leaves behind (BULK_FIX.md ordering). Only when no other
        # Sentence (furigana) write is queued: a scene fill owns the field.
        if furigana_tier:
            if furigana_generator is None:
                if "furigana-generator-unavailable" not in warned:
                    warned.add("furigana-generator-unavailable")
                    warnings.append(
                        "batch_regenerate_furigana is on but no furigana generator"
                        " is available (Japanese Support unreachable) — dimension"
                        " skipped"
                    )
            elif not any(w.field == FURIGANA_FIELD and w.default_checked for w in target_writes):
                furigana_write, furigana_reason, furigana_detail = _furigana_write_for(
                    target,
                    furigana_generator,
                    target_writes,
                    allow_override=bool(active_anns),
                )
                if furigana_write is not None:
                    target_writes.append(furigana_write)
                elif furigana_reason is not None:
                    expr = target.get("Expression") or "(sentence card)"
                    warnings.append(
                        f"note {target.note_id} ({expr}): furigana regeneration"
                        f" skipped — {furigana_detail}"
                    )
        # Inline subtitle readings (issue #9): atomicity — a sentence strip
        # only lands when the ruby carries the overridden reading.
        if active_anns:
            effective_after_sentence = next(
                (w.new_value for w in target_writes if w.field == "Sentence" and w.default_checked),
                inline_cleaned,
            )
            fw = next(
                (w for w in target_writes if w.field == FURIGANA_FIELD and w.default_checked), None
            )
            new_ruby = (
                override_furigana_reading(fw.new_value, effective_after_sentence, active_anns)
                if fw is not None
                else None
            )
            if fw is None or new_ruby is None:
                # Roll back the inline-reading strip cleanly while keeping
                # non-inline repairs (e.g. bold or arrows) alive.
                stripped_sentence = any(
                    w.field == "Sentence" and "strip-inline-readings" in w.badges
                    for w in target_writes
                )
                stripped_expansion = (
                    exp_write is not None and "expanded-strip-inline-readings" in exp_write.badges
                )
                if stripped_sentence:
                    target_writes = [
                        w
                        for w in target_writes
                        if not (w.field == "Sentence" and "strip-inline-readings" in w.badges)
                        and w.op != OP_REGENERATE_FURIGANA
                    ]
                    if non_inline_rules or not any(
                        w.field == "Sentence" and w.default_checked for w in target_writes
                    ):
                        _append_local_sentence_writes(
                            target,
                            target_writes,
                            non_inline_rules,
                            reasons,
                            warnings,
                            morph_tokenizer=morph_tokenizer,
                            batch_bold_inflected=bold_inflected,
                            skip_bold=False,
                        )
                elif stripped_expansion and exp_write is not None:
                    # Parent had inline readings that we stripped on expansion,
                    # but ruby override failed: demote expansion and its paired
                    # fills so the parent's inline reading isn't lost.
                    target_writes = [
                        w
                        if w is not exp_write
                        and not (
                            w.field in {FURIGANA_FIELD, "Sentence Audio"}
                            and w.source_note_id == exp_write.source_note_id
                        )
                        else replace(
                            w,
                            default_checked=False,
                            badges=(*w.badges, "inline-reading-no-ruby"),
                        )
                        for w in target_writes
                        if w.op != OP_REGENERATE_FURIGANA
                    ]
                else:
                    target_writes = [w for w in target_writes if w.op != OP_REGENERATE_FURIGANA]
                reasons[target.note_id] = "inline-reading-no-ruby"
                if target_writes:
                    expr_label = target.get("Expression") or "(sentence card)"
                    warnings.append(
                        f"note {target.note_id} ({expr_label}): inline reading kept"
                        " — could not override furigana"
                    )
            else:
                current_ruby = target.get(FURIGANA_FIELD) or ""
                if new_ruby == current_ruby and fw.op == OP_REGENERATE_FURIGANA:
                    target_writes = [w for w in target_writes if w is not fw]
                else:
                    added_badges = (
                        (*fw.badges, "ruby-reading-overridden")
                        if (new_ruby != fw.new_value or fw.op == OP_REGENERATE_FURIGANA)
                        and "ruby-reading-overridden" not in fw.badges
                        else fw.badges
                    )
                    target_writes = [
                        (replace(w, new_value=new_ruby, badges=added_badges) if w is fw else w)
                        for w in target_writes
                    ]

        target_writes = _demote_completion_with_stale_ruby(target, target_writes)
        if (
            had_checked_expansion
            and not any(
                w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE and w.default_checked
                for w in target_writes
            )
            and repair_rules
            and not any(w.field == FURIGANA_FIELD and w.default_checked for w in target_writes)
        ):
            ruby_write, _ruby_reason, _ruby_detail = _ruby_repair_write(target, repair_rules)
            if ruby_write is not None:
                target_writes.append(ruby_write)
        # Last, whatever produced the writes above: the sentence this plan
        # leaves behind keeps exactly one bold on a provable tested word, or
        # the offending write is held back (Q-D3 final-sentence invariant).
        target_writes, bold_held_reason, bold_held_label = _ensure_bold_survives_final_sentence(
            target, target_writes, morph_tokenizer=morph_tokenizer
        )
        if bold_held_reason is not None:
            warnings.append(
                f"note {target.note_id} ({bold_held_label}): sentence write held back"
                " — it would leave the tested word without its bold"
            )
            reasons[target.note_id] = bold_held_reason
        # Tags: union of the target's tags with every contributing source's.
        tags_write = _tags_write_for(target, target_writes, by_id, cfg)
        if tags_write is not None:
            target_writes.append(tags_write)
        # A guarded (unchecked) row never applies; when a checked write now
        # covers the same field, the guarded row would only fight it at apply
        # time (one field, two rows, one of them dead). Drop it — its reason
        # stays in the plan's warnings/reasons.
        applied_fields = {w.field for w in target_writes if w.default_checked}
        if applied_fields:
            target_writes = [
                w
                for w in target_writes
                if w.default_checked
                or w.field not in applied_fields
                # A guarded expansion never applies by default, but it must
                # stay proposed (Q-A10/Q-A11) even when a checked write
                # covers the same field — otherwise the checked bold would
                # silently swallow it (issue #17).
                or (w.op == OP_EXPAND_SENTENCE and not w.default_checked)
            ]
        if target.note_id in neighbour_set and target_writes:
            target_writes = [
                replace(w, badges=(*w.badges, "scene-neighbour"))
                if "scene-neighbour" not in w.badges
                else w
                for w in target_writes
            ]
        if target.note_id in word_duplicate_set and target_writes:
            target_writes = [
                replace(w, badges=(*w.badges, "word-duplicate"))
                if "word-duplicate" not in w.badges
                else w
                for w in target_writes
            ]
        if not target_writes and target.note_id not in reasons:
            reasons[target.note_id] = "nothing-to-fill"
        if target_writes:
            reasons.pop(target.note_id, None)
        writes.extend(target_writes)

    if progress is not None and total_targets:
        progress("Planning cards", total_targets, total_targets)
    for parent_id, uses in parent_usage.items():
        if uses > 20:
            warnings.append(f"parent {parent_id} fills {uses} rows — verify manually")

    writes.sort(key=lambda w: (w.note_id, w.field, w.op))
    # De-duplicate identical (note, field, new_value) rows (scene + word
    # matchers can agree on the same fill).
    deduped: list[PlannedWrite] = []
    seen: set[tuple] = set()
    for w in writes:
        k = (w.note_id, w.field, w.op, w.new_value)
        if k in seen:
            continue
        seen.add(k)
        deduped.append(w)
    return Plan(version=PLAN_VERSION, writes=tuple(deduped), reasons=reasons, warnings=warnings)
