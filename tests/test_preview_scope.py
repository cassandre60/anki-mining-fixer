"""Scopes that grow past the selection: same-line neighbours and word duplicates.

``collection_io`` imports ``aqt``, so it is imported behind a stub. The preview
is built from an explicit record snapshot, so no Anki, Qt or collection is
started; the fake collection only answers the model lookup and media folder.
"""

from __future__ import annotations

import importlib
import sys
import types
from dataclasses import replace
from typing import Any

import pytest
from test_golden_scene import CFG as SCENE_CFG
from test_golden_scene import CHILD, PARENT

from mining_fixer.batch import default_ops, select
from mining_fixer.matching import DAY_MS, NoteRecord
from mining_fixer.plan import (
    PreparedSources,
    build_plan,
    expand_scope_with_definition_duplicates,
)

DEFINITION = (
    "人と人を結ぶ、人力を超えた不思議な力。"
    '<div>「こうなったのも何かの<span style="font-weight: bold;">━</span>」</div>'
)

CFG = {
    "deck_name": "Mining",
    "note_type_name": "Mining",
    "window_days": 3,
    "fix_neighbours": True,
}


@pytest.fixture
def controller(monkeypatch):
    for name in [n for n in list(sys.modules) if n == "aqt" or n.startswith("aqt.")]:
        del sys.modules[name]
    aqt: Any = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace(col=object())
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    sys.modules.pop("mining_fixer.collection_io", None)
    module = importlib.import_module("mining_fixer.collection_io")
    yield module
    sys.modules.pop("mining_fixer.collection_io", None)


class _Collection:
    """The collection calls ``plan_preview`` makes for a record snapshot."""

    def __init__(self) -> None:
        self.models = types.SimpleNamespace(id_for_name=lambda name: 1)
        self.media = types.SimpleNamespace(dir=lambda: None, strip=lambda text: text)


def _card(note_id: int, definition: str) -> NoteRecord:
    return NoteRecord(
        note_id=note_id,
        notetype_id=1,
        fields={
            "Expression": "縁",
            "reading": "えん",
            "Definition": definition,
            # Japanese, like the newest donor's gloss, so that gloss can
            # prove it adds content beyond it (script-aware gate, Q-D18);
            # the field itself is never written.
            "Extended definition": "<div>別の拡張定義</div>",
            "Sentence": "",
            "Source": "",
        },
    )


def _records() -> list[NoteRecord]:
    return [
        _card(1_728_590_093_237, "<div>older gloss</div>"),
        _card(1_758_826_213_607, DEFINITION),
        _card(1_796_829_009_791, ""),
    ]


def test_selecting_a_duplicate_adds_the_empty_definition_card(controller):
    ci = controller
    records = _records()
    donor = records[1]
    target = records[2]

    preview = ci.plan_preview(_Collection(), CFG, scope_note_ids=[donor.note_id], records=records)

    assert preview.error is None
    assert preview.word_duplicates == (target.note_id,)
    assert preview.scope == (donor.note_id, target.note_id)
    assert "same-word duplicate(s) added" in preview.scope_label
    rows = [w for w in preview.plan.writes if w.note_id == target.note_id]
    assert [(w.field, w.new_value) for w in rows] == [("Definition", DEFINITION)]
    assert rows[0].source_note_id == donor.note_id
    assert "word-duplicate" in rows[0].badges
    # The donor itself is never written, and the target did not need selecting.
    assert not [w for w in preview.plan.writes if w.note_id == donor.note_id]
    assert not [w for w in preview.plan.writes if w.field == "Extended definition"]


def test_the_duplicate_scope_does_not_depend_on_scene_neighbours(controller):
    ci = controller
    records = _records()
    donor = records[1]
    target = records[2]

    preview = ci.plan_preview(
        _Collection(),
        {**CFG, "fix_neighbours": False},
        scope_note_ids=[donor.note_id],
        records=records,
    )

    assert preview.neighbours == ()
    assert preview.word_duplicates == (target.note_id,)
    assert [w.note_id for w in preview.plan.writes if w.field == "Definition"] == [target.note_id]


