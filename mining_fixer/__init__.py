"""Mining Fixer — Anki add-on entry point.

Wires the Tools-menu actions (preview & apply, undo last run), the Browser and
Reviewer shortcuts, and the Reviewer answer-side control. The control's status
and HTML live in the pure ``reviewer_status`` module; this file owns only the
Anki hooks, click-triggered planning, collection writes and host refresh.
Nothing here plans unasked (QUALITY Q-A15).

The pure core (``plan``, ``matching``, ``applier``, …) must stay importable
without Anki — the headless audit builder and the test suite depend on it —
so the ``aqt`` import is optional here and every handler imports Anki's
utilities lazily. Nothing in this module may raise: an exception at import
time is what Anki shows users as "add-on failed to load".
"""

from __future__ import annotations

import contextlib
import json
import traceback
from pathlib import Path

from . import reviewer_status

try:
    from aqt import gui_hooks, mw
except ImportError:  # headless import of the package (tests, audit builder)
    gui_hooks = None
    mw = None

PREVIEW_LABEL = "Mining Fixer: preview and apply…"
UNDO_LABEL = "Mining Fixer: undo last run"
SETTINGS_LABEL = "Mining Fixer: settings..."
SELECTION_LABEL = "Mining Fixer: preview and apply on selection"
BATCH_LABEL = "Mining Fixer: batch-fix selection…"
REFERENCE_LABEL = "Mining Fixer: fix selection using reference card…"
REVIEWER_LABEL = "Mining Fixer: fix current card"
DEFAULT_SHORTCUT_FIX = "Ctrl+Alt+F"

_menu_added = False
_reviewer_action = None

#: Per-note status cache, valid only for the current collection epoch.
#: A status is derived from the exact narrow plan the click will apply
#: (this card + same-line neighbours only); content changes drop it so a
#: cached result can never outlive the state it described.
_STATUS_CACHE: dict[int, tuple[int, reviewer_status.Status]] = {}
#: The narrow plan the status was computed from, reused on click so fixing
#: never plans twice AND the click can never find work the button hid (or
#: nothing after the button was shown). One slot for the current card.
_PREVIEW_SLOT: tuple[int, int, object] | None = None
#: Post-click feedback for the card the learner just fixed. It stays visible
#: until the reviewer moves to another card or the collection content changes
#: under it (a live edit, undo, another Apply) — ``_bump_status_epoch`` drops
#: it with every other cached status; ``_fix_applied`` stores it only after
#: its own bump, so the confirmation for the fix just written still shows.
_FIXED_SLOT: tuple[int, reviewer_status.Status] | None = None
_STATUS_EPOCH = 0
_STATUS_EPOCH_AT_START = 0
_STATUS_IN_FLIGHT: int | None = None
_STATUS_PENDING: int | None = None
_FIX_IN_FLIGHT: int | None = None
#: False on a host without the JS-message filter: the control is not rendered,
#: because a button that cannot reach Python is worse than no button.
_REVIEWER_BRIDGE_AVAILABLE = False


def _configured_shortcut() -> str:
    """The key combination for batch-fixing cards, or empty string if disabled."""
    try:
        from .collection_io import load_config

        cfg = load_config()
        val = cfg.get("shortcut_fix")
        if val is None:
            return DEFAULT_SHORTCUT_FIX
        return str(val).strip()
    except Exception:
        return DEFAULT_SHORTCUT_FIX


def _apply_shortcut(action, shortcut_str: str) -> None:
    if not shortcut_str or not hasattr(action, "setShortcut"):
        return
    with contextlib.suppress(Exception):
        from aqt.qt import QKeySequence

        action.setShortcut(QKeySequence(shortcut_str))


def addon_version() -> str:
    """``human_version`` from the packaged manifest, for the load banner."""
    try:
        manifest = Path(__file__).with_name("manifest.json")
        return str(json.loads(manifest.read_text(encoding="utf-8")).get("human_version", "?"))
    except Exception:
        return "?"


def _run_preview(scope_note_ids=None, browser=None, reference_note_ids=None) -> None:
    from aqt.utils import showWarning

    try:
        from .preview_dialog import open_preview_dialog

        open_preview_dialog(scope_note_ids, browser=browser, reference_note_ids=reference_note_ids)
    except Exception:
        print(f"Mining Fixer: preview failed\n{traceback.format_exc()}")
        showWarning("Mining Fixer: preview failed — see the debug console.")


def _on_preview() -> None:
    _run_preview()


def _on_selection_preview(note_ids, browser=None) -> None:
    _run_preview(list(note_ids), browser=browser)


