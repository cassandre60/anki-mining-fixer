"""Markdown report rendering for a plan run.

Pure module: no anki/aqt imports.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .batch import reason_text
from .fieldconfig import image_files, sound_files
from .matching import NoteRecord
from .normalize import strip_renderable
from .plan import (
    ACTIONABLE_CATEGORIES,
    INFORMATIONAL_CATEGORIES,
    OP_ADD_TAGS,
    OP_BOLD_CLOZE_WORD,
    OP_EXPAND_SENTENCE,
    OP_FILL,
    OP_REGENERATE_FURIGANA,
    OP_REPAIR_EXPRESSION,
    OP_REPAIR_SENTENCE,
    OP_REPLACE_SOURCE,
    OP_STRIP_EMPTY_GLOSSARY,
    OP_TRIM_DEFINITION_BREAKS,
    DetectionReport,
    Plan,
    PlannedWrite,
)

__all__ = [
    "DETECTION_LABELS",
    "GLANCE_LIMIT",
    "OP_LABELS",
    "OP_NOUNS",
    "apply_result_lines",
    "apply_result_tooltip",
    "badge_explanation",
    "change_lines",
    "change_lines_with_notes",
    "change_summary",
    "detection_breakdown",
    "detection_lines",
    "detection_lines_with_notes",
    "detection_list_heading",
    "detection_title",
    "field_label",
    "guard_reason",
    "op_breakdown",
    "plain_problem",
    "print_problems",
    "render_batch_summary",
    "render_detection_summary",
    "render_markdown",
    "safety_label",
]

OP_LABELS = {
    OP_FILL: "fill",
    OP_REPLACE_SOURCE: "replace the asbplayer link",
    OP_EXPAND_SENTENCE: "expand to scene sentence",
    OP_BOLD_CLOZE_WORD: "bold markup (text unchanged)",
    OP_REPAIR_SENTENCE: "repair subtitle noise",
    OP_REGENERATE_FURIGANA: "regenerate furigana",
    OP_REPAIR_EXPRESSION: "repair Expression spelling",
    OP_STRIP_EMPTY_GLOSSARY: "clear empty definition",
    OP_TRIM_DEFINITION_BREAKS: "trim definition line breaks (text unchanged)",
    OP_ADD_TAGS: "add tags (never removes)",
}

# Human-readable badge explanations, one line each.  Shown as tooltips in the
# preview dialog and included in the detail pane for the selected row.
_BADGE_EXPLANATIONS: dict[str, str] = {
    # Bold repair
    "bold-added-to-cloze-word": "Bold wrapped around the mined cloze body",
    "bold-added-to-expression": "Bold placed on the Expression (cloze body was missing or junk)",
    "bold-added-to-surface-form": "Bold placed on the subtitle surface form of the word",
    "bold-added-to-reading-form": "Bold placed on the reading-derived form of the word",
    "bold-added-to-kana-mix": "Bold placed on a mixed-kana form of the word",
    "bold-added-to-inflected-form": "Bold placed on an inflected form found by MeCab",
    "bold-normalized-to-one": "Multiple bold runs in the sentence merged to one",
    "bold-trimmed-punctuation": "Punctuation moved outside the bold span",
    "bold-retargeted-to-cloze-word": "Parent's bold replaced with the child's tested word",
    "bold-retargeted-to-expression": (
        "Expansion anchored on the card's Expression (no cloze-body stored); "
        "the parent's bold is retargeted to the card's word"
    ),
    "stale-parent-bold": (
        "Expansion kept the parent's bold — could not retarget to this card's word"
    ),
    "parent-bold-removed": "Parent's bold removed (this card's word was not in the sentence)",
    "bold-ensured": "Final check placed the single bold on the tested word",
    "bold-anchor-lost": ("Sentence write held back — it would remove the tested word or its bold"),
    # Scene expansion
    "expands-sentence": "The sentence was completed from a card from the same scene",
    "expansion-guard": "This sentence change needs a check before applying",
    "fragment-kept-in-cloze": "The card's original text is still kept elsewhere on the card",
    "fragment-kept-in-scene": "The card's original text is contained in the completed sentence",
    "ports-scene-formatting": "Line-break layout copied from a same-scene card",
    "slice-formatting-ported": (
        "Overlapping sentence layout copied from a longer same-scene card"
        " (this card keeps its own audio)"
    ),
    "fragment-not-recoverable": "Applying this would lose the card's current text",
    "cloze-anchor-not-unique": "The tested word appears more than once in the completed sentence",
    "paired-with-expansion": (
        "This change depends on a sentence change that needs a check — both wait together"
    ),
    # Scene source confidence
    "divergent-parents": (
        "Other cards from this scene disagree about the audio or sentence — check by hand"
    ),
    "far-from-source": "The source card is far away in time — it may be a different scene",
    "explicit-reference": "Source card was named explicitly as the reference for this fix",
    "corroborated-against-divergence": "Multiple scene groups but sentences agree — corroborated",
    "same-scene-tighter-clip": "Corroborated via a tighter clip within the same scene",
    "interior-span": "Parent's sentence is an interior span (boundary mismatch possible)",
    "scene-block-parent": "Value sourced from a scene-block parent",
    # Furigana
    "replaces-fragment-furigana": "Furigana replaced from the scene parent's ruby",
    "ruby-will-be-regenerated": "Ruby annotation will be regenerated after the sentence write",
    "stale-fragment-furigana-risk": "The furigana would no longer match the sentence",
    "scene-furigana": "Furigana filled from the scene parent",
    "furigana-regenerated": "Furigana regenerated by the reading engine",
    "after-sentence-write": "Furigana regenerated from the sentence this run writes",
    "ruby": "Furigana field repaired by subtitle-noise rules",
    # Sentence recovery & repair
    "recovered-sentence": "Sentence recovered from word-group siblings",
    "word-in-sentence": "Tested word confirmed present in the recovered sentence",
    # Expression repair
    "expression-repaired-from-furigana": "Expression spelling corrected from the furigana base",
    "expression-normalized-to-lemma": (
        "Expression normalized to dictionary form from the furigana base"
    ),
    # Glossary
    "cleared-empty-glossary": "Empty definition shell cleared",
    "definition-from-newest-duplicate": (
        "Definition copied from the most recently mined duplicate card of this word"
    ),
    "trimmed-definition-line-breaks": (
        "Leading/trailing line breaks removed from the Definition field"
    ),
    # Tags
    "tags-union-never-removes": "Tags merged from sources — no tags were removed",
    # Source
    "replaces-blob-url": "Source field filled, replacing a blob URL",
    "fills-empty-source": "Source field filled from parent",
    # Word-level source provenance
    "dictionary-version-may-differ": "Value may come from a different dictionary version",
    "yomitan-gloss": "Value sourced from a Yomitan gloss",
    "single-source-user-authored": "Only one sibling source — user-authored content",
    "reading-derived-from-furigana": "Reading derived from note's own furigana",
    # Repair rules (applied to Sentence)
    "strip-arrows": "Continuation arrows stripped from line tails",
    "flatten-div-blocks": "HTML div blocks flattened to line breaks",
    "join-speaker-lines": "Speaker-prefixed lines joined",
    "strip-dash": "Stray horizontal bars stripped from the Sentence field",
    "strip-dash-variants": "Line-tail em/en dashes (— / – / ─) stripped",
    "strip-nbsp": "Non-breaking spaces (&nbsp;) stripped",
    "strip-inline-readings": "Inline reading annotations stripped from the Sentence",
    "expanded-strip-inline-readings": (
        "Inline reading annotations in the copied scene sentence were stripped"
    ),
    "ruby-reading-overridden": "Generated ruby reading overridden by an inline annotation",
    # Scope propagation (B12)
    "scene-neighbour": "Fixed because it was mined from the same subtitle line as a selected card",
    # Same-word duplicate cascade (Q-D18)
    "word-duplicate": (
        "Fixed because it is another mined card of the same word with an empty Definition"
    ),
    # Clean-run tagging (B12)
    "card-finished-clean": "The card has nothing left to fix — the run is finished with it",
}


def badge_explanation(badge: str) -> str:
    """Return a human-readable explanation for *badge*, or the badge itself."""
    # Static badges
    text = _BADGE_EXPLANATIONS.get(badge)
    if text is not None:
        return text
    # Dynamic badges: source-note:*, N-siblings-agree, added-gap:*, expanded-*
    if badge.startswith("source-note:"):
        return f"Value sourced from note {badge.split(':', 1)[1]}"
    if badge.endswith("-siblings-agree"):
        n = badge.split("-", 1)[0]
        return f"{n} sibling cards agree on this value"
    if badge.startswith("added-gap:"):
        return f"Source is {badge.split(':', 1)[1]} away in time"
    if badge.startswith("expanded-"):
        rule = badge[len("expanded-") :]
        rule_text = _BADGE_EXPLANATIONS.get(rule, rule.replace("-", " "))
        return f"Repair rule applied after expansion: {rule_text.lower()}"
    return badge


_GUARD_BADGES: tuple[str, ...] = (
    "divergent-parents",
    "far-from-source",
    "fragment-not-recoverable",
    "cloze-anchor-not-unique",
    "stale-fragment-furigana-risk",
    "paired-with-expansion",
    "expansion-guard",
)


def guard_reason(write: PlannedWrite, cfg: dict | None = None) -> str:
    """Return a human-readable explanation for why a write is checked or unchecked by default."""
    if write.default_checked:
        return "Checked by default"

    for badge in _GUARD_BADGES:
        if badge in write.badges:
            return f"Unchecked by default: {badge_explanation(badge)}"

    optin_fields = set(cfg.get("optin_fields", ["Notes"])) if cfg is not None else {"Notes"}
    if write.field in optin_fields:
        return f"Unchecked by default: {write.field} auto-check is disabled in configuration"
    if write.field == "Translation":
        return "Unchecked by default: Translation auto-check is disabled in configuration"
    if write.op == OP_REPLACE_SOURCE or write.field == "Source":
        return "Unchecked by default: Source replacement is disabled in configuration"
    if write.op == OP_EXPAND_SENTENCE:
        return "Unchecked by default: Sentence expansion is disabled in configuration"

    return "Unchecked by default: needs a check before applying"


#: Guard badge → the short reason shown in a list row. The full sentence lives
#: in ``guard_reason`` (the row's tooltip), so the list stays scannable.
_SHORT_GUARDS: dict[str, str] = {
    "divergent-parents": "source cards disagree",
    "far-from-source": "source card is far away",
    "fragment-not-recoverable": "the card's original text would be lost",
    "cloze-anchor-not-unique": "the word appears more than once",
    "stale-fragment-furigana-risk": "furigana would not match",
    "paired-with-expansion": "linked to a sentence change that needs a check",
    "expansion-guard": "sentence change needs a check",
}


def safety_label(write: PlannedWrite) -> str:
    """One word for the preview's safety column.

    ``ready`` means every guard passed and the row arrives checked; anything
    else says *why* a human should look, in the shortest form that still names
    the problem. The full sentence is the tooltip.
    """
    if write.default_checked:
        return "ready"
    for badge in _GUARD_BADGES:
        if badge in write.badges:
            return f"review: {_SHORT_GUARDS.get(badge, badge_explanation(badge).lower())}"
    return "off in settings"


# --- plain-language apply result -------------------------------------------
#
# The dialogs ask one question — "was my card fixed?" — and must answer it
# before saying anything else. The verification strings
# (``applier.verify_writes``, ``collection_io.preflight_fields``) stay in their
# precise internal shape for logs and tests; only ``plain_problem`` turns them
# into what a learner reads.

#: Internal field name → the plain word a learner recognises on the card.
_PLAIN_FIELDS = {
    "Sentence": "sentence",
    "Sentence (furigana)": "furigana",
    "Sentence Audio": "sentence audio",
    "Word Audio": "word audio",
    "Picture": "picture",
    "Translation": "translation",
    "Source": "source",
    "Expression": "expression",
    "Definition": "definition",
    "Extended definition": "extended definition",
    "Notes": "notes",
    "Pitch Accent": "pitch accent",
    "Frequency": "frequency",
    "reading": "reading",
    "furigana": "furigana",
}

_PROBLEM_VALUE = re.compile(r"^note (\d+) field (.+): value did not land$")
_PROBLEM_TAGS = re.compile(r"^note (\d+) tags: (.*)$")
_PROBLEM_BOLD = re.compile(r"^note (\d+) Sentence: (\d+) bold items.*$")
_PROBLEM_RUBY = re.compile(r"^note (\d+) Sentence \(furigana\): ruby does not match the sentence$")
_PROBLEM_MEDIA = re.compile(r"^note (\d+): media file\(s\) missing \[(.*)\]$")
_PROBLEM_FIELD = re.compile(r"^note (\d+): field “(.+)” is not on its note type$")
_PROBLEM_RESIDUAL = re.compile(
    r"^still (\d+) row\(s\) to write after \d+ passes — press Apply again$"
)


def _plain_field(field: str) -> str:
    return _PLAIN_FIELDS.get(field, field.lower())


def plain_problem(problem: str) -> str:
    """One internal verification string as a plain-language sentence.

    An unrecognised string is returned unchanged, so nothing is ever dropped
    silently. The sentence starts with a capital and names the card last.
    """
    match = _PROBLEM_VALUE.match(problem)
    if match:
        note_id, field = match.groups()
        return f"The {_plain_field(field)} change did not save (card {note_id})."
    match = _PROBLEM_TAGS.match(problem)
    if match:
        return f"The tags did not save as expected (card {match.group(1)})."
    match = _PROBLEM_BOLD.match(problem)
    if match:
        note_id, count = match.groups()
        return f"The sentence now has {count} bold parts; it should have one (card {note_id})."
    match = _PROBLEM_RUBY.match(problem)
    if match:
        return f"The furigana no longer matches the sentence (card {match.group(1)})."
    match = _PROBLEM_MEDIA.match(problem)
    if match:
        note_id, names = match.groups()
        return (
            f"A media file this card uses is missing from your collection: {names} "
            f"(card {note_id})."
        )
    match = _PROBLEM_FIELD.match(problem)
    if match:
        note_id, field = match.groups()
        return f"Your note type has no field named “{field}” (card {note_id})."
    match = _PROBLEM_RESIDUAL.match(problem)
    if match:
        count = int(match.group(1))
        return (
            f"{_plain_count(count, 'change')} still "
            f"{'needs' if count == 1 else 'need'} a second run — press Fix again."
        )
    if problem == "nothing was written":
        return "Nothing was changed."
    if problem.startswith("backup failed"):
        return "Nothing was changed — the safety backup failed."
    return problem


def _plain_count(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular}" if n == 1 else f"{n} {plural or singular + 's'}"


def _fixed_headline(modified: int, writes: int) -> str:
    return f"Fixed {_plain_count(modified, 'card')} · {_plain_count(writes, 'change')}"


def apply_result_lines(
    *,
    modified: int,
    writes: int,
    problems: Sequence[str] = (),
    skipped: int = 0,
) -> list[str]:
    """The apply result, outcome first, in plain language.

    The first line answers the user's question — *was my card fixed?* — and
    only then comes the caveat or the skipped note. Internal strings become
    plain sentences through :func:`plain_problem`.

    ``modified`` is how many cards were actually written; ``writes`` how many
    field changes; ``problems`` the verification strings; ``skipped`` how many
    cards changed since the preview and were left untouched.
    """
    problems = list(problems)
    wrote = modified > 0 or writes > 0
    lines: list[str] = [
        _fixed_headline(modified, writes) + "." if wrote else "Nothing was changed."
    ]
    if problems:
        if wrote:
            needs = "needs" if len(problems) == 1 else "need"
            lines.append(f"But {_plain_count(len(problems), 'thing')} still {needs} a look:")
        lines.extend("• " + plain_problem(problem) for problem in problems[:5])
        if len(problems) > 5:
            lines.append(f"... and {len(problems) - 5} more.")
    if skipped:
        was = "was" if skipped == 1 else "were"
        them = "it" if skipped == 1 else "them"
        lines.append(
            f"{_plain_count(skipped, 'card')} {was} edited since the preview, "
            f"so {them} {'was' if skipped == 1 else 'were'} left alone."
        )
    if wrote:
        lines.append("Undo: Tools → “Mining Fixer: undo last run”.")
    return lines


def print_problems(problems: Sequence[str]) -> None:
    """Post-write problems to the debug console, one plain line per problem.

    A landed fix is confirmed with a quiet tooltip, never a modal (owner
    decision 2026-12-15): the problems stay recorded here instead of
    interrupting the review, and the Reviewer chip carries the caveat.
    """
    for problem in problems:
        print(f"Mining Fixer: {plain_problem(problem)}")


def apply_result_tooltip(modified: int, writes: int) -> str:
    """The quiet success message: never a dialog when nothing is wrong."""
    return (
        f"Mining Fixer: fixed {_plain_count(modified, 'card')} · "
        f"{_plain_count(writes, 'change')} · undo in Tools."
    )


#: Op → (one, many) for the headline breakdown ("9 fills · 2 sentences completed").
OP_NOUNS = {
    OP_FILL: ("fill", "fills"),
    OP_REPLACE_SOURCE: ("source replaced", "sources replaced"),
    OP_EXPAND_SENTENCE: ("sentence completed", "sentences completed"),
    OP_BOLD_CLOZE_WORD: ("bold fixed", "bolds fixed"),
    OP_REPAIR_SENTENCE: ("sentence cleaned", "sentences cleaned"),
    OP_REGENERATE_FURIGANA: ("furigana rebuilt", "furigana rebuilt"),
    OP_REPAIR_EXPRESSION: ("expression corrected", "expressions corrected"),
    OP_STRIP_EMPTY_GLOSSARY: ("empty definition cleared", "empty definitions cleared"),
    OP_TRIM_DEFINITION_BREAKS: ("definition break trimmed", "definition breaks trimmed"),
    OP_ADD_TAGS: ("tag update", "tag updates"),
}


def op_breakdown(selection) -> str:
    """What a run does, by dimension, in human words with correct plurals."""
    parts = []
    for op, count in selection.count_by_op().items():
        one, many = OP_NOUNS.get(op, (op, op))
        parts.append(f"{count} {one if count == 1 else many}")
    return " · ".join(parts)


#: Rows a capped list shows before pointing at the full report — one knob for
#: the batch window's glance lists so neither grows with the selection.
GLANCE_LIMIT = 40


def change_lines(
    selection,
    records: dict[int, NoteRecord],
    limit: int = GLANCE_LIMIT,
) -> list[str]:
    """The glimpse lines of :func:`change_lines_with_notes`, without the ids."""
    return [line for _note_id, line in change_lines_with_notes(selection, records, limit)]


def change_lines_with_notes(
    selection,
    records: dict[int, NoteRecord],
    limit: int = GLANCE_LIMIT,
) -> list[tuple[int | None, str]]:
    """One glimpse line per changed note: the word, what changes, and for the
    sentence rewrites a short before → after sample.

    Built for the batch window's "planned changes" list — labels and a
    sample, never full field values; the report has the complete page. The
    risky dimensions (sentence expansion, subtitle repair) get the sample so
    soundness is checkable at a glance; ruby markup and markup-only bold
    stay label-only because their values are noise.

    Each line travels with its note id so a click on the row can open that
    card; the trailing "… and N more" line carries ``None`` because it
    stands for notes the glance list does not show.
    """
    by_note: dict[int, list] = {}
    for write in selection.rows:
        by_note.setdefault(write.note_id, []).append(write)

    entries: list[tuple[int | None, str]] = []
    for note_id, writes in list(by_note.items())[:limit]:
        record = records.get(note_id)
        word = record.get("Expression") if record is not None else ""
        labels = []
        for write in writes:
            label = field_label(write)
            if write.op in (OP_EXPAND_SENTENCE, OP_REPAIR_SENTENCE):
                label += f" ({_plain(write.old_value, 40)} → {_plain(write.new_value, 60)})"
            labels.append(label)
        prefix = word if word else f"note {note_id}"
        entries.append((note_id, f"{prefix} — {' · '.join(labels)}"))
    if len(by_note) > limit:
        entries.append(
            (
                None,
                f"… and {len(by_note) - limit} more note(s) — the report has the full list",
            )
        )
    return entries


#: Plain-language labels for detection categories (``plan.DETECTION_CATEGORIES``).
DETECTION_LABELS = {
    "missing-scene-field": "missing scene fields",
    "blob-or-missing-source": "blob/missing source",
    "word-audio-scene": "word audio in scene field",
    "empty-word-field": "empty word fields",
    "bold": "bold missing or wrong",
    "sentence-noise": "sentence cleanup needed",
    "inline-reading": "inline readings",
    "slice-layout": "cleaner layout in a longer scene card",
    "ruby-mismatch": "furigana mismatch",
    "expression-mismatch": "expression spelling",
    "definition-shell": "empty definition shells",
    "definition-breaks": "definition edge breaks",
    "blank-definition": "blank definition",
}


def detection_breakdown(
    report: DetectionReport,
    categories: tuple[str, ...] = ACTIONABLE_CATEGORIES,
) -> str:
    """Detected issues by category, in human words, detection order."""
    parts = []
    for category in categories:
        count = report.category_counts.get(category, 0)
        if count:
            parts.append(f"{count} {DETECTION_LABELS.get(category, category)}")
    return " · ".join(parts)


def detection_title(report: DetectionReport, *, fix_neighbours: bool = True) -> str:
    """Batch-dialog headline, consistent with both actionable and sibling-gap flags.

    ``cards_with_issues`` counts ACTIONABLE flags only, while ``any_flagged``
    includes informational gaps (``empty-word-field``, ``blank-definition``,
    ``blob-or-missing-source``, ``word-audio-scene`` — fixable only when a
    sibling/source carries the value). Saying "No issues detected" when
    ``any_flagged > 0`` contradicted the list right underneath it (owner
    report 2026-12-17, 殺気 screenshot).
    """
    if report.cards_with_issues:
        noun = "card" if report.cards_with_issues == 1 else "cards"
        return f"{report.cards_with_issues} {noun} with detected issues"
    if report.any_flagged:
        # Detection checks each card's own fields only (Q-C13), so "no
        # detected fixes" would overclaim: the flagged fields may be
        # fixable from a sibling/source at Fix time.
        noun = "card" if report.any_flagged == 1 else "cards"
        verb = "needs" if report.any_flagged == 1 else "need"
        base = f"No own-field issues detected — {report.any_flagged} {noun} {verb} a sibling"
        if fix_neighbours:
            return f"{base}; Fix also checks same-line neighbours"
        return base
    # Detection covers the selected cards' own fields only (Q-C13): a clean
    # card can still receive a same-line layout port or fragment completion
    # when Fix runs the full scene plan. Never claim "no issues" unscoped.
    base = "No issues detected in the selected cards' own fields"
    if fix_neighbours:
        return f"{base} — Fix also checks same-line neighbours and scene matches"
    return f"{base} — Fix runs the full scene plan"


def detection_list_heading(report: DetectionReport) -> str:
    """Heading above the batch dialog's detected-card list."""
    if report.cards_with_issues:
        return "Detected issues — click a card to see it in the Browser"
    return "Also detected (needs a sibling) — click a card to see it in the Browser"