def _scene_cfg(**overrides) -> dict:
    return {
        **SCENE_CFG,
        "deck_name": "Mining",
        "note_type_name": "Mining",
        "fix_neighbours": False,
        **overrides,
    }


def _far_reference() -> tuple[int, NoteRecord]:
    ref_id = CHILD.note_id - 619 * DAY_MS
    return ref_id, replace(PARENT, note_id=ref_id)


def test_plan_preview_named_reference_far_outside_window_fills(controller):
    ci = controller
    ref_id, ref = _far_reference()
    cfg = _scene_cfg()

    plain = ci.plan_preview(
        _Collection(), cfg, scope_note_ids=[CHILD.note_id], records=[ref, CHILD]
    )
    assert plain.error is None
    assert not [
        w for w in plain.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id
    ]

    preview = ci.plan_preview(
        _Collection(),
        cfg,
        scope_note_ids=[CHILD.note_id],
        records=[ref, CHILD],
        reference_note_ids=[ref_id],
    )
    assert preview.error is None
    assert preview.reference_note_ids == (ref_id,)
    assert preview.scope == (CHILD.note_id,)
    assert f"reference note {ref_id}" in preview.scope_label
    rows = [
        w for w in preview.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id
    ]
    assert rows
    assert all("explicit-reference" in w.badges for w in rows)


def test_plan_preview_rejects_missing_and_wrong_type_reference(controller):
    ci = controller
    missing = ci.plan_preview(
        _Collection(),
        _scene_cfg(),
        scope_note_ids=[CHILD.note_id],
        records=[CHILD],
        reference_note_ids=[123],
    )
    assert missing.error and "not found" in missing.error

    ref_id, ref = _far_reference()
    wrong = replace(ref, notetype_id=2)
    preview = ci.plan_preview(
        _Collection(),
        _scene_cfg(),
        scope_note_ids=[CHILD.note_id],
        records=[CHILD, wrong],
        reference_note_ids=[ref_id],
    )
    assert preview.error and "different note type" in preview.error


def test_plan_preview_rebuilds_sources_missing_scope_or_reference(controller):
    ci = controller
    ref_id, ref = _far_reference()
    cfg = _scene_cfg()

    # Caller-supplied cache lacks the selected target.
    ref_only = PreparedSources.build([ref], cfg)
    p1 = ci.plan_preview(
        _Collection(),
        cfg,
        scope_note_ids=[CHILD.note_id],
        records=[ref, CHILD],
        sources=ref_only,
        reference_note_ids=[ref_id],
    )
    assert p1.error is None
    assert [w for w in p1.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id]

    # Caller-supplied cache lacks the named reference.
    scope_only = PreparedSources.build([CHILD], cfg)
    p2 = ci.plan_preview(
        _Collection(),
        cfg,
        scope_note_ids=[CHILD.note_id],
        records=[ref, CHILD],
        sources=scope_only,
        reference_note_ids=[ref_id],
    )
    assert p2.error is None
    assert [w for w in p2.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id]


def test_plan_preview_never_promotes_reference_to_target(controller):
    ci = controller
    ref = replace(PARENT, note_id=CHILD.note_id - 1_000)
    other = replace(PARENT, note_id=CHILD.note_id - 2_000)
    preview = ci.plan_preview(
        _Collection(),
        _scene_cfg(fix_neighbours=True),
        scope_note_ids=[CHILD.note_id],
        records=[ref, other, CHILD],
        reference_note_ids=[ref.note_id],
    )
    assert preview.error is None
    assert ref.note_id not in preview.scope
    assert ref.note_id not in preview.neighbours
    assert other.note_id in preview.neighbours
    assert preview.scope == (CHILD.note_id, other.note_id)
    assert not [w for w in preview.plan.writes if w.note_id == ref.note_id]