def _on_reference_selection(note_ids, browser=None) -> None:
    """Fix the selection using one explicitly named reference card.

    Prompts for a Card ID, Note ID, or first-field value (Expression), resolves
    it to its note, and opens the usual preview with that note as a
    window-bypassing source. Expression lookup is accepted only when exactly
    one note of the configured note type has that first field; zero or
    several matches are reported instead of guessing. Nothing is written
    here: the preview's Apply stays the only write path, and the reference
    itself is never a target unless selected.
    """
    from aqt.utils import getText, showWarning

    try:
        text, accepted = getText(
            "Enter the reference: Card ID, Note ID, or Expression (first field).\n"
            "An Expression is accepted only when it matches exactly one note.\n"
            "The selected card(s) will be fixed using that card as the "
            "reference, in addition to the usual sources.",
            parent=mw,
        )
    except Exception:
        print(f"Mining Fixer: reference prompt failed\n{traceback.format_exc()}")
        return
    if not accepted:
        return
    raw = str(text).strip()
    try:
        from .collection_io import resolve_reference_note_id

        reference_id, problem = resolve_reference_note_id(
            getattr(mw, "col", None), raw, _reviewer_config()
        )
    except Exception:
        print(f"Mining Fixer: reference lookup failed\n{traceback.format_exc()}")
        reference_id, problem = (
            None,
            "Mining Fixer: reference lookup failed — see the debug console.",
        )
    if problem:
        showWarning(problem, parent=mw)
        return
    _run_preview(list(note_ids), browser=browser, reference_note_ids=(reference_id,))


def _on_batch_selection(note_ids, browser=None) -> None:
    from aqt.utils import showWarning

    try:
        from .batch_dialog import open_batch_dialog

        open_batch_dialog(list(note_ids), browser=browser)
    except Exception:
        print(f"Mining Fixer: batch failed\n{traceback.format_exc()}")
        showWarning("Mining Fixer: batch failed — see the debug console.")


def _on_browser_context_menu(browser, menu) -> None:
    """Offer the selection action in the Browser's right-click menu.

    Only when something is selected: the Tools entry already covers whole-deck
    runs, and an action that does nothing is worse than no action. The ids are
    captured now, so a selection change between opening the menu and clicking
    cannot silently retarget the run.
    """
    try:
        selected = list(browser.selected_notes())
    except Exception:
        return
    if not selected:
        return
    try:
        action = menu.addAction(SELECTION_LABEL)
        if action is not None:
            action.triggered.connect(
                lambda _checked=False: _on_selection_preview(selected, browser)
            )
        batch_action = menu.addAction(BATCH_LABEL)
        if batch_action is not None:
            _apply_shortcut(batch_action, _configured_shortcut())
            batch_action.triggered.connect(
                lambda _checked=False: _on_batch_selection(selected, browser)
            )
        reference_action = menu.addAction(REFERENCE_LABEL)
        if reference_action is not None:
            reference_action.triggered.connect(
                lambda _checked: _on_reference_selection(selected, browser)
            )
    except Exception:
        print(f"Mining Fixer: could not add the Browser action\n{traceback.format_exc()}")


def _on_browser_will_show(browser) -> None:
    try:
        sc = _configured_shortcut()
        if not sc:
            return
        from aqt.qt import QAction

        action = QAction("Mining Fixer: batch-fix selection", browser)
        _apply_shortcut(action, sc)
        action.triggered.connect(
            lambda _checked=False: _on_batch_selection(list(browser.selected_notes()), browser)
        )
        browser.addAction(action)
    except Exception:
        pass


def _on_reviewer_context_menu(reviewer, menu) -> None:
    try:
        card = getattr(reviewer, "card", None)
        if card is None or not hasattr(card, "nid"):
            return
        action = menu.addAction(REVIEWER_LABEL)
        if action is not None:
            _apply_shortcut(action, _configured_shortcut())
            action.triggered.connect(lambda _checked=False: _on_batch_selection([card.nid]))
    except Exception:
        print(f"Mining Fixer: could not add Reviewer action\n{traceback.format_exc()}")


def _on_review_shortcut() -> None:
    if mw is not None and getattr(mw, "state", None) == "review":
        reviewer = getattr(mw, "reviewer", None)
        card = getattr(reviewer, "card", None)
        if card is not None and hasattr(card, "nid"):
            _on_batch_selection([card.nid])


def _add_reviewer_shortcut() -> None:
    global _reviewer_action
    if _reviewer_action is not None or mw is None or not hasattr(mw, "addAction"):
        return
    try:
        sc = _configured_shortcut()
        if not sc:
            return
        from aqt.qt import QAction

        action = QAction("Mining Fixer: fix current review card", mw)
        _apply_shortcut(action, sc)
        action.triggered.connect(lambda _checked=False: _on_review_shortcut())
        mw.addAction(action)
        _reviewer_action = action
    except Exception:
        pass


# --- Reviewer card control ------------------------------------------------
#
# The answer-side control is Anki's `card_will_show` filter plus the webview
# bridge. Nothing here touches a template or a field: the control exists only
# in the rendered answer. The status is the same plan/select pair the dialogs
# use, and a click is one Apply to the existing fixpoint.


def _reviewer_config() -> dict:
    try:
        from .collection_io import load_config

        return dict(load_config())
    except Exception:
        return {}


def _configured_note_type_id(cfg: dict) -> int | None:
    col = getattr(mw, "col", None) if mw is not None else None
    if col is None:
        return None
    name = str(cfg.get("note_type_name") or "")
    if not name:
        return None
    try:
        mid = col.models.id_for_name(name)
        return int(mid) if mid is not None else None
    except Exception:
        return None


