"""The Reviewer control's pure rules: status mapping, HTML, bridge parsing."""

from __future__ import annotations

from mining_fixer import reviewer_status as rs
from mining_fixer.batch import allowed_ops, default_ops, select
from mining_fixer.plan import (
    OP_EXPAND_SENTENCE,
    OP_FILL,
    Plan,
    PlannedWrite,
)


def w(
    note_id: int,
    field: str,
    op: str,
    *,
    checked: bool = True,
    badges: tuple[str, ...] = (),
) -> PlannedWrite:
    return PlannedWrite(
        note_id=note_id,
        field=field,
        op=op,
        old_value="",
        new_value="value",
        default_checked=checked,
        badges=badges,
    )


def status_for(plan: Plan, note_id: int = 1, neighbours=(), ops=None) -> rs.Status:
    selection = select(plan, default_ops({}) if ops is None else ops)
    return rs.status_from_plan(plan, selection, note_id, neighbours)


def test_a_complete_card_is_green():
    status = status_for(Plan(reasons={1: "nothing-to-fill"}))
    assert status.state is rs.State.CLEAN
    assert status.label == "Nothing to fix ✓"
    assert status.clickable is False


def test_a_fillable_card_is_clickable():
    status = status_for(Plan(writes=(w(1, "Picture", OP_FILL),)))
    assert status.state is rs.State.NEEDS
    assert status.label == "Fix this card"
    assert status.clickable is True
    assert status.writes == 1


def test_a_neighbour_only_fix_names_the_neighbour():
    plan = Plan(writes=(w(2, "Picture", OP_FILL),))
    status = status_for(plan, neighbours=(2,))
    assert status.state is rs.State.NEEDS
    assert status.label == "Fix 1 neighbour"
    assert status.neighbour_notes == 1
    assert status.writes == 1


def test_card_and_neighbour_are_named_together():
    plan = Plan(writes=(w(1, "Picture", OP_FILL), w(2, "Picture", OP_FILL)))
    status = status_for(plan, neighbours=(2,))
    assert status.state is rs.State.NEEDS
    assert status.label == "Fix this card + 1 neighbour"
    assert status.neighbour_notes == 1
    assert status.writes == 2


def test_a_locked_card_is_not_clickable():
    status = status_for(Plan(reasons={1: "opted-out"}))
    assert status.state is rs.State.LOCKED
    assert status.label == "Locked (no-autofill)"
    assert status.clickable is False


def test_a_guarded_row_is_reported_left_alone():
    plan = Plan(
        writes=(
            w(
                1,
                "Sentence",
                OP_EXPAND_SENTENCE,
                checked=False,
                badges=("fragment-not-recoverable",),
            ),
        )
    )
    status = status_for(plan)
    assert status.state is rs.State.LEFT
    assert status.label == "Left alone"
    assert "fragment not recoverable" in status.detail


def test_a_missing_source_is_reported_with_the_planner_wording():
    status = status_for(Plan(reasons={1: "no-parent-that-fills"}))
    assert status.state is rs.State.LEFT
    assert status.label == "No source sibling"
    assert "no other card contains this sentence" in status.detail


def test_a_row_disabled_by_settings_is_not_called_clean():
    plan = Plan(writes=(w(1, "Sentence", OP_EXPAND_SENTENCE),))
    status = status_for(plan, ops=allowed_ops())
    assert status.state is rs.State.LEFT
    assert status.label == "Left alone"
    assert "settings" in status.detail


def test_a_clean_card_reports_a_left_alone_neighbour():
    plan = Plan(
        reasons={1: "nothing-to-fill"},
        writes=(
            w(
                2,
                "Sentence",
                OP_EXPAND_SENTENCE,
                checked=False,
                badges=("fragment-not-recoverable",),
            ),
        ),
    )
    status = status_for(plan, neighbours=(2,))
    assert status.state is rs.State.CLEAN
    assert "neighbour(s) left alone" in status.detail


def test_an_error_is_never_clickable():
    status = rs.error(1, "deck not found")
    assert status.state is rs.State.ERROR
    assert status.clickable is False
    assert status.detail == "deck not found"


def test_the_needs_control_carries_the_fix_message():
    html = rs.render_control(rs.Status(rs.State.NEEDS, 7, "Fix this card", "3 writes"))
    assert rs.ELEMENT_ID in html
    assert 'data-nid="7"' in html
    assert "onclick=\"pycmd('mining_fixer:reviewer:fix:7')\"" in html
    assert " disabled" not in html


def test_the_clean_control_is_hidden():
    html = rs.render_control(rs.Status(rs.State.CLEAN, 7, "Nothing to fix ✓"))
    assert "display:none" in html
    assert "<button" not in html
    assert "onclick" not in html


def test_the_checking_control_is_hidden_and_asks_for_a_status_only_when_rendering():
    requesting = rs.render_control(rs.checking(7), request=True)
    updating = rs.render_control(rs.checking(7), request=False)
    assert "display:none" in requesting
    assert "<button" not in requesting
    assert "<script>pycmd('mining_fixer:reviewer:status:7');</script>" in requesting
    assert "<script>" not in updating


def test_the_fixed_control_stays_visible():
    html = rs.render_control(rs.applied(7, 1, 3))
    assert "Fixed ✓" in html
    assert "display:none" not in html
    assert "<button" in html


def test_left_locked_and_error_controls_are_hidden():
    for status in (
        rs.Status(rs.State.LEFT, 7, "Left alone"),
        rs.locked(7),
        rs.error(7, "boom"),
    ):
        html = rs.render_control(status)
        assert "display:none" in html
        assert "<button" not in html


def test_the_update_js_targets_only_the_same_card():
    js = rs.render_update_js(7, rs.clean(7))
    assert "el.outerHTML" in js
    assert '"7"' in js
    assert rs.ELEMENT_ID in js


def test_detail_text_is_html_escaped():
    html = rs.render_control(
        rs.Status(rs.State.NEEDS, 1, "Fix this card", 'a "quote" <b>not bold</b>')
    )
    assert "&quot;quote&quot;" in html
    assert "&lt;b&gt;not bold&lt;/b&gt;" in html
    assert "<b>not bold</b>" not in html


def test_bridge_messages_parse_with_a_kind_and_a_note_id():
    assert rs.parse_message("mining_fixer:reviewer:status:123") == ("status", 123)
    assert rs.parse_message("mining_fixer:reviewer:fix:456") == ("fix", 456)


def test_foreign_or_malformed_messages_are_ignored():
    assert rs.parse_message("mining_fixer:reviewer:status:") is None
    assert rs.parse_message("mining_fixer:reviewer:status:-1") is None
    assert rs.parse_message("mining_fixer:reviewer:status:12x") is None
    assert rs.parse_message("another-addon:fix:1") is None
    assert rs.parse_message(None) is None  # type: ignore[arg-type]