def test_plan_preview_honours_expand_definition_duplicates_off(controller):
    # The flag itself still works for callers that pass it; the Reviewer
    # caller no longer does (owner decision 2026-12-16, Q-D18 — pinned in
    # tests/test_background_plan.py).
    ci = controller
    records = _records()
    donor = records[1]
    target = records[2]

    preview = ci.plan_preview(
        _Collection(),
        CFG,
        scope_note_ids=[donor.note_id],
        records=records,
        expand_definition_duplicates=False,
    )

    assert preview.word_duplicates == ()
    assert preview.scope == (donor.note_id,)
    assert "same-word duplicate" not in preview.scope_label
    assert not [w for w in preview.plan.writes if w.note_id == target.note_id]


# --- expansion closure (QUALITY Q-C12, Q-A2) --------------------------------
#
# Shape from card 1729105678019 (2026-12-26): twins A/B share a word and a
# scene but were mined 44 days apart, so B joins an A-rooted preview only as
# a same-word duplicate. B's own same-line neighbours C (empty Notes) and D
# (the Notes donor) sit near B, outside A's window. The closure must pull
# them into the same preview; otherwise meeting B next shows the Fix button
# again for C — a second run with work, which Q-A2 forbids.

_CLOSURE_PLAIN = (
    "（茂）兄ちゃん！今日も町に行くの？<br>（花子）私も行く！<br>（母）ダメよ<br>"
    "今日は荷車を引いていけないから乗せてもらって休んだりできないのよ"
)
_CLOSURE_RUBY = (
    "（ 茂[しげる]） 兄[にい]ちゃん！ 今日[きょう]も 町[まち]に 行[い]くの？<br>"
    "（ 花子[はなこ]） 私[わたし]も 行[い]く！<br>（ 母[はは]）ダメよ<br>"
    " 今日[きょう]は 荷車[にぐるま]を 引[い]いていけないから"
    " 乗[の]せてもらって 休[やす]んだりできないのよ"
)
_CLOSURE_NOTES = "荷[に]物[もつ] : noun, luggage<br><div>引[ひ]く -て : to pull</div>"
_CLOSURE_GLOSS = "<div>五十音図マ行第五段の仮名。両唇鼻音の有声子音。</div>"

_A_ID = 1_700_000_000_000
_B_ID = _A_ID + 44 * DAY_MS
_D_ID = _B_ID + 300_000
_C_ID = _B_ID + 600_000


def _closure_card(note_id, *, expression, reading, furigana, definition, notes, sentence):
    return NoteRecord(
        note_id=note_id,
        notetype_id=1,
        fields={
            "Expression": expression,
            "reading": reading,
            "furigana": furigana,
            "Definition": definition,
            "Extended definition": "",
            "Sentence": sentence,
            "Sentence (furigana)": _CLOSURE_RUBY,
            "Sentence Audio": "[sound:scene.mp3]",
            "Picture": '<img src="p.webp">',
            "Source": "Show S01E01 (1m34s)",
            "Translation": "",
            "Notes": notes,
            "context": "",
            "Kanji Notes": "",
            "Word Audio": f"[sound:w_{note_id}.mp3]",
            "Pitch Accent": "",
            "Frequency": "",
            "cloze-prefix": "",
            "cloze-body": "",
            "cloze-suffix": "",
        },
        tags=frozenset({"yomitan"}),
    )


