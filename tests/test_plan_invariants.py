"""Property-based invariants for the planner (``build_plan``).

``tests/test_invariants.py`` covers the apply/undo engine over generated plans;
this file covers the *planner's* output contract over generated notes:

- deterministic output and untouched input records;
- every row names its target, changes a real value, carries a badge, and honors
  the old-value contract (empty old value iff ``fill``);
- tag writes only ever add tags (case-insensitive superset);
- applying the selected checked rows repeatedly reaches a fixpoint within the
  apply bound (QUALITY Q-A2).

The generators cover both a standalone mining note (word/bold/repair paths) and
a parent/child scene pair (scene propagation, word fills, flags and repair
rules).
"""

from __future__ import annotations

from collections.abc import Sequence

from hypothesis import given, settings
from hypothesis import strategies as st
from test_golden_scene import CFG, CHILD, PARENT

from mining_fixer.batch import default_ops, select
from mining_fixer.fieldconfig import is_empty
from mining_fixer.matching import NoteRecord
from mining_fixer.plan import (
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
    Plan,
    PlannedWrite,
    build_plan,
    detect_issues,
)

FIELDS = [
    "Expression",
    "reading",
    "furigana",
    "Sentence",
    "Sentence (furigana)",
    "Sentence Audio",
    "Picture",
    "Source",
    "Definition",
    "Extended definition",
    "Translation",
    "cloze-prefix",
    "cloze-body",
    "cloze-suffix",
    "Word Audio",
    "Pitch Accent",
    "Frequency",
    "context",
    "Notes",
    "Kanji Notes",
]

REPAIR_RULES = [
    "flatten-div-blocks",
    "strip-arrows",
    "join-speaker-lines",
    "strip-dash",
    "strip-dash-variants",
    "strip-nbsp",
    "normalize-parens",
    "strip-inline-readings",
]

MAX_FIXPOINT_PASSES = 8


def _optional(choices: Sequence[str]) -> st.SearchStrategy[str]:
    return st.sampled_from(["", *choices])


_FIELD_STRATEGY = st.fixed_dictionaries(
    {
        "Expression": st.sampled_from(["診察", "猫", "走る", "こう", "", "テスト"]),
        "reading": st.sampled_from(["しんさつ", "ねこ", "はしる", "こう", "", "てすと"]),
        "furigana": st.sampled_from(["診察[しんさつ]", "猫[ねこ]", "走[はし]る", "", "こう"]),
        "Sentence": st.sampled_from(
            [
                "先生は今 <b>診察</b>中ですので➡",
                "先生は今 <b>診察</b>中ですので<br>",
                "(ヒロミ)おはよう<br>皆さん",
                "あの歌(葉子)を聞いた",
                "診察中です",
                "",
            ]
        ),
        "Sentence (furigana)": st.sampled_from(
            [
                "",
                "先生[せんせい]は 今[いま] <b>診察[しんさつ]</b>中[ちゅう]ですので",
                "（ 常磐[ときわ]）",
            ]
        ),
        "Sentence Audio": _optional([" [sound:scene.webm] "]),
        "Picture": _optional(['<img src="pic.jpg">']),
        "Source": _optional(["asbplayerhttps://app.asbplayer.dev/?video=blob", "Show.mp4 (1m)"]),
        "Definition": _optional(["gloss", "<div></div>"]),
        "Extended definition": _optional(["extended gloss"]),
        "Translation": _optional(["translation"]),
        "cloze-prefix": _optional(["先生は今 "]),
        "cloze-body": _optional(["診察", "猫"]),
        "cloze-suffix": _optional(["中ですので"]),
        "Word Audio": _optional([" [sound:word.ogg] "]),
        "Pitch Accent": _optional(["しんさつ"]),
        "Frequency": _optional(["1234"]),
        "context": _optional(["ctx"]),
        "Notes": _optional(["notes"]),
        "Kanji Notes": _optional(["kanji"]),
    }
)


@st.composite
def _single_records(draw) -> NoteRecord:
    values = draw(_FIELD_STRATEGY)
    fields = {name: values[name] for name in FIELDS}
    tags = frozenset(
        draw(st.sets(st.sampled_from(["yomitan", "asbplayer", "no-autofill"]), max_size=3))
    )
    return NoteRecord(note_id=1_000_000, notetype_id=1, fields=fields, tags=tags)