def detection_lines(
    report: DetectionReport,
    records: dict[int, NoteRecord],
    limit: int = GLANCE_LIMIT,
) -> list[str]:
    """The glimpse lines of :func:`detection_lines_with_notes`, without the ids."""
    return [line for _note_id, line in detection_lines_with_notes(report, records, limit)]


def detection_lines_with_notes(
    report: DetectionReport,
    records: dict[int, NoteRecord],
    limit: int = GLANCE_LIMIT,
) -> list[tuple[int | None, str]]:
    """One glimpse line per flagged note: the word and its detected issues.

    Same shape as :func:`change_lines_with_notes` so the batch window's
    click-to-open wiring is identical for detection rows.
    """
    entries: list[tuple[int | None, str]] = []
    for note_id, flags in list(report.flags_by_note.items())[:limit]:
        record = records.get(note_id)
        word = record.get("Expression") if record is not None else ""
        labels = " · ".join(DETECTION_LABELS.get(flag, flag) for flag in flags)
        prefix = word if word else f"note {note_id}"
        if flags == ("slice-layout",):
            entries.append(
                (
                    note_id,
                    f"{prefix} — detected in scene: {DETECTION_LABELS['slice-layout']}",
                )
            )
        elif "slice-layout" in flags:
            entries.append((note_id, f"{prefix} — detected: {labels}"))
        else:
            entries.append((note_id, f"{prefix} — detected in own fields: {labels}"))
    if len(report.flags_by_note) > limit:
        remaining = len(report.flags_by_note) - limit
        entries.append((None, f"… and {remaining} more note(s) — the report has the full list"))
    return entries