def _closure_records() -> list[NoteRecord]:
    sent_mo = _CLOSURE_PLAIN.replace("私も行く", "私<b>も</b>行く")
    sent_dame = _CLOSURE_PLAIN.replace("（母）ダメよ", "（母）<b>ダメ</b>よ")
    sent_niguruma = _CLOSURE_PLAIN.replace("今日は荷車を", "今日は<b>荷車</b>を")
    return [
        _closure_card(
            _A_ID,
            expression="も",
            reading="も",
            furigana="も",
            definition=_CLOSURE_GLOSS,
            notes="",
            sentence=sent_mo,
        ),
        _closure_card(
            _B_ID,
            expression="も",
            reading="も",
            furigana="も",
            definition="",
            notes="",
            sentence=sent_mo,
        ),
        _closure_card(
            _D_ID,
            expression="荷車",
            reading="にぐるま",
            furigana="荷車[にぐるま]",
            definition="<div>車の一種で荷を載せる車。</div>",
            notes=_CLOSURE_NOTES,
            sentence=sent_niguruma,
        ),
        _closure_card(
            _C_ID,
            expression="駄目",
            reading="だめ",
            furigana="ダメ",
            definition="<div>役に立たないこと。</div>",
            notes="",
            sentence=sent_dame,
        ),
    ]


def _closure_cfg(**overrides) -> dict:
    cfg = {
        **SCENE_CFG,
        "deck_name": "Mining",
        "note_type_name": "Mining",
        "fix_neighbours": True,
        "scene_optin_fields": ["Notes"],
        "notes_autocheck": True,
        "batch_copy_definition": True,
        "batch_regenerate_furigana": False,
        "applied_tag": "auto-filled",
    }
    cfg.update(overrides)
    return cfg


def _apply_rows(records, rows):
    by_id = {r.note_id: r for r in records}
    for write in rows:
        record = by_id[write.note_id]
        if write.field == "tags":
            by_id[write.note_id] = replace(record, tags=frozenset(write.new_value.split()))
        else:
            fields = dict(record.fields)
            fields[write.field] = write.new_value
            by_id[write.note_id] = replace(record, fields=fields)
    return list(by_id.values())


def _fixpoint_over_scope(records, cfg, scope):
    current = list(records)
    for _ in range(4):
        plan = build_plan(current, cfg, scope_note_ids=list(scope))
        rows = select(plan, default_ops(cfg)).rows
        if not rows:
            return current
        current = _apply_rows(current, rows)
    return current


def test_neighbour_of_a_word_duplicate_joins_the_same_apply_and_converges(controller):
    ci = controller
    cfg = _closure_cfg()
    records = _closure_records()

    preview = ci.plan_preview(_Collection(), cfg, scope_note_ids=[_A_ID], records=records)

    assert preview.error is None
    assert preview.word_duplicates == (_B_ID,)
    assert preview.neighbours == (_D_ID, _C_ID)
    assert preview.scope == (_A_ID, _B_ID, _D_ID, _C_ID)
    writes = {(w.note_id, w.field): w for w in preview.plan.writes}
    assert writes[(_B_ID, "Definition")].new_value == _CLOSURE_GLOSS
    assert writes[(_B_ID, "Notes")].new_value == _CLOSURE_NOTES
    assert writes[(_C_ID, "Notes")].new_value == _CLOSURE_NOTES
    assert "scene-neighbour" in writes[(_C_ID, "Notes")].badges

    # Confluence (Q-A2 across roots): after this Apply reaches its fixpoint,
    # re-probing from the duplicate or from its neighbour finds no new
    # targets and no selected rows — the button cannot reappear.
    fixed = _fixpoint_over_scope(records, cfg, preview.scope)
    for root in (_B_ID, _C_ID):
        probe = ci.plan_preview(_Collection(), cfg, scope_note_ids=[root], records=fixed)
        assert probe.error is None
        assert set(probe.scope) <= set(preview.scope)
        assert select(probe.plan, default_ops(cfg)).rows == ()