def _card_note(card):
    try:
        return card.note()
    except Exception:
        return None


def _card_note_id(card) -> int | None:
    nid = getattr(card, "nid", None)
    if nid is None:
        note = _card_note(card)
        nid = getattr(note, "id", None)
    try:
        return int(nid) if nid is not None else None
    except Exception:
        return None


def _is_configured_card(card, cfg: dict) -> bool:
    mid = _configured_note_type_id(cfg)
    note = _card_note(card)
    if mid is None or note is None:
        return False
    try:
        return int(getattr(note, "mid", -1)) == mid
    except Exception:
        return False


def _is_locked(card, cfg: dict) -> bool:
    note = _card_note(card)
    tag = str(cfg.get("optout_tag") or "")
    if note is None or not tag:
        return False
    try:
        return bool(note.has_tag(tag))
    except Exception:
        return False


def _cached_status(note_id: int) -> reviewer_status.Status | None:
    entry = _STATUS_CACHE.get(note_id)
    if entry is not None and entry[0] == _STATUS_EPOCH:
        return entry[1]
    return None


def _store_status(note_id: int, status: reviewer_status.Status) -> None:
    if len(_STATUS_CACHE) > 512:
        _STATUS_CACHE.clear()
    _STATUS_CACHE[note_id] = (_STATUS_EPOCH, status)


def _cached_preview(note_id: int):
    if _PREVIEW_SLOT is None:
        return None
    epoch, slot_note, preview = _PREVIEW_SLOT
    if epoch == _STATUS_EPOCH and slot_note == note_id:
        return preview
    return None


def _store_preview(note_id: int, preview) -> None:
    global _PREVIEW_SLOT
    _PREVIEW_SLOT = (_STATUS_EPOCH, note_id, preview)


def _bump_status_epoch() -> None:
    global _STATUS_EPOCH, _PREVIEW_SLOT, _FIXED_SLOT
    _STATUS_EPOCH += 1
    _STATUS_CACHE.clear()
    _PREVIEW_SLOT = None
    # The ``Fixed ✓`` confirmation describes the state the fix left behind; a
    # later content change (the learner editing the live card, undo, another
    # Apply) invalidates that claim exactly like a cached status.
    _FIXED_SLOT = None


#: Change flags that can alter a cached ``NoteRecord`` or its plan. Note
#: scheduling is deliberately absent: Anki 26.09 reports ``card``, ``deck``,
#: ``mtime`` and ``study_queues`` on every answer, and a rating changes none of
#: the note data a plan is built from.
_CONTENT_CHANGES = ("note_text", "note", "tag", "notetype", "config", "deck_config")


def _on_operation_did_execute(changes, _handler) -> None:
    """Drop cached statuses when the data they described has changed.

    Ratings do not change a note's fields, tags, note type or the configured
    deck slice, so an answer must not throw the cached statuses away.
    Deck-membership changes are still caught: Anki sets exactly one of
    ``card``/``deck`` for them (``set_deck``/suspend set ``card``; adding or
    renaming a deck sets ``deck``), while an answer sets both.

    A content change is also how saving an edit to the live card (EditCurrent
    or the Browser editor) arrives, and Anki's own handler may already have
    redrawn the reviewer — with the chip that was on screen — before this
    one runs. So besides dropping the caches, a dropped ``Fixed ✓`` for the
    card currently on screen is withdrawn in place. Nothing is re-planned
    here (QUALITY Q-A15): invalidation is in-memory only; the back-card quick
    check runs only when an answer is shown.
    """
    try:
        content = any(getattr(changes, name, False) for name in _CONTENT_CHANGES)
        card = bool(getattr(changes, "card", False))
        deck = bool(getattr(changes, "deck", False))
        if content or card != deck:
            dropped_fixed = _FIXED_SLOT[0] if _FIXED_SLOT is not None else None
            _bump_status_epoch()
            _withdraw_fixed_on_screen(dropped_fixed)
    except Exception:
        pass


def _withdraw_fixed_on_screen(dropped_fixed_note: int | None) -> None:
    """Withdraw a dropped ``Fixed ✓`` from the card currently on screen.

    Only while reviewing, and never while a click's own fix is in flight (its
    lifecycle owns the DOM). With the control switched off, any chip on
    screen is removed too. No plan is computed here (Q-A15): the next answer
    display runs the narrow plan again.
    """
    if mw is None or not _REVIEWER_BRIDGE_AVAILABLE:
        return
    if getattr(mw, "state", None) != "review":
        return
    reviewer = getattr(mw, "reviewer", None)
    note_id = _card_note_id(getattr(reviewer, "card", None))
    if note_id is None or note_id == _FIX_IN_FLIGHT:
        return
    if not bool(_reviewer_config().get("reviewer_control", True)):
        _update_control(note_id, reviewer_status.clean(note_id))
        return
    if dropped_fixed_note == note_id:
        _update_control(note_id, reviewer_status.clean(note_id))


