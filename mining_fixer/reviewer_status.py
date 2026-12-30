"""Pure state and HTML for the Reviewer card control.

The add-on injects a small control into the rendered back of a configured
mining card (``card_will_show`` with ``kind == "reviewAnswer"``). When the
card's *own* front is critically broken — the bold on the mined word is
missing, wrong or duplicated, the sentence is a fragment, or the front shows
a headword that needs repair — the same control is also rendered on the
question side (``kind == "reviewQuestion"``), so the learner can fix the card
before revealing the answer. This module owns only the pure part: what the
control says for one card and the HTML/JS used to render or update it. No
``anki``/``aqt``/PyQt imports (QUALITY Q-S1), so the status rules are testable
without a running Anki.

The status comes from a fast, engine-free quick check of the shown card and
its same-line neighbours when the back is revealed (:func:`flagged`), and
after a click from the *real* plan — the same ``Plan`` and ``batch.select``
the dialogs use (QUALITY Q-A12/Q-A15, T86). Green means the planner has no
row left to write for the card (or its same-line neighbours). ``Status.front``
says whether the card's own selected rows repair the question side; a
neighbour-only or back-only row never sets it.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum

from .batch import BatchSelection, reason_text
from .fieldconfig import is_empty
from .matching import NoteRecord
from .normalize import MorphToken, norm_sentence_match, strip_renderable
from .plan import (
    OP_BOLD_CLOZE_WORD,
    OP_EXPAND_SENTENCE,
    OP_FILL,
    OP_REPAIR_EXPRESSION,
    Plan,
    PlannedWrite,
    _fold,
    _is_morph_match,
    _placeable_bold_candidates,
    _single_bold,
    is_listening_front,
)

#: Unique bridge-message prefixes. The reviewer's own link handler must never
#: see these; the entry point swallows them after acting.
STATUS_MESSAGE = "mining_fixer:reviewer:status:"
FIX_MESSAGE = "mining_fixer:reviewer:fix:"

ELEMENT_ID = "mining-fixer-card-control"
BUTTON_CLASS = "mining-fixer-card-button"

_UNDO_HINT = "undo: Tools → Mining Fixer: undo last run"


class State(Enum):
    """What the control is showing."""

    CHECKING = "checking"
    NEEDS = "needs"
    FIXING = "fixing"
    FIXED = "fixed"
    CLEAN = "clean"
    LEFT = "left"
    LOCKED = "locked"
    ERROR = "error"


#: Only these states put a control on the card. Everything else stays hidden:
#: the learner should see nothing unless the add-on has something to offer.
_VISIBLE = frozenset({State.CHECKING, State.NEEDS, State.FIXING, State.FIXED})


@dataclass(frozen=True)
class Status:
    """One card's control state, ready to render."""

    state: State
    note_id: int
    label: str
    detail: str = ""
    writes: int = 0
    neighbour_notes: int = 0
    #: The card's own selected rows repair the question side. This is the only
    #: key that lets a control appear before the answer is revealed; a
    #: neighbour-only or back-only defect never sets it.
    front: bool = False

    @property
    def clickable(self) -> bool:
        return self.state is State.NEEDS


def checking(note_id: int) -> Status:
    """Visible quick-check status shown inside the button while the back-card
    check runs (owner decision 2026-12-30, T86)."""
    return Status(
        State.CHECKING,
        note_id,
        "Checking…",
        "quick check of this card and its same-line neighbours",
    )


def fixing(note_id: int) -> Status:
    return Status(State.FIXING, note_id, "Fixing…", "the add-on is writing this card")


def locked(note_id: int) -> Status:
    return Status(
        State.LOCKED,
        note_id,
        "Locked (no-autofill)",
        "this card opted out of automatic fixes with the no-autofill tag",
    )


def error(note_id: int, detail: str) -> Status:
    return Status(State.ERROR, note_id, "Could not check", detail)


def failed(note_id: int, detail: str) -> Status:
    """The fix could not be written at all."""
    return Status(State.ERROR, note_id, "Could not fix", detail)


def fixed_with_warning(note_id: int, detail: str, *, front: bool = False) -> Status:
    """The fix was written, but something on the card still needs a look.

    Green like a normal fix — the change did land — while the tooltip carries
    the caveat, so the learner is never told "could not check" after a write.
    """
    return Status(State.FIXED, note_id, "Fixed ✓", detail, front=front)