def test_duplicate_of_a_neighbour_joins_the_same_apply(controller):
    ci = controller
    cfg = _closure_cfg()
    neighbour_id = _A_ID + 600_000
    duplicate_id = _A_ID + 44 * DAY_MS
    sent_mo = _CLOSURE_PLAIN.replace("私も行く", "私<b>も</b>行く")
    sent_niguruma = _CLOSURE_PLAIN.replace("今日は荷車を", "今日は<b>荷車</b>を")
    gloss = "<div>車の一種で荷を載せる車。</div>"
    records = [
        _closure_card(
            _A_ID,
            expression="も",
            reading="も",
            furigana="も",
            definition=_CLOSURE_GLOSS,
            notes="",
            sentence=sent_mo,
        ),
        _closure_card(
            neighbour_id,
            expression="荷車",
            reading="にぐるま",
            furigana="荷車[にぐるま]",
            definition=gloss,
            notes=_CLOSURE_NOTES,
            sentence=sent_niguruma,
        ),
        _closure_card(
            duplicate_id,
            expression="荷車",
            reading="にぐるま",
            furigana="荷車[にぐるま]",
            definition="",
            notes=_CLOSURE_NOTES,
            sentence=sent_niguruma,
        ),
    ]

    preview = ci.plan_preview(_Collection(), cfg, scope_note_ids=[_A_ID], records=records)

    assert preview.error is None
    assert preview.neighbours == (neighbour_id,)
    assert preview.word_duplicates == (duplicate_id,)
    rows = [w for w in preview.plan.writes if w.note_id == duplicate_id]
    assert [(w.field, w.new_value) for w in rows] == [("Definition", gloss)]
    assert "word-duplicate" in rows[0].badges


# --- identity cascade (QUALITY Q-A2, card 1726252908976, 2026-12-29) -------
#
# Shape from the live log: the reviewed card's Expression is the inflected
# surface form 強く; its own furigana records the dictionary form 強い, so
# this run's repair rewrites it. Same-word duplicates mined under 強い sit
# outside the reviewed card's window, and the duplicate's own same-line
# neighbours sit near the duplicate. Grouping scope expansion by the
# pre-repair spelling left the duplicates (and their neighbours) for a
# second click on the same card — the floating button offered the fix
# twice in a row. Expansion must group by the identity the run leaves
# behind, in both directions.

_IDENTITY_GLOSS = "<div>強さが大きいさま。</div>"


def _identity_records(
    *,
    root_expression: str,
    root_sentence: str,
    dup_expression: str,
    root_reading: str = "つよい",
):
    sent_dame = _CLOSURE_PLAIN.replace("（母）ダメよ", "（母）<b>ダメ</b>よ")
    sent_niguruma = _CLOSURE_PLAIN.replace("今日は荷車を", "今日は<b>荷車</b>を")
    return [
        _closure_card(
            _A_ID,
            expression=root_expression,
            reading=root_reading,
            furigana="強[つよ]い",
            definition=_IDENTITY_GLOSS,
            notes="",
            sentence=root_sentence,
        ),
        _closure_card(
            _B_ID,
            expression=dup_expression,
            reading="つよい",
            furigana="強[つよ]い",
            definition="",
            notes="",
            sentence=_CLOSURE_PLAIN,
        ),
        _closure_card(
            _D_ID,
            expression="荷車",
            reading="にぐるま",
            furigana="荷車[にぐるま]",
            definition="<div>車の一種で荷を載せる車。</div>",
            notes=_CLOSURE_NOTES,
            sentence=sent_niguruma,
        ),
        _closure_card(
            _C_ID,
            expression="駄目",
            reading="だめ",
            furigana="ダメ",
            definition="<div>役に立たないこと。</div>",
            notes="",
            sentence=sent_dame,
        ),
    ]


