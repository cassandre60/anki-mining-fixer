"""The Reviewer control's pure rules: status mapping, HTML, bridge parsing."""

from __future__ import annotations

from mining_fixer import reviewer_status as rs
from mining_fixer.batch import allowed_ops, default_ops, select
from mining_fixer.matching import NoteRecord
from mining_fixer.plan import (
    OP_BOLD_CLOZE_WORD,
    OP_EXPAND_SENTENCE,
    OP_FILL,
    OP_REPAIR_EXPRESSION,
    OP_REPAIR_SENTENCE,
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


def record(fields: dict[str, str] | None = None, *, tags: tuple[str, ...] = ()) -> NoteRecord:
    values = {
        "Expression": "何じゃ",
        "Sentence": "何じゃそれ",
        "Definition": "what",
    }
    values.update(fields or {})
    return NoteRecord(
        note_id=1,
        notetype_id=42,
        fields=values,
        tags=frozenset(tags),
    )


def status_for(plan: Plan, note_id: int = 1, neighbours=(), ops=None, target=None) -> rs.Status:
    selection = select(plan, default_ops({}) if ops is None else ops)
    return rs.status_from_plan(plan, selection, note_id, neighbours, target=target)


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


def test_a_front_bold_repair_marks_the_front_broken():
    plan = Plan(writes=(w(1, "Sentence", OP_BOLD_CLOZE_WORD),))
    status = status_for(plan, target=record())
    assert status.state is rs.State.NEEDS
    assert status.front is True
    assert rs.should_show_on_question(status) is True


def test_a_cloze_fallback_bold_does_not_mark_the_front_broken():
    # The front template rebuilds the bold from a complete trio, so the stored
    # Sentence being bold-less is not visible to the learner.
    target = record(
        {
            "Sentence": "何じゃそれです",
            "cloze-prefix": "何じゃ",
            "cloze-body": "それ",
            "cloze-suffix": "です",
        }
    )
    plan = Plan(writes=(w(1, "Sentence", OP_BOLD_CLOZE_WORD),))
    status = status_for(plan, target=target)
    assert status.state is rs.State.NEEDS
    assert status.front is False


def test_an_incomplete_cloze_trio_leaves_the_front_unbolded():
    # Without the suffix the template cannot rebuild the bold, so the repair
    # is visible on the question side.
    target = record(
        {
            "Sentence": "何じゃそれ",
            "cloze-prefix": "何じゃ",
            "cloze-body": "それ",
            "cloze-suffix": "",
        }
    )
    plan = Plan(writes=(w(1, "Sentence", OP_BOLD_CLOZE_WORD),))
    assert status_for(plan, target=target).front is True


def test_a_wrong_bold_is_a_front_defect():
    target = record({"Sentence": "<b>違う</b>何じゃそれ"})
    plan = Plan(writes=(w(1, "Sentence", OP_BOLD_CLOZE_WORD),))
    assert status_for(plan, target=target).front is True


def test_a_fragment_sentence_marks_the_front_broken():
    plan = Plan(writes=(w(1, "Sentence", OP_EXPAND_SENTENCE),))
    assert status_for(plan, target=record()).front is True


def test_a_neighbour_only_front_defect_does_not_mark_the_front_broken():
    plan = Plan(writes=(w(2, "Sentence", OP_BOLD_CLOZE_WORD),))
    status = status_for(plan, neighbours=(2,), target=record())
    assert status.state is rs.State.NEEDS
    assert status.front is False
    assert rs.should_show_on_question(status) is False


def test_a_back_only_repair_does_not_mark_the_front_broken():
    plan = Plan(writes=(w(1, "Source", OP_FILL),))
    assert status_for(plan, target=record()).front is False


def test_a_cosmetic_sentence_repair_does_not_mark_the_front_broken():
    plan = Plan(writes=(w(1, "Sentence", OP_REPAIR_SENTENCE),))
    assert status_for(plan, target=record()).front is False


def test_a_listening_front_is_never_broken():
    target = record(
        {
            "Expression": "何じゃ",
            "Sentence": "何じゃ",
            "Definition": "",
            "Extended definition": "",
            "Frequency": "",
            "Sentence Audio": "[sound:scene.webm]",
        }
    )
    plan = Plan(writes=(w(1, "Sentence", OP_EXPAND_SENTENCE),))
    assert status_for(plan, target=target).front is False


def test_an_expression_repair_is_a_front_defect_only_without_a_sentence():
    plan = Plan(writes=(w(1, "Expression", OP_REPAIR_EXPRESSION),))
    assert status_for(plan, target=record()).front is False
    blank = record({"Expression": "ひと握り", "Sentence": ""})
    assert status_for(plan, target=blank).front is True


def test_a_blank_front_fill_marks_the_front_broken():
    plan = Plan(writes=(w(1, "Sentence", OP_FILL),))
    blank = record({"Expression": "", "Sentence": ""})
    assert status_for(plan, target=blank).front is True
    expression_only = record({"Expression": "何じゃ", "Sentence": ""})
    assert status_for(plan, target=expression_only).front is False


def test_should_show_on_question_needs_both_a_front_defect_and_a_visible_state():
    assert rs.should_show_on_question(rs.Status(rs.State.NEEDS, 1, "Fix", front=True))
    assert not rs.should_show_on_question(rs.Status(rs.State.NEEDS, 1, "Fix"))
    assert not rs.should_show_on_question(rs.clean(1))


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
    assert "the card's original text would be lost" in status.detail


def test_a_missing_source_is_reported_with_the_planner_wording():
    status = status_for(Plan(reasons={1: "no-parent-that-fills"}))
    assert status.state is rs.State.LEFT
    assert status.label == "No card to copy from"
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
    assert "1 neighbour left alone" in status.detail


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
    assert rs.render_control(rs.Status(rs.State.CLEAN, 7, "Nothing to fix ✓")) == ""


def test_the_checking_control_is_hidden():
    assert rs.render_control(rs.checking(7)) == ""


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
        assert rs.render_control(status) == ""


def test_the_update_js_removes_a_hidden_control():
    js = rs.render_update_js(7, rs.clean(7))
    assert "el.remove()" in js
    assert '"7"' in js
    assert rs.ELEMENT_ID in js


def test_the_update_js_injects_a_needs_control():
    js = rs.render_update_js(7, rs.Status(rs.State.NEEDS, 7, "Fix this card"))
    assert "insertAdjacentHTML" in js
    assert "outerHTML" in js
    assert "Fix this card" in js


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