@st.composite
def _scene_pairs(draw) -> tuple[list[NoteRecord], dict]:
    child_fields = dict(CHILD.fields)
    parent_fields = dict(PARENT.fields)
    child_sentence, parent_sentence = draw(
        st.sampled_from(
            [
                (
                    "先生は今 <b>診察</b>中ですので➡",
                    "先生は今 <b>診察</b>中ですので 代わりに伺います医師の川上です。",
                ),
                (
                    "先生は今 <b>診察</b>中ですので<br>",
                    "先生は今 <b>診察</b>中ですので➡<br>代わりに伺います",
                ),
                (
                    "(ヒロミ)おはよう<br>皆さん",
                    "(ヒロミ)おはよう<br>皆さん<br>元気ですか",
                ),
                (
                    "あの歌(葉子)を聞いた",
                    "あの歌(葉子)を聞いた<br>続きを歌った",
                ),
            ]
        )
    )
    child_fields["Sentence"] = child_sentence
    parent_fields["Sentence"] = parent_sentence
    child_fields["Sentence (furigana)"] = draw(
        st.sampled_from(
            [
                "",
                "先生[せんせい]は 今[いま] <b>診察[しんさつ]</b>中[ちゅう]ですので➡",
                "（ 常磐[ときわ]）",
            ]
        )
    )
    child_fields["Source"] = draw(
        st.sampled_from(["asbplayerhttps://app.asbplayer.dev/?video=blob", "Show.mp4 (1m)", ""])
    )
    child_fields["Expression"] = draw(st.sampled_from(["診察", "猫", "こう", ""]))
    child_fields["reading"] = draw(st.sampled_from(["しんさつ", "", "ねこ"]))
    child_fields["furigana"] = draw(st.sampled_from(["診察[しんさつ]", "", "診察[しんさつ]"]))
    child_fields["cloze-body"] = draw(st.sampled_from(["診察", "", "猫"]))
    child_fields["Sentence Audio"] = draw(st.sampled_from(["", " [sound:child.webm] "]))
    child_fields["Picture"] = draw(st.sampled_from(["", '<img src="child.jpg">']))
    parent_fields["Source"] = draw(st.sampled_from(["Show.mp4 (1m)", ""]))
    parent_fields["Sentence Audio"] = draw(st.sampled_from([" [sound:scene.webm] ", ""]))
    parent_fields["Picture"] = draw(st.sampled_from(['<img src="pic.jpg">', ""]))
    child_tags = frozenset(draw(st.sets(st.sampled_from(["yomitan", "asbplayer"]), max_size=2)))
    parent_tags = frozenset(
        draw(st.sets(st.sampled_from(["yomitan", "asbplayer"]), min_size=1, max_size=2))
        | {"source-tag"}
    )
    flags = draw(
        st.fixed_dictionaries(
            {
                "batch_expand_sentence": st.booleans(),
                "batch_replace_source": st.booleans(),
                "batch_repair_sentence": st.booleans(),
                "batch_repair_expression": st.booleans(),
                "batch_scene_propagation": st.booleans(),
                "batch_bold_inflected": st.booleans(),
                "replaces_autocheck": st.booleans(),
                "translation_autocheck": st.booleans(),
            }
        )
    )
    rules = draw(st.lists(st.sampled_from(REPAIR_RULES), unique=True, max_size=5))
    cfg = {
        **CFG,
        **flags,
        "sentence_repair_rules": rules,
        "batch_regenerate_furigana": False,
    }
    return (
        [
            NoteRecord(PARENT.note_id, 1, parent_fields, parent_tags),
            NoteRecord(CHILD.note_id, 1, child_fields, child_tags),
        ],
        cfg,
    )


def _assert_row_contract(plan: Plan, records: list[NoteRecord], scope: list[int]) -> None:
    by_id = {record.note_id: record for record in records}
    keys = [(write.note_id, write.field, write.op) for write in plan.writes]
    assert keys == sorted(keys), keys
    checked_keys = [(write.note_id, write.field) for write in plan.writes if write.default_checked]
    assert len(checked_keys) == len(set(checked_keys)), checked_keys
    for write in plan.writes:
        assert write.note_id in scope, write
        assert write.new_value != write.old_value, write
        assert write.badges, write
        if write.op == OP_ADD_TAGS:
            assert write.field == "tags", write
            old_tags = {tag.lower() for tag in write.old_value.split()}
            new_tags = {tag.lower() for tag in write.new_value.split()}
            assert old_tags <= new_tags, write
            continue
        assert write.field != "tags", write
        target = by_id[write.note_id]
        assert target.get(write.field) == write.old_value, (write, target.get(write.field))
        assert is_empty(write.old_value) == (write.op == OP_FILL), write
        if write.op == OP_FILL:
            assert not is_empty(write.new_value), write


def _apply_rows(records: list[NoteRecord], rows: Sequence[PlannedWrite]) -> list[NoteRecord]:
    fields_by_id = {record.note_id: dict(record.fields) for record in records}
    tags_by_id = {record.note_id: set(record.tags) for record in records}
    for write in rows:
        if write.op == OP_ADD_TAGS:
            tags_by_id[write.note_id] = set(write.new_value.split())
        else:
            fields_by_id[write.note_id][write.field] = write.new_value
    return [
        NoteRecord(
            record.note_id,
            record.notetype_id,
            fields_by_id[record.note_id],
            frozenset(tags_by_id[record.note_id]),
            record.mod,
        )
        for record in records
    ]