def _assert_identity_converges(controller, cfg, records, preview):
    ci = controller
    assert preview.error is None
    assert preview.word_duplicates == (_B_ID,)
    assert preview.neighbours == (_D_ID, _C_ID)
    assert preview.scope == (_A_ID, _B_ID, _D_ID, _C_ID)

    fixed = _fixpoint_over_scope(records, cfg, preview.scope)
    by_id = {r.note_id: r for r in fixed}
    assert by_id[_A_ID].get("Expression") == "強い"
    assert by_id[_B_ID].get("Expression") == "強い"
    assert by_id[_B_ID].get("Definition") == _IDENTITY_GLOSS
    assert by_id[_C_ID].get("Notes") == _CLOSURE_NOTES

    # Re-probing from the root (what the reviewer does after Fixed ✓) finds
    # no new target and no selected row: one Apply was the whole fix.
    for root in (_A_ID, _B_ID, _C_ID):
        probe = ci.plan_preview(_Collection(), cfg, scope_note_ids=[root], records=fixed)
        assert probe.error is None
        assert set(probe.scope) <= set(preview.scope)
        assert select(probe.plan, default_ops(cfg)).rows == ()


def test_inflected_root_joins_dictionary_duplicates_in_one_apply(controller):
    cfg = _closure_cfg()
    records = _identity_records(
        root_expression="強く",
        root_sentence="<b>強く</b>",
        dup_expression="強い",
    )
    preview = controller.plan_preview(_Collection(), cfg, scope_note_ids=[_A_ID], records=records)
    writes = {(w.note_id, w.field): w for w in preview.plan.writes}
    assert writes[(_A_ID, "Expression")].new_value == "強い"
    _assert_identity_converges(controller, cfg, records, preview)


def test_dictionary_root_joins_inflected_duplicate_in_one_apply(controller):
    cfg = _closure_cfg()
    records = _identity_records(
        root_expression="強い",
        root_sentence="<b>強い</b>",
        dup_expression="強く",
    )
    preview = controller.plan_preview(_Collection(), cfg, scope_note_ids=[_A_ID], records=records)
    _assert_identity_converges(controller, cfg, records, preview)


def test_identity_grouping_requires_the_furigana_to_describe_this_word(controller):
    # The root's reading field contradicts its furigana (つよい), so the
    # Q-D12 oracle guard refuses the repair — and no identity change is
    # owed, so the dictionary-form duplicate stays out of scope.
    records = _identity_records(
        root_expression="強く",
        root_sentence="<b>強く</b>",
        dup_expression="強い",
        root_reading="よわい",
    )
    preview = controller.plan_preview(
        _Collection(), _closure_cfg(), scope_note_ids=[_A_ID], records=records
    )
    assert preview.error is None
    assert preview.scope == (_A_ID,)
    assert not [w for w in preview.plan.writes if w.note_id == _B_ID]


def test_identity_grouping_is_off_when_expression_repair_is_off(controller):
    records = _identity_records(
        root_expression="強く",
        root_sentence="<b>強く</b>",
        dup_expression="強い",
    )
    preview = controller.plan_preview(
        _Collection(),
        _closure_cfg(batch_repair_expression=False),
        scope_note_ids=[_A_ID],
        records=records,
    )
    assert preview.error is None
    assert preview.scope == (_A_ID,)


def test_scope_closure_never_promotes_a_named_reference(controller):
    ci = controller
    cfg = _closure_cfg()
    records = _closure_records()
    reference_id = _B_ID + 900_000
    sent_hayai = _CLOSURE_PLAIN.replace("速く歩けない", "<b>速く</b>歩けない")
    reference = _closure_card(
        reference_id,
        expression="速い",
        reading="はやい",
        furigana="速い[はやい]",
        definition="<div>速さが大きいこと。</div>",
        notes=_CLOSURE_NOTES,
        sentence=sent_hayai,
    )

    preview = ci.plan_preview(
        _Collection(),
        cfg,
        scope_note_ids=[_A_ID],
        records=[*records, reference],
        reference_note_ids=[reference_id],
    )

    assert preview.error is None
    assert preview.reference_note_ids == (reference_id,)
    assert reference_id not in preview.scope
    assert reference_id not in preview.neighbours
    assert reference_id not in preview.word_duplicates
    assert _C_ID in preview.scope
    assert not [w for w in preview.plan.writes if w.note_id == reference_id]