def _on_card_will_show(text: str, card, kind: str) -> str:
    """Place the Reviewer control on the side that has actionable work.

    Rendering itself does no collection work (QUALITY Q-A15). On the answer
    side it shows ``Checking…`` until the narrow plan (run from
    ``reviewer_did_show_answer``, this card + its same-line neighbours and
    same-word recovery sources only) finishes; the clickable chip appears
    iff that plan selects rows (the exact plan the click reuses), otherwise
    it is removed. The question side stays untouched while the same narrow
    plan runs from ``reviewer_did_show_question`` (no visible chip), then
    shows the control only when ``Status.front`` says the card's *own*
    front is critically broken (QUALITY Q-A12/Q-A15).
    """
    if kind not in ("reviewAnswer", "reviewQuestion") or not _REVIEWER_BRIDGE_AVAILABLE:
        return text
    question_side = kind == "reviewQuestion"
    try:
        cfg = _reviewer_config()
        if not bool(cfg.get("reviewer_control", True)):
            return text
        if not _is_configured_card(card, cfg):
            return text
        note_id = _card_note_id(card)
        if note_id is None:
            return text
        # The lock is checked before the fixed confirmation: Anki redraws the
        # reviewer from its own operation handler, which can run before this
        # add-on's invalidation, so a render racing a tag edit must not
        # resurrect ``Fixed ✓`` on a card that just opted out.
        if _is_locked(card, cfg):
            return text
        if _FIXED_SLOT is not None and _FIXED_SLOT[0] == note_id:
            fixed = _FIXED_SLOT[1]
            if not question_side or fixed.front:
                return reviewer_status.render_control(fixed) + text
        cached = _cached_status(note_id)
        if cached is not None:
            if question_side:
                if reviewer_status.should_show_on_question(cached):
                    return reviewer_status.render_control(cached) + text
                return text
            if reviewer_status.should_show(cached):
                return reviewer_status.render_control(cached) + text
            return text
        if question_side:
            return text
        return reviewer_status.render_control(reviewer_status.checking(note_id)) + text
    except Exception:
        print(f"Mining Fixer: could not render the reviewer control\n{traceback.format_exc()}")
        return text


def _request_status_on_show(card, side: str) -> None:
    """Start the narrow status plan when a configured card side is shown.

    Owner-authorised exception to Q-A15 (T86/T87/T89, 2026-12-30): this card
    + its same-line neighbours and same-word recovery sources are planned
    when either side is shown. One narrow band read, one plan in flight,
    cached per epoch; the answer side shows ``Checking…`` while it runs, the
    question side stays untouched until a front-broken status lands. The
    status comes from that exact plan and the click reuses it (so the button
    can never be a false promise).
    """
    global _FIXED_SLOT
    note_id = _card_note_id(card)
    if _FIXED_SLOT is not None and _FIXED_SLOT[0] != note_id:
        _FIXED_SLOT = None
    if not _REVIEWER_BRIDGE_AVAILABLE:
        return
    try:
        cfg = _reviewer_config()
        if not bool(cfg.get("reviewer_control", True)):
            return
        if not _is_configured_card(card, cfg) or _is_locked(card, cfg):
            return
        if note_id is None:
            return
        if _FIXED_SLOT is not None and _FIXED_SLOT[0] == note_id:
            return
        _request_status(note_id)
    except Exception:
        print(f"Mining Fixer: reviewer {side} status check failed\n{traceback.format_exc()}")


def _on_reviewer_did_show_question(card) -> None:
    """Run the narrow plan when the question is revealed (T89).

    The question side gets no visible checking chip; a front-broken status is
    injected by ``_update_control`` when the plan lands, and the answer hook
    then reuses the cached status/preview without planning again.
    """
    _request_status_on_show(card, "question")


def _on_reviewer_did_show_answer(card) -> None:
    """Run the narrow plan when the answer is revealed (or reuse the
    question's cached result), with ``Checking…`` visible in the button."""
    _request_status_on_show(card, "answer")


def _update_control(
    note_id: int, status: reviewer_status.Status, *, question: bool | None = None
) -> None:
    """Send a status to the control on the side that should show it.

    ``question`` is the override for a fix that started on the question side:
    its lifecycle (fixing → fixed/clean) must be allowed to update the DOM on
    the side where the click happened. Click outcomes leave it ``None`` and
    are injected on the question side only when ``Status.front`` says the
    card's own front is broken (QUALITY Q-A12); a back-only or neighbour-only
    result removes a stale control without rendering on the question.
    """
    if mw is None:
        return
    reviewer = getattr(mw, "reviewer", None)
    card = getattr(reviewer, "card", None)
    if card is None or _card_note_id(card) != note_id:
        return
    side = getattr(reviewer, "state", None)
    rendered_status = status
    if side == "answer":
        pass
    elif side == "question":
        if question is None and not status.front:
            keep_current = note_id == _FIX_IN_FLIGHT or (
                _FIXED_SLOT is not None and _FIXED_SLOT[0] == note_id and _FIXED_SLOT[1].front
            )
            if keep_current:
                return
            rendered_status = reviewer_status.clean(note_id)
        if question is False:
            return
    else:
        return
    web = getattr(reviewer, "web", None)
    if web is None or not hasattr(web, "eval"):
        return
    try:
        web.eval(reviewer_status.render_update_js(note_id, rendered_status))
    except Exception as exc:
        print(f"Mining Fixer: could not update the reviewer control: {exc}")