def render_detection_summary(
    report: DetectionReport,
    records: dict[int, NoteRecord],
    meta: dict,
    limit: int = 200,
) -> str:
    """One readable page: issues detected per card, before any solving.

    Detection is deliberately a superset (QUALITY Q-C13): on Fix the full
    plan runs and its report gives the exact outcome per card.
    """
    lines: list[str] = []
    lines.append("# Mining Fixer — detected issues (nothing was changed)")
    lines.append("")
    lines.append(f"- selected: {meta.get('scope', report.total)} note(s)")
    breakdown = detection_breakdown(report)
    lines.append(
        f"- with detected issues: {report.cards_with_issues} note(s)"
        + (f" — {breakdown}" if breakdown else "")
    )
    informational = detection_breakdown(report, INFORMATIONAL_CATEGORIES)
    if informational:
        lines.append(
            "- also detected in own fields (fixable only if a sibling/source"
            f" carries the value): {informational}"
        )
    clean = report.total - report.any_flagged - report.opted_out
    if clean:
        lines.append(f"- nothing detected in own fields: {clean} note(s)")
    if report.opted_out:
        lines.append(f"- opted out (never touched): {report.opted_out} note(s)")
    lines.append("")
    lines.append(
        "Detection covers each selected card's own fields only for own-field"
        " issues; it does not compare cards except for the bounded"
        " slice-layout check (a cleaner layout available in a longer"
        " same-scene card). Pressing Fix runs the full plan (scene matching,"
        " same-audio siblings, word fills, reading engine) and its report"
        " gives the exact outcome per card. A card clean here can therefore"
        " still change at Fix time (for example formatting ported from a"
        " same-line sibling), and a detected issue can turn out unfixable"
        " then — no scene parent, disagreeing sources."
    )
    lines.append("")
    lines.append("## Cards with detected issues")
    lines.append("")
    if not report.flags_by_note:
        lines.append("Nothing.")
    else:
        lines.append("| word | note | detected |")
        lines.append("|---|---|---|")
        for note_id, flags in list(report.flags_by_note.items())[:limit]:
            record = records.get(note_id)
            word = record.get("Expression") if record is not None else ""
            labels = " · ".join(DETECTION_LABELS.get(flag, flag) for flag in flags)
            lines.append(f"| {word or '—'} | {note_id} | {labels} |")
        if len(report.flags_by_note) > limit:
            lines.append("")
            lines.append(f"(showing the first {limit} of {len(report.flags_by_note)} notes)")
    lines.append("")
    return "\n".join(lines) + "\n"