def test_scope_closure_respects_the_expansion_switches(controller):
    ci = controller
    records = _closure_records()

    no_duplicates = ci.plan_preview(
        _Collection(),
        _closure_cfg(),
        scope_note_ids=[_A_ID],
        records=records,
        expand_definition_duplicates=False,
    )
    assert no_duplicates.error is None
    assert no_duplicates.scope == (_A_ID,)
    assert no_duplicates.neighbours == ()
    assert no_duplicates.word_duplicates == ()

    no_neighbours = ci.plan_preview(
        _Collection(),
        _closure_cfg(fix_neighbours=False),
        scope_note_ids=[_A_ID],
        records=records,
    )
    assert no_neighbours.error is None
    assert no_neighbours.scope == (_A_ID, _B_ID)
    assert no_neighbours.neighbours == ()
    assert no_neighbours.word_duplicates == (_B_ID,)

    flag_off = ci.plan_preview(
        _Collection(),
        _closure_cfg(),
        scope_note_ids=[_A_ID],
        records=records,
        expand_neighbours=False,
    )
    assert flag_off.error is None
    assert flag_off.scope == (_A_ID, _B_ID)
    assert flag_off.neighbours == ()
    assert flag_off.word_duplicates == (_B_ID,)

    # No `fix_neighbours` key at all: the documented default is on.
    cfg = _closure_cfg()
    del cfg["fix_neighbours"]
    default_on = ci.plan_preview(_Collection(), cfg, scope_note_ids=[_A_ID], records=records)
    assert default_on.error is None
    assert default_on.neighbours == (_D_ID, _C_ID)
    assert _C_ID in default_on.scope


def test_neighbour_of_a_neighbour_of_a_duplicate_joins_the_same_apply(controller):
    # Three-hop shape: A -duplicate-> B -neighbour-> C -neighbour-> E, where
    # E sits outside B's window but inside C's. Round 2 of the closure adds
    # only C (no duplicate joins that round), so the loop must run a third
    # round to reach E — a closure that stops after a neighbour-only round
    # would leave E (and its probe) for a second run.
    ci = controller
    cfg = _closure_cfg()
    c_id = _B_ID + 2 * DAY_MS
    e_id = _B_ID + 4 * DAY_MS
    sent_mo = _CLOSURE_PLAIN.replace("私も行く", "私<b>も</b>行く")
    sent_niguruma = _CLOSURE_PLAIN.replace("今日は荷車を", "今日は<b>荷車</b>を")
    sent_hayai = _CLOSURE_PLAIN.replace("速く歩けない", "<b>速く</b>歩けない")
    records = [
        _closure_card(
            _A_ID,
            expression="も",
            reading="も",
            furigana="も",
            definition=_CLOSURE_GLOSS,
            notes="",
            sentence=sent_mo,
        ),
        _closure_card(
            _B_ID,
            expression="も",
            reading="も",
            furigana="も",
            definition="",
            notes="",
            sentence=sent_mo,
        ),
        _closure_card(
            c_id,
            expression="荷車",
            reading="にぐるま",
            furigana="荷車[にぐるま]",
            definition="<div>車の一種で荷を載せる車。</div>",
            notes="",
            sentence=sent_niguruma,
        ),
        _closure_card(
            e_id,
            expression="速い",
            reading="はやい",
            furigana="速い[はやい]",
            definition="<div>速さが大きいこと。</div>",
            notes="",
            sentence=sent_hayai,
        ),
    ]

    preview = ci.plan_preview(_Collection(), cfg, scope_note_ids=[_A_ID], records=records)

    assert preview.error is None
    assert preview.word_duplicates == (_B_ID,)
    assert preview.neighbours == (c_id, e_id)
    assert preview.scope == (_A_ID, _B_ID, c_id, e_id)


