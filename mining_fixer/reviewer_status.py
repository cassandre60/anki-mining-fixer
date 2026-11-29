"""Pure state and HTML for the Reviewer card control.

The add-on injects a small control into the rendered back of a configured
mining card (``gui_hooks.card_will_show`` with ``kind == "reviewAnswer"``).
This module owns only the pure part: what the control says for one card and
the HTML/JS used to render or update it. No ``anki``/``aqt``/PyQt imports
(QUALITY Q-S1), so the status rules are testable without a running Anki.

The status is the *real* plan, not a guess: the entry point feeds in the same
``Plan`` and ``batch.select`` result the dialogs use, plus the notes the scope
propagation added. Green means the planner has no row left to write for the
card (or its same-line neighbours).
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from enum import Enum

from .batch import BatchSelection, reason_text
from .plan import Plan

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
_VISIBLE = frozenset({State.NEEDS, State.FIXING, State.FIXED})


@dataclass(frozen=True)
class Status:
    """One card's control state, ready to render."""

    state: State
    note_id: int
    label: str
    detail: str = ""
    writes: int = 0
    neighbour_notes: int = 0

    @property
    def clickable(self) -> bool:
        return self.state is State.NEEDS


def checking(note_id: int) -> Status:
    return Status(
        State.CHECKING,
        note_id,
        "Checking card…",
        "the add-on is checking whether this card still needs anything",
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


def clean(note_id: int, detail: str = "already complete") -> Status:
    return Status(State.CLEAN, note_id, "Nothing to fix ✓", detail)


def _count(n: int, noun: str) -> str:
    """'1 change', '2 changes' — the chip is always on screen, so it reads."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def applied(note_id: int, notes: int, writes: int) -> Status:
    detail = f"{_count(notes, 'card')} · {_count(writes, 'change')} · {_UNDO_HINT}"
    return Status(State.FIXED, note_id, "Fixed ✓", detail, writes=writes)


def should_show(status: Status) -> bool:
    """True only when the learner should see a control on the card."""
    return status.state in _VISIBLE


def status_from_plan(
    plan: Plan,
    selection: BatchSelection,
    note_id: int,
    neighbours: tuple[int, ...] | list[int] = (),
) -> Status:
    """Map the batch selection to this card's control state.

    ``neighbours`` is the same-line scope added by
    ``plan.expand_scope_with_neighbours``. A click fixes exactly the rows
    ``selection`` selected — no second policy is invented here.
    """
    reason = plan.reasons.get(note_id)
    if reason == "opted-out":
        return locked(note_id)

    target_rows = [write for write in selection.rows if write.note_id == note_id]
    neighbour_ids = {int(nid) for nid in neighbours} - {note_id}
    neighbour_rows = [write for write in selection.rows if write.note_id in neighbour_ids]
    neighbour_notes = len({write.note_id for write in neighbour_rows})
    writes = len(target_rows) + len(neighbour_rows)

    if target_rows or neighbour_rows:
        noun = "neighbour" if neighbour_notes == 1 else "neighbours"
        if target_rows and neighbour_notes:
            label = f"Fix this card + {neighbour_notes} {noun}"
        elif target_rows:
            label = "Fix this card"
        else:
            label = f"Fix {neighbour_notes} {noun}"
        detail = _count(writes, "change")
        if neighbour_notes:
            detail += f" · {_count(neighbour_notes, 'neighbour')}"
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
        return Status(State.LEFT, note_id, "No source sibling", reason_text(reason))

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


def render_placeholder(note_id: int) -> str:
    """An invisible hook for the status update while the card is being checked.

    The placeholder is part of the answer HTML, so Anki's own render cannot
    race with the later JavaScript update; it is replaced by the control (or
    removed) as soon as the plan arrives. It never draws anything.
    """
    return (
        f'<div id="{ELEMENT_ID}" data-nid="{note_id}" data-state="checking"'
        f' style="display:none" aria-hidden="true"></div>'
    )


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
    """Show, replace, or remove the control on the current answer.

    Hidden states remove the control (there is nothing to show). Visible ones
    replace it in place, or insert it as the first child of ``#qa`` when the
    answer was rendered without one. The insert is deferred one tick so Anki's
    queued answer render has populated ``#qa`` first.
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
        f"if(el&&el.dataset.nid==={nid}){{el.outerHTML={payload};return;}}"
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