def _plain(value: str, limit: int = 160) -> str:
    text = value or ""
    text = text.replace("\n", " ⏎ ")
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text.replace("|", "\\|")


def render_batch_summary(
    plan: Plan,
    records: dict[int, NoteRecord],
    selection,
    meta: dict,
    limit: int = 200,
) -> str:
    """One readable page: what changes, per card, and what was left alone.

    Written for a human skimming a bulk run, not for a machine: one row per
    note, human field labels, and the reasons listed in plain words. The
    per-field old → new detail stays in the plan JSON.
    """
    lines: list[str] = []
    lines.append("# Mining Fixer — preview (nothing was changed)")
    lines.append("")
    by_op = selection.count_by_op()
    filled = ", ".join(
        f"{count} {OP_LABELS.get(op, op)}" for op, count in by_op.items() if op != OP_ADD_TAGS
    )
    lines.append(f"- selected: {meta.get('scope', '?')} note(s)")
    lines.append(
        f"- will be fixed: {selection.field_notes} note(s)" + (f" — {filled}" if filled else "")
    )
    if selection.tag_only_notes:
        lines.append(f"- only tag updates: {selection.tag_only_notes} note(s)")
    lines.append(f"- unchanged: {selection.untouched} note(s)")
    lines.append(f"- left alone: {len(selection.left_alone)} note(s)")
    lines.append("")

    by_note: dict[int, list[str]] = {}
    for write in selection.rows:
        label = field_label(write)
        labels = by_note.setdefault(write.note_id, [])
        if label not in labels:
            labels.append(label)
    lines.append("## What will be fixed")
    lines.append("")
    if not by_note:
        lines.append("Nothing.")
    else:
        lines.append("| word | note | what changes |")
        lines.append("|---|---|---|")
        for note_id in list(by_note)[:limit]:
            record = records.get(note_id)
            word = record.get("Expression") if record is not None else ""
            lines.append(f"| {word or '—'} | {note_id} | {' · '.join(by_note[note_id])} |")
        if len(by_note) > limit:
            lines.append("")
            lines.append(f"(showing the first {limit} of {len(by_note)} notes)")
    lines.append("")

    if selection.left_alone:
        lines.append("## Left alone")
        lines.append("")
        lines.append("| word | note | why |")
        lines.append("|---|---|---|")
        for item in selection.left_alone[:limit]:
            record = records.get(item.note_id)
            word = record.get("Expression") if record is not None else ""
            lines.append(f"| {word or '—'} | {item.note_id} | {item.reason} |")
        lines.append("")
        lines.append("Nothing here needs a decision — these are simply untouched.")
    return "\n".join(lines) + "\n"