def _reviewer_shows(note_id: int) -> bool:
    reviewer = getattr(mw, "reviewer", None) if mw is not None else None
    card = getattr(reviewer, "card", None)
    return card is not None and _card_note_id(card) == note_id


def _request_status(note_id: int) -> None:
    """Run the one narrow back-card plan behind the status; one in flight.

    Law (QUALITY Q-A15/T87): the control's status is derived from the exact
    :func:`collection_io.plan_reviewer_preview` a click applies — this card
    plus its same-line neighbours only, no ±2-band margin, no word-mate
    fetch. A button is shown iff that plan selects rows; the cached preview
    is reused by the click, so the button can never promise work the click
    then fails to find (the 土竜 false-positive bug).
    """
    global _STATUS_IN_FLIGHT, _STATUS_PENDING, _STATUS_EPOCH_AT_START
    if mw is None or getattr(mw, "col", None) is None:
        return
    if not _reviewer_shows(note_id):
        return
    cached = _cached_status(note_id)
    if cached is not None:
        if note_id != _FIX_IN_FLIGHT:
            _update_control(note_id, cached)
        return
    if note_id == _STATUS_IN_FLIGHT:
        return
    if _STATUS_IN_FLIGHT is not None:
        _STATUS_PENDING = note_id
        return
    _STATUS_IN_FLIGHT = note_id
    _STATUS_EPOCH_AT_START = _STATUS_EPOCH
    from .collection_io import plan_reviewer_in_background, plan_reviewer_preview

    cfg = _reviewer_config()
    started = plan_reviewer_in_background(
        mw,
        cfg,
        note_id,
        lambda preview: _status_done(note_id, preview),
        lambda exc: _status_failed(note_id, exc),
    )
    if started:
        return
    try:
        preview = plan_reviewer_preview(mw.col, cfg, note_id)
    except Exception as exc:
        _status_failed(note_id, exc)
        return
    _status_done(note_id, preview)


def _status_done(note_id: int, preview) -> None:
    global _STATUS_IN_FLIGHT, _STATUS_PENDING
    stale = _STATUS_EPOCH_AT_START != _STATUS_EPOCH
    try:
        if not stale:
            status = _status_from_preview(note_id, preview)
            _store_status(note_id, status)
            if getattr(preview, "plan", None) is not None and not getattr(preview, "error", None):
                _store_preview(note_id, preview)
            if note_id != _FIX_IN_FLIGHT:
                _update_control(note_id, status)
    except Exception:
        print(f"Mining Fixer: reviewer status failed\n{traceback.format_exc()}")
        if not stale:
            _update_control(note_id, reviewer_status.error(note_id, "could not read the plan"))
    finally:
        _STATUS_IN_FLIGHT = None
        pending = _STATUS_PENDING
        _STATUS_PENDING = None
        if stale and _reviewer_shows(note_id):
            pending = note_id
        if pending is not None:
            _request_status(pending)


def _status_failed(note_id: int, exc: Exception) -> None:
    global _STATUS_IN_FLIGHT, _STATUS_PENDING
    _STATUS_IN_FLIGHT = None
    print(f"Mining Fixer: reviewer status check failed: {exc}")
    if note_id != _FIX_IN_FLIGHT:
        _update_control(
            note_id,
            reviewer_status.error(note_id, "could not check this card — see the debug console"),
        )
    pending = _STATUS_PENDING
    _STATUS_PENDING = None
    if pending is not None and pending != note_id:
        _request_status(pending)


def _reviewer_morph_tokenizer():
    """The planner's morph tokenizer for the front verdict, or ``None``.

    ``None`` keeps the conservative placeable-spelling-only verdict; the
    entry point never raises for a cosmetic side judgement (rule 10).
    """
    try:
        from .collection_io import japanese_support_morph_tokenizer

        return japanese_support_morph_tokenizer(
            getattr(mw, "col", None) if mw is not None else None
        )
    except Exception:
        return None


def _status_from_preview(note_id: int, preview) -> reviewer_status.Status:
    from .batch import default_ops, select

    error = getattr(preview, "error", None)
    if error:
        return reviewer_status.error(note_id, str(error))
    plan = getattr(preview, "plan", None)
    if plan is None:
        return reviewer_status.error(note_id, "the plan could not be built")
    selection = select(plan, default_ops(_reviewer_config()))
    neighbours = tuple(getattr(preview, "neighbours", ()) or ())
    word_duplicates = tuple(getattr(preview, "word_duplicates", ()) or ())
    records = getattr(preview, "records_by_id", None) or {}
    return reviewer_status.status_from_plan(
        plan,
        selection,
        note_id,
        neighbours,
        target=records.get(note_id),
        word_duplicates=word_duplicates,
        morph_tokenizer=_reviewer_morph_tokenizer(),
    )


def _is_reviewer_context(context) -> bool:
    return all(hasattr(context, name) for name in ("card", "web", "state", "mw"))