def _assert_reaches_fixpoint(records: list[NoteRecord], cfg: dict, scope: list[int]) -> None:
    current = list(records)
    last_rows: list[str] = []
    for _ in range(MAX_FIXPOINT_PASSES):
        plan = build_plan(current, cfg, scope_note_ids=scope)
        rows = select(plan, default_ops(cfg)).rows
        if not rows:
            return
        assert all(write.default_checked for write in rows), rows
        assert len(rows) == len({(write.note_id, write.field) for write in rows}), rows
        _assert_row_contract(plan, current, scope)
        last_rows = [f"{write.field}:{write.op}" for write in plan.writes]
        current = _apply_rows(current, rows)
    raise AssertionError(
        f"planner did not reach a fixpoint in {MAX_FIXPOINT_PASSES} passes: {last_rows}"
    )


@settings(max_examples=80, deadline=None)
@given(record=_single_records())
def test_generated_record_planner_contract(record: NoteRecord) -> None:
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows", "normalize-parens"]}
    before_fields = dict(record.fields)
    before_tags = set(record.tags)
    plan = build_plan([record], cfg, scope_note_ids=[record.note_id])
    assert plan == build_plan([record], cfg, scope_note_ids=[record.note_id])
    assert dict(record.fields) == before_fields
    assert set(record.tags) == before_tags
    _assert_row_contract(plan, [record], [record.note_id])
    _assert_reaches_fixpoint([record], cfg, [record.note_id])


@settings(max_examples=80, deadline=None)
@given(data=_scene_pairs())
def test_generated_scene_pair_reaches_a_fixpoint(data: tuple[list[NoteRecord], dict]) -> None:
    records, cfg = data
    scope = [CHILD.note_id]
    before = [(record.note_id, dict(record.fields), set(record.tags)) for record in records]
    plan = build_plan(list(records), cfg, scope_note_ids=scope)
    assert plan == build_plan(list(records), cfg, scope_note_ids=scope)
    assert [(record.note_id, record.fields, set(record.tags)) for record in records] == [
        (note_id, fields, tags) for note_id, fields, tags in before
    ]
    _assert_row_contract(plan, records, scope)
    _assert_reaches_fixpoint(records, cfg, scope)


def _expected_detection_categories(write: PlannedWrite, cfg: dict) -> frozenset[str]:
    """Detection categories a solver row must correspond to (Q-C13).

    Tag-only unions and cross-card-only fills (definition donors) are outside
    detection; an empty set means the row is not part of the own-field
    superset contract.
    """
    scene_fields = set(cfg.get("scene_fill_fields", ())) - {"Translation"}
    word_fields = set(cfg.get("word_fill_fields", ()))
    if write.op == OP_BOLD_CLOZE_WORD:
        return frozenset({"bold"})
    if write.op == OP_REPAIR_SENTENCE:
        return frozenset(
            {"inline-reading"} if "strip-inline-readings" in write.badges else {"sentence-noise"}
        )
    if write.op == OP_REPAIR_EXPRESSION:
        return frozenset({"expression-mismatch"})
    if write.op == OP_TRIM_DEFINITION_BREAKS:
        return frozenset({"definition-breaks"})
    if write.op == OP_STRIP_EMPTY_GLOSSARY:
        return frozenset({"definition-shell"})
    if write.op == OP_REPLACE_SOURCE:
        return frozenset({"blob-or-missing-source"})
    if write.op == OP_EXPAND_SENTENCE:
        if "slice-formatting-ported" in write.badges:
            return frozenset({"slice-layout"})
        return frozenset({"missing-scene-field"})
    if write.op == OP_REGENERATE_FURIGANA:
        return frozenset({"ruby-mismatch"})
    if write.op == OP_FILL:
        if write.field in scene_fields:
            return frozenset({"missing-scene-field"})
        if write.field in word_fields:
            return frozenset({"empty-word-field"})
    return frozenset()


def _assert_detection_covers(
    plan: Plan, records: list[NoteRecord], cfg: dict, note_id: int
) -> None:
    expected: set[str] = set()
    writes: list[PlannedWrite] = []
    for write in plan.writes:
        if not write.default_checked or write.note_id != note_id or write.op == OP_ADD_TAGS:
            continue
        categories = _expected_detection_categories(write, cfg)
        if categories:
            expected.update(categories)
            writes.append(write)
    if not expected:
        return
    flags = set(detect_issues(records, cfg, context_records=records).flags_by_note.get(note_id, ()))
    assert expected & flags, (records, writes, expected, flags, plan.reasons)


@settings(max_examples=80, deadline=None)
@given(record=_single_records())
def test_generated_solver_writes_are_visible_to_detection(record: NoteRecord) -> None:
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows", "normalize-parens"]}
    plan = build_plan([record], cfg, scope_note_ids=[record.note_id])
    _assert_detection_covers(plan, [record], cfg, record.note_id)


@settings(max_examples=80, deadline=None)
@given(data=_scene_pairs())
def test_generated_scene_solver_writes_are_visible_to_detection(
    data: tuple[list[NoteRecord], dict],
) -> None:
    records, cfg = data
    plan = build_plan(list(records), cfg, scope_note_ids=[CHILD.note_id])
    _assert_detection_covers(plan, records, cfg, CHILD.note_id)