_LABELS_BY_FIELD = {
    "Sentence Audio": "scene audio",
    "Picture": "picture",
    "Translation": "translation",
    "Source": "timestamped source",
    "Sentence (furigana)": "furigana",
    "Expression": "expression",
    "Definition": "definition",
}


def field_label(write: PlannedWrite) -> str:
    """A human phrase for one planned write."""
    if write.op == OP_ADD_TAGS:
        added = " ".join(sorted(set(write.new_value.split()) - set(write.old_value.split())))
        return f"tags: {added}" if added else "tags"
    if write.op == OP_EXPAND_SENTENCE and write.field == "Sentence":
        return "full scene sentence"
    if write.op == OP_BOLD_CLOZE_WORD:
        return "bold on the tested word"
    if write.op == OP_REPAIR_SENTENCE:
        return "sentence noise repair"
    if write.op == OP_REGENERATE_FURIGANA:
        return "furigana regenerated"
    if write.op == OP_REPAIR_EXPRESSION:
        return f"Expression → {write.new_value}"
    if write.op == OP_STRIP_EMPTY_GLOSSARY:
        return "empty definition cleared"
    if write.op == OP_TRIM_DEFINITION_BREAKS:
        return "definition line breaks trimmed"
    return _LABELS_BY_FIELD.get(write.field, write.field)