def _on_js_message(handled, message, context):
    """Route this add-on's bridge messages; never let the reviewer link handler see them.

    A ``status`` message plans nothing (QUALITY Q-A15): statuses are computed
    only by a fix click, never on request from rendered HTML.
    """
    request = reviewer_status.parse_message(message)
    if request is None:
        return handled
    try:
        kind, note_id = request
        if not _is_reviewer_context(context):
            return (True, None)
        card = getattr(context, "card", None)
        if card is None or _card_note_id(card) != note_id:
            return (True, None)
        if kind == "status":
            return (True, None)
        _start_reviewer_fix(context, note_id)
    except Exception:
        print(f"Mining Fixer: reviewer bridge failed\n{traceback.format_exc()}")
    return (True, None)


def _tooltip(message: str) -> None:
    try:
        from aqt.utils import tooltip

        tooltip(message, parent=mw)
    except Exception:
        print(message)


def _show_info(message: str) -> None:
    try:
        from aqt.utils import showInfo

        showInfo(message, parent=mw)
    except Exception:
        print(message)


def _start_reviewer_fix(reviewer, note_id: int) -> None:
    """Plan the clicked card (and its same-line neighbours), then apply it."""
    global _FIX_IN_FLIGHT
    col = getattr(mw, "col", None) if mw is not None else None
    if _FIX_IN_FLIGHT is not None or col is None:
        return
    _FIX_IN_FLIGHT = note_id
    # A click can happen on either side; let the fix lifecycle update the side
    # the learner is looking at, not only the answer (Q-A12).
    _update_control(note_id, reviewer_status.fixing(note_id), question=True)
    from .collection_io import plan_reviewer_in_background, plan_reviewer_preview

    cached = _cached_preview(note_id)
    if cached is not None:
        _fix_plan_ready(reviewer, note_id, cached)
        return
    cfg = _reviewer_config()
    started = plan_reviewer_in_background(
        mw,
        cfg,
        note_id,
        lambda preview: _fix_plan_ready(reviewer, note_id, preview),
        lambda exc: _fix_failed(reviewer, note_id, exc),
    )
    if started:
        return
    try:
        preview = plan_reviewer_preview(col, cfg, note_id)
    except Exception as exc:
        _fix_failed(reviewer, note_id, exc)
        return
    _fix_plan_ready(reviewer, note_id, preview)


def _fix_plan_ready(reviewer, note_id: int, preview) -> None:
    global _FIX_IN_FLIGHT
    col = getattr(mw, "col", None) if mw is not None else None
    if col is None:
        _fix_failed(reviewer, note_id, RuntimeError("Anki is not ready"))
        return
    try:
        error = getattr(preview, "error", None)
        if error:
            _fix_failed(reviewer, note_id, RuntimeError(str(error)))
            return
        plan = getattr(preview, "plan", None)
        if plan is None:
            _fix_failed(reviewer, note_id, RuntimeError("the plan could not be built"))
            return
        from .batch import default_ops, select
        from .collection_io import build_batch_decision

        cfg = _reviewer_config()
        selection = select(plan, default_ops(cfg))
        status = _status_from_preview(note_id, preview)
        if not selection.rows:
            _FIX_IN_FLIGHT = None
            _store_status(note_id, status)
            _update_control(note_id, status, question=True)
            _tooltip("Mining Fixer: nothing to fix on this card.")
            return
        decision = build_batch_decision(col, plan, selection.rows, cfg)
        if not decision.row_count():
            _FIX_IN_FLIGHT = None
            _bump_status_epoch()
            # Clear the click's "Fixing…" chip; the next answer display
            # re-runs the narrow plan (Q-A15/T87).
            _update_control(note_id, reviewer_status.clean(note_id), question=True)
            _tooltip("Mining Fixer: nothing to fix — the card changed since the check.")
            return
        meta = {
            "kind": "reviewer",
            "run": plan.version,
            "deck": cfg.get("deck_name"),
            "scope": list(getattr(preview, "scope", ()) or ()),
            "rows": decision.row_count(),
        }
        _start_apply(reviewer, note_id, cfg, preview, decision, meta)
    except Exception as exc:
        _fix_failed(reviewer, note_id, exc)


def _start_apply(reviewer, note_id: int, cfg: dict, preview, decision, meta: dict) -> None:
    from anki.collection import OpChanges
    from aqt.operations import CollectionOp

    from .collection_io import apply_plan_to_fixpoint

    if mw is None:
        _fix_failed(reviewer, note_id, RuntimeError("Anki is not ready"))
        return
    parent = mw

    class _Outcome:
        def __init__(self, result) -> None:
            self.result = result
            # The current side is re-rendered by the add-on below; a full Anki
            # reset would re-fetch the study queue and flip the card's side.
            self.changes = OpChanges()

    def op(col):
        result = apply_plan_to_fixpoint(
            col,
            cfg,
            tuple(getattr(preview, "scope", ()) or ()),
            meta,
            first_decision=decision,
            take_backup=False,
            initial_records=getattr(preview, "records_by_id", None),
        )
        return _Outcome(result)

    CollectionOp(parent, op).success(
        lambda outcome: _fix_applied(reviewer, note_id, outcome.result)
    ).failure(lambda exc: _fix_failed(reviewer, note_id, exc)).run_in_background()