def test_newest_preview_keeps_one_step_expansions(controller):
    # The newest-notes preview (no explicit selection) keeps the one-step
    # expansions: neighbours and duplicates of the newest selection only,
    # `fix_neighbours` defaulting on, the expand flag and named references
    # still honoured on this branch.
    ci = controller
    newest_id = _A_ID + 600_000
    neighbour_id = _A_ID
    duplicate_id = _A_ID - 44 * DAY_MS
    sent_mo = _CLOSURE_PLAIN.replace("私も行く", "私<b>も</b>行く")
    sent_niguruma = _CLOSURE_PLAIN.replace("今日は荷車を", "今日は<b>荷車</b>を")
    records = [
        _closure_card(
            duplicate_id,
            expression="も",
            reading="も",
            furigana="も",
            definition="",
            notes="",
            sentence=sent_mo,
        ),
        _closure_card(
            neighbour_id,
            expression="荷車",
            reading="にぐるま",
            furigana="荷車[にぐるま]",
            definition="<div>車の一種で荷を載せる車。</div>",
            notes="",
            sentence=sent_niguruma,
        ),
        _closure_card(
            newest_id,
            expression="も",
            reading="も",
            furigana="も",
            definition=_CLOSURE_GLOSS,
            notes="",
            sentence=sent_mo,
        ),
    ]
    cfg = _closure_cfg(preview_last_n=1)
    del cfg["fix_neighbours"]

    preview = ci.plan_preview(_Collection(), cfg, records=records)
    assert preview.error is None
    assert preview.neighbours == (neighbour_id,)
    assert preview.word_duplicates == (duplicate_id,)
    assert preview.scope == (newest_id, neighbour_id, duplicate_id)

    flag_off = ci.plan_preview(_Collection(), cfg, records=records, expand_neighbours=False)
    assert flag_off.error is None
    assert flag_off.neighbours == ()
    assert flag_off.scope == (newest_id, duplicate_id)

    ref_neighbour = ci.plan_preview(
        _Collection(), cfg, records=records, reference_note_ids=[neighbour_id]
    )
    assert ref_neighbour.error is None
    assert ref_neighbour.neighbours == ()
    assert ref_neighbour.word_duplicates == (duplicate_id,)
    assert neighbour_id not in ref_neighbour.scope

    ref_duplicate = ci.plan_preview(
        _Collection(), cfg, records=records, reference_note_ids=[duplicate_id]
    )
    assert ref_duplicate.error is None
    assert ref_duplicate.neighbours == (neighbour_id,)
    assert ref_duplicate.word_duplicates == ()
    assert duplicate_id not in ref_duplicate.scope


def test_duplicate_expansion_without_sources_uses_post_repair_identity():
    root_id, duplicate_id = 1_700_000_000_000, 1_700_001_000_000
    records = [
        NoteRecord(
            note_id=root_id,
            notetype_id=1,
            fields={
                "Expression": "強く",
                "reading": "つよい",
                "furigana": "強[つよ]い",
                "Definition": "<div>強さが大きいさま。</div>",
                "Extended definition": "",
            },
        ),
        NoteRecord(
            note_id=duplicate_id,
            notetype_id=1,
            fields={
                "Expression": "強い",
                "reading": "つよい",
                "furigana": "強[つよ]い",
                "Definition": "",
                "Extended definition": "",
            },
        ),
    ]
    # batch_repair_expression defaults on: the inflected root joins its
    # dictionary-form duplicate even with no prepared sources.
    assert expand_scope_with_definition_duplicates(
        records, {"batch_copy_definition": True}, [root_id]
    ) == [root_id, duplicate_id]
    assert expand_scope_with_definition_duplicates(
        records,
        {"batch_copy_definition": True, "batch_repair_expression": False},
        [root_id],
    ) == [root_id]