#: Repair-rule badges → the short noun shown in the preview's change column.
_RULE_LABELS = {
    "strip-arrows": "arrows",
    "flatten-div-blocks": "line blocks",
    "join-speaker-lines": "speaker lines",
    "strip-dash": "stray dashes",
    "strip-nbsp": "non-breaking spaces",
    "normalize-parens": "speaker brackets",
    "strip-inline-readings": "inline readings",
}

#: Fill-field labels for the preview column (lower-case, user-facing).
_FILL_LABELS = {
    "Sentence": "sentence",
    "Translation": "translation",
    "Source": "source",
    "Expression": "expression",
    "Definition": "definition",
    "reading": "reading",
    "furigana": "furigana",
    "Pitch Accent": "pitch accent",
    "Frequency": "frequency",
    "Notes": "notes",
    "Sentence (furigana)": "furigana",
}


def _excerpt(value: str, limit: int = 60) -> str:
    """Plain-text rendering of a field value, whitespace collapsed and clipped."""
    text = " ".join(strip_renderable(value or "").split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def change_summary(write: PlannedWrite) -> str:
    """One scannable phrase: what this row does, never the raw field value.

    The preview table shows this in its change column; the exact old → new
    value stays in the row's tooltip and in the detail pane below the table.
    """
    if write.op == OP_ADD_TAGS:
        added = " ".join(sorted(set(write.new_value.split()) - set(write.old_value.split())))
        return f"tags: + {added}" if added else "tags (no change)"

    if write.op == OP_BOLD_CLOZE_WORD:
        return "bold the tested word"

    if write.op == OP_REPAIR_SENTENCE:
        rules = [_RULE_LABELS[b] for b in write.badges if b in _RULE_LABELS]
        return f"clean: {', '.join(rules)}" if rules else "clean subtitle noise"

    if write.op == OP_REGENERATE_FURIGANA:
        return "rebuild furigana"

    if write.op == OP_REPAIR_EXPRESSION:
        return f"expression: {_excerpt(write.old_value, 20)} → {_excerpt(write.new_value, 20)}"

    if write.op == OP_STRIP_EMPTY_GLOSSARY:
        return "clear empty definition"

    if write.op == OP_TRIM_DEFINITION_BREAKS:
        return "trim definition line breaks"

    if write.op == OP_EXPAND_SENTENCE:
        return f"full scene sentence: {_excerpt(write.new_value, 70)}"

    if write.op == OP_REPLACE_SOURCE:
        return f"replace source: {_excerpt(write.new_value, 70)}"

    if write.field in ("Sentence Audio", "Word Audio"):
        prefix = "scene audio" if write.field == "Sentence Audio" else "word audio"
        names = sound_files(write.new_value)
        return f"{prefix}: {', '.join(names)}" if names else prefix

    if write.field == "Picture":
        names = image_files(write.new_value)
        return f"picture: {', '.join(names)}" if names else "picture"

    if write.field == "Sentence (furigana)":
        return "furigana from scene"

    label = _FILL_LABELS.get(write.field, write.field.lower())
    value = _excerpt(write.new_value, 80)
    return f"{label}: {value}" if value else label


def render_markdown(plan: Plan, records: dict[int, NoteRecord], run_meta: dict) -> str:
    by_note: dict[int, list] = {}
    for w in plan.writes:
        by_note.setdefault(w.note_id, []).append(w)

    checked = [w for w in plan.writes if w.default_checked]
    lines: list[str] = []
    lines.append("# Mining Fixer — run report")
    lines.append("")
    for k, v in run_meta.items():
        lines.append(f"- **{k}**: {v}")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- notes in scope: {len(plan.reasons) + len(by_note)}")
    lines.append(f"- notes with proposed changes: {len(by_note)}")
    lines.append(f"- field writes: {len(plan.writes)} (default-checked: {len(checked)})")
    fills = sum(1 for w in plan.writes if w.op == OP_FILL)
    markup = sum(1 for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD)
    tag_adds = sum(1 for w in plan.writes if w.op == OP_ADD_TAGS)
    replaces = sum(1 for w in plan.writes if w.op not in (OP_FILL, OP_BOLD_CLOZE_WORD, OP_ADD_TAGS))
    lines.append(f"- fills: {fills}, replaces: {replaces}")
    if markup:
        lines.append(f"- markup-only bold repairs: {markup}")
    if tag_adds:
        lines.append(f"- tag additions: {tag_adds}")
    unfixable = [r for r in plan.reasons.values()]
    reason_counts: dict[str, int] = {}
    for r in unfixable:
        reason_counts[r] = reason_counts.get(r, 0) + 1
    for reason, count in sorted(reason_counts.items(), key=lambda kv: -kv[1]):
        lines.append(f"- unfixable ({reason}): {count}")
    if plan.warnings:
        lines.append("")
        lines.append("## Warnings")
        lines.append("")
        for warning in plan.warnings:
            lines.append(f"- {warning}")

    lines.append("")
    lines.append("## Proposed changes")
    lines.append("")
    for note_id in sorted(by_note):
        record = records.get(note_id)
        expr = record.get("Expression") if record else "?"
        lines.append(f"### {expr or '(sentence card)'} — note {note_id}")
        lines.append("")
        lines.append("| field | op | new value (from note) | default | badges |")
        lines.append("|---|---|---|---|---|")
        for w in by_note[note_id]:
            src = f" note {w.source_note_id}" if w.source_note_id else ""
            val = _plain(w.new_value)
            if w.op in (
                OP_EXPAND_SENTENCE,
                OP_REPAIR_SENTENCE,
                OP_REGENERATE_FURIGANA,
                OP_REPAIR_EXPRESSION,
                OP_STRIP_EMPTY_GLOSSARY,
                OP_TRIM_DEFINITION_BREAKS,
            ):
                val = f"{_plain(w.old_value, 60)} → {_plain(w.new_value, 90)}"
            elif w.op == OP_ADD_TAGS:
                added = " ".join(sorted(set(w.new_value.split()) - set(w.old_value.split())))
                val = f"{_plain(w.old_value, 40) or '(no tags)'} + {_plain(added, 40)}"
            if w.field == "Sentence Audio" or w.field == "Word Audio":
                val = ", ".join(sound_files(w.new_value)) or _plain(w.new_value, 60)
            state = "✓" if w.default_checked else "—"
            badges = ", ".join(w.badges) or "-"
            lines.append(
                f"| {w.field} | {OP_LABELS.get(w.op, w.op)}{src} | {val} | {state} | {badges} |"
            )
        lines.append("")

    lines.append("## Notes without proposed changes")
    lines.append("")
    lines.append("| note | expression | reason |")
    lines.append("|---|---|---|")
    for note_id in sorted(plan.reasons):
        record = records.get(note_id)
        expr = record.get("Expression") if record else "?"
        lines.append(
            f"| {note_id} | {_plain(expr or '(sentence card)', 40)} |"
            f" {reason_text(str(plan.reasons[note_id]))} |"
        )
    lines.append("")
    return "\n".join(lines)