def _fix_applied(reviewer, note_id: int, result) -> None:
    global _FIX_IN_FLIGHT, _FIXED_SLOT
    _FIX_IN_FLIGHT = None
    _bump_status_epoch()
    # The learner may have clicked on either side. A front fix keeps its green
    # confirmation on the front; an answer fix stays an answer-side chip.
    front = getattr(reviewer, "state", None) == "question"
    writes = int(getattr(result, "writes", 0) or 0)
    modified = int(getattr(result, "modified", 0) or 0)
    problems = list(getattr(result, "problems", ()) or ())
    wrote = writes if getattr(result, "log_path", None) is not None else 0
    if problems:
        if wrote:
            # The fix landed: confirm quietly like a clean run and leave the
            # problems in the debug console (plus the warning chip below);
            # a modal listing neighbour bookkeeping interrupts the review
            # (owner decision 2026-12-15).
            from .report import apply_result_tooltip, print_problems

            print_problems(problems)
            _tooltip(apply_result_tooltip(modified, wrote))
        else:
            from .report import apply_result_lines

            _show_info(
                "\n".join(apply_result_lines(modified=modified, writes=wrote, problems=problems))
            )
        status = (
            reviewer_status.fixed_with_warning(
                note_id, "the fix was written, but one thing still needs a look", front=front
            )
            if wrote
            else reviewer_status.failed(note_id, "nothing was changed; see the message")
        )
        if wrote and _reviewer_shows(note_id):
            _FIXED_SLOT = (note_id, status)
        _update_control(note_id, status, question=True)
    elif wrote:
        from .report import apply_result_tooltip

        _tooltip(apply_result_tooltip(modified, wrote))
        applied = reviewer_status.applied(note_id, modified, wrote, front=front)
        if _reviewer_shows(note_id):
            _FIXED_SLOT = (note_id, applied)
        _update_control(note_id, applied, question=True)
    else:
        _tooltip("Mining Fixer: nothing to fix.")
        _update_control(note_id, reviewer_status.clean(note_id), question=True)
    try:
        _refresh_after_fix(reviewer)
    except Exception:
        print(f"Mining Fixer: reviewer refresh failed\n{traceback.format_exc()}")


def _fix_failed(reviewer, note_id: int, exc: Exception) -> None:
    global _FIX_IN_FLIGHT
    _FIX_IN_FLIGHT = None
    print(f"Mining Fixer: could not fix the reviewer card: {exc}")
    _bump_status_epoch()
    _update_control(note_id, reviewer_status.failed(note_id, "the fix failed"), question=True)
    with contextlib.suppress(Exception):
        _refresh_after_fix(reviewer)
    _show_info("Mining Fixer: could not fix this card — see the debug console.")


def _refresh_after_fix(reviewer) -> None:
    """Keep the current side visible and the host's caches in sync (Q-A9)."""
    from .collection_io import notify_collection_changed

    notify_collection_changed(reset=False, reload_reviewer=False)
    if not _redraw_reviewer_side(reviewer):
        notify_collection_changed()


def _redraw_reviewer_side(reviewer) -> bool:
    """Re-render the current side from the live note, without replaying audio.

    Anki's ``mw.reset()`` marks every change flag, so the reviewer's
    ``op_executed`` schedules a study-queue re-fetch and a fixed answer
    disappears behind the question. This is the same render path Anki uses
    (``_mungeQA`` + ``card_will_show`` + ``_showAnswer``/``_showQuestion``)
    minus the audio call. The question path passes the fresh answer as well,
    because ``_showQuestion`` caches it for the later flip.
    """
    card = getattr(reviewer, "card", None)
    if card is None:
        return True
    try:
        if hasattr(card, "load"):
            card.load()
        side = getattr(reviewer, "state", None)
        web = getattr(reviewer, "web", None)
        if web is None or not hasattr(web, "eval"):
            return False
        munge = getattr(reviewer, "_mungeQA", None)
        if side == "answer":
            answer = card.answer()
            if callable(munge):
                answer = munge(answer)
            if gui_hooks is not None:
                answer = gui_hooks.card_will_show(str(answer), card, "reviewAnswer")
            web.eval(f"_showAnswer({json.dumps(answer)});")
            return True
        if side == "question":
            question = card.question()
            if callable(munge):
                question = munge(question)
            if gui_hooks is not None:
                question = gui_hooks.card_will_show(str(question), card, "reviewQuestion")
            answer = card.answer()
            col = getattr(mw, "col", None) if mw is not None else None
            escape = getattr(getattr(col, "media", None), "escape_media_filenames", None)
            if callable(escape):
                answer = escape(answer)
            web.eval(
                f"_showQuestion({json.dumps(question)}, {json.dumps(answer)}, "
                "document.body.className);"
            )
            return True
        return True
    except Exception:
        print(f"Mining Fixer: in-place reviewer refresh failed\n{traceback.format_exc()}")
        return False