def clean(note_id: int, detail: str = "already complete") -> Status:
    return Status(State.CLEAN, note_id, "Nothing to fix ✓", detail)


def _count(n: int, noun: str) -> str:
    """'1 change', '2 changes' — the chip is always on screen, so it reads."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def applied(note_id: int, notes: int, writes: int, *, front: bool = False) -> Status:
    detail = f"{_count(notes, 'card')} · {_count(writes, 'change')} · {_UNDO_HINT}"
    return Status(State.FIXED, note_id, "Fixed ✓", detail, writes=writes, front=front)


def flagged(
    note_id: int,
    *,
    self_needs: bool,
    neighbour_notes: int = 0,
) -> Status:
    """Status from the fast back-card quick check (QUALITY Q-A15, T86).

    The quick check flags the current card and/or its same-line neighbours
    from their own fields (engine-free); the button names the same-line
    neighbours the click will plan and fix (not only the flagged ones, so
    the label matches the click's scope). ``front`` stays false — the quick
    check runs on the answer side only.
    """
    extras = ""
    if neighbour_notes:
        extras = f" + {_count(neighbour_notes, 'neighbour')}"
    if self_needs:
        label = f"Fix this card{extras}"
    elif neighbour_notes:
        label = f"Fix {_count(neighbour_notes, 'neighbour')}"
    else:
        return clean(note_id)
    detail = f"quick check flagged work{extras} · click fixes these cards · {_UNDO_HINT}"
    return Status(
        State.NEEDS,
        note_id,
        label,
        detail,
        writes=0,
        neighbour_notes=neighbour_notes,
    )


def should_show(status: Status) -> bool:
    """True only when the learner should see a control on the card."""
    return status.state in _VISIBLE


def should_show_on_question(status: Status) -> bool:
    """True only when the control belongs on the question side.

    The question side is reserved for a card whose own front is critically
    broken. A back-only repair (the common case) waits for the answer, and a
    neighbour's repair is never a reason to interrupt the front.
    """
    return status.front and should_show(status)


#: The front template's bold selector is `document.querySelector('b, strong')`.
_FRONT_BOLD_RE = re.compile(r"<(?:b(?:\s|>)|strong\b)", re.IGNORECASE)
#: One complete simple bold span, in document order (the same shape the
#: planner's `_BOLD_RE` uses), plus every bold opening tag: a span count that
#: disagrees with the opening count means attributed/nested markup this
#: check cannot see through, so the verdict stays conservative.
_BOLD_SPAN_RE = re.compile(r"<(?:b|strong)>([^<]{1,80})</(?:b|strong)>", re.IGNORECASE)
_BOLD_OPEN_RE = re.compile(r"<(?:b|strong)\b[^>]*>", re.IGNORECASE)
_INSERTED_INTERJECTIONS = frozenset({"あ", "あっ", "え", "えっ", "うん", "んっ", "はい"})
_INSERTED_READING_RE = re.compile(r"[\(（][ぁ-ゖァ-ヺー・ヽヾ]+[\)）]")
#: A parenthesized or bracketed insertion is attribution/presentation — a
#: speaker tag (`（釘崎）`), a stage direction (`(ドアが開く音)`), a reading —
#: never sentence material the stored front is missing. `strip_renderable`
#: NFKC-folds fullwidth round brackets, so one width suffices here.
_INSERTED_BRACKETED_RE = re.compile(r"(?:\([^()]*\)|【[^【】]*】)")


def _nonessential_insertion(value: str) -> bool:
    # Markup is presentation: an inserted `<br>` adds a line break, not text.
    cleaned = strip_renderable(value).strip()
    value = value.strip()
    return (
        not cleaned
        or value in _INSERTED_INTERJECTIONS
        or cleaned in _INSERTED_INTERJECTIONS
        or bool(_INSERTED_READING_RE.fullmatch(value))
        or bool(_INSERTED_READING_RE.fullmatch(cleaned))
        or bool(_INSERTED_BRACKETED_RE.fullmatch(cleaned))
    )


#: Terminal punctuation of a finished sentence, in rendered form
#: (`strip_renderable` folds `。`/`！`/`？` onto `.`/`!`/`?`).
_TERMINAL_END_CHARS = frozenset(".!?…。｡！？")


def _ends_at_sentence_boundary(sentence: str) -> bool:
    """True when the rendered sentence already ends at a sentence boundary."""
    rendered = strip_renderable(sentence).strip().rstrip("」』）)]\"'”’")
    return bool(rendered) and rendered[-1] in _TERMINAL_END_CHARS


#: Characters that mark a sentence-boundary span in a containment key
#: (punctuation is already folded by `norm_sentence_match`). The end side
#: accepts only terminal punctuation or a closing quote: an opening bracket
#: after the stored text is inserted matter (a speaker tag completing a
#: clause), not a boundary the stored sentence ends at.
_TERMINAL_SPAN_CHARS = frozenset(".!?…」』")
#: What may precede the stored span: terminal punctuation, a closing quote,
#: or the `)` that ends a speaker tag / stage direction.
_START_PRECEDING_CHARS = frozenset(".!?…」』)")
_OPENING_CHARS = frozenset("「『(")
#: Endings that cannot finish a sentence — continuative て/で and the
#: particles still awaiting their complement (を/に/は/が/と/へ). A stored
#: sentence ending in one of these at the expansion's end is a fragment,
#: however it starts; finite endings (んだ, だ, ぞ…) are complete dialog.
_CONTINUATIVE_END_CHARS = frozenset("てでをにはがとへ")
_WHITESPACE_RE = re.compile(r"\s+")


def _ends_at_finite_ending(sentence: str) -> bool:
    """True when the rendered sentence ends as a finished utterance.

    Finite means the last rendered character is not a continuative
    fragment marker (:data:`_CONTINUATIVE_END_CHARS`): terminal
    punctuation, a finite verb/adjective/copula ending (…た, …んだ, …だ),
    and noun-final subtitle lines (…院長夫人, note 1740083446249) all count;
    a clause still awaiting its complement (…形で, …人生を) does not. This
    is the same fragment-ending definition the preserved-span check uses,
    so the two paths cannot disagree about whether the stored front is
    already complete as mined.
    """
    rendered = strip_renderable(sentence).strip().rstrip("」』）)]\"'”’")
    return bool(rendered) and rendered[-1] not in _CONTINUATIVE_END_CHARS


def _containment_key(text: str) -> str:
    """The scene-matching key with every whitespace difference folded away."""
    return _WHITESPACE_RE.sub("", norm_sentence_match(text))


def _expansion_preserves_stored_sentence(sentence: str, new_value: str) -> bool:
    """True when `new_value` preserves the stored sentence at a boundary span.

    The stored sentence's containment key must occur in the new value's,
    starting at its start, after terminal punctuation, or after the `)`
    ending a speaker tag (or itself starting with an opening character),
    and ending at terminal punctuation — or at the new value's end with a
    finite (non-continuative) ending, the subtitle norm (`…もんなんだ`,
    note 1747138594429). Formatting-only rewrites — paren width, `<br>`
    rewraps, spacing — fold away in the key, so they cannot manufacture a
    front defect. A clause completion (`…引き継ぐ形で` + `市議になった｡`,
    with or without an inserted speaker tag) fails the end check, as does
    a fragment sitting at the new value's end; a mid-clause occurrence
    (`無銭飲食で` inside `…飲食店で無銭飲食で逮捕されました`) fails the
    start check.
    """
    old_key = _containment_key(sentence)
    if not old_key:
        return False
    new_key = _containment_key(new_value)
    start = 0
    while True:
        pos = new_key.find(old_key, start)
        if pos < 0:
            return False
        end = pos + len(old_key)
        start_ok = (
            pos == 0 or old_key[0] in _OPENING_CHARS or new_key[pos - 1] in _START_PRECEDING_CHARS
        )
        end_ok = (
            old_key[-1] in _TERMINAL_END_CHARS
            or (end < len(new_key) and new_key[end] in _TERMINAL_SPAN_CHARS)
            or (end == len(new_key) and old_key[-1] not in _CONTINUATIVE_END_CHARS)
        )
        if start_ok and end_ok:
            return True
        start = pos + 1


def _normalized_expansion_is_answer_side(sentence: str, new_value: str) -> bool:
    """True when the containment-key diff is insertion-only and nonessential.

    The preserved-span check needs the stored sentence contiguous in the
    expansion; a speaker tag inserted *inside* the stored block (note
    1735563869593: `（マキマ）` between its two sentences) breaks that
    contiguity while leaving every stored character in place. Diffing the
    containment keys instead folds the formatting-only rewrites that ride
    along (`<div>` -> `<br>`, the space moved out of `<b>恋人 </b>`) away,
    so they cannot manufacture a front defect either. The shapes mirror
    the raw-diff paths in ``_nonessential_expansion_of_readable_front``:
    insert-only around a sentence that already ends at a boundary
    (following scene lines are enrichment), insert-only into a sentence
    that already ends finitely — every stored character survives whatever
    is inserted inside or around the block, so the stored front is
    complete as mined (note 1740083446249: the hesitation `んっ` inserted
    inside a noun-final block ending 院長夫人, with no terminal
    punctuation), or every insertion itself nonessential (a speaker tag,
    a reading). A material rewrite or a deletion is a replace/delete
    opcode and still fails, as is completing a fragment ending.
    """
    old_key = _containment_key(sentence)
    new_key = _containment_key(new_value)
    if not old_key:
        return False
    opcodes = SequenceMatcher(None, old_key, new_key, autojunk=False).get_opcodes()
    if (
        _ends_at_finite_ending(sentence)
        and any(tag != "equal" for tag, *_ in opcodes)
        and all(tag in ("equal", "insert") for tag, *_ in opcodes)
    ):
        return True
    changed = False
    for tag, _a1, _a2, b1, b2 in opcodes:
        if tag == "equal":
            continue
        changed = True
        if tag != "insert" or not _nonessential_insertion(new_key[b1:b2]):
            return False
    return changed


def _nonessential_expansion_of_readable_front(target: NoteRecord, row: PlannedWrite) -> bool:
    """Whether `expand_sentence` only adds detail a readable front does not need.

    True only when the stored ``Sentence`` already renders one correctly placed
    bold target — stored and left untouched by the planner's own
    ``_single_bold``, or supplied by a complete cloze trio the template
    rebuilds — and every change is the insertion of whitespace, markup, a
    short interjection, or a parenthesized span (reading, speaker tag,
    stage direction). A truncated
    sentence that needs material text still marks the front broken.

    Also true when the expansion preserves the stored sentence at a
    sentence-boundary span under normalization (see
    ``_expansion_preserves_stored_sentence``), or when the stored sentence
    already ends at a sentence boundary or with a finite ending and the
    expansion only inserts text around or inside it — following scene
    lines, a backchannel or speaker line, a hesitation interjection inside
    the block, line breaks (notes 1739217195419, 1792677735046,
    1747138594429, 1740083446249). The
    stored front
    is complete and reviewable as mined; the expansion is answer-side
    enrichment, not a fragment repair. A speaker tag inserted inside the
    stored block likewise breaks contiguity without touching stored text,
    so the containment keys are diffed directly as well (note
    1735563869593). An expansion that does not preserve
    the stored text keeps the conservative verdict.
    """
    sentence = target.get("Sentence")
    if not sentence.strip():
        return False
    expression = target.get("Expression")
    if _FRONT_BOLD_RE.search(sentence):
        if (
            _single_bold(sentence, expression, tuple(_placeable_bold_candidates(target)))
            != sentence
        ):
            return False
    elif not _complete_cloze_trio(target):
        return False
    if _expansion_preserves_stored_sentence(sentence, row.new_value):
        return True
    if _normalized_expansion_is_answer_side(sentence, row.new_value):
        return True
    matcher = SequenceMatcher(None, row.old_value, row.new_value)
    opcodes = matcher.get_opcodes()
    if (
        _ends_at_sentence_boundary(sentence)
        and any(tag != "equal" for tag, *_ in opcodes)
        and all(tag in ("equal", "insert") for tag, *_ in opcodes)
    ):
        return True
    changed = False
    for tag, _a1, _a2, b1, b2 in opcodes:
        if tag == "equal":
            continue
        changed = True
        if tag != "insert" or not _nonessential_insertion(row.new_value[b1:b2]):
            return False
    return changed


def _complete_cloze_trio(target: NoteRecord) -> bool:
    """The front template can rebuild a bold target from these three fields."""
    return all(
        strip_renderable(target.get(field)).strip()
        for field in ("cloze-prefix", "cloze-body", "cloze-suffix")
    )


def _bold_repair_touches_the_front(
    target: NoteRecord,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> bool:
    """True when the bold repair changes what the question side renders.

    A stored bold renders even when it marks the wrong word, and a second
    stored bold carrying visible text renders alongside the tested word, so
    relocating or de-duplicating either is a visible front change. A stray
    bold wrapping only whitespace renders nothing, though: when every
    visible bold span is exactly the one span on the mined word, stripping
    the whitespace-only tags behind it (note 1732043821004: ``<b> </b>``
    ahead of ``<b>死に方</b>``) is invisible cleanup and stays answer-side.
    "On the mined word" is judged by the planner's own recognition — a
    placeable spelling, or (when a morph tokenizer is supplied) any
    morphologically recognized inflected form of the word, e.g. the
    ``磨いていた`` of note 1746128230158, whose front already highlights
    磨く and must not be called broken merely because the bolded surface
    is not the dictionary spelling. Without a tokenizer the verdict stays
    conservative (placeable spellings only). With no stored bold, the
    template's cloze fallback supplies a target only when the trio is
    complete; otherwise the repair adds a bold that was not there, also
    visible.
    """
    sentence = target.get("Sentence")
    if _FRONT_BOLD_RE.search(sentence):
        spans = _BOLD_SPAN_RE.findall(sentence)
        if len(spans) == len(_BOLD_OPEN_RE.findall(sentence)):
            visible = [text for span in spans if (text := strip_renderable(span).strip())]
            wanted = {_fold(cand) for cand in _placeable_bold_candidates(target)}
            if len(visible) == 1 and _fold(visible[0]) in wanted:
                return False
            if (
                len(visible) == 1
                and morph_tokenizer is not None
                and _is_morph_match(
                    visible[0],
                    strip_renderable(target.get("Expression")).strip(),
                    target.get("reading") or "",
                    morph_tokenizer,
                    target.get("furigana"),
                )
            ):
                return False
        return True
    return not _complete_cloze_trio(target)


def front_is_broken(
    target: NoteRecord | None,
    rows: Iterable[PlannedWrite],
    *,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> bool:
    """True when these selected rows repair what this card's front renders.

    The question-side control exists for a front that cannot be reviewed as
    mined: the bold on the mined word is missing, wrong or duplicated; the
    sentence is a fragment; or the front shows a headword instead of a
    sentence. A listening front renders audio only, so none of its sentence
    repairs are front defects. Back-only writes, neighbour writes and
    cosmetic cleanups are not front defects either. ``morph_tokenizer``
    (the planner's Japanese Support tokenizer, when the caller has one)
    lets the bold judgement recognize inflected forms of the tested word
    exactly as the planner does, instead of only its dictionary spellings.
    """
    if target is None or is_listening_front(target):
        return False
    sentence = target.get("Sentence")
    expression = target.get("Expression")
    for row in rows:
        if row.field == "Sentence":
            if row.op == OP_EXPAND_SENTENCE:
                return not _nonessential_expansion_of_readable_front(target, row)
            if row.op == OP_BOLD_CLOZE_WORD and _bold_repair_touches_the_front(
                target, morph_tokenizer
            ):
                return True
            # A blank front (no Sentence, no Expression) becomes readable.
            if row.op == OP_FILL and is_empty(expression):
                return True
        elif row.field == "Expression" and row.op == OP_REPAIR_EXPRESSION and is_empty(sentence):
            # Expression is the front only when there is no Sentence.
            return True
    return False


def status_from_plan(
    plan: Plan,
    selection: BatchSelection,
    note_id: int,
    neighbours: tuple[int, ...] | list[int] = (),
    *,
    target: NoteRecord | None = None,
    word_duplicates: tuple[int, ...] | list[int] = (),
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> Status:
    """Map the batch selection to this card's control state.

    ``neighbours`` is the same-line scope added by
    ``plan.expand_scope_with_neighbours``; ``word_duplicates`` is the
    same-word definition-duplicate scope added by
    ``plan.expand_scope_with_definition_duplicates`` (QUALITY Q-D18) —
    both are named on the chip, so a click never writes a card the
    learner was not told about. ``target`` is the card's own
    ``NoteRecord`` when the caller has it; it decides whether the selected
    rows repair the question side (``Status.front``). A click fixes exactly
    the rows ``selection`` selected — no second policy is invented here.
    ``morph_tokenizer`` is forwarded to :func:`front_is_broken` so the
    front verdict recognizes inflected tested-word forms with the same
    morphological oracle the planner used.
    """
    reason = plan.reasons.get(note_id)
    if reason == "opted-out":
        return locked(note_id)

    target_rows = [write for write in selection.rows if write.note_id == note_id]
    neighbour_ids = {int(nid) for nid in neighbours} - {note_id}
    neighbour_rows = [write for write in selection.rows if write.note_id in neighbour_ids]
    neighbour_notes = len({write.note_id for write in neighbour_rows})
    duplicate_ids = {int(nid) for nid in word_duplicates} - {note_id} - neighbour_ids
    duplicate_rows = [write for write in selection.rows if write.note_id in duplicate_ids]
    duplicate_notes = len({write.note_id for write in duplicate_rows})
    writes = len(target_rows) + len(neighbour_rows) + len(duplicate_rows)

    if target_rows or neighbour_rows or duplicate_rows:
        front = front_is_broken(target, target_rows, morph_tokenizer=morph_tokenizer)
        extras: list[str] = []
        if neighbour_notes:
            extras.append(_count(neighbour_notes, "neighbour"))
        if duplicate_notes:
            extras.append(_count(duplicate_notes, "same-word duplicate"))
        if target_rows:
            label = "Fix this card" + (f" + {' + '.join(extras)}" if extras else "")
        else:
            label = f"Fix {' + '.join(extras)}"
        detail = _count(writes, "change")
        if neighbour_notes:
            detail += f" · {_count(neighbour_notes, 'neighbour')}"
        if duplicate_notes:
            detail += f" · {_count(duplicate_notes, 'same-word duplicate')}"
        detail += f" · {_UNDO_HINT}"
        left = next(
            (item for item in selection.left_alone if item.note_id == note_id),
            None,
        )
        if left is not None:
            detail += f" · this card left alone: {left.reason}"
        return Status(
            State.NEEDS,
            note_id,
            label,
            detail,
            writes=writes,
            neighbour_notes=neighbour_notes,
            front=front,
        )

    target_left = next(
        (item for item in selection.left_alone if item.note_id == note_id),
        None,
    )
    if target_left is not None:
        return Status(State.LEFT, note_id, "Left alone", target_left.reason)

    target_writes = [write for write in plan.writes if write.note_id == note_id]
    if reason == "nothing-to-fill" and not target_writes:
        detail = "already complete"
        neighbour_left = [item for item in selection.left_alone if item.note_id in neighbour_ids]
        if neighbour_left:
            detail += (
                f" · {_count(len(neighbour_left), 'neighbour')} left alone: "
                f"{neighbour_left[0].reason}"
            )
        return Status(State.CLEAN, note_id, "Nothing to fix ✓", detail)

    if reason == "no-parent-that-fills":
        return Status(State.LEFT, note_id, "No card to copy from", reason_text(reason))

    if reason is not None:
        return Status(State.LEFT, note_id, "Left alone", reason_text(reason))

    if target_writes:
        return Status(
            State.LEFT,
            note_id,
            "Left alone",
            "the current settings leave every change switched off",
        )

    return Status(State.CLEAN, note_id, "Nothing to fix ✓", "already complete")


def parse_message(message: str) -> tuple[str, int] | None:
    """Parse one of this module's bridge messages, or return ``None``."""
    if not isinstance(message, str):
        return None
    for kind, prefix in (("status", STATUS_MESSAGE), ("fix", FIX_MESSAGE)):
        if not message.startswith(prefix):
            continue
        raw = message[len(prefix) :]
        if raw.isascii() and raw.isdigit():
            return kind, int(raw)
    return None


def render_control(status: Status) -> str:
    """The visible control HTML, or an empty string when it should not show.

    Only an actionable state (needs fixing / fixing / fixed) draws a control.
    Every other state renders nothing at all: the learner should see no DOM
    change when the add-on has nothing to do.
    """
    if not should_show(status):
        return ""
    note_id = status.note_id
    state = status.state.value
    label = _escape(status.label)
    detail = _escape(status.detail)
    title = f' title="{detail}"' if detail else ""
    disabled = "" if status.clickable else " disabled"
    onclick = f" onclick=\"pycmd('{FIX_MESSAGE}{note_id}')\"" if status.clickable else ""
    return (
        f'<div id="{ELEMENT_ID}" data-nid="{note_id}" data-state="{state}"'
        f' aria-live="polite"{title}>'
        f"{_STYLE}"
        f'<button type="button" class="{BUTTON_CLASS}" data-state="{state}"'
        f' tabindex="-1"{disabled}{onclick}{title}>{label}</button>'
        "</div>"
    )


def render_update_js(note_id: int, status: Status) -> str:
    """Show, replace, or remove the control on the current side.

    Hidden states remove the control (there is nothing to show). Visible ones
    replace it in place, or insert it as the first child of ``#qa`` when the
    side was rendered without one. The insert is deferred one tick so Anki's
    queued render has populated ``#qa`` first.
    """
    nid = json.dumps(str(note_id))
    if not should_show(status):
        return (
            "(function(){"
            f"var el=document.getElementById({json.dumps(ELEMENT_ID)});"
            f"if(el&&el.dataset.nid==={nid})el.remove();"
            "})();"
        )
    payload = json.dumps(render_control(status))
    return (
        "(function(){"
        "function inject(){"
        "var qa=document.getElementById('qa');"
        "if(!qa)return;"
        f"var el=document.getElementById({json.dumps(ELEMENT_ID)});"
        f"if(el){{if(el.dataset.nid==={nid})el.outerHTML={payload};return;}}"
        f"qa.insertAdjacentHTML('afterbegin',{payload});"
        "}"
        "setTimeout(inject,0);"
        "})();"
    )


def _escape(value: str) -> str:
    return html.escape(value, quote=True)


# Inline so no template/CSS change is needed. Scoped to the control; the
# night-mode selectors use the body classes Anki already sets.
_STYLE = (
    "<style>"
    f"#{ELEMENT_ID}{{position:fixed;right:.75em;bottom:.75em;"
    "z-index:2147483647;display:flex;justify-content:flex-end;"
    "user-select:none;-webkit-user-select:none;}"
    f"#{ELEMENT_ID} .{BUTTON_CLASS}{{font:inherit;font-size:.88em;"
    "display:inline-flex;align-items:center;gap:.45em;max-width:92vw;"
    "padding:.4em .95em;border-radius:999px;border:1px solid currentColor;"
    "background:rgba(255,255,255,.94);box-shadow:0 1px 4px rgba(0,0,0,.16);"
    "color:inherit;cursor:default;opacity:.9;}"
    f"body.nightMode #{ELEMENT_ID} .{BUTTON_CLASS},"
    f"body.night_mode #{ELEMENT_ID} .{BUTTON_CLASS}{{"
    "background:rgba(32,32,32,.94);}"
    f"#{ELEMENT_ID} .{BUTTON_CLASS}[data-state=needs]{{cursor:pointer;"
    "border-color:#c77700;color:#a35f00;opacity:1;}"
    f"#{ELEMENT_ID} .{BUTTON_CLASS}[data-state=clean],"
    f"#{ELEMENT_ID} .{BUTTON_CLASS}[data-state=fixed]{{"
    "border-color:#2e7d32;color:#2e7d32;}"
    f"body.nightMode #{ELEMENT_ID} .{BUTTON_CLASS}[data-state=needs],"
    f"body.night_mode #{ELEMENT_ID} .{BUTTON_CLASS}[data-state=needs]{{"
    "border-color:#ffb74d;color:#ffb74d;}"
    f"body.nightMode #{ELEMENT_ID} .{BUTTON_CLASS}[data-state=clean],"
    f"body.nightMode #{ELEMENT_ID} .{BUTTON_CLASS}[data-state=fixed],"
    f"body.night_mode #{ELEMENT_ID} .{BUTTON_CLASS}[data-state=clean],"
    f"body.night_mode #{ELEMENT_ID} .{BUTTON_CLASS}[data-state=fixed]{{"
    "border-color:#81c784;color:#81c784;}"
    "</style>"
)