def _on_undo() -> None:
    from aqt.utils import showInfo, showWarning

    try:
        from .collection_io import (
            apply_decision,
            latest_run_log,
            notify_collection_changed,
            restore_from_log,
        )

        if mw is None or mw.col is None:
            showInfo("Open a profile first.")
            return
        found = latest_run_log()
        if found is None:
            showInfo("Mining Fixer: no run to undo.")
            return
        path, log = found
        decision = restore_from_log(mw.col, log)
        if not decision.row_count() and not decision.skipped:
            showInfo("Mining Fixer: that run is already undone.")
            return
        notes = apply_decision(mw.col, decision)
        if decision.row_count() and not notes:
            showWarning("Mining Fixer: undo could not write to the collection — undo log kept.")
            return
        if notes:
            notify_collection_changed()
        changes = decision.row_count()
        lines = [
            f"Restored {changes} change{'s' if changes != 1 else ''} "
            f"on {notes} card{'s' if notes != 1 else ''}."
        ]
        if decision.skipped:
            skipped_count = len(decision.skipped)
            was = "was" if skipped_count == 1 else "were"
            lines.append(
                f"{skipped_count} card{'s' if skipped_count != 1 else ''} {was} "
                "edited since the run and left alone:"
            )
            lines.extend(
                f"• card {skipped.note_id} — {skipped.reason}" for skipped in decision.skipped[:5]
            )
            if len(decision.skipped) > 5:
                lines.append(f"... and {len(decision.skipped) - 5} more.")
        # Archive the log so the same run cannot be undone twice by accident.
        path.rename(path.with_name(f"undone-{path.name.removeprefix('run-')}"))
        if decision.skipped:
            showInfo("\n".join(lines))
        else:
            _tooltip(
                f"Mining Fixer: restored {changes} change{'s' if changes != 1 else ''} "
                f"on {notes} card{'s' if notes != 1 else ''}."
            )
    except Exception:
        print(f"Mining Fixer: undo failed\n{traceback.format_exc()}")
        showWarning("Mining Fixer: undo failed — see the debug console.")


def _on_settings() -> None:
    from aqt.utils import showWarning

    try:
        from .settings_dialog import open_settings_dialog

        open_settings_dialog()
    except Exception:
        print(f"Mining Fixer: settings failed\n{traceback.format_exc()}")
        showWarning("Mining Fixer: settings failed — see the debug console.")


def _add_menu_entries() -> None:
    """Add the Tools entries once the main window (and its menu) exists."""
    global _menu_added
    if not _menu_added and mw is not None and hasattr(mw, "form"):
        try:
            menu = mw.form.menuTools
            preview_action = menu.addAction(PREVIEW_LABEL)
            if preview_action is not None:
                preview_action.triggered.connect(lambda _checked=False: _on_preview())
                menu.insertSeparator(preview_action)
            undo_action = menu.addAction(UNDO_LABEL)
            if undo_action is not None:
                undo_action.triggered.connect(lambda _checked=False: _on_undo())
            settings_action = menu.addAction(SETTINGS_LABEL)
            if settings_action is not None:
                menu.insertSeparator(settings_action)
                settings_action.triggered.connect(lambda _checked=False: _on_settings())
            _menu_added = True
        except Exception:
            print(f"Mining Fixer: could not add the Tools menu entries\n{traceback.format_exc()}")
    _add_reviewer_shortcut()


if mw is not None:
    _add_menu_entries()
    with contextlib.suppress(Exception):  # a banner must never break startup
        print(f"Mining Fixer {addon_version()} loaded.")

# main_window_did_init fires once the menu bar exists; the import-time call
# above covers the common case, and this makes the entry point robust if
# Anki ever loads add-ons earlier in startup.
if gui_hooks is not None:
    gui_hooks.main_window_did_init.append(_add_menu_entries)
    gui_hooks.browser_will_show_context_menu.append(_on_browser_context_menu)
    if hasattr(gui_hooks, "browser_will_show"):
        gui_hooks.browser_will_show.append(_on_browser_will_show)
    if hasattr(gui_hooks, "reviewer_will_show_context_menu"):
        gui_hooks.reviewer_will_show_context_menu.append(_on_reviewer_context_menu)
    # The Reviewer control needs both the render filter and the bridge. If
    # either is missing on an older host, no control is rendered.
    if hasattr(gui_hooks, "webview_did_receive_js_message"):
        gui_hooks.webview_did_receive_js_message.append(_on_js_message)
        _REVIEWER_BRIDGE_AVAILABLE = True
    if _REVIEWER_BRIDGE_AVAILABLE and hasattr(gui_hooks, "card_will_show"):
        gui_hooks.card_will_show.append(_on_card_will_show)
    if _REVIEWER_BRIDGE_AVAILABLE and hasattr(gui_hooks, "reviewer_did_show_question"):
        gui_hooks.reviewer_did_show_question.append(_on_reviewer_did_show_question)
    if _REVIEWER_BRIDGE_AVAILABLE and hasattr(gui_hooks, "reviewer_did_show_answer"):
        gui_hooks.reviewer_did_show_answer.append(_on_reviewer_did_show_answer)
    if hasattr(gui_hooks, "operation_did_execute"):
        gui_hooks.operation_did_execute.append(_on_operation_did_execute)
