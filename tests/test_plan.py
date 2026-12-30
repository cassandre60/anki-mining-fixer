"""Tests for plan.py — safety invariants."""

from __future__ import annotations

import json
from pathlib import Path

from test_golden_scene import (
    AUDIO,
    CFG,
    CHILD,
    CHILD_ID,
    FOREIGN_BOLD_PLAIN_SENTENCE,
    PARENT,
    PARENT_ID,
    foreign_bold_child,
    foreign_bold_sibling,
)

from mining_fixer.matching import (
    DAY_MS,
    DEFAULT_SCENE_OPTIN_FIELDS,
    NoteRecord,
    SceneMatch,
    SceneParentIndex,
)
from mining_fixer.normalize import (
    REPAIR_RULES,
    MorphToken,
    furigana_base_matches,
    strip_renderable,
)
from mining_fixer.plan import (
    FURIGANA_FIELD,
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
    OPS_TOUCHING_NONEMPTY,
    PLAN_VERSION,
    PlannedWrite,
    PreparedSources,
    _best_agreement_group,
    _bold_issue_detected,
    _bold_repair_for,
    _existing_bold_anchor,
    _expansion_anchor,
    _furigana_write_for,
    _is_morph_match,
    _mixed_form_candidates,
    _placeable_bold_candidates,
    _retarget_bold,
    _ruby_repair_write,
    _scene_writes_for,
    _shared_audio_matches,
    _single_bold,
    _word_present_in_sentence,
    build_plan,
    detect_issues,
    expand_scope_with_definition_duplicates,
    expand_scope_with_neighbours,
    same_word_scene_sources,
    scope_from_selection,
)


def rec(nid, fields, tags=(), mod=0):
    return NoteRecord(note_id=nid, notetype_id=1, fields=fields, tags=frozenset(tags), mod=mod)


BASE = dict(CHILD.fields)


def test_plan_version_and_determinism():
    p1 = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    p2 = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    assert p1.version == PLAN_VERSION
    assert p1.writes == p2.writes
    ids = [(w.note_id, w.field, w.op) for w in p1.writes]
    assert ids == sorted(ids)


def test_explicit_reference_bypasses_window_only():
    # Owner example (2026-12-25): today's re-mined child of a scene whose
    # enriched parent was mined 619 days earlier — far outside ±window_days.
    # Unnamed, the parent is invisible; named as the reference, it fills the
    # child (checked, badged) and is itself never a target. A named parent
    # whose sentence does not contain the child's fragment still fills nothing.
    far_id = PARENT_ID - 619 * DAY_MS
    far_parent = rec(far_id, dict(PARENT.fields), tags=("asbplayer", "yomitan"))

    plain = build_plan([far_parent, CHILD], CFG, scope_note_ids=[CHILD_ID])
    assert not [
        w
        for w in plain.writes
        if w.note_id == CHILD_ID and w.field in ("Sentence Audio", "Picture", "Sentence", "Source")
    ]

    plan = build_plan(
        [far_parent, CHILD],
        CFG,
        scope_note_ids=[CHILD_ID],
        reference_note_ids=[far_id],
    )
    rows = [w for w in plan.writes if w.note_id == CHILD_ID and w.source_note_id == far_id]
    assert {w.field for w in rows} >= {"Sentence Audio", "Picture", "Sentence", "Source"}
    assert all(w.default_checked for w in rows)
    assert all("explicit-reference" in w.badges for w in rows)
    assert not [w for w in plan.writes if w.note_id == far_id]

    other = rec(
        far_id,
        {**PARENT.fields, "Sentence": "全く別の場面の字幕ですこれは関係ありません。"},
        tags=("asbplayer", "yomitan"),
    )
    refused = build_plan(
        [other, CHILD],
        CFG,
        scope_note_ids=[CHILD_ID],
        reference_note_ids=[far_id],
    )
    assert not [w for w in refused.writes if w.source_note_id == far_id]


def test_explicit_reference_beats_disagreeing_window_parent():
    far_id = PARENT_ID - 619 * DAY_MS
    ref = rec(far_id, dict(PARENT.fields), tags=("asbplayer", "yomitan"))
    rival = rec(
        CHILD_ID - 1_000,
        {
            **PARENT.fields,
            "Sentence Audio": " [sound:rival_scene.webm] ",
            "Picture": '<img src="rival.jpeg">',
        },
        tags=("asbplayer", "yomitan"),
    )
    plan = build_plan(
        [ref, rival, CHILD],
        CFG,
        scope_note_ids=[CHILD_ID],
        reference_note_ids=[far_id],
    )
    rows = [w for w in plan.writes if w.note_id == CHILD_ID and w.source_note_id == far_id]
    assert rows
    assert all(w.default_checked for w in rows)
    assert all("explicit-reference" in w.badges for w in rows)
    assert all("divergent-parents" not in w.badges for w in rows)


def test_explicit_reference_fills_a_two_char_word_fragment():
    # Owner report 2026-12-28 (関東 mined alone from Yomitan search, its
    # scene sibling 宿り mined 685 days earlier): the child's Sentence is
    # the bare tested word (2 chars, below MIN_FRAGMENT_CHARS), so no
    # window parent can ever identify its scene. Naming the far parent as
    # the reference waives the floor for that parent only: containment
    # holds (診察 occurs once in it), so the child is completed checked
    # from the reference — and stays untouched unnamed, even by a parent
    # inside the window.
    far_id = PARENT_ID - 619 * DAY_MS
    far_parent = rec(far_id, dict(PARENT.fields), tags=("asbplayer", "yomitan"))
    child_fields = {
        **CHILD.fields,
        "Sentence": "<b>診察</b>",
        "cloze-prefix": "",
        "cloze-suffix": "",
    }
    word_child = rec(CHILD_ID, child_fields, tags=("yomitan",))

    plain = build_plan([far_parent, word_child], CFG, scope_note_ids=[CHILD_ID])
    assert not [w for w in plain.writes if w.source_note_id == far_id]
    windowed = build_plan([PARENT, word_child], CFG, scope_note_ids=[CHILD_ID])
    assert not [
        w for w in windowed.writes if w.field in ("Sentence Audio", "Picture", "Sentence", "Source")
    ]

    plan = build_plan(
        [far_parent, word_child],
        CFG,
        scope_note_ids=[CHILD_ID],
        reference_note_ids=[far_id],
    )
    rows = [w for w in plan.writes if w.note_id == CHILD_ID and w.source_note_id == far_id]
    assert {w.field for w in rows} >= {"Sentence Audio", "Picture", "Sentence", "Source"}
    assert all(w.default_checked for w in rows)
    assert all("explicit-reference" in w.badges for w in rows)
    sentence = next(w for w in rows if w.field == "Sentence")
    assert "<b>診察</b>" in sentence.new_value
    assert "<b>至急</b>" not in sentence.new_value
    assert not [w for w in plan.writes if w.note_id == far_id]


def test_never_overwrite_invariant():
    # A fill only ever writes into an empty field (QUALITY Q-D1).
    plan = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    for w in plan.writes:
        if w.op == OP_FILL:
            assert w.old_value == "", (w.field, w.new_value)


def test_replaces_only_approved_ops():
    plan = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    for w in plan.writes:
        if w.old_value:
            assert w.op in OPS_TOUCHING_NONEMPTY, w.field


def test_expansion_guard_when_fragment_not_recoverable():
    # The child stores no cloze-* and its word is not unique in the parent
    # block (the parent sentence carries 診察 twice), so no anchor exists;
    # the fragment is not reconstructible either. The row stays guarded.
    child = dict(CHILD.fields)
    child["cloze-prefix"] = ""
    child["cloze-body"] = ""
    child["cloze-suffix"] = ""
    child["Expression"] = ""
    c = rec(CHILD.note_id, child, tags=("yomitan",))
    plan = build_plan([PARENT, c], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id and w.field == "Sentence"]
    assert rows and rows[0].default_checked is False
    assert "fragment-not-recoverable" in rows[0].badges


def test_expansion_uses_the_fragment_when_anchor_not_unique():
    parent_f = dict(PARENT.fields)
    # 診察 occurs three times in the block, but the card's own fragment
    # 「先生は今 診察中ですので➡」 is unique — the highlight is unambiguous.
    parent_f["Sentence"] = "[TEL] 診察の先生は今 診察中ですので➡代わりに診察します。"
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    plan = build_plan([p, CHILD], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id and w.field == "Sentence"]
    assert rows and rows[0].default_checked
    assert "先生は今 <b>診察</b>中ですので➡" in rows[0].new_value


def test_expansion_is_checked_when_parent_bolds_a_different_word():
    # FOREIGN_BOLD: the tested word occurs twice in the parent block
    # (飲食店 / 無銭飲食) and the sibling bolds 無銭 — 「<b>無銭</b>飲食で…」.
    # Bold is markup, so the cloze fragment must still be found and the
    # expansion must ship checked with the highlight retargeted to 飲食.
    parent = foreign_bold_sibling()
    child = foreign_bold_child()
    plan = build_plan([parent, child], CFG, scope_note_ids=[child.note_id])
    rows = [
        w
        for w in plan.writes
        if w.note_id == child.note_id and w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE
    ]
    assert len(rows) == 1
    assert rows[0].default_checked
    assert "cloze-anchor-not-unique" not in rows[0].badges
    assert "<b>無銭</b>" not in rows[0].new_value
    assert rows[0].new_value == FOREIGN_BOLD_PLAIN_SENTENCE.replace(
        "無銭飲食で逮捕されました｡", "無銭<b>飲食</b>で逮捕されました｡"
    )


def test_skipped_expansion_is_recovered_on_the_next_run():
    # POST_PARTIAL_APPLY: audio, picture, ruby and Source came from the
    # sibling, but the Sentence stayed a fragment. A later run must finish
    # the job instead of reporting nothing-to-fill (QUALITY Q-A2).
    parent = foreign_bold_sibling()
    child = foreign_bold_child(post_partial_apply=True)
    plan = build_plan([parent, child], CFG, scope_note_ids=[child.note_id])
    rows = [
        w
        for w in plan.writes
        if w.note_id == child.note_id and w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE
    ]
    assert len(rows) == 1 and rows[0].default_checked
    expected = FOREIGN_BOLD_PLAIN_SENTENCE.replace(
        "無銭飲食で逮捕されました｡", "無銭<b>飲食</b>で逮捕されました｡"
    )
    assert rows[0].new_value == expected

    # Fixpoint: once the expansion is applied, the next run writes nothing.
    applied = dict(child.fields)
    applied["Sentence"] = expected
    child2 = rec(child.note_id, applied, tags=child.tags)
    plan2 = build_plan([parent, child2], CFG, scope_note_ids=[child.note_id])
    assert not [w for w in plan2.writes if w.note_id == child.note_id and w.field == "Sentence"]


def test_expansion_inherits_hand_corrected_sentence_when_cloze_body_empty():
    # Issue #10: A hand-corrected sibling card (戦闘不能, note 1737313442998)
    # has reflowed Sentence and speaker tag. The sibling card (不能, note
    # 1737313493933) has empty cloze-* fields. It must anchor on its Expression
    # (不能), retarget the bold to its own word, copy the corrected ruby, and
    # ship checked.
    parent_sent = "（レロ･ロー）挑戦者チームがすべて<b>戦闘不能</b><br>もしくは失格となりました"
    parent_ruby = (
        "（レロ･ロー） 挑戦者[ちょうせんしゃ]チームが すべて "
        "戦闘[せんとう] 不能[ふのう]<br>もしくは 失格[しっかく]となりました"
    )

    child_sent = "挑戦者チームが<br>すべて戦闘<b>不能</b><br>もしくは失格となりました"
    child_ruby = (
        "（レロ･ロー） 挑戦者[ちょうせんしゃ]チームが<br>すべて "
        "戦闘[せんとう] 不能[ふのう]<br>もしくは 失格[しっかく]となりました"
    )

    parent = rec(
        1737313442998,
        {
            "Expression": "戦闘不能",
            "reading": "せんとうふのう",
            "Sentence": parent_sent,
            "Sentence (furigana)": parent_ruby,
            "Sentence Audio": "[sound:kami_s01e05.mp3]",
            "Picture": "<img src='kami_s01e05.jpg'>",
            "Source": "[Judas] Kami no Tou - S01E05.mkv (9m07s)",
            "cloze-body": "",
        },
    )

    child = rec(
        1737313493933,
        {
            "Expression": "不能",
            "reading": "ふのう",
            "Sentence": child_sent,
            "Sentence (furigana)": child_ruby,
            "Sentence Audio": "[sound:kami_s01e05.mp3]",
            "Picture": "<img src='kami_s01e05.jpg'>",
            "Source": "[Judas] Kami no Tou - S01E05.mkv (9m07s)",
            "cloze-body": "",
        },
    )

    plan = build_plan([parent, child], CFG, scope_note_ids=[child.note_id])
    sent_writes = [
        w
        for w in plan.writes
        if w.note_id == child.note_id and w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE
    ]
    assert len(sent_writes) == 1
    w = sent_writes[0]
    assert w.default_checked
    assert "bold-retargeted-to-expression" in w.badges
    expected_sent = "（レロ･ロー）挑戦者チームがすべて戦闘<b>不能</b><br>もしくは失格となりました"
    assert w.new_value == expected_sent

    furi_writes = [
        w
        for w in plan.writes
        if w.note_id == child.note_id
        and w.field == "Sentence (furigana)"
        and w.op == OP_EXPAND_SENTENCE
    ]
    assert len(furi_writes) == 1
    assert furi_writes[0].default_checked
    assert furi_writes[0].new_value == parent_ruby

    # Fixpoint (Q-A2): a second plan pass writes nothing
    fixed_child = rec(
        child.note_id,
        {
            **child.fields,
            "Sentence": w.new_value,
            "Sentence (furigana)": furi_writes[0].new_value,
        },
    )
    pass2 = build_plan([parent, fixed_child], CFG, scope_note_ids=[child.note_id])
    assert not pass2.writes


def test_expansion_anchors_on_inflected_verb_surface_issue_15():
    # Issue #15: A card for 夢見る (1764854219074) has fragment sentence
    # "［ボニーが　くまと夢見た<br>一番なりたかった未来］". Parent has
    # 4-block recap with 夢見た. _expansion_anchor must resolve the inflected
    # form 夢見た via morph_tokenizer, retarget the bold, and ship both
    # the expansion and Sentence Audio checked (Q-D16).
    parent_sent = (
        "［ボニーたちのエッグヘッド脱出を阻む<br>五老星の猛攻］<br>"
        "［追いつめられたボニーの耳に<br>くまと踊った解放のドラムが<br>鳴り響く］<br>"
        "［ボニーが　くまと夢見た<br>一番なりたかった未来］<br>"
        "［今　新たな力が目覚める！］"
    )
    child_sent = "［ボニーが　くまと夢見た<br>一番なりたかった未来］"

    parent = rec(
        1764854118187,
        {
            "Expression": "阻む",
            "reading": "はばむ",
            "Sentence": parent_sent,
            "Sentence Audio": "[sound:egghead_sp11.mp3]",
            "Picture": "<img src='egghead_sp11.jpg'>",
            "Source": "[ASW] One Piece - Egghead SP11 [1080p HEVC][EA157CAC]",
            "cloze-body": "",
        },
    )
    child = rec(
        1764854219074,
        {
            "Expression": "夢見る",
            "reading": "ゆめみる",
            "Sentence": child_sent,
            "Sentence Audio": "",
            "Picture": "",
            "Source": "asbplayer://blob",
            "cloze-body": "",
        },
    )

    def mock_tok(text: str):
        if "夢見た" in text:
            return [
                MorphToken("阻む", "動詞", "阻む", "ハバム"),
                MorphToken("夢見", "動詞", "夢見る", "ユメミ"),
                MorphToken("た", "助動詞", "た", "タ"),
                MorphToken("未来", "名詞", "未来", "ミライ"),
            ]
        return []

    plan = build_plan(
        [parent, child], CFG, scope_note_ids=[child.note_id], morph_tokenizer=mock_tok
    )
    sent_writes = [
        w
        for w in plan.writes
        if w.note_id == child.note_id and w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE
    ]
    assert len(sent_writes) == 1
    assert sent_writes[0].default_checked
    assert "<b>夢見た</b>" in sent_writes[0].new_value
    assert "bold-retargeted-to-expression" in sent_writes[0].badges

    audio_writes = [
        w for w in plan.writes if w.note_id == child.note_id and w.field == "Sentence Audio"
    ]
    assert len(audio_writes) == 1
    assert audio_writes[0].default_checked
    assert "paired-with-expansion" not in audio_writes[0].badges

    # Fixpoint (Q-A2): once applied, second pass writes 0
    applied_fields = dict(child.fields)
    for w in plan.writes:
        if w.default_checked:
            applied_fields[w.field] = w.new_value
    fixed_child = rec(child.note_id, applied_fields, tags=child.tags)
    plan2 = build_plan(
        [parent, fixed_child], CFG, scope_note_ids=[child.note_id], morph_tokenizer=mock_tok
    )
    assert not plan2.writes


def test_selected_card_ports_formatting_and_speakers_to_same_audio_neighbours():
    # Real 泳ぐ scene (note 1736454176870) and its three same-audio neighbours
    # 沼 (missing （鈴井） + split line), 増える (missing （夢子）え？ +
    # （鈴井）), and 疲れる (same words/speakers, different <br> breaks).
    # Applying on 泳ぐ ports 泳ぐ's layout & speakers to all three neighbours,
    # keeping each neighbour's own bolded word, and converges in one pass.
    audio = "[sound:kakegurui_01_21m11s.mp3]"
    pic = '<img src="kakegurui_01_21m11s.webp">'
    src = "[Erai-raws] Kakegurui - 01 [720p][JPN].ass (21m11s)"
    oyogu_sent = (
        "（鈴井）学園を辞めるよ<br>（夢子）え？<br>（鈴井）借金があったんだ<br>"
        "早乙女芽亜里に500万円<br>ギャンブルで返そうとしてまた借金が増えて<br>"
        "沼を<b>泳いでる</b>ような気分だった<br>もう疲れた"
    )
    oyogu_ruby = (
        "（ 鈴井[すずい]） 学園[がくえん]を 辞[や]めるよ<br>（ 夢子[ゆめこ]）え？<br>"
        "（ 鈴井[すずい]） 借金[しゃっきん]があったんだ<br>"
        " 早乙女[さおとめ] 芽[め] 亜[あ] 里[さと]に 500 万[まん] 円[えん]<br>"
        "ギャンブルで 返[かえ]そうとしてまた 借金[しゃっきん]が 増[ふ]えて<br>"
        " 沼[ぬま]を 泳[およ]いでるような 気分[きぶん]だった<br>もう 疲[つか]れた"
    )
    oyogu = rec(
        1736454176870,
        {
            "Expression": "泳ぐ",
            "reading": "およぐ",
            "Sentence": oyogu_sent,
            "Sentence (furigana)": oyogu_ruby,
            "Sentence Audio": audio,
            "Picture": pic,
            "Source": src,
            "cloze-body": "",
        },
        mod=2000,
    )
    numa = rec(
        1736454133184,
        {
            "Expression": "沼",
            "reading": "ぬま",
            "Sentence": (
                "（鈴井）学園を辞めるよ<br>（夢子）え？<br>借金があったんだ<br>"
                "早乙女芽亜里に500万円<br>ギャンブルで返そうとして<br>また借金が増えて<br>"
                "<b>沼</b>を泳いでるような気分だった<br>もう疲れた"
            ),
            "Sentence (furigana)": (
                "（ 鈴井[すずい]） 学園[がくえん]を 辞[や]めるよ<br>（ 夢子[ゆめこ]）え？<br>"
                " 借金[しゃっきん]があったんだ<br>"
                " 早乙女[さおとめ] 芽[め] 亜[あ] 里[さと]に 500 万[まん] 円[えん]<br>"
                "ギャンブルで 返[かえ]そうとして<br>また 借金[しゃっきん]が 増[ふ]えて<br>"
                " 沼[ぬま]を 泳[およ]いでるような 気分[きぶん]だった<br>もう 疲[つか]れた"
            ),
            "Sentence Audio": audio,
            "Picture": pic,
            "Source": src,
            "cloze-body": "",
        },
        mod=1000,
    )
    fueru = rec(
        1736454235088,
        {
            "Expression": "増える",
            "reading": "ふえる",
            "Sentence": (
                "（鈴井）学園を辞めるよ<br>借金があったんだ<br>"
                "早乙女芽亜里に500万円<br>ギャンブルで返そうとしてまた借金が<b>増えて</b><br>"
                "沼を泳いでるような気分だった<br>もう疲れた"
            ),
            "Sentence (furigana)": (
                "（ 鈴井[すずい]） 学園[がくえん]を 辞[や]めるよ<br>"
                " 借金[しゃっきん]があったんだ<br>"
                " 早乙女[さおとめ] 芽[め] 亜[あ] 里[さと]に 500 万[まん] 円[えん]<br>"
                "ギャンブルで 返[かえ]そうとしてまた 借金[しゃっきん]が 増[ふ]えて<br>"
                " 沼[ぬま]を 泳[およ]いでるような 気分[きぶん]だった<br>もう 疲[つか]れた"
            ),
            "Sentence Audio": audio,
            "Picture": pic,
            "Source": src,
            "cloze-body": "",
        },
        mod=2100,
    )
    tsukareru = rec(
        1736454278398,
        {
            "Expression": "疲れる",
            "reading": "つかれる",
            "Sentence": (
                "（鈴井）学園を辞めるよ<br>（夢子）え？<br>（鈴井）借金があったんだ<br>"
                "早乙女芽亜里に500万円<br>ギャンブルで返そうとして<br>また借金が増えて<br>"
                "沼を泳いでるような気分だった<br>もう<b>疲れた</b>"
            ),
            "Sentence (furigana)": (
                "（ 鈴井[すずい]） 学園[がくえん]を 辞[や]めるよ<br>（ 夢子[ゆめこ]）え？<br>"
                "（ 鈴井[すずい]） 借金[しゃっきん]があったんだ<br>"
                " 早乙女[さおとめ] 芽[め] 亜[あ] 里[さと]に 500 万[まん] 円[えん]<br>"
                "ギャンブルで 返[かえ]そうとして<br>また 借金[しゃっきん]が 増[ふ]えて<br>"
                " 沼[ぬま]を 泳[およ]いでるような 気分[きぶん]だった<br>もう 疲[つか]れた"
            ),
            "Sentence Audio": audio,
            "Picture": pic,
            "Source": src,
            "cloze-body": "",
        },
        mod=1500,
    )

    def mock_tok(text: str):
        if text == "増えて":
            return [
                MorphToken("増え", "動詞", "増える", "フエ"),
                MorphToken("て", "助詞", "て", "テ"),
            ]
        if text == "疲れた":
            return [
                MorphToken("疲れ", "動詞", "疲れる", "ツカレ"),
                MorphToken("た", "助動詞", "た", "タ"),
            ]
        return []

    records = [oyogu, numa, fueru, tsukareru]
    expanded = expand_scope_with_neighbours(records, CFG, [oyogu.note_id])
    neighbours = [nid for nid in expanded if nid != oyogu.note_id]
    plan = build_plan(
        records,
        CFG,
        scope_note_ids=expanded,
        neighbour_note_ids=neighbours,
        morph_tokenizer=mock_tok,
    )

    # 泳ぐ itself needs nothing
    assert not [w for w in plan.writes if w.note_id == oyogu.note_id]

    for nid, expected_bold in (
        (numa.note_id, "<b>沼</b>"),
        (fueru.note_id, "<b>増えて</b>"),
        (tsukareru.note_id, "<b>疲れた</b>"),
    ):
        sent_w = [w for w in plan.writes if w.note_id == nid and w.field == "Sentence"]
        ruby_w = [w for w in plan.writes if w.note_id == nid and w.field == FURIGANA_FIELD]
        assert len(sent_w) == 1, f"expected Sentence write for {nid}"
        assert sent_w[0].default_checked
        assert "scene-neighbour" in sent_w[0].badges
        assert expected_bold in sent_w[0].new_value
        assert "ギャンブルで返そうとしてまた借金が" in sent_w[0].new_value
        assert "（鈴井）借金があったんだ" in sent_w[0].new_value
        assert len(ruby_w) == 1, f"expected ruby write for {nid}"
        assert ruby_w[0].default_checked
        assert ruby_w[0].new_value == oyogu_ruby

    # Second pass is a complete no-op (Q-A2 fixpoint)
    updated_by_id = {r.note_id: dict(r.fields) for r in records}
    for w in plan.writes:
        if w.default_checked:
            updated_by_id[w.note_id][w.field] = w.new_value
    pass2_records = [rec(r.note_id, updated_by_id[r.note_id], mod=r.mod) for r in records]
    pass2 = build_plan(
        pass2_records,
        CFG,
        scope_note_ids=expanded,
        neighbour_note_ids=(),
        morph_tokenizer=mock_tok,
    )
    assert not pass2.writes


_PORT_AUDIO = "[sound:scene_2m31s.mp3]"
_PORT_PIC = '<img src="scene_2m31s.webp">'
_PORT_SRC = "Hunter x Hunter (3).srt (2m31s)"
_PORT_A = (
    "（キリコ）我々は試験会場まで<br>案内するのが仕事なのさ<br>"
    "つまりナビゲートなしで試験会場へ<br>たどり着くのは至難の業さ"
)
_PORT_B = (
    "（キリコ）我々は試験会場まで<br>案内するのが仕事なのさ<br>"
    "つまりナビゲートなしで<br>試験会場へたどり着くのは至難の業さ"
)
_PORT_C = (
    "（キリコ）我々は試験会場まで案内するのが<br>仕事なのさ<br>"
    "つまりナビゲートなしで試験会場へ<br>たどり着くのは至難の業さ"
)


def _port_rec(note_id, expr, sentence, mod):
    plain = sentence.replace("<b>", "").replace("</b>", "")
    return rec(
        note_id,
        {
            "Expression": expr,
            "reading": expr,
            "Sentence": sentence,
            "Sentence (furigana)": plain,
            "Sentence Audio": _PORT_AUDIO,
            "Picture": _PORT_PIC,
            "Source": _PORT_SRC,
            "cloze-body": "",
        },
        mod=mod,
    )


def _layout_scene(source_mod=3000, extra_newer=None):
    """Reference layout A (newest), broken layout B on the target + two siblings."""
    source = _port_rec(1741289345000, "至難", _PORT_A.replace("至難", "<b>至難</b>"), source_mod)
    target = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 1000
    )
    sib1 = _port_rec(1741289400000, "仕事", _PORT_B.replace("仕事", "<b>仕事</b>"), 1000)
    sib2 = _port_rec(1741289450000, "案内", _PORT_B.replace("案内", "<b>案内</b>"), 1000)
    records = [source, target, sib1, sib2]
    if extra_newer is not None:
        records.append(extra_newer)
    return source, target, records


def test_selected_card_receives_formatting_from_newer_same_audio_sibling():
    # Owner report 2026-12-23 (cards 1741289345884 -> 1741289433540): applying
    # to the broken card itself never inherited the hand-corrected sibling's
    # layout, because the port only flowed selected -> neighbour. A selected
    # card now also receives when every newer same-audio sibling agrees on one
    # layout (here the two older layout-B siblings must not outvote it).
    source, target, records = _layout_scene()
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)

    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].default_checked
    assert sent[0].source_note_id == source.note_id
    assert "ports-scene-formatting" in sent[0].badges
    assert "scene-neighbour" not in sent[0].badges
    assert "ナビゲートなしで試験会場へ<br>" in sent[0].new_value
    assert "<b>たどり着く</b>" in sent[0].new_value

    ruby = [w for w in plan.writes if w.note_id == target.note_id and w.field == FURIGANA_FIELD]
    assert len(ruby) == 1
    assert ruby[0].default_checked
    assert ruby[0].source_note_id == source.note_id
    assert ruby[0].new_value == source.get("Sentence (furigana)")

    # The reference card itself is never rewritten with the older layout.
    assert not [w for w in plan.writes if w.note_id == source.note_id and w.field == "Sentence"]


def test_both_selected_cards_port_formatting_from_the_newer_one():
    source, target, records = _layout_scene()
    plan = build_plan(
        records,
        CFG,
        scope_note_ids=[source.note_id, target.note_id],
        neighbour_note_ids=(),
    )
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].default_checked
    assert sent[0].source_note_id == source.note_id
    assert "ports-scene-formatting" in sent[0].badges


def test_selected_card_receiving_is_refused_when_newer_siblings_disagree():
    other = _port_rec(1741289500000, "キリコ", _PORT_C.replace("キリコ", "<b>キリコ</b>"), 2500)
    _source, target, records = _layout_scene(extra_newer=other)
    # Candidate is the earliest-created card of the scene: its own layout is
    # the anchor, so it never receives in reverse from disagreeing newer
    # siblings (QUALITY Q-D16).
    candidate = rec(1741289300000, dict(target.fields), tags=target.tags, mod=target.mod)
    records = [candidate if r.note_id == target.note_id else r for r in records]
    target = candidate
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    assert not [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]


def test_selected_card_receiving_requires_a_strictly_newer_source():
    # Equal mod carries no hand-edit signal either way: the unique other
    # layout is offered checked, exactly as an equal-mod shape-3 port is.
    source, target, records = _layout_scene(source_mod=1000)
    plan = build_plan(records, CFG, scope_note_ids=[target.note_id], neighbour_note_ids=())
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].default_checked
    assert sent[0].source_note_id == source.note_id


def test_selected_card_receiving_from_an_older_sibling_ships_unchecked():
    # Owner report 2026-12-23, second act: today's applies bumped the broken
    # card's mod past the reference's, so the strict-newer tier refused and
    # the reviewer said "nothing to fix". The unique other layout is offered
    # (badged) instead of erased; with a competing payload group it diverges
    # unchecked. The trusted sole-group case ships checked instead — see
    # test_selected_card_receiving_from_an_older_sibling_ships_checked.
    older_other = _port_rec(1741289360000, "仕事", _PORT_A.replace("仕事", "<b>仕事</b>"), 400)
    source, target, records = _layout_scene(source_mod=500, extra_newer=older_other)
    for record in records:
        if record.note_id in (1741289400000, 1741289450000):
            record.fields["Translation"] = "訳文テキスト"
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert not sent[0].default_checked
    assert sent[0].source_note_id == source.note_id
    assert "ports-scene-formatting" in sent[0].badges
    assert "neighbour-modified-more-recently" in sent[0].badges
    ruby = [w for w in plan.writes if w.note_id == target.note_id and w.field == FURIGANA_FIELD]
    assert len(ruby) == 1
    assert not ruby[0].default_checked


def test_selected_card_receiving_from_an_older_sibling_ships_checked():
    # Third act of the same report: unchecked rows are invisible to the
    # reviewer/batch paths. The candidate is the card the user pointed at,
    # so a trusted receiving group ships checked (badged) instead — every
    # surface still previews the exact old -> new before writing.
    older_other = _port_rec(1741289360000, "仕事", _PORT_A.replace("仕事", "<b>仕事</b>"), 400)
    source, target, records = _layout_scene(source_mod=500, extra_newer=older_other)
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].default_checked
    assert sent[0].source_note_id == source.note_id
    assert "ports-scene-formatting" in sent[0].badges
    assert "neighbour-modified-more-recently" in sent[0].badges
    ruby = [w for w in plan.writes if w.note_id == target.note_id and w.field == FURIGANA_FIELD]
    assert len(ruby) == 1
    assert ruby[0].default_checked


def test_receiving_port_is_stable_across_fixpoint_passes():
    # Owner report 2026-12-23, fourth act (run log 13:51): pass 1 ported the
    # target to the reference layout, then the fixpoint's second pass —
    # every card preferred — pulled it back to the majority layout, so the
    # apply oscillated and landed nowhere. The demoted tier must anchor at
    # the earliest-created sibling's layout, which no pass can flip.
    older_other = _port_rec(1741289360000, "仕事", _PORT_A.replace("仕事", "<b>仕事</b>"), 400)
    # Source mod sits between target (1000) and the pass-1 bump: pass 1 takes
    # the checked tier for the target and leaves the source itself untouched
    # (its reverse port is filtered upstream), exactly as in the live run.
    source, target, records = _layout_scene(source_mod=1500, extra_newer=older_other)
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    applied = []
    for record in records:
        fields = dict(record.fields)
        touched = False
        for write in plan.writes:
            if write.note_id == record.note_id and write.default_checked and write.field in fields:
                fields[write.field] = write.new_value
                touched = True
        applied.append(
            rec(record.note_id, fields, tags=record.tags, mod=9000 if touched else record.mod)
        )
    target_after = next(r for r in applied if r.note_id == target.note_id)
    assert "なしで試験会場へ<br>" in target_after.get("Sentence")

    # Second pass (the fixpoint replan: fixed scope, no neighbours) must not
    # revert the target, and a fresh apply on the settled state writes none.
    pass2 = build_plan(applied, CFG, scope_note_ids=expanded, neighbour_note_ids=())
    assert not [w for w in pass2.writes if w.note_id == target.note_id and w.field == "Sentence"]
    expanded2 = expand_scope_with_neighbours(applied, CFG, [target.note_id])
    neighbours2 = [nid for nid in expanded2 if nid != target.note_id]
    again = build_plan(applied, CFG, scope_note_ids=expanded2, neighbour_note_ids=neighbours2)
    assert not [w for w in again.writes if w.note_id == target.note_id and w.field == "Sentence"]


def test_earliest_created_sibling_anchors_layout_against_an_outlier():
    # Owner report 2026-12-23, fifth act (live scene after undo): the scene
    # has a third, outlier layout on a sibling (無しで's 4-line dump) besides
    # the earliest-created reference's 6-line layout and the target's 7-line
    # layout. The unique-other guard refused the port because two layouts
    # differed from the candidate, so the card reported nothing to fix. The
    # earliest-created card is the scene reference and its layout must anchor
    # regardless of outlier siblings.
    outlier = _port_rec(1741289378475, "なしで", _PORT_C.replace("なしで", "<b>なしで</b>"), 1000)
    source, target, records = _layout_scene(source_mod=500, extra_newer=outlier)
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].default_checked
    assert sent[0].source_note_id == source.note_id
    assert "ports-scene-formatting" in sent[0].badges
    assert "ナビゲートなしで試験会場へ<br>" in sent[0].new_value


def test_earliest_created_card_never_receives_layout_in_reverse():
    # The first-mined card of the scene is the reference itself: even when a
    # majority of later siblings share another layout, it is never rewritten.
    source = _port_rec(1741289345000, "至難", _PORT_A.replace("至難", "<b>至難</b>"), 5000)
    target = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 1000
    )
    sib1 = _port_rec(1741289400000, "仕事", _PORT_B.replace("仕事", "<b>仕事</b>"), 1000)
    sib2 = _port_rec(1741289450000, "案内", _PORT_B.replace("案内", "<b>案内</b>"), 1000)
    plan = build_plan(
        [source, target, sib1, sib2], CFG, scope_note_ids=[source.note_id], neighbour_note_ids=()
    )
    assert not [w for w in plan.writes if w.note_id == source.note_id and w.field == "Sentence"]


def test_neighbour_layout_port_from_older_source_ships_unchecked():
    # _scene_writes_for owns the mod demotion: a layout match from an older
    # preferred parent onto a neighbour candidate (shape 3) stays unchecked
    # there, unlike a receiving port for the selected card itself.
    parent = _port_rec(1741289345000, "至難", _PORT_A.replace("至難", "<b>至難</b>"), 500)
    candidate = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 1000
    )
    match = SceneMatch(
        parent=parent,
        tier_gap_ms=88540,
        exact_equal=True,
        boundary_ok=True,
        fillable=0,
        fill_payload=(),
        layout_differs=True,
    )
    writes, reason = _scene_writes_for(
        candidate,
        [match],
        CFG,
        preferred_source_ids=frozenset({parent.note_id}),
        neighbour_set=frozenset({candidate.note_id}),
    )
    assert reason is None
    sent = [w for w in writes if w.field == "Sentence"]
    assert len(sent) == 1
    assert not sent[0].default_checked
    assert "neighbour-modified-more-recently" in sent[0].badges


def test_receiving_is_a_no_op_when_newer_sibling_shares_the_candidate_layout():
    source = _port_rec(1741289345000, "至難", _PORT_B.replace("至難", "<b>至難</b>"), 3000)
    target = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 1000
    )
    plan = build_plan([source, target], CFG, scope_note_ids=[target.note_id])
    assert not [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]


def test_equal_mod_receiving_stays_divergent_against_a_payload_majority():
    # Equal mod is not newer: corroboration must not fire, so a competing
    # payload-bearing layout group keeps the port unchecked and divergent.
    source, target, records = _layout_scene(source_mod=1000)
    for record in records:
        if record.note_id in (1741289400000, 1741289450000):
            record.fields["Translation"] = "訳文テキスト"
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].source_note_id == source.note_id
    assert not sent[0].default_checked
    assert "divergent-parents" in sent[0].badges


def test_selected_card_receiving_refuses_two_older_layouts():
    other = _port_rec(1741289500000, "キリコ", _PORT_C.replace("キリコ", "<b>キリコ</b>"), 400)
    _source, target, records = _layout_scene(source_mod=500, extra_newer=other)
    # Candidate is the earliest-created card of the scene: its own layout is
    # the anchor, so it never receives in reverse from older competing layouts
    # (QUALITY Q-D16).
    candidate = rec(1741289300000, dict(target.fields), tags=target.tags, mod=target.mod)
    records = [candidate if r.note_id == target.note_id else r for r in records]
    target = candidate
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    assert not [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]


def test_receiving_source_beats_older_layout_majority_carrying_a_payload():
    # The two layout-B siblings carry a Translation the target lacks, so they
    # outrank the receiving source on agreement size alone. The receiving
    # source (unique newest layout) must still win the group and corroborate.
    source, target, records = _layout_scene()
    for record in records:
        if record.note_id in (1741289400000, 1741289450000):
            record.fields["Translation"] = "訳文テキスト"
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].default_checked
    assert sent[0].source_note_id == source.note_id
    assert "ports-scene-formatting" in sent[0].badges


def test_receiving_picks_the_newest_of_two_newer_siblings_sharing_a_layout():
    newest = _port_rec(1741289345000, "至難", _PORT_A.replace("至難", "<b>至難</b>"), 3000)
    older = _port_rec(1741289360000, "仕事", _PORT_A.replace("仕事", "<b>仕事</b>"), 2500)
    target = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 1000
    )
    records = [newest, older, target]
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].source_note_id == newest.note_id


def test_receiving_from_a_far_sibling_is_trusted_as_exact_text():
    source = _port_rec(
        1741289433540 - 172_800_000, "至難", _PORT_A.replace("至難", "<b>至難</b>"), 3000
    )
    target = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 1000
    )
    records = [source, target]
    expanded = expand_scope_with_neighbours(records, CFG, [target.note_id])
    neighbours = [nid for nid in expanded if nid != target.note_id]
    plan = build_plan(records, CFG, scope_note_ids=expanded, neighbour_note_ids=neighbours)
    sent = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert len(sent) == 1
    assert sent[0].default_checked
    assert "far-from-source" not in sent[0].badges
    assert "interior-span" not in sent[0].badges


def test_shared_audio_match_at_exact_window_boundary_is_kept():
    window_ms = 259_200_000
    parent_rec = _port_rec(1741289433540 - window_ms, "至難", _PORT_B, 1000)
    candidate = _port_rec(1741289433540, "たどり着く", "試験会場へたどり着くのは至難の業さ", 1000)
    matches = _shared_audio_matches(
        candidate,
        {"scene_2m31s.mp3": [parent_rec]},
        window_ms=window_ms,
        min_len=6,
        repair_rules=(),
        strip_inline_enabled=False,
        preferred_source_ids=frozenset(),
        neighbour_set=frozenset(),
        key_cache={},
        layout_cache={},
    )
    assert [m.parent.note_id for m in matches] == [parent_rec.note_id]


def test_corrupted_same_audio_sibling_with_junk_symbol_never_overwrites_clean_card():
    # Owner report 2026-12-26 (card 1731778667959): a sibling with a stray ``²``
    # inserted mid-sentence was treated as the fuller clip because the clean
    # card's matching key is an ordered subsequence of it (``²`` NFKC-folds to
    # ``2``). The expansion then copied the junk character (and ruby) onto the
    # clean card. A lone symbol/digit insertion is not scene content.
    clean = _PORT_A.replace("至難", "<b>至難</b>")
    corrupted = clean.replace("（キリコ）", "（キリコ）²")
    target = _port_rec(1741289433540, "至難", clean, 1000)
    sibling = _port_rec(1741289345000, "至難", corrupted, 1000)
    params = {
        "window_ms": 259_200_000,
        "min_len": 6,
        "repair_rules": (),
        "strip_inline_enabled": False,
        "preferred_source_ids": frozenset(),
        "neighbour_set": frozenset(),
        "key_cache": {},
        "layout_cache": {},
    }
    assert not _shared_audio_matches(target, {"scene_2m31s.mp3": [sibling]}, **params)
    plan = build_plan([target, sibling], CFG, scope_note_ids=[target.note_id])
    assert not [
        w
        for w in plan.writes
        if w.note_id == target.note_id and w.field in ("Sentence", "Sentence (furigana)")
    ]
    assert all("²" not in w.new_value for w in plan.writes)


def test_shared_audio_receiving_requires_a_selected_candidate_with_known_mod():
    sibling = _port_rec(1741289345000, "至難", _PORT_A.replace("至難", "<b>至難</b>"), 3000)
    parents = {"scene_2m31s.mp3": [sibling]}

    def layout_matches(candidate, preferred, neighbours):
        matches = _shared_audio_matches(
            candidate,
            parents,
            window_ms=259_200_000,
            min_len=6,
            repair_rules=(),
            strip_inline_enabled=False,
            preferred_source_ids=preferred,
            neighbour_set=neighbours,
            key_cache={},
            layout_cache={},
        )
        return [m for m in matches if m.layout_differs]

    candidate = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 1000
    )
    # Neither selected nor an added neighbour: no receiving direction exists.
    assert not layout_matches(candidate, frozenset(), frozenset())
    # Selected, but its mod is unknown (0): newer cannot be established.
    cand_unknown_mod = _port_rec(
        1741289433540, "たどり着く", _PORT_B.replace("たどり着く", "<b>たどり着く</b>"), 0
    )
    assert not layout_matches(cand_unknown_mod, frozenset({cand_unknown_mod.note_id}), frozenset())


def test_mixed_form_candidates_cover_trailing_kana_spelling():
    # Owner report 2026-12-14 (後程 card 1743779171814): the leading-kana
    # direction (鬱病 → うつ病) was generated, but the trailing direction
    # (後程 → 後ほど, the form the sentence actually carries) was not, so no
    # candidate could ever anchor the word in a sibling's sentence.
    assert "うつ病" in _mixed_form_candidates("鬱病", "うつびょう")
    assert "後ほど" in _mixed_form_candidates("後程", "のちほど")


def test_bold_repair_finds_trailing_kana_surface_form():
    fields = {
        "Expression": "後程",
        "reading": "のちほど",
        "furigana": "後程[のちほど]",
        "cloze-body": "",
        "Sentence": "時間と場所は 後ほどです",
    }
    write, reason, _detail = _bold_repair_for(rec(1, fields), morph_tokenizer=None)
    assert reason is None
    assert write is not None
    assert write.new_value == "時間と場所は <b>後ほど</b>です"


def test_existing_bold_anchor_accepts_morph_reading_match_with_shared_kanji():
    # Alternate-kanji spelling (日差し → 日射し): the token's lemma is the
    # alternate surface, so a lemma-only comparison never matches the
    # Expression. _is_morph_match already accepts the token when its
    # *reading* equals the card's reading and it shares a kanji with the
    # Expression; the expansion anchors apply the same oracle. A reading
    # match with no shared kanji (homophone) must not anchor.
    target = rec(
        1,
        {
            "Expression": "日差し",
            "reading": "ひざし",
            "furigana": "日[ひ]差[ざ]し",
            "cloze-body": "",
            "Sentence": "今日は <b>日射し</b>が強い",
        },
    )
    parent_sentence = "今日は 日射しが強いですね"

    def mock_tok(text: str):
        if "日射し" in text:
            return [MorphToken("日射し", "名詞", "日射し", "ヒザシ")]
        return []

    assert _existing_bold_anchor(target, parent_sentence, mock_tok) == "日射し"
    assert _expansion_anchor(target, parent_sentence, mock_tok) == "日射し"

    homophone = rec(
        2,
        {
            "Expression": "先生",
            "reading": "せんせい",
            "furigana": "先[せん]生[せい]",
            "cloze-body": "",
            "Sentence": "彼は <b>選征</b>だ",
        },
    )

    def homophone_tok(text: str):
        if "選征" in text:
            return [MorphToken("選征", "名詞", "選征", "センセイ")]
        return []

    assert _existing_bold_anchor(homophone, "彼は 選征だと思う", homophone_tok) == ""


def test_selected_card_ports_speakers_to_neighbour_with_trailing_kana_word():
    # Real scene (owner report 2026-12-14): 折り入って (1743779085441) carries
    # the speaker tags and the tight line breaks; its same-audio neighbour
    # 後程 (1743779171814) drops the speakers and splits 折り入って onto its
    # own line. The neighbour's word appears in the source only as 後ほど
    # (its trailing kanji in kana) and cloze-* is empty, so the expansion
    # anchor must come from its own existing bold — pre-fix it shipped as a
    # guarded expansion and the reviewer/batch dropped it, leaving only an
    # unrelated Definition trim on the neighbour.
    audio = "[sound:Meitantei_Conan_Movie_05_1171537_KVEvrXO0.mp3]"
    pic = '<img src="Meitantei_Conan_Movie_05_1173287_jhuD9JDv.webp">'
    src = "Meitantei Conan Movie 05.Netflix.ja[cc].ass (19m33s)<br>https://hianime.to/"
    sib_sentence = (
        "（ 光彦）蘭さん<br>実は <b>折り入って</b>ご相談したいことがあるんですが<br>"
        "明日 会っていただけませんか？<br>（蘭）ええ　いいけど<br>"
        "（ 光彦）時間と場所は 後ほど"
    )
    sib_ruby = (
        "（ 光彦[みつひこ]） 蘭[らん]さん<br> 実[じつ]は 折り入[おりい]ってご 相談[そうだん]"
        "したいことがあるんですが<br> 明日[あした] 会[あ]っていただけませんか？<br>"
        "（ 蘭[らん]）ええ　いいけど<br>（ 光彦[みつひこ]） 時間[じかん]と 場所[ばしょ]は"
        " 後[のち]ほど"
    )
    sib = rec(
        1743779085441,
        {
            "Expression": "折り入って",
            "reading": "おりいって",
            "furigana": "折[お]り 入[い]って",
            "Sentence": sib_sentence,
            "Sentence (furigana)": sib_ruby,
            "Sentence Audio": audio,
            "Picture": pic,
            "Source": src,
            "cloze-body": "",
        },
        mod=2000,
    )
    target = rec(
        1743779171814,
        {
            "Expression": "後程",
            "reading": "のちほど",
            "furigana": "後程[のちほど]",
            "Sentence": (
                "蘭さん<br>実は 折り入って<br>ご相談したいことがあるんですが<br>"
                "明日 会っていただけませんか？<br>ええ　いいけど<br>"
                "時間と場所は <b>後ほど</b>"
            ),
            "Sentence (furigana)": (
                "蘭[らん]さん<br> 実[じつ]は 折り入[おりい]って<br>ご 相談[そうだん]"
                "したいことがあるんですが<br> 明日[あした] 会[あ]っていただけませんか？<br>"
                "ええ　いいけど<br> 時間[じかん]と 場所[ばしょ]は 後[のち]ほど"
            ),
            "Sentence Audio": audio,
            "Picture": pic,
            "Source": src,
            "cloze-body": "",
        },
        mod=1000,
    )
    records = [sib, target]
    expanded = expand_scope_with_neighbours(records, CFG, [sib.note_id])
    neighbours = [nid for nid in expanded if nid != sib.note_id]
    assert neighbours == [target.note_id]
    plan = build_plan(
        records,
        CFG,
        scope_note_ids=expanded,
        neighbour_note_ids=neighbours,
    )

    assert not [w for w in plan.writes if w.note_id == sib.note_id]
    sent_w = [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    ruby_w = [w for w in plan.writes if w.note_id == target.note_id and w.field == FURIGANA_FIELD]
    assert len(sent_w) == 1, f"expected Sentence write for {target.note_id}: {plan.writes}"
    assert sent_w[0].default_checked
    assert "expansion-guard" not in sent_w[0].badges
    assert "（ 光彦）蘭さん" in sent_w[0].new_value
    assert "（蘭）ええ" in sent_w[0].new_value
    assert "実は 折り入ってご相談したいことがあるんですが" in sent_w[0].new_value
    assert "<b>後ほど</b>" in sent_w[0].new_value
    assert "<b>折り入って</b>" not in sent_w[0].new_value
    assert len(ruby_w) == 1
    assert ruby_w[0].default_checked
    assert ruby_w[0].new_value == sib_ruby

    # Second pass is a complete no-op (Q-A2 fixpoint)
    updated_by_id = {r.note_id: dict(r.fields) for r in records}
    for w in plan.writes:
        if w.default_checked:
            updated_by_id[w.note_id][w.field] = w.new_value
    pass2_records = [rec(r.note_id, updated_by_id[r.note_id], mod=r.mod) for r in records]
    pass2 = build_plan(
        pass2_records,
        CFG,
        scope_note_ids=expanded,
        neighbour_note_ids=(),
    )
    assert not pass2.writes


def test_shared_audio_porting_refuses_conflicting_neighbour_edit():
    audio = "[sound:same_clip.mp3]"
    source = rec(
        1,
        {
            "Expression": "今日",
            "Sentence": "（鈴井）今日は暑いですね",
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    conflicting = rec(
        2,
        {
            "Expression": "寒い",
            "Sentence": "今日は<b>寒い</b>ですね",
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    plan = build_plan(
        [source, conflicting],
        CFG,
        scope_note_ids=[1, 2],
        neighbour_note_ids=[2],
    )
    assert not [w for w in plan.writes if w.note_id == 2 and w.op == OP_EXPAND_SENTENCE]


def test_shared_audio_layout_porting_guards_newer_edited_neighbour():
    # Equal normalized text, differing only in <br>: an older card must not
    # auto-overwrite a sibling that was edited more recently.
    audio = "[sound:same_clip.mp3]"
    older = rec(
        1,
        {
            "Expression": "泳ぐ",
            "Sentence": "沼を<b>泳いでる</b><br>気分だった",
            "Sentence (furigana)": "沼[ぬま]を 泳[およ]いでる<br> 気分[きぶん]だった",
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
        mod=1000,
    )
    newer = rec(
        2,
        {
            "Expression": "気分",
            "Sentence": "沼を泳いでる<b>気分</b>だった",
            "Sentence (furigana)": "沼[ぬま]を 泳[およ]いでる 気分[きぶん]だった",
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
        mod=2000,
    )
    plan = build_plan(
        [older, newer],
        CFG,
        scope_note_ids=[1, 2],
        neighbour_note_ids=[2],
    )
    checked_expansions = [
        w
        for w in plan.writes
        if w.note_id == 2 and w.op == OP_EXPAND_SENTENCE and w.default_checked
    ]
    assert not checked_expansions


def test_shared_audio_uncleaned_arrows_do_not_make_sibling_look_richer():
    audio = "[sound:same_clip.mp3]"
    cleaned = rec(
        1,
        {
            "Expression": "研究",
            "Sentence": "わが校での<b>研究</b>に興味があれば<br>ぜひご紹介ください",
            "Sentence (furigana)": (
                "わが 校[こう]での 研究[けんきゅう]に 興味[きょうみ]があれば"
                "<br>ぜひご 紹介[しょうかい]ください"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    uncleaned_arrows = rec(
        2,
        {
            "Expression": "紹介",
            "Sentence": "わが校での研究に興味があれば➡<br>ぜひご<b>紹介</b>ください",
            "Sentence (furigana)": (
                "わが 校[こう]での 研究[けんきゅう]に 興味[きょうみ]があれば➡"
                "<br>ぜひご 紹介[しょうかい]ください"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    plan = build_plan(
        [cleaned, uncleaned_arrows],
        {**CFG, "sentence_repair_rules": ["strip-arrows", "join-speaker-lines"]},
        scope_note_ids=[1],
    )
    assert not [w for w in plan.writes if w.note_id == 1 and w.op == OP_EXPAND_SENTENCE]


def test_selected_source_beats_closer_unselected_sibling_with_different_breaks():
    audio = "[sound:same_clip.mp3]"
    target = rec(
        100,
        {
            "Expression": "沼",
            "Sentence": "（夢子）え？<br>借金があったんだ<br><b>沼</b>を泳ぐ",
            "Sentence (furigana)": (
                "（ 夢子[ゆめこ]）え？<br> 借金[しゃっきん]があったんだ<br> 沼[ぬま]を 泳[およ]ぐ"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    closer_unselected = rec(
        110,
        {
            "Expression": "借金",
            "Sentence": "（夢子）え？<br>（鈴井）<b>借金</b>があったんだ<br>沼を<br>泳ぐ",
            "Sentence (furigana)": (
                "（ 夢子[ゆめこ]）え？<br>（ 鈴井[すずい]） 借金[しゃっきん]があったんだ"
                "<br> 沼[ぬま]を<br> 泳[およ]ぐ"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    selected_source = rec(
        120,
        {
            "Expression": "泳ぐ",
            "Sentence": "（夢子）え？<br>（鈴井）借金があったんだ<br>沼を<b>泳ぐ</b>",
            "Sentence (furigana)": (
                "（ 夢子[ゆめこ]）え？<br>（ 鈴井[すずい]） 借金[しゃっきん]があったんだ"
                "<br> 沼[ぬま]を 泳[およ]ぐ"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    plan = build_plan(
        [target, closer_unselected, selected_source],
        CFG,
        scope_note_ids=[120, 100, 110],
        neighbour_note_ids=[100, 110],
    )
    sent_w = [w for w in plan.writes if w.note_id == 100 and w.field == "Sentence"]
    assert len(sent_w) == 1
    assert sent_w[0].default_checked
    assert sent_w[0].source_note_id == 120
    assert sent_w[0].new_value == "（夢子）え？<br>（鈴井）借金があったんだ<br><b>沼</b>を泳ぐ"


def test_unselected_divergent_layout_siblings_are_never_auto_checked():
    audio = "[sound:same_clip.mp3]"
    target = rec(
        100,
        {
            "Expression": "沼",
            "Sentence": "（夢子）え？<br>借金があったんだ<br><b>沼</b>を泳ぐ",
            "Sentence (furigana)": (
                "（ 夢子[ゆめこ]）え？<br> 借金[しゃっきん]があったんだ<br> 沼[ぬま]を 泳[およ]ぐ"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    sibling_a = rec(
        110,
        {
            "Expression": "借金",
            "Sentence": "（夢子）え？<br>（鈴井）<b>借金</b>があったんだ<br>沼を<br>泳ぐ",
            "Sentence (furigana)": (
                "（ 夢子[ゆめこ]）え？<br>（ 鈴井[すずい]） 借金[しゃっきん]があったんだ"
                "<br> 沼[ぬま]を<br> 泳[およ]ぐ"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    sibling_b = rec(
        120,
        {
            "Expression": "泳ぐ",
            "Sentence": "（夢子）え？<br>（鈴井）借金があったんだ<br>沼を<b>泳ぐ</b>",
            "Sentence (furigana)": (
                "（ 夢子[ゆめこ]）え？<br>（ 鈴井[すずい]） 借金[しゃっきん]があったんだ"
                "<br> 沼[ぬま]を 泳[およ]ぐ"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="a.jpg">',
            "Source": "Ep1 (1m00s)",
        },
    )
    plan = build_plan(
        [target, sibling_a, sibling_b],
        CFG,
        scope_note_ids=[100],
    )
    sent_w = [w for w in plan.writes if w.note_id == 100 and w.field == "Sentence"]
    assert sent_w
    assert not any(w.default_checked for w in sent_w)
    assert any("divergent-parents" in w.badges for w in sent_w)


def test_checked_only_apply_keeps_guarded_work_reachable():
    """Q-A11: a guarded row skipped by a run is still owed on the next one.

    Metamorphic property: apply only the checked writes, re-plan, and every
    previously guarded field must still be proposed. The 飲食 incident broke
    exactly this — the checked audio fill destroyed the guarded expansion's
    only trigger, so the next run reported nothing-to-fill.

    The guarded expansion is produced by the golden child with its cloze
    fields and Expression blanked (no anchor remains: the reading the
    word-less card falls back to does not occur in the parent block).
    """
    fields = dict(CHILD.fields)
    fields["cloze-prefix"] = ""
    fields["cloze-body"] = ""
    fields["cloze-suffix"] = ""
    fields["Expression"] = ""
    child = rec(CHILD.note_id, fields, tags=("yomitan",))
    first = build_plan([PARENT, child], CFG, scope_note_ids=[child.note_id])
    checked = [w for w in first.writes if w.note_id == child.note_id and w.default_checked]
    guarded = [w for w in first.writes if w.note_id == child.note_id and not w.default_checked]
    assert checked and guarded

    after = dict(child.fields)
    for write in checked:
        if write.field != "tags":
            after[write.field] = write.new_value
    child2 = rec(child.note_id, after, tags=child.tags)
    second = build_plan([PARENT, child2], CFG, scope_note_ids=[child.note_id])

    for write in guarded:
        if write.field == "tags":
            continue
        assert any(q.field == write.field for q in second.writes if q.note_id == child.note_id), (
            f"guarded {write.field} vanished after only checked writes were applied"
        )


def test_furigana_fill_paired_with_guarded_expansion():
    # The expansion is guarded, so the furigana fill must ship unchecked too:
    # full-scene ruby under a fragment sentence is a broken card.
    child = dict(CHILD.fields)
    child["cloze-prefix"] = ""
    child["cloze-body"] = ""
    child["cloze-suffix"] = ""
    child["Expression"] = ""
    c = rec(CHILD.note_id, child, tags=("yomitan",))
    plan = build_plan([PARENT, c], CFG, scope_note_ids=[CHILD.note_id])
    fills = [
        w for w in plan.writes if w.note_id == CHILD.note_id and w.field == "Sentence (furigana)"
    ]
    assert fills and fills[0].op == OP_FILL
    assert fills[0].default_checked is False
    assert "paired-with-expansion" in fills[0].badges


def test_atomic_furigana_replace_when_both_have_it():
    # Child carries fragment ruby; the parent has scene ruby. The replace is
    # atomic with the Sentence expansion and carries its own badge.
    child = dict(CHILD.fields)
    child_furigana = "先生[せんせい]は今 診察[しんさつ]中ですので➡"
    child["Sentence (furigana)"] = child_furigana
    c = rec(CHILD.note_id, child, tags=("yomitan",))
    plan = build_plan([PARENT, c], CFG, scope_note_ids=[CHILD.note_id])
    rows = {
        w.field: w for w in plan.writes if w.note_id == CHILD.note_id and w.op == OP_EXPAND_SENTENCE
    }
    assert set(rows) == {"Sentence", "Sentence (furigana)"}
    furi = rows["Sentence (furigana)"]
    assert furi.old_value == child_furigana
    assert furi.new_value == PARENT.get("Sentence (furigana)")
    assert furi.default_checked
    assert "replaces-fragment-furigana" in furi.badges


def test_stale_furigana_blocks_default_checked():
    # Parent lacks furigana: expanding would leave the child's fragment ruby
    # stale under the scene text -> expansion ships unchecked.
    parent_f = dict(PARENT.fields)
    parent_f["Sentence (furigana)"] = ""
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    child = dict(CHILD.fields)
    child["Sentence (furigana)"] = "先生[せんせい]は今 診察[しんさつ]中ですので➡"  # fragment ruby
    c = rec(CHILD.note_id, child, tags=("yomitan",))
    plan = build_plan([p, c], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id and w.field == "Sentence"]
    assert rows and rows[0].default_checked is False
    assert "stale-fragment-furigana-risk" in rows[0].badges


def test_scene_furigana_filled_when_parent_has_it():
    # PARENT carries the full-scene ruby (its base text is the parent's
    # sentence); CHILD's ruby is empty, so it is filled with the parent's —
    # byte-identical to the user's manual fix (see test_golden_scene). The
    # ruby must describe the sentence the card ends up with; a value that
    # does not is never copied (test_a_foreign_ruby_is_never_copied...).
    plan = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD.note_id])
    fills = [
        w for w in plan.writes if w.note_id == CHILD.note_id and w.field == "Sentence (furigana)"
    ]
    assert fills and fills[0].op == OP_FILL and fills[0].default_checked
    assert fills[0].new_value == PARENT.get("Sentence (furigana)")


def test_furigana_generation_uses_the_sentence_that_will_be_written():
    # A guarded (unchecked) expansion never applies, so the generator must be
    # fed the *checked* Sentence write. Feeding it the first Sentence write in
    # the list (a guarded expansion added earlier) builds the ruby for a
    # sentence the card does not end up with, and the ruby then lands checked
    # on a different text (author's 高鳴る: a scene block's ruby on the card's
    # own sentence).
    seen: list[str] = []

    def gen(sentence: str) -> str:
        seen.append(sentence)
        return sentence

    writes = [
        PlannedWrite(
            note_id=CHILD.note_id,
            field="Sentence",
            op=OP_EXPAND_SENTENCE,
            old_value="",
            new_value="[TEL] 別の場面の 文です。",
            default_checked=False,
        ),
        PlannedWrite(
            note_id=CHILD.note_id,
            field="Sentence",
            op=OP_BOLD_CLOZE_WORD,
            old_value=CHILD.get("Sentence"),
            new_value=CHILD.get("Sentence"),
            default_checked=True,
        ),
    ]
    write, _reason, _detail = _furigana_write_for(CHILD, gen, writes)
    assert seen == [CHILD.get("Sentence")]
    assert write is not None and write.default_checked


def test_furigana_regeneration_strips_annotation_padding():
    # Bug 1: Japanese Support pads token boundaries with spaces; the written
    # ruby must not keep ``[ TV]`` / ``[ かんじ]``. Base text is unchanged.
    def gen(sentence: str) -> str:
        return sentence.replace("[TV]", "[ TV]").replace("はじめまして", " はじめまして")

    rec = NoteRecord(
        note_id=CHILD.note_id,
        notetype_id=CHILD.notetype_id,
        fields={**CHILD.fields, "Sentence": "はじめまして [TV]", "Sentence (furigana)": ""},
        tags=frozenset(),
    )
    write, _reason, _detail = _furigana_write_for(rec, gen, [], allow_override=True)
    assert write is not None
    assert "[ TV]" not in write.new_value and "[TV]" in write.new_value
    assert " はじめまして" in write.new_value  # leading space OUTSIDE [] kept


def test_ruby_repair_restores_the_engine_space_inside_a_speaker_tag():
    # Owner report 2026-12-17, card 1785866845929 (安い): the ruby landed as
    # ``（常磐[ときわ]）`` and renders badly; Japanese Support emits
    # ``（ 常磐[ときわ]）``. The 2026-12-15 speaker-paren padding strip is
    # Sentence-field behaviour — the ruby repair must restore the engine
    # space on an already-stripped ruby and leave the engine form alone,
    # so the fixpoint converges in one Apply (Q-A2).
    stripped = rec(
        1785866845929,
        {**BASE, "Sentence (furigana)": "（常磐[ときわ]） 行[い]くよ　どうすんの？"},
    )
    write, _reason, _detail = _ruby_repair_write(stripped, REPAIR_RULES)
    assert write is not None
    assert write.new_value == "（ 常磐[ときわ]） 行[い]くよ　どうすんの？"
    assert "normalize-parens" in write.badges
    restored = rec(
        stripped.note_id,
        {**stripped.fields, "Sentence (furigana)": write.new_value},
    )
    again, _reason, _detail = _ruby_repair_write(restored, REPAIR_RULES)
    assert again is None


def test_ruby_repair_strips_annotation_padding():
    # Bug 1 applies to the ruby *repair* write too, not only to regenerated
    # ruby: Japanese Support pads annotation tokens with spaces. The 2026-12-20
    # audit found removing the strip_furigana_annotation_space call here
    # survived because the existing [ TV] test covers regeneration.
    ruby = "(太郎[たろう]) [ TV]"
    target = rec(1, {**BASE, "Sentence (furigana)": ruby})
    write, reason, detail = _ruby_repair_write(target, REPAIR_RULES)
    assert write is not None, (reason, detail)
    assert write.field == FURIGANA_FIELD
    assert write.new_value == "（ 太郎[たろう]） [TV]"
    assert "[ TV]" not in write.new_value


def test_ruby_repair_never_applies_sentence_only_dash_rules():
    # strip-dash and strip-dash-variants are Sentence-field-only (Q-D15):
    # the ruby keeps its bars even while another rule repairs the same field.
    # The 2026-12-20 audit found removing either exclusion from
    # RUBY_EXCLUDED_RULES survived because the only existing test was masked
    # by the furigana-base guard.
    dash_target = rec(1, {**BASE, "Sentence (furigana)": "(太郎)その―はち"})
    write, _reason, _detail = _ruby_repair_write(dash_target, REPAIR_RULES)
    assert write is not None
    assert write.new_value == "（太郎）その―はち"
    assert "strip-dash" not in write.badges
    tail_target = rec(1, {**BASE, "Sentence (furigana)": "あ\u2014<br>(太郎)"})
    write, _reason, _detail = _ruby_repair_write(
        tail_target, ("normalize-parens", "strip-dash-variants")
    )
    assert write is not None
    assert write.new_value == "あ\u2014<br>（太郎）"
    assert "strip-dash-variants" not in write.badges


def test_bold_moves_onto_a_half_width_katakana_spelling():
    # A subtitle dump can carry half-width katakana (ｽﾍﾟｸﾄﾗﾑ) while the mined
    # word and its furigana are full-width (スペクトラム): the bold must still
    # land on the card's own word, in the sentence's own characters (author's
    # 自閉症すぺくとらむ: the bold stayed on このたび from another card).
    child = dict(CHILD.fields)
    child["Expression"] = "自閉症すぺくとらむ"
    child["cloze-body"] = "自閉症スペクトラム"
    child["furigana"] = "自閉症[じへいしょう]すぺくとらむ"
    child["Sentence"] = "深也くんは自閉症ｽﾍﾟｸﾄﾗﾑでありながら<br><b>このたび</b> 受賞しました。"
    c = rec(CHILD.note_id, child, tags=("yomitan",))
    write, _reason, _detail = _bold_repair_for(c)
    assert write is not None and write.default_checked
    assert "<b>自閉症ｽﾍﾟｸﾄﾗﾑ</b>" in write.new_value
    assert write.new_value.count("<b>") == 1
    assert strip_renderable(write.new_value) == strip_renderable(child["Sentence"])


def test_a_bold_write_keeps_the_raw_sentence_as_its_old_value():
    # The bold write also strips a tail arrow. Its old_value must be the field
    # as it stands at apply time (with the arrow), while new_value is the
    # cleaned + bolded text. Using the cleaned text as old_value made the
    # applier reject the row as "changed since preview", so the card was never
    # bolded and every run retried it (author: 11 cards on the newest 300).
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows"]}
    child = dict(CHILD.fields)
    child["Expression"] = "診察"
    child["cloze-body"] = "診察"
    child["furigana"] = "診察[しんさつ]"
    child["Sentence"] = "先生は今 診察中ですので➡"
    c = rec(CHILD.note_id, child, tags=("yomitan",))
    plan = build_plan([c], cfg, scope_note_ids=[c.note_id])
    rows = [w for w in plan.writes if w.note_id == c.note_id and w.op == OP_BOLD_CLOZE_WORD]
    assert rows
    write = rows[0]
    assert write.old_value == child["Sentence"]  # the field as it stands (➡ included)
    assert "➡" not in write.new_value  # the arrow is cleaned in the same write
    assert "<b>診察</b>" in write.new_value


def test_a_foreign_ruby_is_never_copied_onto_a_different_sentence():
    # A parent's ruby annotates the *parent's* line. When the child's own
    # sentence is a different block, the parent's ruby describes text the
    # child does not show — it must never ship checked (author's どなた,
    # 日取り: a scene fill copied a parent's ruby under another sentence).
    parent_f = dict(PARENT.fields)
    parent_f["Sentence (furigana)"] = (
        "先生[せんせい]は今 診察[しんさつ]中ですので➡代わりに伺[うかが]います"
    )
    assert not furigana_base_matches(parent_f["Sentence (furigana)"], PARENT.get("Sentence"))
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    plan = build_plan([p, CHILD], CFG, scope_note_ids=[CHILD.note_id])
    checked_rubies = [
        w
        for w in plan.writes
        if w.note_id == CHILD.note_id and w.field == "Sentence (furigana)" and w.default_checked
    ]
    assert not checked_rubies


def test_optout_tag_blocks_target():
    child = dict(CHILD.fields)
    c = rec(CHILD.note_id, child, tags=("yomitan", "no-autofill"))
    plan = build_plan([PARENT, c], CFG, scope_note_ids=[CHILD.note_id])
    assert plan.reasons.get(CHILD.note_id) == "opted-out"
    assert not plan.writes


def test_unfixable_reason_reported():
    # A card that is already complete (bold present, nothing empty) is an
    # honest miss with a reason and no writes.
    f = dict(CHILD.fields)
    f["Sentence"] = "先生は今 <b>診察</b>中ですので➡"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert plan.reasons.get(CHILD.note_id) in ("no-parent-that-fills", "nothing-to-fill")
    assert not plan.writes


def test_translation_fill_and_notes_optin():
    parent_f = dict(PARENT.fields)
    parent_f["Translation"] = "The doctor is examining a patient now."
    parent_f["Notes"] = "grammar: ~て form context"
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    plan = build_plan([p, CHILD], CFG, scope_note_ids=[CHILD.note_id])
    by_field = {w.field: w for w in plan.writes if w.note_id == CHILD.note_id}
    assert by_field["Translation"].default_checked
    assert by_field["Notes"].default_checked is False  # opt-in only


def test_scene_completion_never_copies_word_scoped_lookup_fields():
    """Owner report 2026-12-17: `Notes`, `context` and `Kanji Notes` are
    per-lookup Yomitan fields tied to the card's *word* — `Kanji Notes` is the
    dictionary entry for that word's kanji. A scene sibling studies a
    different word, so copying those fields writes another word's data onto
    the card. Scene completion is sentence-scoped only, so the shipped opt-in
    set is empty (the key stays as an escape hatch)."""
    from mining_fixer import settings_model as sm

    cfg = sm.packaged_defaults()
    assert cfg["scene_optin_fields"] == []
    assert DEFAULT_SCENE_OPTIN_FIELDS == ()
    parent_f = dict(PARENT.fields)
    parent_f.update(
        {
            "Notes": "<div>word-specific note</div>",
            "context": "extra scene line",
            "Kanji Notes": "【境】１４画　土部　キョウ／ケイ／さかい",
        }
    )
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    plan = build_plan([p, CHILD], cfg, scope_note_ids=[CHILD.note_id])
    touched = {w.field for w in plan.writes if w.note_id == CHILD.note_id}
    assert touched, "the scene still completes its sentence-scoped fields"
    for field_name in ("Notes", "context", "Kanji Notes"):
        assert field_name not in touched, field_name


def test_kanji_notes_are_never_scene_copied_even_when_opted_in():
    # Owner report 2026-12-28: the dev-install config (meta.json) predated
    # the 2026-12-17 decision and still listed Notes/context/Kanji Notes
    # in scene_optin_fields, so styling 関東 from its scene sibling 宿り
    # copied 宿's Kanji Notes onto the 関東 card (run log 13:15, 5 rows).
    # The payload builder refuses Kanji Notes outright (a sibling's entry
    # describes a different word's kanji): opting it in changes nothing,
    # while the Notes/context escape hatch and the sentence-scoped
    # completion still land.
    from mining_fixer import settings_model as sm

    cfg = {
        **sm.packaged_defaults(),
        "scene_optin_fields": ["Notes", "context", "Kanji Notes"],
    }
    parent_f = dict(PARENT.fields)
    parent_f.update(
        {
            "Notes": "<div>word-specific note</div>",
            "context": "extra scene line",
            "Kanji Notes": "【境】１４画　土部　キョウ／ケイ／さかい",
        }
    )
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    plan = build_plan([p, CHILD], cfg, scope_note_ids=[CHILD.note_id])
    touched = {w.field for w in plan.writes if w.note_id == CHILD.note_id}
    assert {"Sentence", "Sentence Audio", "Picture", "Notes", "context"} <= touched
    assert "Kanji Notes" not in touched


def test_a_translation_is_not_filled_from_a_longer_parent_sentence_the_card_keeps():
    # Owner report 2026-12-12 (続き, note 1730490184572): the card owns its
    # scene audio, so its sentence is never expanded onto the longer
    # parent's block — but the parent's translation (which also translates
    # the parent's extra line) was filled anyway. No row at all: a
    # translation that does not describe the card's sentence is not written
    # checked, guarded, or at all (QUALITY Q-D19).
    parent_f = dict(PARENT.fields)
    parent_f["Translation"] = "Urgent. The doctor is examining a patient now. Next, please."
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    child_f = dict(CHILD.fields)
    child_f["Sentence Audio"] = " [sound:own_clip.webm] "
    c = rec(CHILD.note_id, child_f, tags=("yomitan",))
    plan = build_plan([p, c], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id]
    assert not [w for w in rows if w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE]
    assert not [w for w in rows if w.field == "Translation"]


def test_a_translation_is_filled_for_a_true_neighbour_with_only_paren_style_perturbed():
    # The same spoken sentence with only presentation perturbed — western
    # `(ベル)` on the parent, Japanese `（ベル）` on this card: a true
    # neighbour still gets the translation (owner, 2026-12-12). Raw string
    # equality would refuse it; the scene matching key folds paren style.
    parent_f = dict(PARENT.fields)
    parent_f["Translation"] = "Urgent. The doctor is examining a patient now."
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    child_f = dict(CHILD.fields)
    child_f["Sentence"] = (
        PARENT.fields["Sentence"]
        .replace("(ベル)", "（ベル）")
        .replace("(受付)", "（受付）")
        .replace("(好美)", "（好美）")
    )
    assert child_f["Sentence"] != PARENT.fields["Sentence"]
    child_f["Sentence Audio"] = " [sound:own_clip.webm] "
    c = rec(CHILD.note_id, child_f, tags=("yomitan",))
    plan = build_plan([p, c], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id and w.field == "Translation"]
    assert len(rows) == 1
    assert rows[0].default_checked
    assert rows[0].new_value == parent_f["Translation"]


def test_a_translation_is_not_filled_when_the_sentence_expansion_is_guarded():
    # The card is missing its scene audio, so the parent's sentence *would*
    # make the translation correct — but the expansion is guarded
    # (stale-fragment-furigana-risk: no parent ruby, no regeneration in this
    # plan), so the card keeps its fragment and must not receive the
    # parent's translation either (QUALITY Q-D19).
    parent_f = dict(PARENT.fields)
    parent_f["Translation"] = "Urgent. The doctor is examining a patient now."
    parent_f["Sentence (furigana)"] = ""
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    child_f = dict(CHILD.fields)
    child_f["Sentence (furigana)"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, child_f, tags=("yomitan",))
    plan = build_plan([p, c], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id]
    expansions = [w for w in rows if w.field == "Sentence" and w.op == OP_EXPAND_SENTENCE]
    assert expansions and not expansions[0].default_checked
    assert "stale-fragment-furigana-risk" in expansions[0].badges
    assert not [w for w in rows if w.field == "Translation"]


def test_retarget_bold_moves_bold_to_child_word():
    scene = "[TEL](ベル)<br><b>至急</b> 日野先生と話したいと｡<br>先生は今 診察中ですので➡"
    value, badge = _retarget_bold(scene, "至急", "診察")
    assert value == "[TEL](ベル)<br>至急 日野先生と話したいと｡<br>先生は今 <b>診察</b>中ですので➡"
    assert badge == "bold-retargeted-to-cloze-word"


def test_retarget_bold_keeps_value_when_bold_on_other_word():
    scene = "彼は<b>天才</b>だ。<br>先生は今 診察中ですので➡"
    value, badge = _retarget_bold(scene, "至急", "診察")
    assert value == scene  # untouched: guessing would be worse than keeping
    assert badge == "stale-parent-bold"


def test_retarget_bold_noop_when_child_already_bold():
    scene = "先生は今 <b>診察</b>中ですので➡"
    value, badge = _retarget_bold(scene, "", "診察")
    assert value == scene
    assert badge is None


def test_expansion_pairing_never_mixes_parents():
    # The whole scene write group carries one source note id; values must
    # all come from the same parent (never mix ruby from a second parent).
    plan = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    scene_rows = [
        w
        for w in plan.writes
        if w.note_id == CHILD_ID and w.group_id and w.group_id.startswith("scene-")
    ]
    assert scene_rows
    assert {w.source_note_id for w in scene_rows} == {PARENT_ID}


def test_add_tags_union_from_default_checked_sources():
    # The user's own example: 診察 (yomitan) fed by 至急 (asbplayer+yomitan)
    # must end up with both tags — and nothing removed.
    plan = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    rows = [w for w in plan.writes if w.note_id == CHILD_ID and w.op == OP_ADD_TAGS]
    assert len(rows) == 1
    row = rows[0]
    assert row.old_value == "yomitan"
    assert row.new_value == "asbplayer yomitan"
    assert row.default_checked
    assert "tags-union-never-removes" in row.badges
    added = set(row.new_value.split()) - set(row.old_value.split())
    assert added == {"asbplayer"}
    assert set(row.new_value.split()) >= set(row.old_value.split())


def test_add_tags_filters_control_tags():
    # Anki control tags and this tool's own tags never propagate.
    p = rec(
        PARENT.note_id,
        dict(PARENT.fields),
        tags=("asbplayer", "yomitan", "marked", "leech", "no-autofill", "auto-filled"),
    )
    plan = build_plan([p, CHILD], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id and w.op == OP_ADD_TAGS]
    assert rows and rows[0].new_value == "asbplayer yomitan"


def test_add_tags_skipped_when_target_already_has_all_tags():
    child = rec(CHILD.note_id, dict(CHILD.fields), tags=("asbplayer", "yomitan"))
    plan = build_plan([PARENT, child], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_ADD_TAGS]


def test_add_tags_needs_default_checked_writes():
    # Sources of UNCHECKED writes contribute nothing: a card the plan does
    # not act on has not earned tag authority. A parent outside the mining
    # session (far-from-source) demotes every row it proposes.
    p = rec(PARENT.note_id + 86_400_000, dict(PARENT.fields), tags=("asbplayer", "yomitan"))
    c = rec(CHILD.note_id, dict(CHILD.fields), tags=("yomitan",))
    plan = build_plan([p, c], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.note_id == CHILD.note_id]
    assert rows and all(not w.default_checked for w in rows)
    assert not [w for w in plan.writes if w.op == OP_ADD_TAGS]


def test_bold_repair_exact_tier():
    # The cloze body occurs exactly once, unbolded: wrap it.
    f = dict(CHILD.fields)
    f["Sentence"] = "先生は今 診察中ですので➡"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert bold[0].new_value == "先生は今 <b>診察</b>中ですので➡"
    assert "bold-added-to-cloze-word" in bold[0].badges
    assert bold[0].default_checked
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)


def test_bold_repair_folded_cloze_body_with_trailing_ellipsis():
    # Note 1787246517317: the stored cloze-body carries the sentence's trailing
    # `…`, which render-folding maps to `...` — the folded candidate never
    # occurs verbatim in the raw Sentence although the word does. Tier 1 must
    # locate the delimiter-trimmed core under folding and bold it (without
    # swallowing the ellipsis), or no bold row exists and the reviewer front
    # button never shows.
    target = rec(
        1787246517317,
        {
            "Expression": "押し殺す",
            "reading": "おしころす",
            "cloze-body": "押し殺して…",
            "Sentence": "ずっと自分を押し殺して…<br>次",
        },
    )
    write, _reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert write is not None
    assert write.new_value == "ずっと自分を<b>押し殺して</b>…<br>次"
    assert "bold-added-to-cloze-word" in write.badges
    assert write.default_checked
    assert strip_renderable(write.new_value) == strip_renderable(write.old_value)


def test_bold_repair_folded_cloze_body_at_sentence_start():
    # The folded fallback must accept an occurrence at index 0, not only after
    # a prefix (the loop condition is inclusive).
    target = rec(
        14,
        {
            "Expression": "押し殺す",
            "reading": "おしころす",
            "cloze-body": "押し殺して…",
            "Sentence": "押し殺して…次",
        },
    )
    write, _reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert write is not None
    assert write.new_value == "<b>押し殺して</b>…次"


def test_bold_repair_folded_cloze_body_skips_markup_occurrence_for_safe_one():
    # An occurrence inside a tag attribute is not an anchor: the fallback must
    # keep scanning and bold the first safe occurrence after it.
    target = rec(
        15,
        {
            "Expression": "押し殺す",
            "reading": "おしころす",
            "cloze-body": "押し殺して…",
            "Sentence": '<span title="押し殺して…">押し殺して…</span>',
        },
    )
    write, _reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert write is not None
    assert write.new_value == '<span title="押し殺して…"><b>押し殺して</b>…</span>'


def test_bold_repair_folded_cloze_body_with_trailing_period():
    # Same folding gap for `。` -> `.`: a cloze-body ending at the sentence
    # terminator must still anchor Tier 1.
    target = rec(
        12,
        {
            "Expression": "押し殺す",
            "reading": "おしころす",
            "cloze-body": "押し殺して。",
            "Sentence": "彼は押し殺して。次",
        },
    )
    write, _reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert write is not None
    assert write.new_value == "彼は<b>押し殺して</b>。次"


def test_bold_repair_folded_cloze_body_inside_markup_only_is_refused():
    # The folded fallback keeps the markup anchor guard: a candidate occurring
    # only inside a tag attribute leaves the card alone.
    target = rec(
        13,
        {
            "Expression": "押し殺す",
            "reading": "おしころす",
            "cloze-body": "押し殺して…",
            "Sentence": '<span title="押し殺して…">本文です</span>',
        },
    )
    write, _reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert write is None


def test_bold_repair_cloze_body_with_trailing_ellipsis():
    test_bold_repair_folded_cloze_body_with_trailing_ellipsis()


def test_bold_repair_cloze_body_with_trailing_period():
    test_bold_repair_folded_cloze_body_with_trailing_period()


def test_bold_repair_surface_form():
    # 鬱病-shaped: cloze-* hold dictionary-entry text, the sentence spells
    # the leading kanji as kana (うつ病, exactly once) -> inferred tier.
    f = dict(CHILD.fields)
    f["Expression"] = "鬱病"
    f["reading"] = "うつびょう"
    f["cloze-prefix"] = "うつ‐びょう【"
    f["cloze-body"] = "鬱病"
    f["cloze-suffix"] = "】〔―ビヤウ〕"
    f["Sentence"] = "母は うつ病にかかってたんです｡"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert bold[0].new_value == "母は <b>うつ病</b>にかかってたんです｡"
    assert "bold-added-to-surface-form" in bold[0].badges
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)


def test_bold_repair_repeated_word_bolds_first_occurrence_not_guessed_candidate():
    # Q-D3 owner rule: a repeated *same* word no longer blocks bold repair —
    # bold the first safe occurrence in reading order, markup-only, still
    # exactly one bold. General rule, not a per-card patch.
    f = dict(CHILD.fields)
    f["Sentence"] = "診察の先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert bold[0].new_value == "<b>診察</b>の先生は今 診察中ですので"
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)
    assert bold[0].new_value.count("<b>") == 1


def test_bold_repair_trims_punctuation_on_repeated_word():
    # Real case from Issue #2 (note 1793112599834 とんでもない):
    # The subtitle caret '>' was captured inside the bold: <b>とんでもない></b>.
    # The word occurs twice in the sentence, so placing a new bold would be ambiguous,
    # but trimming the outer non-word delimiter preserves the existing occurrence
    # while restoring exact tag boundaries.
    f = dict(CHILD.fields)
    f["Expression"] = "とんでもない"
    f["reading"] = "とんでもない"
    f["cloze-body"] = "とんでもない"
    f["Sentence"] = "<b>とんでもない></b>大物か,とんでもないバカかのどちらかだな."
    c = rec(1_793_112_599_834, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[c.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert bold[0].new_value == "<b>とんでもない</b>>大物か,とんでもないバカかのどちらかだな."
    assert "bold-trimmed-punctuation" in bold[0].badges
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)

    # Second run is an exact no-op (Q-A2)
    f2 = dict(f)
    f2["Sentence"] = bold[0].new_value
    c2 = rec(c.note_id, f2, tags=("yomitan",))
    plan2 = build_plan([c2], CFG, scope_note_ids=[c2.note_id])
    assert not [w for w in plan2.writes if w.op == OP_BOLD_CLOZE_WORD]


def test_bold_repair_trims_escaped_html_entities():
    # Sibling issue case: <b>芸者&gt;</b> with escaped entity delimiter
    f = dict(CHILD.fields)
    f["Expression"] = "芸者"
    f["reading"] = "げいしゃ"
    f["cloze-body"] = "芸者"
    f["Sentence"] = "それは<b>芸者&gt;</b>というものだ。"
    c = rec(2_000_000, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[c.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert bold[0].new_value == "それは<b>芸者</b>&gt;というものだ。"
    assert "bold-trimmed-punctuation" in bold[0].badges
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)


def test_bold_repair_with_br_markup():
    # Regression: "<b" in sentence matches <br> — the build data is full of
    # <br>, which silently disabled every repair. Bold-tag detection must
    # ignore line-break markup.
    f = dict(CHILD.fields)
    f["Sentence"] = "母は うつ病に<br>かかってたんです｡"
    f["Expression"] = "鬱病"
    f["reading"] = "うつびょう"
    f["cloze-body"] = "鬱病"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert bold[0].new_value == "母は <b>うつ病</b>に<br>かかってたんです｡"


def test_bold_repair_skipped_when_expansion_queued():
    # The golden child's Sentence is queued for a checked scene expansion
    # that already carries the retargeted bold: no markup repair, no noise.
    plan = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    assert not [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert not any("no bold in Sentence" in w for w in plan.warnings)


# --- bold from expression (BULK_FIX.md dimension 6, slice shipped part) ------


def test_bold_repair_uses_the_expression_when_the_cloze_body_is_missing():
    # The mined fragment is junk or missing; the Expression itself occurs
    # once in the sentence — bold it (前人未到-shaped card).
    f = dict(CHILD.fields)
    f["Expression"] = "前人未到"
    f["reading"] = "ぜんじんみとう"
    f["furigana"] = ""
    f["cloze-prefix"] = ""
    f["cloze-body"] = ""
    f["cloze-suffix"] = ""
    f["Sentence"] = "ついに 前人未到の世界一周を<br>達成した。"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert "<b>前人未到</b>" in bold[0].new_value
    assert "bold-added-to-expression" in bold[0].badges
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)


def test_bold_repair_refuses_a_clause_like_expression():
    # The invalid card: the Expression field holds a whole clause that also
    # occurs verbatim in the sentence — bolding it would mask the sentence.
    f = dict(CHILD.fields)
    f["Expression"] = "漢字は読めるようになりたいかな"
    f["reading"] = ""
    f["furigana"] = ""
    f["cloze-prefix"] = ""
    f["cloze-body"] = ""
    f["cloze-suffix"] = ""
    f["Sentence"] = "漢字は読めるようになりたいかな<br>漢字読めないの?"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert any("not word-like enough" in w for w in plan.warnings)


def test_bold_repair_accepts_a_long_katakana_word_expression():
    # Long legitimate words (e.g. ベーコンチーズバーガー) are accepted and bolded.
    f = dict(CHILD.fields)
    f["Expression"] = "ベーコンチーズバーガー"
    f["reading"] = ""
    f["furigana"] = ""
    f["cloze-prefix"] = ""
    f["cloze-body"] = ""
    f["cloze-suffix"] = ""
    f["Sentence"] = "ベーコンチーズバーガーをください"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    writes = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(writes) == 1
    assert writes[0].new_value == "<b>ベーコンチーズバーガー</b>をください"


def test_bold_repair_skips_a_listening_tag_card():
    # The template's tag path: listening + usable audio hides the sentence.
    f = dict(CHILD.fields)
    f["Sentence"] = "先生は今 診察中ですので"
    f["Sentence Audio"] = " [sound:scene.webm] "
    c = rec(CHILD.note_id, f, tags=("yomitan", "listening"))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]


def test_bold_repair_skips_the_no_gloss_listening_shape():
    # The template's shape path: no Definition/Extended definition/Frequency
    # and Sentence Audio present -> audio-only front, nothing to bold.
    f = dict(CHILD.fields)
    f["Sentence"] = "先生は今 診察中ですので"
    f["Definition"] = ""
    f["Extended definition"] = ""
    f["Frequency"] = ""
    f["Sentence Audio"] = " [sound:scene.webm] "
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]


def test_bold_repair_skips_the_shell_only_definition_listening_shape():
    # Backlog B11: Yomitan empty shells (<ol></ol>) render nothing in the template,
    # so the card is rendered as audio-only listening.
    f = dict(CHILD.fields)
    f["Sentence"] = "先生は今 診察中ですので"
    f["Definition"] = '<div class="yomitan-glossary"><ol></ol></div>'
    f["Extended definition"] = ""
    f["Frequency"] = ""
    f["Sentence Audio"] = " [sound:scene.webm] "
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]


def test_frequency_without_glosses_is_not_listening():
    # The template deliberately shows the normal sentence for those cards.
    f = dict(CHILD.fields)
    f["Sentence"] = "先生は今 診察中ですので"
    f["Definition"] = ""
    f["Extended definition"] = ""
    f["Sentence Audio"] = " [sound:scene.webm] "
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1


def test_bold_repair_uses_the_reading_when_the_sentence_is_all_kana():
    # The author's 予て card: expression 予て, reading かねて, sentence
    # 私は かねてより… — the kana spelling must be bolded.
    target = rec(
        1,
        {
            "Expression": "予て",
            "reading": "かねて",
            "furigana": "予[かね]て",
            "cloze-body": "",
            "Sentence": "私は かねてより<br>精神疾患と脳との関係について<br>研究してまいりました。",
        },
    )
    plan = build_plan([target], CFG, scope_note_ids=[1])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert "<b>かねて</b>" in bold[0].new_value
    assert "bold-added-to-reading-form" in bold[0].badges
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)


def test_a_short_reading_is_never_bolded():
    # Two-kana readings match too much to bold without guessing.
    target = rec(
        1,
        {
            "Expression": "為る",
            "reading": "する",
            "furigana": "",
            "cloze-body": "",
            "Sentence": "それをするつもりです。",
        },
    )
    plan = build_plan([target], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]


def test_repeated_reading_form_bolds_first_occurrence():
    # Q-D3 owner rule: a repeated *same* reading-form candidate no longer
    # blocks bold repair — bold the first safe occurrence, markup-only.
    target = rec(
        1,
        {
            "Expression": "予て",
            "reading": "かねて",
            "furigana": "",
            "cloze-body": "",
            "Sentence": "かねてから かねてより",
        },
    )
    plan = build_plan([target], CFG, scope_note_ids=[1])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert bold[0].new_value == "<b>かねて</b>から かねてより"
    assert "bold-added-to-reading-form" in bold[0].badges
    assert strip_renderable(bold[0].new_value) == strip_renderable(bold[0].old_value)


def test_two_agreeing_parents_beat_a_divergent_one():
    # The author's 自閉症 ← 自負 case: two parents write byte-identical
    # payloads while a third differs. The agreement is corroborated, so the
    # rows are trusted (they used to ship unchecked and the card stayed
    # unfinished).
    child = scene(10_000_000, "先生は今 診察中ですので", **CHILD_SCENE)
    first = scene(
        10_000_000 + 60_000,
        "先生は今 診察中ですので 次の患者さんが",
        picture='<img src="a.jpeg">',
        audio=" [sound:a.webm] ",
    )
    twin = scene(
        10_000_000 + 61_000,
        "先生は今 診察中ですので 次の患者さんが",
        picture='<img src="a.jpeg">',
        audio=" [sound:a.webm] ",
    )
    other = scene(
        10_000_000 + 120_000,
        "先生は今 診察中ですので お待ちください",
        picture='<img src="b.jpeg">',
        audio=" [sound:b.webm] ",
    )
    plan = build_plan([child, first, twin, other], CFG, scope_note_ids=[child.note_id])
    rows = [w for w in plan.writes if w.note_id == child.note_id]
    assert rows
    assert any(w.default_checked for w in rows), [w.badges for w in rows]
    assert any("2-siblings-agree" in w.badges for w in rows)
    assert any("corroborated-against-divergence" in w.badges for w in rows)
    assert not any("divergent-parents" in w.badges for w in rows)


def test_a_stray_angle_bracket_does_not_block_the_match():
    # Mining leaves <b>芸者&gt;</b>; the parent has 芸者. The matching key
    # ignores angle brackets, so the child still finds its scene (author's
    # 芸者/ハマり/ギャンブル依存症 cards).
    child = rec(
        1,
        {
            "Expression": "芸者",
            "reading": "げいしゃ",
            "furigana": "",
            "Sentence": "夢乃とかいう<b>芸者&gt;</b>じゃないのか?",
            "Sentence Audio": "",
            "Picture": "",
            "Translation": "",
            "Sentence (furigana)": "",
            "Source": "blob:https://asbplayer/xyz",
            "cloze-prefix": "夢乃とかいう",
            "cloze-body": "芸者",
            "cloze-suffix": "じゃないのか?",
        },
    )
    parent = rec(
        2,
        {
            "Expression": "占領",
            "reading": "せんりょう",
            "Sentence": "なぁ 今 お前の心の中占領してんのは誰だ?夢乃とかいう芸者じゃないのか?",
            "Sentence Audio": " [sound:a.webm] ",
            "Picture": '<img src="a.jpg">',
            "Translation": "",
            "Sentence (furigana)": "",
            "Source": "Show.mp4 (1m00s)",
            "cloze-prefix": "",
            "cloze-body": "",
            "cloze-suffix": "",
        },
    )
    plan = build_plan([child, parent], CFG, scope_note_ids=[1])
    rows = [w for w in plan.writes if w.note_id == 1 and w.op == OP_EXPAND_SENTENCE]
    assert rows, plan.reasons.get(1)
    assert "芸者" in rows[0].new_value


def test_a_bold_write_cleans_the_arrow_it_would_have_left():
    # 手を出す-shaped: the card needs a bold term AND carries tail arrows.
    # The bold write owns the field, so it must clean what it writes — the
    # arrow cleaner defers to it.
    target = rec(
        1,
        {
            "Expression": "手を出す",
            "reading": "てをだす",
            "furigana": "",
            "cloze-body": "手を出す",
            "Sentence": "女性に手を出すと➡<br>あっという間に症状は<br>悪化します。",
        },
    )
    plan = build_plan(
        [target],
        {**CFG, "sentence_repair_rules": ["strip-arrows"]},
        scope_note_ids=[1],
    )
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert "➡" not in bold[0].new_value
    assert "<b>手を出す</b>" in bold[0].new_value
    assert "strip-arrows" in bold[0].badges

    applied = dict(target.fields)
    applied["Sentence"] = bold[0].new_value
    again = build_plan([rec(1, applied)], CFG, scope_note_ids=[1])
    assert not [w for w in again.writes if w.note_id == 1 and w.field == "Sentence"]


def test_nested_scene_clips_are_trusted():
    # The author's 自閉症 case: two parents hold the same subtitle block, one
    # clipped shorter. That is a clip difference, not a different source, so
    # the tighter pick is trusted.
    child = scene(10_000_000, "先生は今 診察中ですので", **CHILD_SCENE)
    tight = scene(10_000_000 + 60_000, "先生は今 診察中ですので")
    wide = scene(
        10_000_000 + 61_000,
        "それでは 先生は今 診察中ですので お待ちください",
        picture='<img src="b.jpeg">',
        audio=" [sound:b.webm] ",
    )
    plan = build_plan([child, tight, wide], CFG, scope_note_ids=[child.note_id])
    rows = [w for w in plan.writes if w.note_id == child.note_id]
    assert rows
    assert any(w.default_checked for w in rows), [w.badges for w in rows]
    badges = {badge for w in rows for badge in w.badges}
    assert badges & {"same-scene-tighter-clip", "corroborated-against-divergence"}
    assert "divergent-parents" not in badges


def test_bold_repair_uses_the_furigana_spellings_of_the_word():
    # 類い希's sentence spells it 類いまれ (kanji kept, rest in kana): the
    # note's own furigana gives that spelling. Since T60 the symmetric
    # mixed-form split (類い + まれ) generates it in Tier 3 before the
    # furigana tier runs, so the badge is the surface-form one; the bold
    # placement is unchanged.
    target = rec(
        1,
        {
            "Expression": "類い希",
            "reading": "たぐいまれ",
            "furigana": "類[たぐ]い 希[まれ]",
            "cloze-body": "類い希",
            "Sentence": "その立体造形に<br>類いまれなる才能を持ち<br>グランプリを受賞されました。",
        },
    )
    plan = build_plan([target], CFG, scope_note_ids=[1])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert len(bold) == 1
    assert "<b>類いまれ</b>" in bold[0].new_value
    assert "bold-added-to-surface-form" in bold[0].badges


def test_a_full_kana_sentence_keeps_the_reading_badge():
    # 予て -> かねて is the reading tier's case (no kanji in the matched span).
    target = rec(
        1,
        {
            "Expression": "予て",
            "reading": "かねて",
            "furigana": "予[かね]て",
            "cloze-body": "",
            "Sentence": "私は かねてより<br>研究してまいりました。",
        },
    )
    plan = build_plan([target], CFG, scope_note_ids=[1])
    bold = [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]
    assert bold and "bold-added-to-reading-form" in bold[0].badges


def test_a_stale_fragment_ruby_is_regenerated_when_the_engine_is_available():
    # The scene parent carries no ruby, so completing the card would leave its
    # fragment ruby under the full scene text. When the furigana tier runs
    # with a working engine, it rebuilds the ruby from the completed sentence
    # in the same plan, so the completion ships *checked*
    # (`ruby-will-be-regenerated`) instead of being demoted.
    child = rec(
        1,
        {
            **_ZHENGDAO_CHILD,
            "Sentence (furigana)": "兄[あに](オレ)が 正道[せいどう]を 歩[あゆ]んだのなら",
        },
    )
    parent = rec(
        2,
        {
            "Expression": "出来",
            "reading": "でき",
            "Sentence": "兄(オレ)が正道を歩んだのなら 弟は 後をついてくればいい",
            "Sentence Audio": " [sound:asbp_x.webm] ",
            "Picture": '<img src="asbp_x.jpeg">',
            "Source": "[Judas] JUJUTSU KAISEN - S03E02",
            "Sentence (furigana)": "",
            "cloze-prefix": "",
            "cloze-body": "出来",
            "cloze-suffix": "",
        },
        tags=("asbplayer",),
    )

    def gen(sentence: str) -> str:
        return sentence  # base text == sentence, so the Q-D11 guard passes

    regen_cfg = {**CFG, "batch_regenerate_furigana": True}
    plan = build_plan([child, parent], regen_cfg, scope_note_ids=[1], furigana_generator=gen)
    expansion = next(w for w in plan.writes if w.note_id == 1 and w.op == OP_EXPAND_SENTENCE)
    assert expansion.default_checked
    assert "ruby-will-be-regenerated" in expansion.badges
    assert any(w.note_id == 1 and w.op == OP_REGENERATE_FURIGANA for w in plan.writes)


def test_a_completion_is_demoted_when_the_ruby_engine_returns_nothing():
    # The engine is present (so the completion ships expecting a rebuilt
    # ruby) but produces nothing: the card would keep its fragment ruby under
    # the full scene text. The post-check demotes the completion instead of
    # writing a broken pair.
    child = rec(
        1,
        {
            **_ZHENGDAO_CHILD,
            "Sentence (furigana)": "兄[あに](オレ)が 正道[せいどう]を 歩[あゆ]んだのなら",
        },
    )
    parent = rec(
        2,
        {
            "Expression": "出来",
            "reading": "でき",
            "Sentence": "兄(オレ)が正道を歩んだのなら 弟は 後をついてくればいい",
            "Sentence Audio": " [sound:asbp_x.webm] ",
            "Picture": '<img src="asbp_x.jpeg">',
            "Source": "[Judas] JUJUTSU KAISEN - S03E02",
            "Sentence (furigana)": "",
            "cloze-prefix": "",
            "cloze-body": "出来",
            "cloze-suffix": "",
        },
        tags=("asbplayer",),
    )
    regen_cfg = {**CFG, "batch_regenerate_furigana": True}
    plan = build_plan(
        [child, parent], regen_cfg, scope_note_ids=[1], furigana_generator=lambda _s: ""
    )
    expansion = next(w for w in plan.writes if w.note_id == 1 and w.op == OP_EXPAND_SENTENCE)
    assert not expansion.default_checked
    assert "stale-fragment-furigana-risk" in expansion.badges


def test_a_completed_sentence_is_never_expanded_again():
    # Convergence: a card that already carries its own Sentence Audio is a
    # scene unit in its own right — its audio matches its own sentence — so no
    # longer neighbouring block is forced onto it (and run two stays a no-op).
    child = rec(
        1,
        {
            "Expression": "校",
            "reading": "こう",
            "furigana": "校[こう]",
            "Sentence": "それでは わが<b>校</b>での研究に興味があれば",
            "Sentence Audio": " [sound:x.webm] ",
            "Picture": '<img src="x.jpg">',
            "Source": "Show.mp4 (10m00s)",
            "cloze-prefix": "わが",
            "cloze-body": "校",
            "cloze-suffix": "での研究に興味があれば",
        },
    )
    parent = scene(10_000_000 + 60_000, "それでは わが校での研究に興味があれば ぜひ ご紹介ください")
    plan = build_plan([child, parent], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.op == OP_EXPAND_SENTENCE]


def test_a_mismined_sentence_is_recovered_from_the_word_in_the_same_episode():
    # The author's 類い希 card: its Sentence is the wrong subtitle block, so it
    # matches no parent, yet the word (written 類いまれ) is in the scene the
    # same episode mined elsewhere. Recovery anchors on the word, uses the
    # tighter clip of two nested blocks, and bolds the word it found.
    target = rec(
        1,
        {
            "Expression": "類い希",
            "reading": "たぐいまれ",
            "furigana": "類[たぐ]い 希[まれ]",
            "Sentence": "関係のない文です。",
            "Sentence Audio": "",
            "Picture": "",
            "Sentence (furigana)": "",
            "Source": "Show.mp4 (15m01s)",
            "cloze-prefix": "たぐいまれ【類いまれ】[",
            "cloze-body": "類い希",
            "cloze-suffix": "] 形動だな",
        },
    )
    wide = rec(
        2,
        {
            "Expression": "診断",
            "reading": "しんだん",
            "Sentence": "今回 対象としたい患者は この方。<br>深也くんは自閉症でありながら"
            "<br>その立体造形に<br>類いまれなる才能を持ち<br><b>診断</b>されます。",
            "Sentence Audio": " [sound:a.webm] ",
            "Picture": '<img src="a.jpg">',
            "Sentence (furigana)": "",
            "Source": "Show.mp4 (15m20s)",
            "cloze-prefix": "",
            "cloze-body": "診断",
            "cloze-suffix": "",
        },
    )
    tight = rec(
        3,
        {
            "Expression": "造形",
            "reading": "ぞうけい",
            "Sentence": "その立体造形に<br>類いまれなる才能を持ち",
            "Sentence Audio": " [sound:b.webm] ",
            "Picture": '<img src="b.jpg">',
            "Sentence (furigana)": "",
            "Source": "Show.mp4 (15m10s)",
            "cloze-prefix": "",
            "cloze-body": "造形",
            "cloze-suffix": "",
        },
    )
    plan = build_plan([target, wide, tight], CFG, scope_note_ids=[1])
    rows = [w for w in plan.writes if w.note_id == 1]
    recovered = [w for w in rows if w.op == OP_EXPAND_SENTENCE and "recovered-sentence" in w.badges]
    assert recovered, plan.reasons.get(1)
    assert "<b>類いまれ</b>" in recovered[0].new_value
    assert recovered[0].default_checked is True
    assert "word-in-sentence" in recovered[0].badges


def test_word_recovery_accepts_a_blob_source_when_the_candidates_agree_on_one_episode():
    # The author's 此の度: no episode in its own Source, but every card that
    # contains このたび is from the same episode — so the scene is adopted.
    target = rec(
        1,
        {
            "Expression": "此の度",
            "reading": "このたび",
            "furigana": "此[こ]の 度[たび]",
            "Sentence": "この‐たび【×此の度】",
            "Sentence Audio": "",
            "Picture": "",
            "Source": "asbplayer blob:https://x",
            "cloze-prefix": "この‐たび【×",
            "cloze-body": "此の度",
            "cloze-suffix": "】",
        },
    )
    other = rec(
        2,
        {
            "Expression": "美術",
            "reading": "びじゅつ",
            "Sentence": "このたび こども美術展において",
            "Sentence Audio": " [sound:a.webm] ",
            "Picture": '<img src="a.jpg">',
            "Source": "Show.mp4 (10m00s)",
            "cloze-prefix": "",
            "cloze-body": "美術",
            "cloze-suffix": "",
        },
    )
    third = rec(
        3,
        {
            "Expression": "受賞",
            "reading": "じゅしょう",
            "Sentence": "このたび こども美術展において グランプリを受賞",
            "Sentence Audio": " [sound:b.webm] ",
            "Picture": '<img src="b.jpg">',
            "Source": "Show.mp4 (10m05s)",
            "cloze-prefix": "",
            "cloze-body": "受賞",
            "cloze-suffix": "",
        },
    )
    plan = build_plan([target, other, third], CFG, scope_note_ids=[1])
    recovered = [w for w in plan.writes if "recovered-sentence" in w.badges]
    assert recovered, plan.reasons.get(1)
    sentence = next(w for w in recovered if w.field == "Sentence")
    assert "<b>このたび</b>" in sentence.new_value
    assert any(w.field == "Picture" for w in recovered)


def test_word_recovery_refuses_candidates_from_different_episodes():
    # The same word in two different shows must not pick a scene: the
    # candidates disagree on the episode, so nothing is recovered.
    target = rec(
        1,
        {
            "Expression": "此の度",
            "reading": "このたび",
            "furigana": "此[こ]の 度[たび]",
            "Sentence": "この‐たび【×此の度】",
            "Sentence Audio": "",
            "Picture": "",
            "Source": "asbplayer blob:https://x",
            "cloze-prefix": "この‐たび【×",
            "cloze-body": "此の度",
            "cloze-suffix": "】",
        },
    )
    first = rec(
        2,
        {
            "Expression": "甲",
            "reading": "こう",
            "Sentence": "このたび こども美術展において",
            "Sentence Audio": " [sound:a.webm] ",
            "Picture": '<img src="a.jpg">',
            "Source": "Show A.mp4 (10m00s)",
            "cloze-prefix": "",
            "cloze-body": "甲",
            "cloze-suffix": "",
        },
    )
    second = rec(
        3,
        {
            "Expression": "乙",
            "reading": "おつ",
            "Sentence": "このたび お招きいただきまして",
            "Sentence Audio": " [sound:b.webm] ",
            "Picture": '<img src="b.jpg">',
            "Source": "Show B.mp4 (10m00s)",
            "cloze-prefix": "",
            "cloze-body": "乙",
            "cloze-suffix": "",
        },
    )
    plan = build_plan([target, first, second], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if "recovered-sentence" in w.badges]


def test_word_recovery_refuses_two_different_scenes():
    # Same episode, same word, genuinely different sentences: no recovery.
    target = rec(
        1,
        {
            "Expression": "類い希",
            "reading": "たぐいまれ",
            "furigana": "類[たぐ]い 希[まれ]",
            "Sentence": "関係のない文です。",
            "Sentence Audio": "",
            "Picture": "",
            "Source": "Show.mp4 (15m01s)",
            "cloze-prefix": "",
            "cloze-body": "類い希",
            "cloze-suffix": "",
        },
    )
    first = rec(
        2,
        {
            "Expression": "甲",
            "reading": "こう",
            "Sentence": "類いまれなる 才能があります。",
            "Sentence Audio": " [sound:a.webm] ",
            "Picture": '<img src="a.jpg">',
            "Source": "Show.mp4 (15m20s)",
            "cloze-prefix": "",
            "cloze-body": "甲",
            "cloze-suffix": "",
        },
    )
    second = rec(
        3,
        {
            "Expression": "乙",
            "reading": "おつ",
            "Sentence": "まったく別の話題で 類いまれな 話をした。",
            "Sentence Audio": " [sound:b.webm] ",
            "Picture": '<img src="b.jpg">',
            "Source": "Show.mp4 (15m30s)",
            "cloze-prefix": "",
            "cloze-body": "乙",
            "cloze-suffix": "",
        },
    )
    plan = build_plan([target, first, second], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if "recovered-sentence" in w.badges], (
        "different scenes must never be adopted"
    )


def test_word_recovery_skips_empty_sentence_kanji_cards():
    target = rec(
        1,
        {
            "Expression": "東京",
            "reading": "とうきょう",
            "furigana": "東京[とうきょう]",
            "Sentence": "",
            "Sentence Audio": "",
            "Picture": "",
            "Source": "",
        },
    )
    a = rec(
        2,
        {
            "Expression": "合格",
            "Sentence": "来年東京で会いたい",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="a.jpg">',
            "Source": "Show.mp4 (1m00s)",
        },
    )
    b = rec(
        3,
        {
            "Expression": "来年",
            "Sentence": "来年東京で会いたい",
            "Sentence Audio": "[sound:b.mp3]",
            "Picture": '<img src="b.jpg">',
            "Source": "Show.mp4 (1m05s)",
        },
    )
    plan = build_plan([target, a, b], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if "recovered-sentence" in w.badges]


def test_word_recovery_never_crosses_non_blob_url_or_window():
    # Book card (reader.ttsu.app) with inflected word 着なさい (furigana 着[き]る)
    # must never recover an unrelated anime scene across time.
    target = rec(
        1_000_000_000,
        {
            "Expression": "着なさい",
            "reading": "きる",
            "furigana": "着[き]る",
            "Sentence": "早く、そのマントを<b>着なさい</b>。",
            "Sentence Audio": "",
            "Picture": "",
            "Source": '走れメロス | ッツ Ebook Reader<a href="https://reader.ttsu.app/b?id=2">link</a>',
        },
    )
    a = rec(
        1_000_000_000 + 5 * 86_400_000,
        {
            "Expression": "勝負",
            "Sentence": "ここで着る服を決めて勝負する",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="a.jpg">',
            "Source": "Hunter.mkv (10m00s)",
        },
    )
    b = rec(
        1_000_000_000 + 5 * 86_400_000 + 1000,
        {
            "Expression": "決める",
            "Sentence": "ここで着る服を決めて勝負する",
            "Sentence Audio": "[sound:b.mp3]",
            "Picture": '<img src="b.jpg">',
            "Source": "Hunter.mkv (10m05s)",
        },
    )
    plan = build_plan([target, a, b], CFG, scope_note_ids=[target.note_id])
    assert not [w for w in plan.writes if "recovered-sentence" in w.badges]


def test_word_recovery_refuses_short_kana_substring_inside_other_word():
    # 刀 (かたな) must not match inside しかたない (仕方ない).
    target = rec(
        1,
        {
            "Expression": "刀",
            "reading": "かたな",
            "furigana": "刀[かたな]",
            "Sentence": "この‐かたな【×刀】",
            "Sentence Audio": "",
            "Picture": "",
            "Source": "Show.mp4 (1m00s)",
        },
    )
    a = rec(
        2,
        {
            "Expression": "プラン",
            "Sentence": "しかたない プランBだ",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="a.jpg">',
            "Source": "Show.mp4 (2m00s)",
        },
    )
    b = rec(
        3,
        {
            "Expression": "次",
            "Sentence": "しかたない プランBだ",
            "Sentence Audio": "[sound:b.mp3]",
            "Picture": '<img src="b.jpg">',
            "Source": "Show.mp4 (2m05s)",
        },
    )
    plan = build_plan([target, a, b], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if "recovered-sentence" in w.badges]


def _same_word_recovery_records(
    target_sentence: str,
    sibling_sentence: str,
    *,
    target_source: str = "異界と日本人",
    sibling_source: str = "異界と日本人",
    sibling_expression: str = "いとも",
) -> tuple[NoteRecord, NoteRecord]:
    target = rec(
        1,
        {
            "Expression": "いとも",
            "furigana": "いとも",
            "Sentence": target_sentence,
            "Sentence Audio": "",
            "Picture": "",
            "Sentence (furigana)": "",
            "Source": target_source,
            "cloze-prefix": "",
            "cloze-body": "",
            "cloze-suffix": "",
        },
    )
    sibling = rec(
        2,
        {
            "Expression": sibling_expression,
            "furigana": sibling_expression,
            "Sentence": sibling_sentence,
            "Sentence Audio": "",
            "Picture": "",
            "Sentence (furigana)": "",
            "Source": sibling_source,
            "cloze-prefix": "",
            "cloze-body": "",
            "cloze-suffix": "",
        },
    )
    return target, sibling


def test_mis_mined_sentence_recovers_from_same_word_sibling_without_audio():
    # Owner report 2026-12-30 (card 1773854432334 / note 1773854432330,
    # いとも): the mined Sentence is an earlier fragment of the scene and
    # contains none of the word, so no bold row was planned and the Reviewer
    # showed no front button although the front had no bold. A same-word
    # sibling with the fuller sentence and the same Source recovers it.
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    sibling_sentence = (
        target_sentence + "長谷雄が上れないでいると、また下りてきて長谷雄を担ぎ、"
        "いとも簡単に門の楼上に上る。"
    )
    target, sibling = _same_word_recovery_records(target_sentence, sibling_sentence)
    plan = build_plan([target, sibling], CFG, scope_note_ids=[1])
    rows = [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert len(rows) == 1
    assert rows[0].op == OP_EXPAND_SENTENCE
    assert rows[0].default_checked is True
    assert "<b>いとも</b>" in rows[0].new_value
    assert "source-note:2" in rows[0].badges
    from mining_fixer import reviewer_status
    from mining_fixer.batch import default_ops, select

    selection = select(plan, default_ops(CFG))
    status = reviewer_status.status_from_plan(plan, selection, 1, target=target)
    assert status.front is True


def test_same_word_recovery_refuses_a_different_source():
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    sibling_sentence = target_sentence + "いとも簡単に門の楼上に上る。"
    target, sibling = _same_word_recovery_records(
        target_sentence, sibling_sentence, sibling_source="別の本"
    )
    plan = build_plan([target, sibling], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.source_note_id == 2]


def test_same_word_recovery_refuses_an_empty_source():
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    sibling_sentence = target_sentence + "いとも簡単に門の楼上に上る。"
    target, sibling = _same_word_recovery_records(
        target_sentence, sibling_sentence, target_source="", sibling_source=""
    )
    plan = build_plan([target, sibling], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.source_note_id == 2]


def test_same_word_recovery_skips_a_sentence_that_already_has_the_word():
    target_sentence = "いとも簡単に門の楼上に上る。"
    sibling_sentence = target_sentence + "この男は朱雀門の鬼だったのである。"
    target, sibling = _same_word_recovery_records(target_sentence, sibling_sentence)
    plan = build_plan([target, sibling], CFG, scope_note_ids=[1])
    assert not [
        w for w in plan.writes if w.note_id == 1 and w.field == "Sentence" and w.source_note_id == 2
    ]


def test_same_word_recovery_refuses_an_unrelated_sibling_sentence():
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    sibling_sentence = "まったく別の場面で、いとも簡単に門の楼上に上る。"
    target, sibling = _same_word_recovery_records(target_sentence, sibling_sentence)
    plan = build_plan([target, sibling], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.source_note_id == 2]


def test_same_word_recovery_requires_the_word_in_the_sibling():
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    sibling_sentence = target_sentence + "この男は朱雀門の鬼だったのである。"
    target, sibling = _same_word_recovery_records(target_sentence, sibling_sentence)
    plan = build_plan([target, sibling], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.source_note_id == 2]


def test_same_word_recovery_refuses_an_empty_target_sentence():
    target_sentence = ""
    sibling_sentence = "いとも簡単に門の楼上に上る。"
    target, sibling = _same_word_recovery_records(target_sentence, sibling_sentence)
    plan = build_plan([target, sibling], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.source_note_id == 2]


def test_word_present_in_sentence_uses_spellings_and_morph_lemmas():
    target = rec(
        1,
        {
            "Expression": "読む",
            "reading": "よむ",
            "furigana": "読[よ]む",
            "Sentence": "",
        },
    )
    assert _word_present_in_sentence(target, "読んだ") is False

    def tokenizer(_text):
        return [MorphToken("読ん", "動詞", "読む", "ヨン")]

    assert _word_present_in_sentence(target, "読んだ", tokenizer) is True
    assert _word_present_in_sentence(target, "読んだ", lambda text: []) is False
    assert (
        _word_present_in_sentence(
            target, "読んだ", lambda text: [MorphToken("読ん", "動詞", "", "ヨン")]
        )
        is False
    )

    def raises(_text):
        raise RuntimeError("no engine")

    assert _word_present_in_sentence(target, "読んだ", raises) is False
    assert _word_present_in_sentence(target, "読む") is True
    clause = rec(
        2,
        {
            "Expression": "漢字は読めるようになりたいかな",
            "reading": "",
            "furigana": "",
            "Sentence": "",
        },
    )
    assert _word_present_in_sentence(clause, "漢字は読めるようになりたいかな") is False


def test_same_word_scene_sources_uses_repaired_word_identity_by_default():
    target = rec(
        1,
        {
            "Expression": "ひと握り",
            "reading": "ひとにぎり",
            "furigana": "一握[ひとにぎ]り",
            "Sentence": "常識を超えた怪物たち",
            "Source": "異界と日本人",
        },
    )
    sibling = rec(
        2,
        {
            "Expression": "一握り",
            "reading": "ひとにぎり",
            "furigana": "一握[ひとにぎ]り",
            "Sentence": "ほんの一握りの常識を超えた怪物たち",
            "Source": "異界と日本人",
        },
    )
    assert same_word_scene_sources(target, [target, sibling], CFG) == [sibling]
    swapped_target = rec(
        3,
        {
            **target.fields,
            "Expression": "一握り",
            "Sentence": "常識を超えた怪物たち",
        },
    )
    swapped_sibling = rec(
        4,
        {
            **sibling.fields,
            "Expression": "ひと握り",
            "Sentence": "ほんの一握りの常識を超えた怪物たち",
        },
    )
    assert same_word_scene_sources(swapped_target, [swapped_target, swapped_sibling], CFG) == [
        swapped_sibling
    ]


def test_same_word_recovery_demotes_checked_row_with_stale_fragment_ruby():
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    sibling_sentence = target_sentence + "いとも簡単に門の楼上に上る。"
    target, sibling = _same_word_recovery_records(target_sentence, sibling_sentence)
    target = rec(1, {**target.fields, "Sentence (furigana)": "古い[ふる]い"})
    plan = build_plan(
        [target, sibling],
        {**CFG, "batch_regenerate_furigana": False},
        scope_note_ids=[1],
        furigana_generator=lambda _sentence: None,
    )
    rows = [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert len(rows) == 1
    assert rows[0].default_checked is False
    assert "stale-fragment-furigana-risk" in rows[0].badges
    assert "ruby-will-be-regenerated" not in rows[0].badges


def test_same_word_scene_sources_selects_only_same_word_same_source_extensions():
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    sibling_sentence = target_sentence + "いとも簡単に門の楼上に上る。"
    target, sibling = _same_word_recovery_records(target_sentence, sibling_sentence)
    other_word = rec(
        3,
        {
            **sibling.fields,
            "Expression": "別の語",
            "furigana": "別の語",
        },
    )
    other_source = rec(
        4,
        {
            **sibling.fields,
            "Source": "別の本",
        },
    )
    sources = same_word_scene_sources(target, [target, sibling, other_word, other_source], CFG)
    assert [record.note_id for record in sources] == [2]


def test_word_recovery_keeps_media_unchecked_when_sentence_demoted():
    # When Sentence recovery is demoted (stale-fragment-furigana-risk),
    # Picture / Sentence Audio / Source must not ship checked alone.
    target = rec(
        1,
        {
            "Expression": "類い希",
            "reading": "たぐいまれ",
            "furigana": "類[たぐ]い 希[まれ]",
            "Sentence": "関係のない文です。",
            "Sentence (furigana)": "関係[かんけい]のない 文[ぶん]です。",
            "Sentence Audio": "",
            "Picture": "",
            "Source": "asbplayer blob:https://x",
            "cloze-body": "類い希",
        },
    )
    a = rec(
        2,
        {
            "Expression": "造形",
            "Sentence": "その立体造形に類いまれなる才能を持ち",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="a.jpg">',
            "Source": "Show.mp4 (15m10s)",
        },
    )
    b = rec(
        3,
        {
            "Expression": "才能",
            "Sentence": "その立体造形に類いまれなる才能を持ち",
            "Sentence Audio": "[sound:b.mp3]",
            "Picture": '<img src="b.jpg">',
            "Source": "Show.mp4 (15m15s)",
        },
    )
    # Run without furigana_generator so Sentence recovery hits stale-fragment-furigana-risk
    plan = build_plan([target, a, b], CFG, scope_note_ids=[1], furigana_generator=None)
    recovered = [w for w in plan.writes if w.note_id == 1 and "recovered-sentence" in w.badges]
    assert recovered
    assert not any(w.default_checked for w in recovered)


def test_a_short_fragment_still_finds_its_parent():
    # 親御-shaped: a five-character fragment. The length floor belongs to the
    # parent's scene sentence, not to the fragment.
    child = scene(
        10_000_000,
        "親御さんは",
        expr="親御",
        reading="おやご",
        body="親御",
        audio="",
        picture="",
        source="blob:https://asbplayer/xyz",
    )
    parent = scene(
        10_000_000 + 60_000,
        "とにかく 親御さんは<br>心配でたまらないようです。<br>もっと信じてあげてください。",
    )
    plan = build_plan([child, parent], CFG, scope_note_ids=[child.note_id])
    rows = [w for w in plan.writes if w.note_id == child.note_id]
    assert rows, plan.reasons.get(child.note_id)


def test_scope_from_selection_preserves_order_and_dedupes():
    # The Browser selection is a list of note ids; its order is the user's.
    scope, unknown = scope_from_selection([3, 1, 3, 9], {1, 2, 3})
    assert scope == [3, 1]
    assert unknown == [9]


def test_scope_from_selection_reports_every_unknown_id():
    scope, unknown = scope_from_selection([9, 8], set())
    assert scope == []
    assert unknown == [9, 8]


def test_explicit_scope_limits_targets_but_not_sources():
    # What the Browser selection relies on: only the selected notes are
    # targets, while every record stays eligible as a parent/word source.
    plan = build_plan([PARENT, CHILD], CFG, scope_note_ids=[CHILD_ID])
    assert {w.note_id for w in plan.writes} == {CHILD_ID}
    assert PARENT_ID not in plan.reasons


# --- source confidence (wrong-source protection) ---------------------


def scene(
    nid,
    sentence,
    *,
    expr="至急",
    reading="しきゅう",
    body="至急",
    audio=" [sound:asbp.webm] ",
    picture='<img src="asbp.jpeg">',
    translation="",
    source="Show Episode 1.mp4 (1m00s)",
    furigana="",
):
    return rec(
        nid,
        {
            "Expression": expr,
            "reading": reading,
            "Sentence": sentence,
            "Sentence Audio": audio,
            "Picture": picture,
            "Translation": translation,
            "Source": source,
            "Sentence (furigana)": furigana,
            "cloze-prefix": "先生は今 ",
            "cloze-body": body,
            "cloze-suffix": "中ですので",
        },
        tags=("asbplayer",),
    )


CHILD_SCENE = dict(
    expr="診察",
    reading="しんさつ",
    body="診察",
    audio="",
    picture="",
    source="blob:https://asbplayer/xyz",
)


def test_divergent_scene_sources_are_never_auto_checked():
    # Two unrelated parents both contain the fragment but would write
    # different payloads: picking either silently risks an unrelated card.
    child = scene(10_000_000, "先生は今 診察中ですので", **CHILD_SCENE)
    first = scene(
        10_000_000 + 60_000,
        "先生は今 診察中ですので 次の患者さんが",
        picture='<img src="a.jpeg">',
        audio=" [sound:a.webm] ",
    )
    second = scene(
        10_000_000 + 120_000,
        "先生は今 診察中ですので お待ちください",
        picture='<img src="b.jpeg">',
        audio=" [sound:b.webm] ",
    )
    plan = build_plan([child, first, second], CFG, scope_note_ids=[child.note_id])
    rows = [w for w in plan.writes if w.note_id == child.note_id]
    assert rows
    scene_rows = [w for w in rows if w.field != "Sentence"]
    assert not any(w.default_checked for w in scene_rows), [w.badges for w in scene_rows]
    assert any("divergent-parents" in w.badges for w in rows)
    assert any("scene sources disagree" in warning for warning in plan.warnings)


def test_a_far_scene_source_is_left_unchecked():
    # Within the ±3-day search window, but far outside a mining session: the
    # match is suggested, never trusted automatically.
    child = scene(0, "先生は今 診察中ですので", **CHILD_SCENE)
    far = scene(30 * 3_600_000, "先生は今 診察中ですので 次の患者さん")
    plan = build_plan([child, far], CFG, scope_note_ids=[child.note_id])
    rows = [w for w in plan.writes if w.note_id == child.note_id]
    assert rows
    scene_rows = [w for w in rows if w.field != "Sentence"]
    assert not any(w.default_checked for w in scene_rows)
    assert any("far-from-source" in w.badges for w in rows)


def test_an_identical_sentence_is_trusted_even_when_far():
    # A byte-identical sentence verifies the source by itself.
    sentence = "先生は今 診察中ですので"
    child = scene(0, sentence, **CHILD_SCENE)
    twin = scene(30 * 3_600_000, sentence)
    plan = build_plan([child, twin], CFG, scope_note_ids=[child.note_id])
    rows = [w for w in plan.writes if w.note_id == child.note_id]
    assert rows
    assert all(w.default_checked for w in rows), [(w.field, w.badges) for w in rows]


# --- subtitle-noise repair (bulk-fix dimension 2, QUALITY Q-D10) ------------

REPAIR_CFG = {**CFG, "sentence_repair_rules": ["strip-arrows"]}
STRIP_DASH_CFG = {**CFG, "sentence_repair_rules": ["strip-dash"]}


def test_a_configured_repair_emits_a_checked_write_with_rule_badges():
    target = rec(
        1,
        {
            "Expression": "見出し",
            "reading": "みだし",
            "furigana": "",
            "cloze-body": "",
            "Sentence": "あしたの朝刊の<b>見出し</b>は<br>こうニャ！➡",
        },
    )
    plan = build_plan([target], REPAIR_CFG, scope_note_ids=[1])
    repair_writes = [w for w in plan.writes if w.op == OP_REPAIR_SENTENCE]
    assert len(repair_writes) == 1
    write = repair_writes[0]
    assert write.op == OP_REPAIR_SENTENCE
    assert write.field == "Sentence"
    assert write.new_value == "あしたの朝刊の<b>見出し</b>は<br>こうニャ！"
    assert write.old_value == "あしたの朝刊の<b>見出し</b>は<br>こうニャ！➡"
    assert write.default_checked is True
    assert write.badges == ("strip-arrows",)


def test_repair_is_off_without_rules():
    target = rec(
        1,
        {"Expression": "", "reading": "", "furigana": "", "cloze-body": "", "Sentence": "前<br>後"},
    )
    plan = build_plan([target], CFG, scope_note_ids=[1])
    assert not any(w.op == OP_REPAIR_SENTENCE for w in plan.writes)


def test_repair_skips_a_note_whose_expansion_is_queued():
    # The fragment "見<br>出しはこうニャ！➡" would be repaired — but the scene
    # expansion already owns the field, so the noise repair stays out.
    parent = scene(9, "あしたの朝刊の見出しはこうニャ！")
    child = rec(
        1,
        {
            **scene(
                1,
                "見<br>出しはこうニャ！➡",
                expr="見出し",
                reading="みだし",
                body="見出し",
                audio="",
                picture="",
                source="asbplayer://blob",
            ).fields,
            "cloze-prefix": "",
            "cloze-body": "見出し",
            "cloze-suffix": "はこうニャ！",
        },
    )
    plan = build_plan([parent, child], REPAIR_CFG, scope_note_ids=[child.note_id])
    assert any(w.op == OP_EXPAND_SENTENCE and w.field == "Sentence" for w in plan.writes), [
        (w.op, w.field) for w in plan.writes
    ]
    assert not any(w.op == OP_REPAIR_SENTENCE for w in plan.writes)


def test_repair_skips_a_note_whose_bold_repair_is_queued():
    # Bold repair owns the field first; the noise repair must not fight it.
    # (The tail arrow would be repairable — that is the point of the test.)
    target = scene(
        1,
        "今のままじゃ<br>あいつらに顔向けできねえよ➡",
        expr="顔向け",
        reading="かおむけ",
        body="顔向け",
        audio="",
        picture="",
    )
    plan = build_plan([target], REPAIR_CFG, scope_note_ids=[target.note_id])
    sentence_writes = [w for w in plan.writes if w.field == "Sentence"]
    assert [w.op for w in sentence_writes] == [OP_BOLD_CLOZE_WORD]


def test_repair_is_dropped_when_the_tested_word_occurrence_would_change():
    # Under arrows-only rules the repair can change the tested word's
    # occurrence count only when that word is itself an arrow glyph
    # (synthetic by necessity — real arrows are never the mined word). The
    # guard stays as defense-in-depth for future rules (Q-D10).
    target = rec(
        1,
        {
            "Expression": "",
            "reading": "",
            "furigana": "",
            "Sentence": "見出し<b>➡</b>➡",
            "cloze-body": "➡",
        },
    )
    plan = build_plan([target], REPAIR_CFG, scope_note_ids=[1])
    assert not any(w.op == OP_REPAIR_SENTENCE for w in plan.writes)
    assert any("sentence repair skipped" in warning for warning in plan.warnings)


def test_unknown_repair_rules_warn_and_the_rest_still_runs():
    target = rec(
        1,
        {
            "Expression": "",
            "reading": "",
            "furigana": "",
            "cloze-body": "",
            "Sentence": "前➡<br>後",
        },
    )
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows", "nonsense"]}
    plan = build_plan([target], cfg, scope_note_ids=[1])
    assert any("unknown sentence_repair_rules ignored: nonsense" in w for w in plan.warnings)
    assert [w.op for w in plan.writes if w.op == OP_REPAIR_SENTENCE] == [OP_REPAIR_SENTENCE]
    write = next(w for w in plan.writes if w.op == OP_REPAIR_SENTENCE)
    assert write.new_value == "前<br>後"


def test_a_stray_dash_is_stripped_from_the_sentence_field_only():
    # Owner report 2026-11-20: the Mining cards' Sentences carried the stray
    # horizontal bar (U+2015) — the extension strips it in the Sentence field
    # only: the ruby ("Sentence (furigana)") and the Definition are untouched
    # ("only inside the sentence field, not everywhere").
    sentence = "をつくった\u2015<br>チームを組んだ"
    target = rec(
        1,
        {
            "Expression": "",
            "reading": "",
            "furigana": "",
            "cloze-body": "",
            "Sentence": sentence,
            "Sentence (furigana)": "その 組み従った\u2015はち",
            "Definition": "組んだ\u2015 — the Definition keeps its bar",
        },
    )
    plan = build_plan([target], STRIP_DASH_CFG, scope_note_ids=[1])
    writes = [w for w in plan.writes if w.op == OP_REPAIR_SENTENCE]
    assert len(writes) == 1
    write = writes[0]
    assert write.field == "Sentence"
    assert write.default_checked is True
    assert write.badges == ("strip-dash",)
    assert write.old_value == sentence
    assert write.new_value == "をつくった<br>チームを組んだ"
    assert not any(w.field == FURIGANA_FIELD for w in plan.writes)
    assert not any(w.field == "Definition" for w in plan.writes)
    assert not any(w.op == OP_BOLD_CLOZE_WORD for w in plan.writes)


def test_strip_dash_is_on_by_default_in_the_shipped_config():
    # The extension handles the owner's report on its own: the shipped
    # config.json ships the rule (automatic mode — every dimension on).
    cfg = json.loads(
        (Path(__file__).resolve().parent.parent / "mining_fixer" / "config.json").read_text()
    )
    assert "strip-dash" in cfg["sentence_repair_rules"]


def test_line_tail_dash_variants_are_stripped_from_the_sentence_field_only():
    # Em/en dashes and box-drawing bars at line tails are the same
    # continuation noise; mid-line dashes and the ruby/Definition are untouched.
    cfg = {**CFG, "sentence_repair_rules": ["strip-dash-variants"]}
    sentence = "変顔だったら\u2014<br>司会者「\u2014\u2014本日は」"
    target = rec(
        1,
        {
            "Expression": "",
            "reading": "",
            "furigana": "",
            "cloze-body": "",
            "Sentence": sentence,
            "Sentence (furigana)": "その\u2014はち",
            "Definition": "定義\u2014 — keeps its dash",
        },
    )
    plan = build_plan([target], cfg, scope_note_ids=[1])
    writes = [w for w in plan.writes if w.op == OP_REPAIR_SENTENCE]
    assert len(writes) == 1
    write = writes[0]
    assert write.field == "Sentence"
    assert write.badges == ("strip-dash-variants",)
    assert write.new_value == "変顔だったら<br>司会者「\u2014\u2014本日は」"
    assert not any(w.field == FURIGANA_FIELD for w in plan.writes)
    assert not any(w.field == "Definition" for w in plan.writes)


def test_strip_dash_variants_is_on_by_default_in_the_shipped_config():
    cfg = json.loads(
        (Path(__file__).resolve().parent.parent / "mining_fixer" / "config.json").read_text()
    )
    assert "strip-dash-variants" in cfg["sentence_repair_rules"]


def test_strip_nbsp_is_on_by_default_in_the_shipped_config():
    cfg = json.loads(
        (Path(__file__).resolve().parent.parent / "mining_fixer" / "config.json").read_text()
    )
    assert "strip-nbsp" in cfg["sentence_repair_rules"]


def test_a_stray_nbsp_is_stripped_from_the_sentence():
    sentence = "彼女は&nbsp;毎朝<b>いつも</b>起きて"
    card = rec(1, {"Sentence": sentence, "Expression": "いつも"})
    cfg = {**CFG, "sentence_repair_rules": ["strip-nbsp"]}
    plan = build_plan([card], cfg, scope_note_ids=[card.note_id])
    writes = [w for w in plan.writes if w.field == "Sentence"]
    assert len(writes) == 1
    write = writes[0]
    assert write.op == OP_REPAIR_SENTENCE
    assert write.badges == ("strip-nbsp",)
    assert write.new_value == "彼女は毎朝<b>いつも</b>起きて"


def test_empty_reading_filled_from_own_furigana():
    card = rec(
        1,
        {
            "Expression": "口",
            "reading": "",
            "furigana": "口[くち]",
        },
    )
    plan = build_plan([card], CFG, scope_note_ids=[1])
    writes = [w for w in plan.writes if w.field == "reading"]
    assert len(writes) == 1
    write = writes[0]
    assert write.op == OP_FILL
    assert write.old_value == ""
    assert write.new_value == "くち"
    assert write.badges == ("reading-derived-from-furigana",)
    assert write.default_checked is True


def test_surface_mined_card_joins_its_dictionary_form_sibling_for_word_audio():
    # Real card 1725239575555: Yomitan kept the imperative surface こらえろ in
    # Expression while the note's own furigana records the dictionary form
    # 堪える[こらえる]. Deriving the reading as えるこらえる gave the card a word
    # key no sibling shared, so its word audio (and every other word-level
    # field) was silently never copied. The fixpoint must reach the enriched
    # dictionary-form sibling within one Apply (QUALITY Q-A2 / Q-D20).
    target = rec(
        1725239575555,
        {
            "Expression": "こらえろ",
            "reading": "",
            "furigana": "堪える[こらえる]",
            "Sentence": "<b>こらえろ</b>！",
            "Sentence Audio": "[sound:scene.aac]",
            "Picture": '<img src="scene.webp">',
            "Word Audio": "",
        },
    )
    sibling = rec(
        1732399027389,
        {
            "Expression": "堪える",
            "reading": "こらえる",
            "furigana": "堪[こら]える",
            "Sentence": "別の場面の字幕",
            "Word Audio": "[sound:yomitan_audio_2024-10-23-21-57-06-456.mp3]",
        },
    )
    fields = dict(target.fields)
    for _ in range(6):  # the applier's fixpoint, in pure plan steps
        current = NoteRecord(
            note_id=target.note_id,
            notetype_id=target.notetype_id,
            fields=fields,
            tags=target.tags,
        )
        plan = build_plan([current, sibling], CFG, scope_note_ids=[target.note_id])
        writes = [w for w in plan.writes if w.note_id == target.note_id and w.default_checked]
        if not writes:
            break
        for write in writes:
            fields[write.field] = write.new_value
    assert fields["reading"] == "こらえる"
    assert fields["Expression"] == "堪える"
    assert "yomitan_audio_2024-10-23-21-57-06-456.mp3" in fields["Word Audio"]


def test_a_stale_derived_reading_does_not_block_the_word_audio_fill():
    # The live post-Apply shape of card 1725239575555: the Expression was
    # normalized to 堪える but the malformed reading えるこらえる stayed.
    # The note's own furigana is the oracle, so the stale value must not keep
    # the card out of the sibling's word group — and it is never overwritten
    # (Q-D1: fills only touch empty fields).
    target = rec(
        1725239575555,
        {
            "Expression": "堪える",
            "reading": "えるこらえる",
            "furigana": "堪える[こらえる]",
            "Sentence": "<b>こらえろ</b>！",
            "Sentence Audio": "[sound:scene.aac]",
            "Picture": '<img src="scene.webp">',
            "Word Audio": "",
        },
    )
    sibling = rec(
        1732399027389,
        {
            "Expression": "堪える",
            "reading": "こらえる",
            "furigana": "堪[こら]える",
            "Sentence": "別の場面の字幕",
            "Word Audio": "[sound:yomitan_audio_2024-10-23-21-57-06-456.mp3]",
        },
    )
    plan = build_plan([target, sibling], CFG, scope_note_ids=[target.note_id])
    rows = [w for w in plan.writes if w.note_id == target.note_id]
    word_audio = [w for w in rows if w.field == "Word Audio"]
    assert len(word_audio) == 1
    assert "yomitan_audio_2024-10-23-21-57-06-456.mp3" in word_audio[0].new_value
    assert not [w for w in rows if w.field == "reading"]  # never overwritten


def test_scoped_plan_parent_windowing_matches_scene_without_indexing_entire_deck(
    monkeypatch,
):
    # Performance invariant (Q-P1): When planning a scoped selection,
    # SceneParentIndex.from_parents must only index candidate parents within
    # window_ms rather than indexing the entire historical deck.
    indexed_parents: list[list[int]] = []
    orig_from_parents = SceneParentIndex.from_parents

    def tracked_from_parents(parents_by_id, cache=None):
        indexed_parents.append(list(parents_by_id.keys()))
        return orig_from_parents(parents_by_id, cache)

    monkeypatch.setattr(SceneParentIndex, "from_parents", tracked_from_parents)

    t_base = 1000 * 86400 * 1000  # Day 1000
    target = rec(
        t_base,
        {
            "Sentence": "どこへ行くの",
            "Sentence Audio": "",
            "Picture": "",
            "Source": "blob:foo",
        },
    )
    in_window_parent = rec(
        t_base + 1000,
        {
            "Sentence": "どこへ行くの？",
            "Sentence Audio": "[sound:sent_audio.mp3]",
            "Picture": '<img src="pic.jpg">',
            "Source": "Show S01E01 10:00",
        },
    )
    # Distant parents across hundreds of days that cannot match the 3-day window
    distant_parents = [
        rec(
            t_base + (i + 10) * 86400 * 1000,
            {
                "Sentence": f"遠い文章です番号{i}",
                "Sentence Audio": f"[sound:audio_{i}.mp3]",
                "Picture": f'<img src="pic_{i}.jpg">',
                "Source": f"Show S01E{i} 10:00",
            },
        )
        for i in range(20)
    ]
    all_records = [target, in_window_parent, *distant_parents]
    plan = build_plan(all_records, CFG, scope_note_ids=[target.note_id])
    assert any(w.field == "Sentence Audio" for w in plan.writes)
    # Only the in-window parent is indexed, none of the 20 distant parents
    assert len(indexed_parents) == 1
    assert in_window_parent.note_id in indexed_parents[0]
    assert len(indexed_parents[0]) == 1


# --- furigana regeneration (bulk-fix dimension 3, QUALITY Q-D11) -------------

REGEN_CFG = {**CFG, "batch_regenerate_furigana": True}


def _regen_card(nid, sentence, furigana=""):
    return rec(
        nid,
        {
            "Expression": "",
            "reading": "",
            "furigana": "",
            "Sentence": sentence,
            "Sentence (furigana)": furigana,
        },
    )


def _generator(value, calls=None):
    def generate(sentence):
        if calls is not None:
            calls.append(sentence)
        return value

    return generate


def test_regeneration_emits_a_checked_write_with_badges():
    target = _regen_card(1, "見出しはこうニャ！", furigana="見出しはこうニャ！")
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("見出[みだ]しはこうニャ！"),
    )
    writes = [w for w in plan.writes if w.op == OP_REGENERATE_FURIGANA]
    assert len(writes) == 1
    write = writes[0]
    assert write.field == FURIGANA_FIELD
    assert write.old_value == "見出しはこうニャ！"
    assert write.new_value == "見出[みだ]しはこうニャ！"
    assert write.default_checked is True
    assert write.badges == ("furigana-regenerated",)


def test_regeneration_accepts_literal_bracket_spans_in_the_sentence():
    # Literal brackets (translator insertions) stay in the ruby base; the
    # generated value is accepted instead of leaving a stale foreign ruby.
    sentence = "妻 [ハウワーゥ ]は、食べ [、良いものを楽しみ ]なさい。"
    target = _regen_card(1, sentence, furigana="まちがった[よみ]")
    generated = "妻[つま] [ハウワーゥ]は、 食[た]べ [、良いものを楽しみ]なさい。"
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator(generated),
    )
    writes = [w for w in plan.writes if w.op == OP_REGENERATE_FURIGANA]
    assert len(writes) == 1
    assert writes[0].new_value == generated
    assert writes[0].default_checked is True


def test_regeneration_is_off_by_default():
    target = _regen_card(1, "見出しはこうニャ！", furigana="見出しはこうニャ！")
    plan = build_plan(
        [target],
        CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("見出[みだ]しはこうニャ！"),
    )
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert not any("furigana" in warning for warning in plan.warnings)


def test_regeneration_is_a_noop_when_the_ruby_already_matches():
    target = _regen_card(1, "見出しはこうニャ！", furigana="見出[みだ]しはこうニャ！")
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("見出[みだ]しはこうニャ！"),
    )
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert not any("furigana" in warning for warning in plan.warnings)


def test_regeneration_does_not_call_the_engine_when_the_ruby_already_matches():
    # Q-P1: in a whole-deck plan the engine must not be consulted for a ruby
    # that will be kept anyway — one MeCab+KaKasi round-trip per token per
    # card is what made whole-deck planning take minutes. The engine-not-
    # called assertion fails on the pre-fix planner, which generated first
    # and compared afterwards.
    calls: list[str] = []
    target = _regen_card(1, "見出しはこうニャ！", furigana="見出[みだ]しはこうニャ！")
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("見出[みだ]しはこうニャ！", calls=calls),
    )
    assert calls == []
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)


def test_bold_repair_does_not_tokenize_an_already_recognized_bold():
    # Q-P1: a bold span that already wraps a recognized spelling needs no
    # morphological confirmation — the tokenize call is one MeCab
    # round-trip per card saved. Fails on the pre-fix planner.
    calls: list[str] = []

    def morph(text):
        calls.append(text)
        return []

    target = rec(
        1,
        {
            "Expression": "こう",
            "reading": "こう",
            "furigana": "",
            "Sentence": "見出しは<b>こう</b>ニャ！",
            "Sentence (furigana)": "",
            "Sentence Audio": "",
            "Definition": "like this",
            "Frequency": "1",
            "cloze-body": "こう",
        },
    )
    write, reason, _detail = _bold_repair_for(target, (), morph_tokenizer=morph)
    assert write is None  # already exactly one bold, on the tested word
    assert reason is None
    assert calls == []


def test_bold_repair_skips_kana_mix_generation_when_verbatim_already_matches(monkeypatch):
    # Q-P1: when the cheap verbatim candidates already recognize the single
    # bold span, the kana-mix/mixed-form candidate generation (per kanji,
    # per card) never runs. Fails on the pre-fix planner.
    from mining_fixer import plan as plan_module

    calls: list[tuple] = []
    original = plan_module.kana_spelling_candidates

    def counting(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(plan_module, "kana_spelling_candidates", counting)
    target = rec(
        1,
        {
            "Expression": "こう",
            "reading": "こう",
            "furigana": "",
            "Sentence": "見出しは<b>こう</b>ニャ！",
            "Sentence (furigana)": "",
            "Sentence Audio": "",
            "Definition": "like this",
            "Frequency": "1",
            "cloze-body": "こう",
        },
    )
    write, reason, _detail = plan_module._bold_repair_for(target, (), morph_tokenizer=lambda _t: [])
    assert write is None
    assert reason is None
    assert calls == []


def test_bold_repair_normalizes_multiple_bolds_when_the_first_is_the_tested_word():
    # A second verbatim early return requires exactly one span: two bold
    # spans, the first on the tested word and the second foreign, must still
    # drop the foreign bold rather than return as already correct.
    target = rec(
        1,
        {
            "Expression": "診察",
            "reading": "しんさつ",
            "furigana": "診察[しんさつ]",
            "Sentence": "<b>診察</b> 先生は今 <b>至急</b>中ですので",
            "Sentence (furigana)": "",
            "Sentence Audio": "",
            "Definition": "examination",
            "Frequency": "1",
            "cloze-body": "診察",
        },
    )
    write, reason, _detail = _bold_repair_for(target, ())
    assert reason is None
    assert write is not None
    assert write.new_value == "<b>診察</b> 先生は今 至急中ですので"


def test_prepared_sources_caches_inline_readings_for_build_plan():
    # PreparedSources detects inline readings once during the build; the
    # stored (cleaned, annotations) must match a fresh detection exactly.
    from mining_fixer.normalize import detect_inline_readings

    card = _inline_card(7)
    sources = PreparedSources.build([card], CFG)
    assert 7 in sources.inline
    cleaned, annotations = sources.inline[7]
    assert (cleaned, annotations) == detect_inline_readings(card.get("Sentence") or "")
    assert annotations


def test_build_plan_reports_progress():
    # Q-A13/Q-P1: a whole-deck plan reports (done, total) so the dialog can
    # show movement instead of "Planning…" forever.
    records = [
        _regen_card(i, "見出しはこうニャ！", furigana="見出[みだ]しはこうニャ！") for i in (1, 2, 3)
    ]
    seen: list[tuple[str, int, int]] = []
    build_plan(
        records,
        REGEN_CFG,
        scope_note_ids=[1, 2, 3],
        furigana_generator=_generator("見出[みだ]しはこうニャ！"),
        progress=lambda label, done, total: seen.append((label, done, total)),
    )
    # PreparedSources indexing reports first; the per-card phase follows.
    assert seen[0] == ("Indexing deck sources", 0, 3)
    planning = [(done, total) for label, done, total in seen if label == "Planning cards"]
    assert planning[0] == (1, 3)
    assert planning[-1] == (3, 3)
    assert [done for done, _total in planning] == sorted(done for done, _total in planning)


def test_regeneration_protects_user_authored_ruby_context():
    # Owner report 2026-11-21: the author deliberately adds speaker tags or hints
    # to Sentence (furigana) on the back (e.g. （炭治郎）) that are omitted from
    # Sentence on the front so as not to reveal the answer. Blind regeneration
    # must NOT overwrite user context on unedited sentences.
    target = _regen_card(
        1,
        "正月になったらみんなに腹いっぱい食べさせてやりたいし",
        furigana=(
            "（ 炭[たん] 治郎[じろう]） "
            "正月[しょうがつ]になったらみんなに 腹[はら]いっぱい 食[た]べさせてやりたいし"
        ),
    )
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator(
            "正月[しょうがつ]になったらみんなに腹[はら]いっぱい食[た]べさせてやりたいし"
        ),
    )
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)


def test_regeneration_protects_user_authored_context_inserted_mid_ruby():
    # Bug 無口: user adds an extra hint/aside line *inside* Sentence (furigana)
    # (not on the front, not a speaker tag, not prefix/suffix enclosure) while
    # Sentence itself is unchanged. The ruby still contains every sentence
    # character in order plus real inserted text, so `norm_sent in norm_base`
    # is False — but Q-D11 user-authored context must NOT be clobbered.
    sentence = "けど どんなヤツかは知らないよ<br>あいつ 無口だからさ"
    clean_ruby = "けどどんなヤツかは 知[し]らないよ<br>あいつ 無口[むくち]だからさ"
    current_ruby = "けどどんなヤツかは 知[し]らないよ<br>んなっ…<br>あいつ 無口[むくち]だからさ"
    target = _regen_card(1, sentence, furigana=current_ruby)
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator(clean_ruby),
    )
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert not any(w.field == FURIGANA_FIELD and w.default_checked for w in plan.writes)
    assert not any(w.field == "Sentence" and w.default_checked for w in plan.writes)


def test_regeneration_still_removes_punctuation_only_mining_junk_mid_ruby():
    # Same shape, but the extra inserted text is punctuation-only mining junk
    # (not user content): stale ruby is still regenerated. Guards the 無口 fix
    # against over-protecting.
    sentence = "このたび こども美術展において"
    target = _regen_card(1, sentence, furigana="この‐たび こども美術展において")
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("この[この]たびこども 美術展[びじゅつてん]において"),
    )
    assert any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)


def test_regeneration_protects_user_authored_ruby_when_a_local_sentence_write_is_queued():
    # Owner report (見学): manually trimmed Sentence (hints removed from the
    # front, kept in Sentence (furigana) on the back); a queued *own*
    # markup-only bold on Sentence must NOT switch off the
    # user-authored-ruby-context protection (Q-D11), so no furigana
    # regeneration is emitted and the kept hints stay as they are.
    target = rec(
        1,
        {
            "Expression": "見学",
            "reading": "けんがく",
            "furigana": "見学[けんがく]",
            "cloze-body": "見学",
            "Sentence": "見学に行きました",  # hints trimmed; no bold yet
            "Sentence (furigana)": "（ヒント）見学[けんがく]に行きました",  # kept on back
        },
    )
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("見学[けんがく]に行きました"),
    )
    # A checked markup-only Sentence write is queued (proving `pending` is set)...
    assert any(w.op == OP_BOLD_CLOZE_WORD and w.field == "Sentence" for w in plan.writes)
    # ...yet user-authored context in Sentence (furigana) is not clobbered.
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert not any(w.field == FURIGANA_FIELD and w.default_checked for w in plan.writes)


def test_regeneration_warns_once_when_no_generator_is_available():
    plan = build_plan(
        [_regen_card(1, "見出しはこうニャ！"), _regen_card(2, "見出しはこうニャ！")],
        REGEN_CFG,
        scope_note_ids=[1, 2],
    )
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert sum("no furigana generator" in w for w in plan.warnings) == 1


def test_regeneration_runs_on_the_sentence_the_plan_leaves_behind():
    # The repair removes the tail arrow; the ruby must describe THAT text
    # (BULK_FIX.md: sentence repair precedes furigana generation).
    calls: list[str] = []
    target = _regen_card(1, "見出しはこうニャ！➡", furigana="見出しはこうニャ！")
    cfg = {**REGEN_CFG, "sentence_repair_rules": ["strip-arrows"]}
    plan = build_plan(
        [target],
        cfg,
        scope_note_ids=[1],
        furigana_generator=_generator("見出[みだ]しはこうニャ！", calls=calls),
    )
    assert calls == ["見出しはこうニャ！"]
    assert any(w.op == OP_REPAIR_SENTENCE for w in plan.writes)
    write = next(w for w in plan.writes if w.op == OP_REGENERATE_FURIGANA)
    assert write.badges == ("furigana-regenerated", "after-sentence-write")


def test_regeneration_defers_to_a_queued_scene_fill_of_the_same_field():
    # The scene fill already owns Sentence (furigana) for this child.
    parent = scene(
        9,
        "あしたの朝刊の見出しはこうニャ！",
        furigana="あしたの朝刊の見出し[みだし]はこうニャ！",
    )
    child = rec(
        1,
        {
            **scene(
                1,
                "見<br>出しはこうニャ！➡",
                expr="見出し",
                reading="みだし",
                body="見出し",
                audio="",
                picture="",
                source="asbplayer://blob",
            ).fields,
            "cloze-prefix": "",
            "cloze-body": "見出し",
            "cloze-suffix": "はこうニャ！",
        },
    )
    plan = build_plan(
        [parent, child],
        REGEN_CFG,
        scope_note_ids=[child.note_id],
        furigana_generator=_generator("見出[みだ]しはこうニャ！"),
    )
    assert any(w.op == OP_FILL and w.field == FURIGANA_FIELD for w in plan.writes)
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)


def test_regeneration_is_dropped_when_the_engine_mangles_the_text():
    target = _regen_card(1, "見出しはこうニャ！", furigana="old")
    plan = build_plan(
        [target],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("全然違うテキスト"),
    )
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert any("furigana regeneration skipped" in warning for warning in plan.warnings)


def test_regeneration_is_dropped_when_the_engine_raises():
    def boom(_sentence):
        raise RuntimeError("mecab is not running")

    target = _regen_card(1, "見出しはこうニャ！", furigana="old")
    plan = build_plan([target], REGEN_CFG, scope_note_ids=[1], furigana_generator=boom)
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert any("reading engine raised" in warning for warning in plan.warnings)


# --- empty-definition cleanup (QUALITY Q-D12, owner ask 2026-11-16) ----------

JUNK_SHELL = '<div style="text-align: left;" class="yomitan-glossary"><ol></ol></div>'


def test_expansion_cleans_the_copied_sentence_in_the_same_write():
    # One run, one fix: the parent's dump may carry a tail arrow, so the
    # expansion cleans what it writes. A second run must find nothing.
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows"]}
    child = scene(10_000_000, "先生は今 診察中ですので", **CHILD_SCENE)
    parent = scene(10_000_000 + 60_000, "それでは 先生は今 診察中ですので お待ちください➡")
    plan = build_plan([child, parent], cfg, scope_note_ids=[child.note_id])
    rows = [w for w in plan.writes if w.note_id == child.note_id and w.op == OP_EXPAND_SENTENCE]
    assert rows
    assert "➡" not in rows[0].new_value
    assert "expanded-strip-arrows" in rows[0].badges

    applied = dict(child.fields)
    applied["Sentence"] = rows[0].new_value
    again = build_plan(
        [rec(child.note_id, applied, tags=("asbplayer",)), parent],
        cfg,
        scope_note_ids=[child.note_id],
    )
    assert not [
        w for w in again.writes if w.note_id == child.note_id and w.op == OP_EXPAND_SENTENCE
    ]


def test_a_shell_definition_is_cleared_then_filled_on_the_next_pass():
    # A shell renders as nothing but is not raw-empty, so the duplicate rule
    # never overwrites it directly: strip_empty_glossary clears it first, and
    # the Apply's next fixpoint pass fills the now-empty field from the
    # duplicate. Both steps are approved writes.
    shell = '<div class="yomitan-glossary"><ol></ol></div>'
    good = '<div class="yomitan-glossary"><ol><li>いっぱく【一白】しろい着物</li></ol></div>'
    target = rec(
        1,
        {
            **scene(1, "先生は今 診察中ですので", body="一白").fields,
            "Definition": shell,
            "cloze-body": "一白",
        },
    )
    sibling = rec(
        2,
        {
            **scene(2, "先生は今 診察中ですので", body="一白").fields,
            "Definition": good,
            "cloze-body": "一白",
        },
        tags=("yomitan",),
    )
    cfg = {**CFG, "definition_fields": ["Definition", "Extended definition"]}
    plan = build_plan([target, sibling], cfg, scope_note_ids=[1])
    fills = [
        w for w in plan.writes if w.note_id == 1 and w.op == OP_FILL and w.field == "Definition"
    ]
    assert fills == []  # no direct overwrite of the non-empty shell
    clears = [
        w
        for w in plan.writes
        if w.note_id == 1 and w.op == OP_STRIP_EMPTY_GLOSSARY and w.field == "Definition"
    ]
    assert len(clears) == 1
    assert clears[0].old_value == shell
    assert clears[0].new_value == ""
    assert "cleared-empty-glossary" in clears[0].badges

    # Pass 2 (the same Apply): the field is raw-empty, so the duplicate fills it.
    cleared = dict(target.fields)
    cleared["Definition"] = ""
    second = build_plan([rec(1, cleared), sibling], cfg, scope_note_ids=[1])
    fills = [
        w for w in second.writes if w.note_id == 1 and w.op == OP_FILL and w.field == "Definition"
    ]
    assert len(fills) == 1
    assert fills[0].new_value == good
    assert fills[0].source_note_id == 2

    # Pass 3: the filled card has nothing left to write.
    filled = dict(cleared)
    filled["Definition"] = good
    third = build_plan([rec(1, filled), sibling], cfg, scope_note_ids=[1])
    assert not [w for w in third.writes if w.note_id == 1 and w.field == "Definition"]


# --- duplicate definition fill (owner ask 2026-12-09) -----------------------

DUPLICATE_DEFINITION = (
    "人と人を結ぶ、人力を超えた不思議な力。"
    '<div>「こうなったのも何かの<span style="font-weight: bold;">━</span>」</div>'
    '<div>「ご<span style="font-weight: bold;">━</span>があったら、また会いましょう」</div>'
)


def duplicate_card(
    nid: int,
    definition: str,
    *,
    expr: str = "縁",
    reading: str = "えん",
    notetype_id: int = 1,
    extended: str = "",
    tags: frozenset[str] = frozenset(),
) -> NoteRecord:
    """A minimal same-word card for the duplicate-Definition rule."""
    return NoteRecord(
        note_id=nid,
        notetype_id=notetype_id,
        fields={
            "Expression": expr,
            "reading": reading,
            "Definition": definition,
            "Extended definition": extended,
            "Sentence": "",
            "Source": "",
        },
        tags=tags,
    )


def _definition_rows(plan, note_id):
    return [w for w in plan.writes if w.note_id == note_id and w.field == "Definition"]


def test_an_empty_definition_is_filled_from_the_newest_duplicate():
    older = duplicate_card(1_728_590_093_237, "<div>older gloss</div>")
    newest = duplicate_card(
        1_758_826_213_607,
        DUPLICATE_DEFINITION,
        extended="<div>donor extended gloss</div>",
    )
    # The captured card keeps a non-empty Extended definition while its plain
    # Definition is blank; only the plain field may be filled. The Extended
    # text shares the donor's script, so the newest donor's Japanese gloss
    # can prove it adds content beyond it (a cross-script Extended gloss
    # could not be compared — see the 去年 cases below).
    target = duplicate_card(1_796_829_009_791, "", extended="<div>別の拡張定義</div>")
    plan = build_plan([target, older, newest], CFG, scope_note_ids=[target.note_id])
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    write = rows[0]
    assert write.op == OP_FILL
    assert write.old_value == ""
    assert write.new_value == DUPLICATE_DEFINITION
    assert write.source_note_id == newest.note_id
    assert write.default_checked is True
    assert write.badges == (
        "definition-from-newest-duplicate",
        f"source-note:{newest.note_id}",
    )
    assert not [w for w in plan.writes if w.field == "Extended definition"]
    # Donor cards are never targets, and snapshot order never changes the donor.
    assert {w.note_id for w in plan.writes} == {target.note_id}
    reordered = build_plan([newest, target, older], CFG, scope_note_ids=[target.note_id])
    assert reordered.writes == plan.writes


def test_a_non_empty_definition_is_never_overwritten_by_a_duplicate():
    target = duplicate_card(1_796_829_009_791, "<div>hand-written gloss</div>")
    newest = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION)
    plan = build_plan([target, newest], CFG, scope_note_ids=[target.note_id])
    assert _definition_rows(plan, target.note_id) == []


def test_a_duplicate_definition_that_adds_nothing_over_the_extended_gloss_is_not_copied():
    # Owner report (note 1732041617880, 赤い): the card's plain Definition is
    # blank but its Extended definition already carries the full gloss, and
    # the template renders Extended as the primary meaning while plain is
    # empty. The only duplicate's plain Definition ("I-adjective, is-red")
    # adds no gloss content beyond that Extended text, so filling it would
    # only demote the rich gloss to the card's hidden detail section.
    extended = (
        '<div class="yomitan-glossary">adjective<ol><li>red</li><li>crimson</li>'
        "<li>scarlet</li></ol></div>"
    )
    donor = duplicate_card(1_724_415_847_619, "I-adjective, is-red", expr="赤い", reading="あかい")
    target = duplicate_card(1_732_041_617_880, "", expr="赤い", reading="あかい", extended=extended)
    plan = build_plan([target, donor], CFG, scope_note_ids=[target.note_id])
    assert _definition_rows(plan, target.note_id) == []
    # Selecting the donor must not add the redundant card to the scope either.
    assert expand_scope_with_definition_duplicates([target, donor], CFG, [donor.note_id]) == [
        donor.note_id
    ]


def test_a_redundant_newest_duplicate_is_skipped_for_an_informative_older_one():
    extended = (
        '<div class="yomitan-glossary">adjective<ol><li>red</li><li>crimson</li>'
        "<li>scarlet</li></ol></div>"
    )
    older = duplicate_card(1, "bright red")
    newest = duplicate_card(2, "red")
    target = duplicate_card(3, "", extended=extended)
    plan = build_plan([target, newest, older], CFG, scope_note_ids=[target.note_id])
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    assert rows[0].source_note_id == older.note_id
    assert rows[0].new_value == "bright red"


def test_a_cross_script_duplicate_does_not_fill_over_a_japanese_extended_gloss():
    # Owner report 2026-12-20 (note 1741723764412, 去年): the card's plain
    # Definition was blank and its Extended definition carried the Daijirin
    # gloss 今の年の前の年。昨年。「━の正月」, which the template renders as
    # the primary meaning. The newest duplicate's Japanese gloss adds
    # nothing beyond it, so it was correctly skipped — but the older
    # duplicate's English "last year (colloquial)" was then treated as new
    # content merely because Latin tokens never overlap Japanese bigrams.
    # Cross-script novelty proves nothing: no Definition row is planned.
    extended = "<div>(大辞林 第四版) 今の年の前の年。昨年。「━の正月」</div>"
    newest = duplicate_card(
        1_725_795_697_594,
        "<div><div>今の年の前の年。昨年。<div>「━の正月」</div></div></div>",
        expr="去年",
        reading="きょねん",
    )
    older = duplicate_card(
        1_708_637_440_131, "last year (colloquial)", expr="去年", reading="きょねん"
    )
    target = duplicate_card(
        1_741_723_764_412, "", expr="去年", reading="きょねん", extended=extended
    )
    records = [target, newest, older]
    plan = build_plan(records, CFG, scope_note_ids=[target.note_id])
    assert _definition_rows(plan, target.note_id) == []
    # Selecting a duplicate must not add the card to the scope either.
    assert expand_scope_with_definition_duplicates(records, CFG, [older.note_id]) == [older.note_id]


def test_a_single_cross_script_duplicate_does_not_fill_over_the_extended_gloss():
    # The same blind spot with only one donor, in both directions: an
    # English gloss over a Japanese Extended gloss, and a Japanese gloss
    # over an English-only Extended gloss, each demote the card's own
    # gloss while the token comparison cannot show they add anything.
    japanese_extended = "<div>今の年の前の年。昨年。</div>"
    english_donor = duplicate_card(
        1_708_637_440_131, "last year (colloquial)", expr="去年", reading="きょねん"
    )
    japanese_target = duplicate_card(
        1_741_723_764_412, "", expr="去年", reading="きょねん", extended=japanese_extended
    )
    plan = build_plan(
        [japanese_target, english_donor], CFG, scope_note_ids=[japanese_target.note_id]
    )
    assert _definition_rows(plan, japanese_target.note_id) == []

    english_extended = (
        '<div class="yomitan-glossary">adjective<ol><li>red</li><li>crimson</li></ol></div>'
    )
    japanese_donor = duplicate_card(
        1_724_415_847_619, "赤色である。", expr="赤い", reading="あかい"
    )
    english_target = duplicate_card(
        1_732_041_617_880, "", expr="赤い", reading="あかい", extended=english_extended
    )
    plan = build_plan(
        [english_target, japanese_donor], CFG, scope_note_ids=[english_target.note_id]
    )
    assert _definition_rows(plan, english_target.note_id) == []


def test_a_shell_extended_definition_does_not_block_the_duplicate_fill():
    # A shell Extended renders nothing, so the card truly has no gloss: the
    # duplicate fill still applies (the shell itself is cleared separately).
    shell = '<div class="yomitan-glossary"><ol></ol></div>'
    donor = duplicate_card(1_724_415_847_619, "I-adjective, is-red")
    target = duplicate_card(1_732_041_617_880, "", extended=shell)
    plan = build_plan([target, donor], CFG, scope_note_ids=[target.note_id])
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    assert rows[0].new_value == "I-adjective, is-red"


def test_extended_definition_is_never_copied_from_a_duplicate():
    donor = duplicate_card(
        1_758_826_213_607,
        "<div>plain gloss</div>",
        extended="<div>extended gloss</div>",
    )
    target = duplicate_card(1_796_829_009_791, "")
    plan = build_plan([target, donor], CFG, scope_note_ids=[target.note_id])
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    assert rows[0].new_value == "<div>plain gloss</div>"
    assert not [w for w in plan.writes if w.field == "Extended definition"]


def test_the_newest_duplicate_without_a_usable_definition_is_skipped():
    newest = duplicate_card(1_796_829_009_791, "")
    shell = duplicate_card(1_758_826_213_607, '<div class="yomitan-glossary"><ol></ol></div>')
    older = duplicate_card(1_728_590_093_237, DUPLICATE_DEFINITION)
    target = duplicate_card(1_796_829_009_792, "")
    plan = build_plan([target, newest, shell, older], CFG, scope_note_ids=[target.note_id])
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    assert rows[0].source_note_id == older.note_id
    assert rows[0].new_value == DUPLICATE_DEFINITION


def test_a_duplicate_of_another_note_type_is_not_a_donor():
    foreign = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION, notetype_id=2)
    target = duplicate_card(1_796_829_009_791, "")
    plan = build_plan([target, foreign], CFG, scope_note_ids=[target.note_id])
    assert _definition_rows(plan, target.note_id) == []


def test_a_same_expression_with_another_reading_is_not_a_duplicate():
    foreign = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION, reading="えにし")
    target = duplicate_card(1_796_829_009_791, "")
    plan = build_plan([target, foreign], CFG, scope_note_ids=[target.note_id])
    assert _definition_rows(plan, target.note_id) == []


def test_a_copied_definition_is_trimmed_and_the_next_pass_is_a_no_op():
    donor = duplicate_card(1_758_826_213_607, "<br>" + DUPLICATE_DEFINITION + "<br>")
    target = duplicate_card(1_796_829_009_791, "")
    plan = build_plan([target, donor], CFG, scope_note_ids=[target.note_id])
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    assert rows[0].new_value == DUPLICATE_DEFINITION
    applied = dict(target.fields)
    applied["Definition"] = rows[0].new_value
    again = build_plan([rec(target.note_id, applied), donor], CFG, scope_note_ids=[target.note_id])
    assert not [w for w in again.writes if w.note_id == target.note_id and w.field == "Definition"]


def test_the_duplicate_definition_fill_can_be_switched_off_in_settings():
    # The GUI setting is the only switch. Legacy config lists must not be able
    # to turn a shipped default off behind the user's back.
    donor = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION)
    target = duplicate_card(1_796_829_009_791, "")
    cfg = {**CFG, "batch_copy_definition": False}
    plan = build_plan([target, donor], cfg, scope_note_ids=[target.note_id])
    assert _definition_rows(plan, target.note_id) == []


def test_a_stale_definition_entry_in_never_copy_fields_is_ignored():
    # Before the GUI-only switch, an old user config could silently disable
    # this dimension. The end user must never have to edit a text file.
    donor = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION)
    target = duplicate_card(1_796_829_009_791, "")
    cfg = {**CFG, "never_copy_fields": ["Definition"]}
    plan = build_plan([target, donor], cfg, scope_note_ids=[target.note_id])
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    assert rows[0].new_value == DUPLICATE_DEFINITION


def test_selecting_a_duplicate_adds_the_empty_definition_card_to_the_scope():
    # The owner's 縁 word: selecting either complete duplicate must fix the
    # broken one in the same Apply, no second run on the broken card.
    older = duplicate_card(1_728_590_093_237, "<div>older gloss</div>")
    newest = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION)
    target = duplicate_card(1_796_829_009_791, "")
    records = [target, older, newest]
    expected = [older.note_id, target.note_id]
    assert expand_scope_with_definition_duplicates(records, CFG, [older.note_id]) == expected
    assert expand_scope_with_definition_duplicates(records, CFG, [newest.note_id]) == [
        newest.note_id,
        target.note_id,
    ]
    # Selecting the broken card adds nothing: it is already the target.
    assert expand_scope_with_definition_duplicates(records, CFG, [target.note_id]) == [
        target.note_id
    ]


def test_selecting_a_duplicate_adds_the_shell_definition_card_to_the_scope():
    # Owner report 2026-12-16 (notes 1744829889727/1750435145095): the broken
    # duplicate's Definition was a Yomitan shell, not raw-empty, so the
    # expansion skipped it although a targeted shell card is cleared in
    # pass 1 and filled from the duplicate in the fixpoint pass 2 — one
    # Apply on the donor never reached it and a second Apply was needed.
    shell = '<div style="text-align: left;" class="yomitan-glossary"></div><br>'
    donor = duplicate_card(1_744_829_889_727, DUPLICATE_DEFINITION)
    broken = duplicate_card(
        1_750_435_145_095,
        shell,
        extended='<div style="text-align: left;" class="yomitan-glossary"></div>',
    )
    records = [broken, donor]
    assert expand_scope_with_definition_duplicates(records, CFG, [donor.note_id]) == [
        donor.note_id,
        broken.note_id,
    ]
    # Pass 1 on the expanded scope clears both shells (never overwrites).
    plan = build_plan(records, CFG, scope_note_ids=[donor.note_id, broken.note_id])
    clears = [
        w for w in plan.writes if w.note_id == broken.note_id and w.op == OP_STRIP_EMPTY_GLOSSARY
    ]
    assert {w.field for w in clears} == {"Definition", "Extended definition"}
    assert not [
        w
        for w in plan.writes
        if w.note_id == broken.note_id and w.op == OP_FILL and w.field == "Definition"
    ]
    # Pass 2 (the same Apply's fixpoint): the now-empty Definition fills
    # from the donor duplicate.
    cleared = dict(broken.fields)
    cleared["Definition"] = ""
    cleared["Extended definition"] = ""
    second = build_plan(
        [rec(broken.note_id, cleared), donor],
        CFG,
        scope_note_ids=[donor.note_id, broken.note_id],
    )
    fills = _definition_rows(second, broken.note_id)
    assert len(fills) == 1
    assert fills[0].op == OP_FILL
    assert fills[0].new_value == DUPLICATE_DEFINITION
    assert fills[0].source_note_id == donor.note_id


def test_a_shell_definition_duplicate_without_a_donor_is_not_added():
    shell = '<div class="yomitan-glossary"><ol></ol></div>'
    broken = duplicate_card(1_750_435_145_095, shell)
    other_broken = duplicate_card(1_744_829_889_727, shell)
    records = [broken, other_broken]
    assert expand_scope_with_definition_duplicates(records, CFG, [other_broken.note_id]) == [
        other_broken.note_id
    ]


def test_the_duplicate_scope_expansion_only_adds_cards_the_rule_would_fill():
    donor = duplicate_card(1, DUPLICATE_DEFINITION)
    addable = duplicate_card(2, "")
    complete = duplicate_card(3, "<div>hand-written gloss</div>")
    other_reading = duplicate_card(4, "", reading="えにし")
    other_type = duplicate_card(5, "", notetype_id=2)
    opted_out = duplicate_card(6, "", tags=frozenset({"no-autofill"}))
    records = [donor, addable, complete, other_reading, other_type, opted_out]
    assert expand_scope_with_definition_duplicates(records, CFG, [donor.note_id]) == [
        donor.note_id,
        addable.note_id,
    ]
    # A group with no usable definition has nothing to add.
    empty = duplicate_card(7, "")
    also_empty = duplicate_card(8, "")
    assert expand_scope_with_definition_duplicates([empty, also_empty], CFG, [empty.note_id]) == [
        empty.note_id
    ]


def test_the_duplicate_scope_expansion_is_off_with_the_settings_switch():
    donor = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION)
    target = duplicate_card(1_796_829_009_791, "")
    cfg = {**CFG, "batch_copy_definition": False}
    assert expand_scope_with_definition_duplicates([target, donor], cfg, [donor.note_id]) == [
        donor.note_id
    ]


def test_a_duplicate_added_by_scope_carries_the_word_duplicate_badge():
    donor = duplicate_card(1_758_826_213_607, DUPLICATE_DEFINITION)
    target = duplicate_card(1_796_829_009_791, "")
    plan = build_plan(
        [target, donor],
        CFG,
        scope_note_ids=[target.note_id],
        word_duplicate_note_ids=[target.note_id],
    )
    rows = _definition_rows(plan, target.note_id)
    assert len(rows) == 1
    assert rows[0].badges == (
        "definition-from-newest-duplicate",
        f"source-note:{donor.note_id}",
        "word-duplicate",
    )
    # A selected note is not badged as an added duplicate.
    selected_plan = build_plan([target, donor], CFG, scope_note_ids=[target.note_id])
    assert _definition_rows(selected_plan, target.note_id)[0].badges == (
        "definition-from-newest-duplicate",
        f"source-note:{donor.note_id}",
    )


def test_a_shell_with_nothing_to_fill_is_cleared():
    shell = '<div class="yomitan-glossary"><ol></ol></div>'
    f = dict(CHILD.fields)
    f["Definition"] = shell
    f["Sentence"] = "先生は今 診察中ですので"
    plan = build_plan([rec(1, f)], CFG, scope_note_ids=[1])
    clears = [w for w in plan.writes if w.op == OP_STRIP_EMPTY_GLOSSARY and w.field == "Definition"]
    assert len(clears) == 1
    assert clears[0].new_value == ""


def test_an_empty_definition_shell_is_cleared():
    f = dict(CHILD.fields)
    f["Definition"] = JUNK_SHELL
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    clears = [w for w in plan.writes if w.op == OP_STRIP_EMPTY_GLOSSARY]
    assert len(clears) == 1
    write = clears[0]
    assert write.field == "Definition"
    assert write.old_value == JUNK_SHELL
    assert write.new_value == ""
    assert write.default_checked is True
    assert write.badges == ("cleared-empty-glossary",)


def test_a_real_definition_is_never_cleared():
    f = dict(CHILD.fields)
    f["Definition"] = '<div class="yomitan-glossary"><ol><li>しんさつ</li></ol></div>'
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_STRIP_EMPTY_GLOSSARY]


def test_both_definition_fields_are_cleaned_when_both_are_shells():
    f = dict(CHILD.fields)
    f["Definition"] = JUNK_SHELL
    f["Extended definition"] = '<div class="yomitan-glossary"><ol></ol></div>'
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    fields = sorted(w.field for w in plan.writes if w.op == OP_STRIP_EMPTY_GLOSSARY)
    assert fields == ["Definition", "Extended definition"]


# --- definition edge line breaks (owner ask 2026-11-29) ----------------------


def test_a_definition_with_edge_line_breaks_is_trimmed():
    f = dict(CHILD.fields)
    f["Definition"] = "<br>しんさつ【診察】医者が調べること<br>"
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    rows = [w for w in plan.writes if w.op == OP_TRIM_DEFINITION_BREAKS]
    assert len(rows) == 1
    write = rows[0]
    assert write.field == "Definition"
    assert write.old_value == "<br>しんさつ【診察】医者が調べること<br>"
    assert write.new_value == "しんさつ【診察】医者が調べること"
    assert write.default_checked is True
    assert write.badges == ("trimmed-definition-line-breaks",)
    # Markup-only: the rendered text is identical.
    assert strip_renderable(write.new_value) == strip_renderable(write.old_value)


def test_only_the_plain_definition_field_is_trimmed():
    # Owner choice 2026-11-29: `Definition` only; `Extended definition` keeps
    # its breaks.
    f = dict(CHILD.fields)
    f["Definition"] = "しんさつ【診察】"
    f["Extended definition"] = "<br>医者が調べること<br>"
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_TRIM_DEFINITION_BREAKS]


def test_a_definition_with_only_internal_breaks_is_kept():
    f = dict(CHILD.fields)
    f["Definition"] = "しんさつ【診察】<br>医者が調べること"
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    assert not [w for w in plan.writes if w.op == OP_TRIM_DEFINITION_BREAKS]


def test_definition_trim_is_idempotent():
    f = dict(CHILD.fields)
    f["Definition"] = "<br>しんさつ【診察】<br>"
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    first = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    trim = next(w for w in first.writes if w.op == OP_TRIM_DEFINITION_BREAKS)

    applied = dict(f)
    applied["Definition"] = trim.new_value
    second = build_plan(
        [rec(CHILD.note_id, applied, tags=("yomitan",))],
        CFG,
        scope_note_ids=[CHILD.note_id],
    )
    assert not [w for w in second.writes if w.op == OP_TRIM_DEFINITION_BREAKS]


def test_a_shell_definition_with_an_edge_break_is_cleared_once():
    # The empty-glossary clear owns the field; the trim must not add a second
    # competing row for the same field.
    f = dict(CHILD.fields)
    f["Definition"] = "<br>" + JUNK_SHELL
    f["Sentence"] = "先生は今 診察中ですので"
    c = rec(CHILD.note_id, f, tags=("yomitan",))
    plan = build_plan([c], CFG, scope_note_ids=[CHILD.note_id])
    definition_rows = [w for w in plan.writes if w.field == "Definition"]
    assert len(definition_rows) == 1
    assert definition_rows[0].op == OP_STRIP_EMPTY_GLOSSARY
    assert definition_rows[0].new_value == ""


# --- dimension picker: scene propagation off (BULK_FIX.md B7) -----------------


def test_the_scene_dimension_off_leaves_scene_fills_out_of_the_plan():
    # The picker can turn propagation off without unlocking anything else:
    # no scene-origin row is planned, so no fill can slip through selection.
    cfg = {**CFG, "batch_scene_propagation": False}
    plan = build_plan([PARENT, CHILD], cfg, scope_note_ids=[CHILD_ID])
    assert not any(w.op == OP_FILL for w in plan.writes)
    assert not any(w.op in (OP_EXPAND_SENTENCE, OP_REPLACE_SOURCE) for w in plan.writes)
    # The lossless core still works (bold repair is not a dimension).
    assert any(w.op == OP_BOLD_CLOZE_WORD for w in plan.writes) or not plan.writes


# --- Expression spelling repair (bulk-fix dimension 4, Q-D12) -----------------

# The real ひと握り card (note 1736973220751): the mining kept the subtitle's
# surface form while the note's own furigana records the dictionary form the
# Yomitan lookup resolved to. Before T15 the planner emitted nothing for it
# ("already complete") — the observation that made the gap visible.
HITONIGIRI = rec(
    1736973220751,
    {
        **BASE,
        "Expression": "ひと握り",
        "reading": "ひとにぎり",
        "furigana": "一握[ひとにぎ]り",
        "Sentence": "選別者の中でも&nbsp;ほんの<b>ひと握り</b>の<br>常識を超えた怪物たち",
        "Sentence (furigana)": "選別[せんべつ]者[しゃ]の 中[なか]でもほんのひと 握[にぎ]りの",
        "Sentence Audio": "[sound:Judas_Kami_no_Tou_-_S0_828541_4f19jx02.mp3]",
        "Word Audio": "[sound:yomitan_audio.mp3]",
        "Picture": '<img src="Judas_Kami_no_Tou_-_S0_828640_CMfYsMCA.webp">',
        "Source": "[Judas] Kami no Tou - S01E02.mkv (13m48s)",
    },
)
EXPR_REPAIR_CFG = {**CFG, "batch_repair_expression": True}


def expression_rows(plan):
    return [w for w in plan.writes if w.field == "Expression"]


def test_expression_repair_rewrites_the_surface_form_to_the_furigana_base():
    plan = build_plan([HITONIGIRI], EXPR_REPAIR_CFG, scope_note_ids=[HITONIGIRI.note_id])
    rows = expression_rows(plan)
    assert len(rows) == 1
    write = rows[0]
    assert write.op == OP_REPAIR_EXPRESSION
    assert write.old_value == "ひと握り"
    assert write.new_value == "一握り"
    assert write.default_checked
    assert "expression-repaired-from-furigana" in write.badges


def test_expression_repair_can_be_switched_off():
    # The escape hatch: `batch_repair_expression: false` removes the tier
    # without reporting an anomaly — the card simply stays untouched.
    cfg = {**CFG, "batch_repair_expression": False}
    plan = build_plan([HITONIGIRI], cfg, scope_note_ids=[HITONIGIRI.note_id])
    assert expression_rows(plan) == []
    # Not reported as a new anomaly either — the card simply stays untouched.
    assert plan.reasons.get(HITONIGIRI.note_id) == "no-parent-that-fills"


def test_expression_repair_removes_html_markup_when_rendered_spelling_already_matches():
    # Regression (card 1724505441635): a `<b><span …>…</span></b>` wrapper in
    # Expression renders as the correct word, but matching normalizes it away
    # and the field is never written back as plain text. The furigana base
    # already matches; the only fix owed is markup removal.
    raw_expression = '<b><span style="font-weight: 400;">思う</span></b>'
    target = rec(
        1724505441635,
        {
            **BASE,
            "Expression": raw_expression,
            "reading": "おもう",
            "furigana": "思[おも]う",
            "Sentence": "俺はあの人が綺麗だと<b>思う</b>。",
            "Sentence (furigana)": "俺[おれ]はあの 人[ひと]が 綺麗[きれい]だと 思[おも]う。",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="p.webp">',
            "Translation": "I think that person looks pretty.",
            "Source": "show (1m02s)",
            "cloze-prefix": "俺はあの人が綺麗だと",
            "cloze-body": "思う",
            "cloze-suffix": "。",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[1724505441635])
    rows = expression_rows(plan)
    assert len(rows) == 1
    write = rows[0]
    assert write.op == OP_REPAIR_EXPRESSION
    assert write.field == "Expression"
    assert write.old_value == raw_expression
    assert write.new_value == "思う"
    assert write.default_checked
    assert strip_renderable(write.new_value) == strip_renderable(write.old_value)


def test_expression_repair_is_inert_when_the_furigana_matches_the_expression():
    # A correctly mined card: furigana `ひと握[にぎ]り` describes ひと握り.
    target = rec(
        2,
        {
            **BASE,
            "Expression": "ひと握り",
            "reading": "ひとにぎり",
            "furigana": "ひと握[にぎ]り",
            "Sentence": "ほんの<b>ひと握り</b>の怪物たち",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[2])
    assert expression_rows(plan) == []
    assert plan.warnings == []


def test_expression_repair_is_silent_without_a_furigana_field():
    # No oracle on the note → nothing to derive; kana-only expressions
    # without furigana stay future work (the offline dictionary seam).
    target = rec(
        3,
        {**BASE, "Expression": "いきなり", "reading": "いきなり", "furigana": ""},
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[3])
    assert expression_rows(plan) == []
    assert plan.warnings == []


EXPR_PAREN_TEXT = (
    "（スピーカー）(６年生女子)給食の時間です。<br>皆さん<br>しっかり手を洗いましょう。"
)
EXPR_PAREN_CFG = {
    **EXPR_REPAIR_CFG,
    "sentence_repair_rules": ["normalize-parens"],
    "batch_repair_sentence": True,
}


def _sentence_expression_card(nid, **overrides):
    fields = {
        **BASE,
        "Expression": EXPR_PAREN_TEXT,
        "Sentence": EXPR_PAREN_TEXT,
        "reading": "",
        "furigana": "",
        "cloze-prefix": "",
        "cloze-body": "",
        "cloze-suffix": "",
    }
    fields.update(overrides)
    return rec(nid, fields)


def test_expression_paren_repair_rewrites_a_sentence_shaped_expression():
    # Owner report 2026-12-20, card 1787959009852: the full sentence was
    # mined into Expression as well as Sentence. The parenthesis fix that
    # lands in Sentence (Q-D10) must land in a sentence-shaped (not
    # word-like) Expression too, as a repair_expression write badged
    # normalize-parens, changing nothing else (Q-D12).
    target = _sentence_expression_card(1787959009851)
    plan = build_plan([target], EXPR_PAREN_CFG, scope_note_ids=[target.note_id])
    rows = expression_rows(plan)
    assert len(rows) == 1
    write = rows[0]
    assert write.op == OP_REPAIR_EXPRESSION
    assert write.old_value == EXPR_PAREN_TEXT
    assert write.new_value == EXPR_PAREN_TEXT.replace("(６年生女子)", "（６年生女子）")
    assert write.default_checked
    assert "normalize-parens" in write.badges
    # Fixpoint (Q-A2): planning the repaired card writes no Expression again.
    repaired = _sentence_expression_card(
        target.note_id, Expression=write.new_value, Sentence=write.new_value
    )
    plan2 = build_plan([repaired], EXPR_PAREN_CFG, scope_note_ids=[target.note_id])
    assert expression_rows(plan2) == []


def test_expression_paren_repair_leaves_a_word_like_expression_alone():
    # A word-like Expression is owned by the furigana-oracle paths; the
    # paren rewrite never touches it, even with the rule configured.
    target = _sentence_expression_card(41, Expression="(ヒロミ)思う", Sentence="彼は思う。")
    plan = build_plan([target], EXPR_PAREN_CFG, scope_note_ids=[41])
    assert expression_rows(plan) == []


def test_expression_paren_repair_requires_the_rule_and_the_tier():
    target = _sentence_expression_card(42)
    no_rule = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[42])
    assert expression_rows(no_rule) == []
    tier_off = {**EXPR_PAREN_CFG, "batch_repair_expression": False}
    plan = build_plan([target], tier_off, scope_note_ids=[42])
    assert expression_rows(plan) == []


def test_expression_paren_repair_preserves_the_cloze_anchor_count():
    # The cloze body is the western speaker tag itself. Counted on
    # strip_renderable text (the Q-D10 guard mirrored in Q-D12), the
    # conversion preserves the anchor exactly — paren glyphs fold and
    # inner padding squeezes away on both sides — so the write is owed
    # and safe; the anchor-risk refusal stands guard behind it.
    from mining_fixer.plan import _expression_paren_repair_for

    target = _sentence_expression_card(43, **{"cloze-body": "(６年生女子)"})
    write, reason, _detail = _expression_paren_repair_for(target, REPAIR_RULES)
    assert write is not None and reason is None
    body = strip_renderable("(６年生女子)").strip()
    assert (
        strip_renderable(write.old_value).count(body)
        == strip_renderable(write.new_value).count(body)
        == 1
    )
    # And the converted form is the fixpoint: no write, no reason.
    converted = _sentence_expression_card(
        43,
        Expression=EXPR_PAREN_TEXT.replace("(６年生女子)", "（６年生女子）"),
        **{"cloze-body": "(６年生女子)"},
    )
    assert _expression_paren_repair_for(converted, REPAIR_RULES) == (None, None, None)


def test_detection_flags_a_sentence_shaped_expression_paren_issue():
    # Detection mirrors the planner (Q-D12): with normalize-parens
    # configured, a sentence-shaped Expression holding a western speaker
    # tag is flagged expression-mismatch; without the rule it is not.
    from mining_fixer.plan import detect_issues

    card = _detect_card(44, Expression=EXPR_PAREN_TEXT)
    cfg = {**DETECT_CFG, "sentence_repair_rules": ["normalize-parens"]}
    report = detect_issues([card], cfg)
    assert "expression-mismatch" in report.flags_by_note.get(44, ())
    cfg_off = {**DETECT_CFG, "sentence_repair_rules": ["strip-arrows"]}
    report_off = detect_issues([card], cfg_off)
    assert "expression-mismatch" not in report_off.flags_by_note.get(44, ())


def test_expression_repair_reports_a_furigana_that_reads_differently():
    # The furigana describes another word than the reading field claims:
    # a mis-mine signal, reported — never rewritten. The card is fully
    # enriched, so the expression reason is the plan's only reason (the
    # scene dimension stays quiet); on a scene-gapped card the same miss
    # surfaces as a run warning instead.
    target = rec(
        4,
        {
            **BASE,
            "Expression": "ひと握り",
            "reading": "にぎる",
            "furigana": "一握[ひとにぎ]り",
            "Sentence": "ほんの<b>ひと握り</b>の怪物たち",
            "Sentence (furigana)": "ほんのひと 握[にぎ]りの怪物たち",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="p.webp">',
            "Translation": "a handful of monsters",
            "Source": "show (13m48s)",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[4])
    assert expression_rows(plan) == []
    assert plan.reasons == {4: "expression-repair-reading-mismatch"}
    assert any("expression repair skipped" in warning for warning in plan.warnings)


def test_expression_repair_refuses_a_kanji_less_base():
    # A pure-kana base would be a different word, never a spelling (Q-D12).
    # `ひとに[ぎり]` reads ひとにぎり like the reading field, but its base
    # ひとに carries no kanji to rewrite to.
    target = rec(
        5,
        {
            **BASE,
            "Expression": "ひと握り",
            "reading": "ひとにぎり",
            "furigana": "ひとに[ぎり]",
            "Sentence": "ほんの<b>ひと握り</b>の怪物たち",
            "Sentence (furigana)": "ほんのひと 握[にぎ]りの怪物たち",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="p.webp">',
            "Translation": "a handful of monsters",
            "Source": "show (13m48s)",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[5])
    assert expression_rows(plan) == []
    assert plan.reasons == {5: "expression-repair-no-kanji-form"}


def test_expression_repair_refuses_a_clause_like_base():
    # The Q-D3 word-like gate applies to the base too: an over-long or
    # clause-like base is refused.
    target = rec(
        6,
        {
            **BASE,
            "Expression": "ひと握り",
            "reading": "ひとにぎり",
            "furigana": "漢字能力検定試験実施企画連合協議会総本部全国大会予選[ひとにぎり]",
            "Sentence": "ほんの<b>ひと握り</b>の怪物たち",
            "Sentence (furigana)": "ほんのひと 握[にぎ]りの怪物たち",
            "Sentence Audio": "[sound:a.mp3]",
            "Picture": '<img src="p.webp">',
            "Translation": "a handful of monsters",
            "Source": "show (13m48s)",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[6])
    assert expression_rows(plan) == []
    assert plan.reasons == {6: "expression-not-word-like"}


def test_expression_repair_completes_a_kana_only_expression_with_kanji():
    # The same class as ひと握り with no kanji mined at all: the dictionary
    # form recorded in the furigana supplies every kanji.
    target = rec(
        20,
        {
            **BASE,
            "Expression": "とっておき",
            "reading": "とっておき",
            "furigana": "取[と]って 置[お]き",
            "Sentence": "ほんの<b>とっておき</b>の話",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[20])
    rows = expression_rows(plan)
    assert len(rows) == 1
    assert rows[0].old_value == "とっておき"
    assert rows[0].new_value == "取って置き"


def test_expression_repair_completes_a_mixed_expression_with_kanji():
    # A kanji + kana spelling that gains one more kanji (子供のころ → 子供の頃).
    target = rec(
        21,
        {
            **BASE,
            "Expression": "子供のころ",
            "reading": "こどものころ",
            "furigana": "子供[こども]の 頃[ころ]",
            "Sentence": "ほんの<b>子供のころ</b>の話",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[21])
    rows = expression_rows(plan)
    assert len(rows) == 1
    assert rows[0].new_value == "子供の頃"


def test_expression_repair_normalizes_an_inflected_dictionary_form():
    # 決まってる → 決まる and 倍にして → 倍にする: the Expression is updated to
    # the uninflected dictionary form recorded in furigana when the reading
    # matches and the kanji stem is preserved.
    target = rec(
        22,
        {
            **BASE,
            "Expression": "決まってる",
            "reading": "きまる",
            "furigana": "決[き]まる",
            "Sentence": "運命は<b>決まってる</b>",
            "Sentence (furigana)": "運命[うんめい]は決[き]まってる",
            "Sentence Audio": "[sound:b.mp3]",
            "Picture": '<img src="q.webp">',
            "Translation": "it is decided",
            "Source": "show (1m02s)",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[22])
    rows = expression_rows(plan)
    assert len(rows) == 1
    assert rows[0].old_value == "決まってる"
    assert rows[0].new_value == "決まる"
    assert "expression-repaired-from-furigana" in rows[0].badges
    assert "expression-normalized-to-lemma" in rows[0].badges

    # Real card 1739215432868: 倍にして → 倍にする
    target_bainishite = rec(
        1739215432868,
        {
            **BASE,
            "Expression": "倍にして",
            "reading": "ばいにする",
            "furigana": "倍[ばい]にする",
            "Sentence": (
                "北村先生 僕 いつごろ歩けるようになるんですか？"
                "じゃあ 今日からリハビリの量を<b>倍にして</b>ください｡"
            ),
        },
    )
    plan_bai = build_plan([target_bainishite], EXPR_REPAIR_CFG, scope_note_ids=[1739215432868])
    rows_bai = expression_rows(plan_bai)
    assert len(rows_bai) == 1
    assert rows_bai[0].old_value == "倍にして"
    assert rows_bai[0].new_value == "倍にする"
    assert "expression-repaired-from-furigana" in rows_bai[0].badges
    assert "expression-normalized-to-lemma" in rows_bai[0].badges


def test_expression_repair_normalizes_a_kana_only_inflected_dictionary_form():
    target = rec(
        1744752396377,
        {
            **BASE,
            "Expression": "くたばって",
            "reading": "くたばる",
            "furigana": "くたばる",
            "Sentence": "そんなことで<b>くたばって</b><br>本当に満足か？",
            "Sentence (furigana)": "そんなことでくたばって<br> 本当[ほんとう]に 満足[まんぞく]か？",
            "Sentence Audio": "[sound:kutaba.mp3]",
            "Picture": '<img src="kutaba.webp">',
            "Source": "Hunter x Hunter (19).srt (18m51s)",
        },
    )

    def morph_tokenizer(text: str):
        if text == "くたばって":
            return (
                MorphToken(surface="くたばっ", pos="動詞", lemma="くたばる", reading="クタバッ"),
                MorphToken(surface="て", pos="助詞", lemma="て", reading="テ"),
            )
        return ()

    plan = build_plan(
        [target],
        EXPR_REPAIR_CFG,
        scope_note_ids=[target.note_id],
        morph_tokenizer=morph_tokenizer,
    )
    rows = expression_rows(plan)
    assert len(rows) == 1
    write = rows[0]
    assert write.op == OP_REPAIR_EXPRESSION
    assert write.old_value == "くたばって"
    assert write.new_value == "くたばる"
    assert write.default_checked
    assert "expression-repaired-from-furigana" in write.badges
    assert "expression-normalized-to-lemma" in write.badges


def test_expression_repair_refuses_kana_only_inflection_without_morphological_proof():
    target = rec(
        1744752396377,
        {
            **BASE,
            "Expression": "くたばって",
            "reading": "くたばる",
            "furigana": "くたばる",
            "Sentence": "そんなことで<b>くたばって</b>",
        },
    )
    plan = build_plan(
        [target],
        EXPR_REPAIR_CFG,
        scope_note_ids=[target.note_id],
        morph_tokenizer=lambda _text: (),
    )
    assert expression_rows(plan) == []


def test_expression_repair_refuses_a_kana_preference_spelling():
    # The dictionary writes 気づき; the mined 気付き is a valid spelling, so
    # dropping kanji is not a completion — reported, never rewritten.
    target = rec(
        23,
        {
            **BASE,
            "Expression": "気付き",
            "reading": "きづき",
            "furigana": "気[き]づき",
            "Sentence": "小さな<b>気付き</b>を大切に",
            "Sentence (furigana)": "小[ちい]さな気[き]づきを大[たい]切[せつ]に",
            "Sentence Audio": "[sound:c.mp3]",
            "Picture": '<img src="r.webp">',
            "Translation": "a small realization",
            "Source": "show (1m03s)",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[23])
    assert expression_rows(plan) == []
    assert plan.reasons == {23: "expression-repair-not-a-kanji-completion"}


def test_expression_repair_refuses_a_different_kanji_homophone():
    # 美味い and 上手い both read うまい but mean different things; the
    # furigana alone cannot decide, so the card is reported (rule 5).
    target = rec(
        24,
        {
            **BASE,
            "Expression": "美味い",
            "reading": "うまい",
            "furigana": "上手[うま]い",
            "Sentence": "この店の料理は<b>美味い</b>",
            "Sentence (furigana)": "この店[みせ]の料理[りょうり]は美[う]味[ま]い",
            "Sentence Audio": "[sound:d.mp3]",
            "Picture": '<img src="s.webp">',
            "Translation": "this restaurant's food is delicious",
            "Source": "show (1m04s)",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[24])
    assert expression_rows(plan) == []
    assert plan.reasons == {24: "expression-repair-not-a-kanji-completion"}


def test_expression_repair_ignores_html_ruby_furigana():
    # An HTML-ruby furigana is an unusable oracle (its <rt> text would
    # corrupt the base), so the card is treated like a furigana-less one:
    # silent, not a reason.
    target = rec(
        25,
        {
            **BASE,
            "Expression": "温める",
            "reading": "あたためる",
            "furigana": "<ruby>温<rt>あたた</rt></ruby>める",
            "Sentence": "キンタマを<b>温めたら</b>ダメ",
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[25])
    assert expression_rows(plan) == []
    assert plan.warnings == []


def test_expression_repair_is_deferred_while_word_writes_are_queued():
    # F2 risk 4: a word-level fill (e.g. Frequency) is sourced from the old
    # spelling's word group; the rewrite must not land in the same run. The
    # next pass, with the word field filled, picks the rewrite up.
    sibling = rec(
        7,
        {
            **BASE,
            "Expression": "ひと握り",
            "reading": "ひとにぎり",
            "furigana": "一握[ひとにぎ]り",
            "Frequency": "14200",
        },
    )
    target = rec(
        8,
        {
            **BASE,
            "Expression": "ひと握り",
            "reading": "ひとにぎり",
            "furigana": "一握[ひとにぎ]り",
            "Sentence": "ほんの<b>ひと握り</b>の怪物たち",
            "Frequency": "",
        },
    )
    plan = build_plan([sibling, target], EXPR_REPAIR_CFG, scope_note_ids=[8])
    assert any(w.field == "Frequency" for w in plan.writes)  # the word tier ran
    assert expression_rows(plan) == []


def test_expression_repair_runs_alongside_non_word_writes():
    # Bold markup and scene media do not depend on the word group: the
    # rewrite is not deferred for them.
    target = rec(
        9,
        {
            **HITONIGIRI.fields,
            "Sentence": "ほんのひと握りの怪物たち",  # no bold → bold repair too
        },
    )
    plan = build_plan([target], EXPR_REPAIR_CFG, scope_note_ids=[9])
    assert expression_rows(plan)
    assert any(w.op == OP_BOLD_CLOZE_WORD for w in plan.writes)


_ZHENGDAO_CHILD = {
    "Expression": "正道",
    "reading": "せいどう",
    "furigana": "正[せい]道[どう]",
    "Sentence": "兄(オレ)が正道を歩んだのなら",
    "Sentence Audio": "",
    "Picture": "",
    # The real 正道 card's Source has no mining timestamp, so the moment-group
    # path does not apply and the scene matcher runs (as it does live).
    "Source": "[Judas] JUJUTSU KAISEN - S03E02",
    "cloze-prefix": "",
    "cloze-body": "正道",
    "cloze-suffix": "",
}


def test_a_dictionary_word_recording_is_not_scene_audio():
    # A parent whose Sentence Audio is a dictionary pack's word recording is a
    # word card, not a scene: its recording is never copied onto a child's
    # scene fields.
    child = rec(1, dict(_ZHENGDAO_CHILD))
    word_card = rec(
        2,
        {
            "Expression": "出来",
            "reading": "でき",
            "Sentence": "兄(オレ)が正道を歩んだのなら 弟は 後をついてくればいい",
            "Sentence Audio": " [sound:yomitan_audio_abc.ogg] ",
            "Picture": '<img src="dictionary_pack.jpg">',
            "Source": "[Judas] JUJUTSU KAISEN - S03E02",
            "cloze-prefix": "",
            "cloze-body": "出来",
            "cloze-suffix": "",
        },
    )
    plan = build_plan([child, word_card], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence Audio"]


def test_a_jidoujisho_clip_is_scene_audio_and_completes_the_card():
    # jidoujisho-* is Jidoujisho's video-player clip export — the scene's own
    # audio/picture, not a dictionary recording (verified on the configured
    # deck: all 683 such files appear only in Sentence Audio, never in Word
    # Audio). The 正道 card is completed from it: the two-line word fragment
    # is replaced by the parent's whole nine-line scene (the word bolded), and
    # the clip and picture come along in the same run.
    child = rec(1, dict(_ZHENGDAO_CHILD))
    scene_parent = rec(
        2,
        {
            "Expression": "出来",
            "reading": "でき",
            "Sentence": (
                "デキがよかろうと<br>悪かろうと<br>兄は 弟の手本なんだ<br>兄(オレ)が"
                "<br>道を誤ったのなら<br>弟は その道を<br>避ければいい"
                "<br>兄(オレ)が正道を歩んだのなら<br>弟は 後をついてくればいい"
            ),
            "Sentence Audio": " [sound:jidoujisho-20260208T104227_6236629731955619868.mp3] ",
            "Picture": '<img src="jidoujisho-20260208T104227_653.jpg">',
            "Source": "[Judas] JUJUTSU KAISEN - S03E02",
            "cloze-prefix": "",
            "cloze-body": "出来",
            "cloze-suffix": "",
        },
        tags=("asbplayer",),
    )
    plan = build_plan([child, scene_parent], CFG, scope_note_ids=[1])
    rows = {(w.field, w.op): w for w in plan.writes if w.note_id == 1}
    expansion = rows[("Sentence", OP_EXPAND_SENTENCE)]
    assert expansion.default_checked
    assert "<b>正道</b>" in expansion.new_value
    assert "デキがよかろうと" in expansion.new_value
    assert "fragment-kept-in-scene" in expansion.badges
    audio = rows[("Sentence Audio", OP_FILL)]
    assert audio.default_checked and "jidoujisho" in audio.new_value
    assert rows[("Picture", OP_FILL)].default_checked


def test_recovery_is_refused_when_the_word_is_present_in_katakana():
    # 自閉症すぺくとらむ: the Expression is kana, the sentence has katakana —
    # the word IS present, so the sentence is not a mis-mine and must not be
    # replaced by another scene that merely mentions the phrase.
    target = rec(
        1,
        {
            "Expression": "自閉症すぺくとらむ",
            "reading": "じへいしょうすぺくとらむ",
            "furigana": "自[じ]閉[へい]症[しょう]すぺくとらむ",
            "Sentence": (
                "深也くんは<br>自閉症スペクトラムでありながら"
                "<br>その立体造形に類いまれなる才能を持ち"
            ),
            "Sentence Audio": "",
            "Picture": "",
            "Source": "Show.mp4 (15m20s)",
            "cloze-prefix": "",
            "cloze-body": "自閉症スペクトラム",
            "cloze-suffix": "でありながら",
        },
    )
    other = rec(
        2,
        {
            "Expression": "親御",
            "reading": "おやご",
            "Sentence": "自閉症スペクトラムの子供を持つ 親御さんは つい自分を責めてしまいます",
            "Sentence Audio": " [sound:asbp_x.webm] ",
            "Picture": '<img src="asbp_x.jpg">',
            "Source": "Show.mp4 (12m00s)",
            "cloze-prefix": "",
            "cloze-body": "親御",
            "cloze-suffix": "",
        },
    )
    third = rec(
        3,
        {
            "Expression": "授乳",
            "reading": "じゅにゅう",
            "Sentence": (
                "自閉症スペクトラムの子供を持つ 親御さんは つい自分を責めてしまいます 授乳中"
            ),
            "Sentence Audio": " [sound:asbp_y.webm] ",
            "Picture": '<img src="asbp_y.jpg">',
            "Source": "Show.mp4 (12m10s)",
            "cloze-prefix": "",
            "cloze-body": "授乳",
            "cloze-suffix": "",
        },
    )
    plan = build_plan([target, other, third], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if "recovered-sentence" in w.badges]


def test_card_with_existing_audio_is_never_overwritten_by_moment_group():
    # A card that already carries its own Sentence Audio is a scene unit in its
    # own right (QUALITY Q-D16) — neither its sentence nor its audio may ever
    # be overwritten by a neighbouring card mined at the same moment.
    target = rec(
        1,
        {
            "Expression": "自負",
            "reading": "じふ",
            "Sentence": "本日は皆さんに研究に関してお願いがあります。自負しております。",
            "Sentence Audio": " [sound:asbp_dr._rintaro_episode_7__1_901356_x830iyzy.webm] ",
            "Source": "Dr. Rintaro Episode 7 (1).mp4 (15m01s)",
            "cloze-body": "自負",
        },
    )
    mate = rec(
        2,
        {
            "Expression": "別の言葉",
            "Sentence": "全く別の文です。",
            "Sentence Audio": " [sound:asbp_show_other.webm] ",
            "Source": "Dr. Rintaro Episode 7 (1).mp4 (15m01s)",
            "cloze-body": "別の言葉",
        },
    )
    plan = build_plan([target, mate], CFG, scope_note_ids=[1])
    assert not [
        w for w in plan.writes if w.note_id == 1 and w.field in ("Sentence", "Sentence Audio")
    ]


def test_sentence_audio_is_strictly_fill_only_never_overwritten():
    # QUALITY Q-D1: Fills only touch empty fields. An existing, non-empty
    # Sentence Audio must never be overwritten even if neighbouring cards agree
    # on a different clip.
    target = rec(
        1,
        {
            "Expression": "単語",
            "Sentence": "共通の文です。",
            "Sentence Audio": " [sound:clip_a.webm] ",
            "Source": "Video.mp4 (10m00s)",
            "cloze-body": "単語",
        },
    )
    mates = [
        rec(
            i,
            {
                "Expression": f"単語{i}",
                "Sentence": "共通の文です。",
                "Sentence Audio": " [sound:clip_b.webm] ",
                "Source": "Video.mp4 (10m00s)",
                "cloze-body": f"単語{i}",
            },
        )
        for i in (2, 3, 4)
    ]
    plan = build_plan([target, *mates], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence Audio"]


def test_word_recovery_never_overwrites_card_that_owns_sentence_audio():
    # A card with its own Sentence Audio and an inflected spelling (読め) is a
    # complete scene unit even when Translation is empty (Q-D16); same-episode
    # cards mentioning 読む in another scene must never overwrite its Sentence.
    target = rec(
        1,
        {
            "Expression": "読む",
            "reading": "よむ",
            "furigana": "読[よ]む",
            "Sentence": "この本を<b>読め</b>と言われた。",
            "Sentence Audio": " [sound:scene_15m01s.webm] ",
            "Picture": '<img src="scene_15m01s.jpg">',
            "Translation": "",
            "Source": "Show.mp4 (15m01s)",
            "cloze-body": "",
        },
    )
    other1 = rec(
        2,
        {
            "Expression": "趣味",
            "Sentence": "毎日新聞を読むのが私の<b>趣味</b>です。",
            "Sentence Audio": " [sound:scene_20m00s.webm] ",
            "Picture": '<img src="scene_20m00s.jpg">',
            "Source": "Show.mp4 (20m00s)",
            "cloze-body": "趣味",
        },
    )
    other2 = rec(
        3,
        {
            "Expression": "新聞",
            "Sentence": "毎日<b>新聞</b>を読むのが私の趣味です。",
            "Sentence Audio": " [sound:scene_20m00s.webm] ",
            "Picture": '<img src="scene_20m00s.jpg">',
            "Source": "Show.mp4 (20m00s)",
            "cloze-body": "新聞",
        },
    )
    plan = build_plan([target, other1, other2], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]


def test_word_recovery_skips_junk_sources_and_cleans_recovered_sentence():
    # Q-D8 + Q-A2: recovered scene sentences strip configured noise in the same
    # write, and placeholder/separator values in scene fill fields are ignored.
    target = rec(
        1,
        {
            "Expression": "類い希",
            "reading": "たぐいまれ",
            "furigana": "類[たぐ]い 希[まれ]",
            "Sentence": "関係のない文です。",
            "Sentence Audio": "",
            "Picture": "",
            "Translation": "",
            "Sentence (furigana)": "",
            "Source": "Show.mp4 (15m01s)",
            "cloze-body": "類い希",
        },
    )
    shared_ruby = (
        "その 立体[りったい] 造形[ぞうけい]に<br> 類[たぐ]いまれなる 才能[さいのう]を 持[も]ち➡"
    )
    s1 = rec(
        2,
        {
            "Expression": "造形",
            "Sentence": "その立体<b>造形</b>に<br>類いまれなる才能を持ち➡",
            "Sentence (furigana)": shared_ruby,
            "Sentence Audio": " [sound:a.webm] ",
            "Picture": '<img src="a.jpg">',
            "Translation": "<hr>",
            "Source": "Show.mp4 (15m20s)",
            "cloze-body": "造形",
        },
    )
    s2 = rec(
        3,
        {
            "Expression": "才能",
            "Sentence": "その立体造形に<br>類いまれなる<b>才能</b>を持ち➡",
            "Sentence (furigana)": shared_ruby,
            "Sentence Audio": " [sound:a.webm] ",
            "Picture": '<img src="a.jpg">',
            "Translation": "<hr>",
            "Source": "Show.mp4 (15m20s)",
            "cloze-body": "才能",
        },
    )
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows"]}
    plan = build_plan([target, s1, s2], cfg, scope_note_ids=[1])
    by_field = {w.field: w for w in plan.writes if w.note_id == 1}
    assert "➡" not in by_field["Sentence"].new_value
    assert "expanded-strip-arrows" in by_field["Sentence"].badges
    assert "Sentence (furigana)" in by_field
    assert "➡" not in by_field["Sentence (furigana)"].new_value
    assert "Translation" not in by_field  # <hr> is junk, never copied


def test_existing_bold_normalization_strips_noise_and_respects_guards():
    # Moving a foreign bold must also strip tail arrows in one pass, and must
    # never place a new bold via a 2-kana reading or a clause-like Expression.
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows"]}
    card = rec(
        1,
        {
            "Expression": "診察",
            "reading": "しんさつ",
            "furigana": "診察[しんさつ]",
            "cloze-body": "診察",
            "Sentence": "<b>至急</b> 先生は今 診察中ですので➡",
        },
    )
    plan = build_plan([card], cfg, scope_note_ids=[1])
    rows = [w for w in plan.writes if w.field == "Sentence"]
    assert len(rows) == 1
    assert rows[0].new_value == "至急 先生は今 <b>診察</b>中ですので"
    assert "strip-arrows" in rows[0].badges

    short_reading = rec(
        2,
        {
            "Expression": "為る",
            "reading": "する",
            "furigana": "",
            "cloze-body": "",
            "Sentence": "<b>それ</b>をするつもりです。",
        },
    )
    assert not build_plan([short_reading], cfg, scope_note_ids=[2]).writes

    clause_expr = rec(
        3,
        {
            "Expression": "漢字は読めるようになりたいかな",
            "reading": "",
            "furigana": "",
            "cloze-body": "",
            "Sentence": "<b>別の語</b> 漢字は読めるようになりたいかな",
        },
    )
    assert not build_plan([clause_expr], cfg, scope_note_ids=[3]).writes


def test_existing_complex_bold_markup_is_not_double_wrapped():
    # Nested HTML inside <b> or <strong> tags is left untouched rather than
    # wrapping a second <b> that would fail post-write verification.
    card = rec(
        1,
        {
            "Expression": "診察",
            "reading": "しんさつ",
            "cloze-body": "診察",
            "Sentence": "<b>至急<br>連絡</b> 先生は今 診察中ですので",
        },
    )
    plan = build_plan([card], CFG, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.op == OP_BOLD_CLOZE_WORD]


def test_demoted_completion_keeps_guard_visible_and_cleans_fragment_ruby_arrows():
    # If furigana regeneration fails on a completion that needed a rebuilt ruby,
    # the completion is demoted with `stale-fragment-furigana-risk` kept visible
    # on Sentence (never silently replaced), while subtitle arrows in the kept
    # fragment ruby are still cleaned.
    child = rec(
        1,
        {
            **_ZHENGDAO_CHILD,
            "Sentence": "兄(オレ)が<b>正道</b>を歩んだのなら",
            "Sentence (furigana)": "兄[あに](オレ)が 正道[せいどう]を 歩[あゆ]んだのなら➡",
        },
    )
    parent = rec(
        2,
        {
            "Expression": "出来",
            "reading": "でき",
            "Sentence": "兄(オレ)が正道を歩んだのなら 弟は 後をついてくればいい",
            "Sentence Audio": " [sound:asbp_x.webm] ",
            "Picture": '<img src="asbp_x.jpeg">',
            "Source": "[Judas] JUJUTSU KAISEN - S03E02",
            "Sentence (furigana)": "",
            "cloze-body": "出来",
        },
    )
    cfg = {
        **CFG,
        "batch_regenerate_furigana": True,
        "sentence_repair_rules": ["strip-arrows"],
    }
    plan = build_plan([child, parent], cfg, scope_note_ids=[1], furigana_generator=lambda _s: "")
    expansion = next(w for w in plan.writes if w.note_id == 1 and w.op == OP_EXPAND_SENTENCE)
    assert not expansion.default_checked
    assert "stale-fragment-furigana-risk" in expansion.badges
    checked = {(w.field, w.op): w for w in plan.writes if w.note_id == 1 and w.default_checked}
    assert ("Sentence (furigana)", OP_REPAIR_SENTENCE) in checked
    assert "➡" not in checked[("Sentence (furigana)", OP_REPAIR_SENTENCE)].new_value


def test_fragment_ruby_arrow_does_not_block_furigana_regeneration_on_expansion():
    # When a card expands to the full scene and its old fragment ruby carries a
    # tail arrow, ruby noise-repair must not claim FURIGANA_FIELD with the old
    # fragment and block furigana regeneration for the expanded sentence.
    child = rec(
        1,
        {
            **_ZHENGDAO_CHILD,
            "Sentence (furigana)": "兄[あに](オレ)が 正道[せいどう]を 歩[あゆ]んだのなら➡",
        },
    )
    parent = rec(
        2,
        {
            "Expression": "出来",
            "reading": "でき",
            "Sentence": "兄(オレ)が正道を歩んだのなら 弟は 後をついてくればいい",
            "Sentence Audio": " [sound:asbp_x.webm] ",
            "Picture": '<img src="asbp_x.jpeg">',
            "Source": "[Judas] JUJUTSU KAISEN - S03E02",
            "Sentence (furigana)": "",
            "cloze-body": "出来",
        },
    )
    cfg = {
        **CFG,
        "batch_regenerate_furigana": True,
        "sentence_repair_rules": ["strip-arrows"],
    }
    plan = build_plan([child, parent], cfg, scope_note_ids=[1], furigana_generator=lambda s: s)
    checked = {(w.field, w.op): w for w in plan.writes if w.note_id == 1 and w.default_checked}
    assert ("Sentence", OP_EXPAND_SENTENCE) in checked
    assert ("Sentence (furigana)", OP_REGENERATE_FURIGANA) in checked


def test_missing_image_alongside_valid_sound_still_drops_fill():
    parent_f = dict(PARENT.fields)
    parent_f["Picture"] = '[sound:ok.webm] <img src="missing.jpeg">'
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    plan = build_plan(
        [p, CHILD],
        CFG,
        scope_note_ids=[CHILD.note_id],
        media_exists=lambda name: name != "missing.jpeg",
    )
    assert not [w for w in plan.writes if w.note_id == CHILD.note_id and w.field == "Picture"]


def test_config_field_and_autocheck_overrides_are_respected():
    parent_f = dict(PARENT.fields)
    parent_f["Translation"] = "The doctor is in an examination."
    parent_f["Notes"] = "polite context"
    p = rec(PARENT.note_id, parent_f, tags=("asbplayer", "yomitan"))
    cfg = {
        **CFG,
        "translation_autocheck": False,
        "notes_autocheck": True,
        "never_copy_fields": ["Picture"],
        "scene_replace_fields": ["Sentence"],  # Source replacement switched off
    }
    plan = build_plan([p, CHILD], cfg, scope_note_ids=[CHILD.note_id])
    by_field = {w.field: w for w in plan.writes if w.note_id == CHILD.note_id}
    assert "Picture" not in by_field
    assert "Source" not in by_field
    assert by_field["Translation"].default_checked is False
    assert by_field["Notes"].default_checked is True


def test_scene_fill_empty_source():
    parent = scene(1, "あしたの朝刊の見出しはこうニャ！", source="Show.mp4 (10m00s)")
    child = scene(2, "あしたの朝刊の見出しはこうニャ！", source="")
    plan = build_plan([parent, child], CFG, scope_note_ids=[2])
    src_write = next((w for w in plan.writes if w.field == "Source"), None)
    assert src_write is not None
    assert src_write.op == OP_FILL
    assert src_write.old_value == ""
    assert src_write.new_value == "Show.mp4 (10m00s)"
    assert "fills-empty-source" in src_write.badges


def test_bold_repair_recognizes_inflected_span_with_morph_tokenizer():
    # Issue #1: 淀む (reading よどむ) with existing bold around よどん
    target = rec(
        1793400721969,
        {
            "Expression": "淀む",
            "reading": "よどむ",
            "Sentence": "それもひどく<b>よどん</b>だ水脈をかきまぜてしまうようなことだった。",
        },
    )

    def mock_tok(text: str):
        return [
            MorphToken("それ", "名詞", "それ", "ソレ"),
            MorphToken("も", "助詞", "も", "モ"),
            MorphToken("ひどく", "形容詞", "ひどい", "ヒドク"),
            MorphToken("よどん", "動詞", "よどむ", "ヨドン"),
            MorphToken("だ", "助動詞", "だ", "ダ"),
        ]

    plan = build_plan([target], CFG, scope_note_ids=[target.note_id], morph_tokenizer=mock_tok)
    # Recognized as already bolded; no write generated, no missing bold reported
    assert not [w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"]
    assert not any("no bold in Sentence" in w for w in plan.warnings)


def test_bold_repair_already_correct_on_te_ru_progressive_is_noop():
    # Issue #33: note 1737389630752, Expression 演じる (reading えんじる,
    # furigana 演[えん]じる), Sentence bolds the inflected tested word
    # <b>演じてる</b> and also contains an unbolded 演じる later. The bundled
    # MeCab tokenizes 演じてる as 演じ(動詞, lemma 演じる) + てる(動詞, lemma てる);
    # an already-correct single bold on the tested word must not be moved.
    target = rec(
        1737389630752,
        {
            "Expression": "演じる",
            "reading": "えんじる",
            "furigana": "演[えん]じる",
            "cloze-body": "",
            "Sentence": (
                "人のこと 言えないけど<br>"
                "俺は <b>演じてる</b>｡<br>"
                "人に好かれたい…<br>"
                "そしたら<br>"
                "演じるのが 少し楽になった｡"
            ),
        },
    )

    def mock_tok(text: str):
        # Faithful to the observed Japanese Support bundled-MeCab output.
        if text == "演じてる":
            return [
                MorphToken("演じ", "動詞", "演じる", "エンジ"),
                MorphToken("てる", "動詞", "てる", "テル"),
            ]
        return []

    plan = build_plan([target], CFG, scope_note_ids=[target.note_id], morph_tokenizer=mock_tok)
    sentence_writes = [
        w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"
    ]
    assert not sentence_writes, sentence_writes
    assert not any("no bold in Sentence" in w for w in plan.warnings)

    # Fixpoint (Q-A2): second pass writes nothing.
    plan2 = build_plan([target], CFG, scope_note_ids=[target.note_id], morph_tokenizer=mock_tok)
    assert not [w for w in plan2.writes if w.note_id == target.note_id and w.field == "Sentence"]


def test_bold_repair_places_inflected_bold_with_morph_tokenizer():
    # 読む (reading よむ) in "本を読め。" -> "本を<b>読め</b>。"
    target = rec(
        1,
        {
            "Expression": "読む",
            "reading": "よむ",
            "Sentence": "本を読め。",
        },
    )

    def mock_tok(text: str):
        return [
            MorphToken("本", "名詞", "本", "ホン"),
            MorphToken("を", "助詞", "を", "ヲ"),
            MorphToken("読め", "動詞", "読む", "ヨメ"),
            MorphToken("。", "記号", "。", "。"),
        ]

    plan = build_plan([target], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    writes = [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert len(writes) == 1
    assert writes[0].op == OP_BOLD_CLOZE_WORD
    assert writes[0].new_value == "本を<b>読め</b>。"
    assert "bold-added-to-inflected-form" in writes[0].badges

    # Verify idempotence on second pass
    target_pass2 = rec(1, {**target.fields, "Sentence": writes[0].new_value})
    plan2 = build_plan([target_pass2], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    assert not [w for w in plan2.writes if w.note_id == 1 and w.field == "Sentence"]


def test_bold_repair_already_correct_on_uncontracted_progressive_is_noop():
    # Note 1746128230158 (Expression 磨く): Sentence bolds the inflected
    # tested word <b>磨いていた</b> and also contains an unbolded 磨く later.
    # The bundled MeCab tokenizes 磨いていた as 磨い(動詞, lemma 磨く) +
    # て(助詞) + い(動詞, lemma いる) + た(助動詞) — the uncontracted
    # spelling of the てる progressive pinned above, which the auxiliary
    # tail must recognize identically, or the correct bold is moved and
    # the Reviewer button is drawn on the front (Q-A12).
    target = rec(
        1746128230158,
        {
            "Expression": "磨く",
            "reading": "みがく",
            "furigana": "磨[みが]く",
            "cloze-body": "",
            "Sentence": (
                "歯ブラシも近くに落ちていました<br>"
                "つまり 被害者は撃たれる前に<br>"
                "歯を<b>磨いていた</b>んです<br>"
                "歯ぐらい誰だって磨くでしょ"
            ),
        },
    )

    def mock_tok(text: str):
        # Faithful to the observed Japanese Support bundled-MeCab output.
        if text == "磨いていた":
            return [
                MorphToken("磨い", "動詞", "磨く", "ミガイ"),
                MorphToken("て", "助詞", "て", "テ"),
                MorphToken("い", "動詞", "いる", "イ"),
                MorphToken("た", "助動詞", "た", "タ"),
            ]
        return []

    plan = build_plan([target], CFG, scope_note_ids=[target.note_id], morph_tokenizer=mock_tok)
    sentence_writes = [
        w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"
    ]
    assert not sentence_writes, sentence_writes
    assert not any("no bold in Sentence" in w for w in plan.warnings)


def test_bold_repair_already_correct_on_conditional_ba_is_noop():
    # Owner report 2026-12-27: Expression 思う was hand-bolded in its
    # conditional form <b>思えば</b>, and the sentence also contains an
    # unbolded とも思う later. The bundled MeCab tokenizes 思えば as
    # 思え(動詞, lemma 思う) + ば(助詞); ば was not an auxiliary tail, so
    # the correct bold was judged foreign and moved onto the later 思う.
    target = rec(
        1,
        {
            "Expression": "思う",
            "reading": "おもう",
            "furigana": "思[おも]う",
            "cloze-body": "",
            "Sentence": "今 <b>思えば</b>しかたなかったことかな とも思う",
        },
    )

    def mock_tok(text: str):
        # Faithful to the observed Japanese Support bundled-MeCab output.
        if text == "思えば":
            return [
                MorphToken("思え", "動詞", "思う", "オモエ"),
                MorphToken("ば", "助詞", "ば", "バ"),
            ]
        return []

    plan = build_plan([target], CFG, scope_note_ids=[target.note_id], morph_tokenizer=mock_tok)
    sentence_writes = [
        w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence"
    ]
    assert not sentence_writes, sentence_writes
    assert not any("no bold in Sentence" in w for w in plan.warnings)


def test_morph_auxiliary_tail_accepts_uncontracted_and_aspectual_forms():
    # One auxiliary-tail definition for every morph consumer: the
    # uncontracted progressive/resultative (て+いる, て+ある) and the
    # other aspectual auxiliaries are grammatical tails, while a
    # following content verb still proves the span runs past the word.
    by_span = {
        "読んでいる": [
            MorphToken("読ん", "動詞", "読む", "ヨン"),
            MorphToken("で", "助詞", "で", "デ"),
            MorphToken("いる", "動詞", "いる", "イル"),
        ],
        "書いてある": [
            MorphToken("書い", "動詞", "書く", "カイ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("ある", "動詞", "ある", "アル"),
        ],
        "してしまう": [
            MorphToken("し", "動詞", "する", "シ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("しまう", "動詞", "しまう", "シマウ"),
        ],
        "食べてみる": [
            MorphToken("食べ", "動詞", "食べる", "タベ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("みる", "動詞", "みる", "ミル"),
        ],
        "持ってくる": [
            MorphToken("持っ", "動詞", "持つ", "モッ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("くる", "動詞", "くる", "クル"),
        ],
        "しておく": [
            MorphToken("し", "動詞", "する", "シ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("おく", "動詞", "おく", "オク"),
        ],
        "読んでる": [
            MorphToken("読ん", "動詞", "読む", "ヨン"),
            MorphToken("でる", "動詞", "でる", "デル"),
        ],
        "思えば": [
            MorphToken("思え", "動詞", "思う", "オモエ"),
            MorphToken("ば", "助詞", "ば", "バ"),
        ],
        "行かなければ": [
            MorphToken("行か", "動詞", "行く", "イカ"),
            MorphToken("なけれ", "助動詞", "ない", "ナケレ"),
            MorphToken("ば", "助詞", "ば", "バ"),
        ],
        "高ければ": [
            MorphToken("高けれ", "形容詞", "高い", "タカケレ"),
            MorphToken("ば", "助詞", "ば", "バ"),
        ],
        "磨いて寝る": [
            MorphToken("磨い", "動詞", "磨く", "ミガイ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("寝る", "動詞", "寝る", "ネル"),
        ],
        "思うと": [
            MorphToken("思う", "動詞", "思う", "オモウ"),
            MorphToken("と", "助詞", "と", "ト"),
        ],
    }

    def mock_tok(text: str):
        return by_span.get(text, [])

    assert _is_morph_match("読んでいる", "読む", "よむ", mock_tok)
    assert _is_morph_match("書いてある", "書く", "かく", mock_tok)
    assert _is_morph_match("してしまう", "する", "する", mock_tok)
    assert _is_morph_match("食べてみる", "食べる", "たべる", mock_tok)
    assert _is_morph_match("持ってくる", "持つ", "もつ", mock_tok)
    assert _is_morph_match("しておく", "する", "する", mock_tok)
    assert _is_morph_match("読んでる", "読む", "よむ", mock_tok)
    # Conditional ば is MeCab-split off the stem as 助詞 (思え+ば); it is
    # part of the inflected form, not a following content word.
    assert _is_morph_match("思えば", "思う", "おもう", mock_tok)
    assert _is_morph_match("行かなければ", "行く", "いく", mock_tok)
    assert _is_morph_match("高ければ", "高い", "たかい", mock_tok)
    assert not _is_morph_match("磨いて寝る", "磨く", "みがく", mock_tok)
    # Non-auxiliary particle (quoting/conditional と) is NOT consumed into the span.
    assert not _is_morph_match("思うと", "思う", "おもう", mock_tok)


def test_existing_bold_anchor_accepts_uncontracted_progressive_span():
    # The anchor consumer shares the same auxiliary-tail definition: an
    # already-bolded 磨いていた ports intact instead of being rejected
    # as a foreign span (note 1746128230158).
    target = rec(
        1746128230158,
        {
            "Expression": "磨く",
            "reading": "みがく",
            "furigana": "磨[みが]く",
            "cloze-body": "",
            "Sentence": "歯を<b>磨いていた</b>んです",
        },
    )

    def mock_tok(text: str):
        if text == "磨いていた":
            return [
                MorphToken("磨い", "動詞", "磨く", "ミガイ"),
                MorphToken("て", "助詞", "て", "テ"),
                MorphToken("い", "動詞", "いる", "イ"),
                MorphToken("た", "助動詞", "た", "タ"),
            ]
        return []

    parent_sentence = "歯を磨いていたんです。歯ぐらい誰だって磨くでしょ"
    assert _existing_bold_anchor(target, parent_sentence, mock_tok) == "磨いていた"


def test_bold_repair_places_full_uncontracted_progressive_surface():
    # Tier 5 consumes the whole auxiliary tail: 読んでいる bolds entire,
    # not the stem alone (本を<b>読ん</b>でいる before the unification).
    target = rec(
        1,
        {
            "Expression": "読む",
            "reading": "よむ",
            "Sentence": "本を読んでいる。",
        },
    )

    def mock_tok(text: str):
        return [
            MorphToken("本", "名詞", "本", "ホン"),
            MorphToken("を", "助詞", "を", "ヲ"),
            MorphToken("読ん", "動詞", "読む", "ヨン"),
            MorphToken("で", "助詞", "で", "デ"),
            MorphToken("いる", "動詞", "いる", "イル"),
            MorphToken("。", "記号", "。", "。"),
        ]

    plan = build_plan([target], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    writes = [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert len(writes) == 1
    assert writes[0].op == OP_BOLD_CLOZE_WORD
    assert writes[0].new_value == "本を<b>読んでいる</b>。"
    assert "bold-added-to-inflected-form" in writes[0].badges


def test_bold_repair_places_full_conditional_ba_surface():
    # Tier 5 consumes the conditional ば tail too: 読めば bolds entire,
    # not the bare stem alone (本を<b>読め</b>ばいい before the fix).
    target = rec(
        1,
        {
            "Expression": "読む",
            "reading": "よむ",
            "Sentence": "本を読めばいい。",
        },
    )

    def mock_tok(text: str):
        if text in ("本を読めばいい.", "本を読めばいい。"):
            return [
                MorphToken("本", "名詞", "本", "ホン"),
                MorphToken("を", "助詞", "を", "ヲ"),
                MorphToken("読め", "動詞", "読む", "ヨメ"),
                MorphToken("ば", "助詞", "ば", "バ"),
                MorphToken("いい", "形容詞", "いい", "イイ"),
                MorphToken("。", "記号", "。", "。"),
            ]
        if text == "読めば":
            return [
                MorphToken("読め", "動詞", "読む", "ヨメ"),
                MorphToken("ば", "助詞", "ば", "バ"),
            ]
        return []

    plan = build_plan([target], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    writes = [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert len(writes) == 1
    assert writes[0].op == OP_BOLD_CLOZE_WORD
    assert writes[0].new_value == "本を<b>読めば</b>いい。"
    assert "bold-added-to-inflected-form" in writes[0].badges

    # Fixpoint (Q-A2): second pass writes nothing.
    target_pass2 = rec(1, {**target.fields, "Sentence": writes[0].new_value})
    plan2 = build_plan([target_pass2], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    assert not [w for w in plan2.writes if w.note_id == 1 and w.field == "Sentence"]


def _shikato_record(sentence: str) -> NoteRecord:
    # Note 1778943771977 (card 1778943771979): Expression 確と read しかと,
    # but the stored cloze-body runs one kanji into the next verb
    # (しかと引 from しかと引き受けた).
    return rec(
        1778943771977,
        {
            "Expression": "確と",
            "reading": "しかと",
            "furigana": " 確[しか]と",
            "cloze-prefix": "",
            "cloze-body": "しかと引",
            "cloze-suffix": "",
            "Sentence": sentence,
        },
    )


def test_bold_repair_does_not_extend_cloze_body_past_the_tested_word():
    # Tier 1 must not trust a cloze-body that strictly contains a spelling
    # of the tested word: bold the reading form instead (no tokenizer —
    # the orthographic guard protects headless runs too).
    target = _shikato_record("君のお願い しかと引き受けた。")
    write, reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert reason is None
    assert write is not None and write.op == OP_BOLD_CLOZE_WORD
    assert write.new_value == "君のお願い <b>しかと</b>引き受けた。"
    assert "bold-added-to-reading-form" in write.badges

    # Fixpoint (Q-A2): the corrected bold is recognized on a second pass.
    passed = rec(target.note_id, {**target.fields, "Sentence": write.new_value})
    again, _reason, _detail = _bold_repair_for(passed, (), morph_tokenizer=None)
    assert again is None


def test_bold_repair_overextended_cloze_body_with_morph_tokenizer():
    # MeCab splits しかと引 as the tested adverb + the next verb's stem:
    # the body is over-extended even though its first token matches.
    target = _shikato_record("君のお願い しかと引き受けた。")

    def mock_tok(text: str):
        if text == "しかと引":
            return [
                MorphToken("しかと", "副詞", "しかと", "シカト"),
                MorphToken("引", "動詞", "引き受ける", "ヒキ"),
            ]
        return []

    write, reason, _detail = _bold_repair_for(target, (), morph_tokenizer=mock_tok)
    assert reason is None
    assert write is not None
    assert write.new_value == "君のお願い <b>しかと</b>引き受けた。"


def test_bold_repair_retargets_bold_off_overextended_cloze_body():
    # An existing bold wrapping the over-extended body is not "already
    # correct": normalize it onto the tested word.
    target = _shikato_record("君のお願い <b>しかと引</b>き受けた。")
    write, _reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert write is not None
    assert write.new_value == "君のお願い <b>しかと</b>引き受けた。"


def test_bold_repair_reports_cloze_body_overextended_when_unprovable():
    # 読め方 tokenizes as the tested verb's stem + a following noun; no
    # lower tier can prove the bold span, so the body is reported, not used.
    target = rec(
        42,
        {
            "Expression": "読む",
            "reading": "よむ",
            "cloze-body": "読め方",
            "Sentence": "読め方次第です。",
        },
    )

    def mock_tok(text: str):
        if text == "読め方":
            return [
                MorphToken("読め", "動詞", "読む", "ヨメ"),
                MorphToken("方", "名詞", "方", "カタ"),
            ]
        return []

    write, reason, detail = _bold_repair_for(target, (), morph_tokenizer=mock_tok)
    assert write is None
    assert reason == "cloze-body-overextended"
    assert detail is not None and "読め方" in detail


def test_trusted_cloze_body_keeps_legitimate_surface_forms():
    from mining_fixer.plan import _trusted_cloze_body

    def trusted(fields, tok=None):
        return _trusted_cloze_body(rec(7, fields), morph_tokenizer=tok)

    # Inflected surface forms are the mined word as it appears: keep them.
    assert trusted({"Expression": "読む", "reading": "よむ", "cloze-body": "読め"}) == "読め"
    assert (
        trusted({"Expression": "増える", "reading": "ふえる", "cloze-body": "増えて"}) == "増えて"
    )
    assert trusted({"Expression": "診察", "reading": "しんさつ", "cloze-body": "診察"}) == "診察"
    # A compound the tokenizer splits internally is inconclusive, not
    # over-extended (the rejected token-count oracle's false refusal).
    assert (
        trusted(
            {"Expression": "響き渡る", "reading": "ひびきわたる", "cloze-body": "響き渡る"},
            tok=lambda _t: [
                MorphToken("響き", "名詞", "響く", "ヒビキ"),
                MorphToken("渡る", "動詞", "渡る", "ワタル"),
            ],
        )
        == "響き渡る"
    )
    # Stem + auxiliary tail (てる) is still the one tested word.
    assert (
        trusted(
            {"Expression": "演じる", "reading": "えんじる", "cloze-body": "演じてる"},
            tok=lambda _t: [
                MorphToken("演じ", "動詞", "演じる", "エンジ"),
                MorphToken("てる", "動詞", "てる", "テル"),
            ],
        )
        == "演じてる"
    )
    # Over-extended bodies are distrusted.
    assert trusted({"Expression": "確と", "reading": "しかと", "cloze-body": "しかと引"}) == ""
    assert trusted({"Expression": "勉強", "reading": "べんきょう", "cloze-body": "勉強する"}) == ""
    assert trusted({"Expression": "診察", "reading": "しんさつ", "cloze-body": "診察中"}) == ""


def test_placeable_bold_candidates_exclude_overextended_body():
    target = _shikato_record("君のお願い しかと引き受けた。")
    candidates = _placeable_bold_candidates(target)
    assert "しかと引" not in candidates
    assert "しかと" in candidates


def test_single_bold_does_not_wrap_overextended_body():
    value = _single_bold("君のお願い しかと引き受けた。", "しかと引", ("しかと", "確と"))
    assert value == "君のお願い <b>しかと</b>引き受けた。"


def test_expansion_anchor_skips_overextended_cloze_body():
    candidate = _shikato_record("君のお願い しかと引き受けた。")
    anchor = _expansion_anchor(candidate, "君のお願い しかと引き受けた。だが勝ってくれ。")
    assert anchor == "しかと"


def test_bold_issue_detection_flags_overextended_span_but_not_inflected():
    wrong = _shikato_record("君のお願い <b>しかと引</b>き受けた。")
    assert _bold_issue_detected(wrong, wrong.get("Sentence")) is True
    right = _shikato_record("君のお願い <b>しかと</b>引き受けた。")
    assert _bold_issue_detected(right, right.get("Sentence")) is False

    inflected = rec(
        9,
        {"Expression": "読む", "reading": "よむ", "Sentence": "本を<b>読め</b>。"},
    )
    assert _bold_issue_detected(inflected, inflected.get("Sentence")) is False


def test_bold_repair_keeps_legitimate_inflected_cloze_body():
    target = rec(
        11,
        {
            "Expression": "読む",
            "reading": "よむ",
            "cloze-body": "読め",
            "Sentence": "本を読め。",
        },
    )
    write, _reason, _detail = _bold_repair_for(target, (), morph_tokenizer=None)
    assert write is not None
    assert write.new_value == "本を<b>読め</b>。"
    assert "bold-added-to-cloze-word" in write.badges


def test_bold_repair_covers_full_inflected_verb_not_bare_stem():
    # Issue #11: When MeCab splits an inflected verb into stem + auxiliary
    # (襲う -> 襲わ + れる), Tier 5 must bold the entire inflected form
    # <b>襲われる</b> rather than the bare stem <b>襲わ</b>れる.
    target = rec(
        1,
        {
            "Expression": "襲う",
            "reading": "おそう",
            "Sentence": "鬼に襲われる前に逃げろ。",
        },
    )

    def mock_tok(text: str):
        if "襲われる" in text:
            return [
                MorphToken("鬼", "名詞", "鬼", "オニ"),
                MorphToken("に", "助詞", "に", "ニ"),
                MorphToken("襲わ", "動詞", "襲う", "オソワ"),
                MorphToken("れる", "動詞", "れる", "レル"),
                MorphToken("前", "名詞", "前", "マエ"),
                MorphToken("に", "助詞", "に", "ニ"),
                MorphToken("逃げろ", "動詞", "逃げる", "ニゲロ"),
                MorphToken("。", "記号", "。", "。"),
            ]
        if text == "襲われる":
            return [
                MorphToken("襲わ", "動詞", "襲う", "オソワ"),
                MorphToken("れる", "動詞", "れる", "レル"),
            ]
        return []

    plan = build_plan([target], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    writes = [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert len(writes) == 1
    assert writes[0].op == OP_BOLD_CLOZE_WORD
    assert writes[0].new_value == "鬼に<b>襲われる</b>前に逃げろ。"
    assert "bold-added-to-inflected-form" in writes[0].badges

    # Fixpoint (Q-A2): second pass recognizes <b>襲われる</b> and writes nothing
    target_pass2 = rec(1, {**target.fields, "Sentence": writes[0].new_value})
    plan2 = build_plan([target_pass2], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    assert not [w for w in plan2.writes if w.note_id == 1 and w.field == "Sentence"]


def test_bold_repair_covers_nominalized_adjective_span():
    # Issue #17: When MeCab splits a nominalized adjective (愚かしい -> 愚かし + さ),
    # Tier 5 must bold the full span <b>愚かしさ</b> rather than bare stem <b>愚かし</b>さ.
    target = rec(
        1,
        {
            "Expression": "愚かしい",
            "reading": "おろかしい",
            "Sentence": "殺される愚かしさ",
        },
    )

    def mock_tok(text: str):
        if text in ("殺される愚かしさ", "殺される<b>愚かしさ</b>"):
            return [
                MorphToken("殺さ", "動詞", "殺す", "コロサ"),
                MorphToken("れる", "動詞", "れる", "レル"),
                MorphToken("愚かし", "形容詞", "愚かしい", "オロカシ"),
                MorphToken("さ", "名詞", "さ", "サ"),
            ]
        if text == "愚かしさ":
            return [
                MorphToken("愚かし", "形容詞", "愚かしい", "オロカシ"),
                MorphToken("さ", "名詞", "さ", "サ"),
            ]
        if text == "愚かし":
            return [MorphToken("愚かし", "形容詞", "愚かしい", "オロカシ")]
        return []

    plan = build_plan([target], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    writes = [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert len(writes) == 1
    assert writes[0].op == OP_BOLD_CLOZE_WORD
    assert writes[0].new_value == "殺される<b>愚かしさ</b>"
    assert "bold-added-to-inflected-form" in writes[0].badges

    # Fixpoint (Q-A2): second pass recognizes <b>愚かしさ</b> and writes nothing
    target_pass2 = rec(1, {**target.fields, "Sentence": writes[0].new_value})
    plan2 = build_plan([target_pass2], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    assert not [w for w in plan2.writes if w.note_id == 1 and w.field == "Sentence"]


def test_bold_repair_refuses_ambiguous_multiple_inflections():
    # 行く occurs as two *distinct* inflected surfaces (行って and
    # 行った) in "早く行って、行ったおいで。" — several distinct
    # candidates stay cloze-word-ambiguous (Q-D3). The previous mock
    # tokenized the same surface 行って two ways (one token, then
    # 行っ+て), manufacturing distinctness from tokenization spelling;
    # a repeated *same* surface is not ambiguous and bolds the first
    # safe occurrence under the Q-D3 owner rule.
    target = rec(
        1,
        {
            "Expression": "行く",
            "reading": "いく",
            "Sentence": "早く行って、行ったおいで。",
        },
    )

    def mock_tok(text: str):
        return [
            MorphToken("早く", "副詞", "早く", "ハヤク"),
            MorphToken("行っ", "動詞", "行く", "イッ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("、", "記号", "、", "、"),
            MorphToken("行っ", "動詞", "行く", "イッ"),
            MorphToken("た", "助動詞", "た", "タ"),
            MorphToken("おいで", "動詞", "おいで", "オイデ"),
            MorphToken("。", "記号", "。", "。"),
        ]

    plan = build_plan([target], CFG, scope_note_ids=[1], morph_tokenizer=mock_tok)
    assert not [w for w in plan.writes if w.note_id == 1 and w.field == "Sentence"]
    assert plan.reasons.get(1) == "cloze-word-ambiguous"


# --- inline subtitle readings (issue #9, issue #20) ---------------------------

_AKU_SENTENCE = "あそこの本町(ほんちゅう)通りの<b>十字路</b>"
_AKU_RUBY = "あそこの 本町[ほんちょう] 通[とお]りの 十字路[じゅうじろ]"
_INLINE_RULES = {**CFG, "sentence_repair_rules": ["strip-inline-readings"]}


def _inline_card(nid=1, /, **overrides):
    fields = {
        "Expression": "十字路",
        "reading": "じゅうじろ",
        "furigana": "十字路[じゅうじろ]",
        "cloze-body": "十字路",
        "Sentence": _AKU_SENTENCE,
        "Sentence (furigana)": _AKU_RUBY,
        "Sentence Audio": "[sound:aku_scene.mp3]",
        "Source": "[FFF] Aku no Hana - 04.mp4 (11m24s)",
        # A real definition keeps the card out of the listening shape (its
        # front would otherwise hide the sentence and skip the bold repair).
        "Definition": "<ol><li>crossroads</li></ol>",
    }
    fields.update(overrides)
    return rec(nid, fields, tags=("yomitan",))


def test_an_inline_reading_is_stripped_and_its_reading_moved_to_the_ruby():
    # Issue #9 acceptance: 本町(ほんちゅう) leaves the Sentence and its
    # show-specific reading replaces the engine's ほんちょう in the ruby.
    cfg = {**_INLINE_RULES, "batch_regenerate_furigana": True}
    plan = build_plan(
        [_inline_card()], cfg, scope_note_ids=[1], furigana_generator=lambda _s: _AKU_RUBY
    )
    sentences = [w for w in plan.writes if w.field == "Sentence"]
    assert len(sentences) == 1
    assert sentences[0].op == OP_REPAIR_SENTENCE
    assert "strip-inline-readings" in sentences[0].badges
    assert sentences[0].new_value == "あそこの本町通りの<b>十字路</b>"

    rubies = [w for w in plan.writes if w.field == FURIGANA_FIELD]
    assert len(rubies) == 1
    assert "本町[ほんちゅう]" in rubies[0].new_value
    assert "ruby-reading-overridden" in rubies[0].badges
    assert furigana_base_matches(rubies[0].new_value, sentences[0].new_value)
    # Every non-annotated span is byte-identical to the engine's output.
    assert rubies[0].new_value.replace("本町[ほんちゅう]", "本町[ほんちょう]") == _AKU_RUBY

    # Fixpoint (Q-A2): applying those two rows leaves nothing to do.
    fixed = _inline_card(**{w.field: w.new_value for w in plan.writes})
    again = build_plan([fixed], cfg, scope_note_ids=[1], furigana_generator=lambda _s: _AKU_RUBY)
    assert again.writes == ()


def test_an_inline_reading_without_a_reading_engine_is_left_alone():
    # Atomicity (issue #9): the annotation is the only record of the
    # show-specific reading, so the Sentence is not stripped when no ruby can
    # carry it — no half-write, just a reason.
    cfg = {**CFG, "sentence_repair_rules": ["strip-inline-readings"]}
    plan = build_plan([_inline_card()], cfg, scope_note_ids=[1])
    assert not [w for w in plan.writes if w.field in ("Sentence", FURIGANA_FIELD)]
    assert plan.reasons[1] == "inline-reading-no-ruby"


def test_bold_and_inline_strip_share_one_sentence_write():
    # The bold write owns the Sentence, so the annotation must go in that same
    # write; two competing Sentence rows would drop one of the two fixes.
    sentence = "あそこの本町(ほんちゅう)通りの十字路"
    card = _inline_card(Sentence=sentence, **{"Sentence (furigana)": ""})
    cfg = {**_INLINE_RULES, "batch_regenerate_furigana": True}
    plan = build_plan([card], cfg, scope_note_ids=[1], furigana_generator=lambda _s: _AKU_RUBY)
    sentences = [w for w in plan.writes if w.field == "Sentence"]
    assert len(sentences) == 1
    assert sentences[0].op == OP_BOLD_CLOZE_WORD
    assert "<b>十字路</b>" in sentences[0].new_value
    assert "(ほんちゅう)" not in sentences[0].new_value
    assert "strip-inline-readings" in sentences[0].badges
    assert any(
        "本町[ほんちゅう]" in w.new_value
        for w in plan.writes
        if w.field == FURIGANA_FIELD and w.default_checked
    )


def test_a_scene_expansion_strips_and_overrides_the_parents_inline_reading():
    # The child was mined from a fragment; the parent's block carries the
    # annotation. The expansion must clean the copied text *and* keep the
    # show-specific reading, in the same run (Q-D16, issue #9 risk 5/6).
    parent = rec(
        2,
        {
            "Expression": "十字路",
            "reading": "じゅうじろ",
            "Sentence": "あそこの本町(ほんちゅう)通りの十字路だ",
            "Sentence (furigana)": "",
            "Sentence Audio": "[sound:aku_scene.mp3]",
            "Source": "[FFF] Aku no Hana - 04.mp4 (11m24s)",
            "cloze-body": "十字路",
        },
        tags=("asbplayer",),
    )
    child = rec(
        1,
        {
            "Expression": "十字路",
            "reading": "じゅうじろ",
            "Sentence": "あそこの本町通り",
            "Sentence (furigana)": "",
            "Sentence Audio": "",
            "Source": "blob:https://hianime.to/abc",
            "cloze-body": "十字路",
        },
    )
    cfg = {**_INLINE_RULES, "batch_regenerate_furigana": True}
    engine = "あそこの 本町[ほんちょう] 通[とお]りの 十字路[じゅうじろ]だ"
    plan = build_plan(
        [child, parent], cfg, scope_note_ids=[1], furigana_generator=lambda _s: engine
    )
    expansion = next(w for w in plan.writes if w.note_id == 1 and w.field == "Sentence")
    assert expansion.default_checked
    assert "(ほんちゅう)" not in expansion.new_value
    assert "expanded-strip-inline-readings" in expansion.badges
    ruby = next(w for w in plan.writes if w.note_id == 1 and w.field == FURIGANA_FIELD)
    assert "本町[ほんちゅう]" in ruby.new_value
    assert "ruby-reading-overridden" in ruby.badges


# --- tested word inside an inline annotation (owner report 2026-12-21) ----------
#
# Card 1777325498865 (note 1777325498863): Expression/cloze-body ナイト occurs
# in the sentence only as 騎士(ナイト) — a parenthetical gloss the inline-reading
# detector reads as a reading annotation of 騎士. A scene expansion placed the
# bold, then strip-inline-readings deleted the whole parenthetical, shipping a
# checked sentence with no bold and no tested word at all.

_KNIGHT_FRAGMENT = "私の騎士(ナイト)になって？"
_KNIGHT_BLOCK = (
    "（麗美）教えてあげてもいいけど<br>私のお願いも聞いて欲しいなぁ<br>"
    "私の騎士(ナイト)になって？<br>（伏黒）分かった　それでいい"
)


def _knight_engine(sentence: str) -> str:
    return sentence.replace("私の騎士", "私の 騎士[きし]")


def _knight_child(nid=1777325498863, *, tags=("Yuuna",), **overrides):
    fields = {
        "Expression": "ナイト",
        "furigana": "ナイト",
        "reading": "",
        "cloze-body": "ナイト",
        "cloze-prefix": "",
        "cloze-suffix": "",
        "Sentence": _KNIGHT_FRAGMENT,
        "Sentence (furigana)": "",
        "Sentence Audio": "",
        "Picture": "",
        "Source": "[Judas] JUJUTSU KAISEN - S03E07",
        "Definition": "knight",
        "Frequency": "16669",
    }
    fields.update(overrides)
    return rec(nid, fields, tags=tags)


def _knight_parent(nid=1777325486168, **overrides):
    fields = {
        "Expression": "",
        "Sentence": _KNIGHT_BLOCK,
        "Sentence (furigana)": "",
        "Sentence Audio": "[sound:scene.mp3]",
        "Picture": '<img src="scene.webp">',
        "Source": "",
        "Definition": "knight",
    }
    fields.update(overrides)
    return rec(nid, fields, tags=("Yuuna",))


def test_an_expansion_keeps_the_bold_when_the_tested_word_is_the_inline_annotation():
    cfg = {**_INLINE_RULES, "batch_regenerate_furigana": True}
    child = _knight_child()
    parent = _knight_parent()
    plan = build_plan(
        [child, parent], cfg, scope_note_ids=[child.note_id], furigana_generator=_knight_engine
    )
    sentences = [w for w in plan.writes if w.note_id == child.note_id and w.field == "Sentence"]
    checked = [w for w in sentences if w.default_checked]
    assert len(checked) == 1
    assert checked[0].op == OP_EXPAND_SENTENCE
    # Exactly one bold, on the tested word, inside the kept parenthetical.
    assert checked[0].new_value.count("<b>ナイト</b>") == 1
    assert "私の騎士(<b>ナイト</b>)になって？" in checked[0].new_value
    assert "expanded-strip-inline-readings" not in checked[0].badges
    rubies = [w for w in plan.writes if w.field == FURIGANA_FIELD and w.default_checked]
    assert all(furigana_base_matches(w.new_value, checked[0].new_value) for w in rubies)
    # Fixpoint (Q-A2): the applied result replans to nothing.
    applied = {w.field: w.new_value for w in plan.writes if w.field != "tags"}
    fixed_fields = dict(child.fields)
    fixed_fields.update(applied)
    fixed = rec(child.note_id, fixed_fields, tags=child.tags)
    again = build_plan(
        [fixed, parent], cfg, scope_note_ids=[child.note_id], furigana_generator=_knight_engine
    )
    assert not [w for w in again.writes if w.field == "Sentence"]
    assert again.writes == ()


def test_bold_repair_keeps_the_tested_word_without_a_cloze_body():
    # Same shape mined word-style: no cloze-body, so the noise guard must key
    # off the Expression-derived candidates, not only the stored body.
    cfg = {**_INLINE_RULES, "batch_regenerate_furigana": True}
    card = _knight_child(
        1,
        **{
            "cloze-body": "",
            "Sentence Audio": "[sound:own.mp3]",
            "Picture": '<img src="own.webp">',
        },
    )
    plan = build_plan([card], cfg, scope_note_ids=[1], furigana_generator=_knight_engine)
    sentences = [w for w in plan.writes if w.field == "Sentence" and w.default_checked]
    assert len(sentences) == 1
    assert sentences[0].op == OP_BOLD_CLOZE_WORD
    assert sentences[0].new_value == "私の騎士(<b>ナイト</b>)になって？"
    rubies = [w for w in plan.writes if w.field == FURIGANA_FIELD]
    assert all("ruby-reading-overridden" not in w.badges for w in rubies)


def test_the_final_sentence_check_demotes_a_write_that_deletes_the_tested_word():
    from mining_fixer.plan import _ensure_bold_survives_final_sentence

    target = _knight_child(1)
    deleting = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=_KNIGHT_FRAGMENT,
        new_value="私の騎士になって？<br>（伏黒）分かった",
        default_checked=True,
        badges=("expands-sentence",),
        source_note_id=2,
    )
    paired_audio = PlannedWrite(
        note_id=1,
        field="Sentence Audio",
        op=OP_FILL,
        old_value="",
        new_value="[sound:scene.mp3]",
        default_checked=True,
        source_note_id=2,
    )
    regenerated_ruby = PlannedWrite(
        note_id=1,
        field=FURIGANA_FIELD,
        op=OP_REGENERATE_FURIGANA,
        old_value="",
        new_value="私の騎士[きし]になって？",
        default_checked=True,
    )
    unpaired_audio = PlannedWrite(
        note_id=1,
        field="Sentence Audio",
        op=OP_FILL,
        old_value="",
        new_value="[sound:other.mp3]",
        default_checked=True,
    )
    held_audio = PlannedWrite(
        note_id=1,
        field="Sentence Audio",
        op=OP_FILL,
        old_value="",
        new_value="[sound:held.mp3]",
        default_checked=False,
        source_note_id=2,
    )
    paired_picture = PlannedWrite(
        note_id=1,
        field="Picture",
        op=OP_FILL,
        old_value="",
        new_value='<img src="scene.webp">',
        default_checked=True,
        source_note_id=2,
    )
    writes, reason, label = _ensure_bold_survives_final_sentence(
        target,
        [deleting, paired_audio, regenerated_ruby, unpaired_audio, held_audio, paired_picture],
    )
    assert reason == "bold-anchor-lost"
    assert label == "ナイト"
    assert all(w.op != OP_REGENERATE_FURIGANA for w in writes)
    demoted = next(w for w in writes if w.op == OP_EXPAND_SENTENCE)
    assert not demoted.default_checked
    assert "bold-anchor-lost" in demoted.badges
    audios = [w for w in writes if w.field == "Sentence Audio"]
    assert not next(w for w in audios if w.new_value == "[sound:scene.mp3]").default_checked
    # A checked audio from no source and an already-held audio keep their
    # exact state; only the expansion's own paired fields are held back.
    assert next(w for w in audios if w.new_value == "[sound:other.mp3]").default_checked
    held = next(w for w in audios if w.new_value == "[sound:held.mp3]")
    assert not held.default_checked
    assert "bold-anchor-lost" not in held.badges
    # Picture is independent of the sentence text and is never paired.
    assert next(w for w in writes if w.field == "Picture").default_checked
    bold = [w for w in writes if w.op == OP_BOLD_CLOZE_WORD and w.default_checked]
    assert len(bold) == 1
    assert bold[0].old_value == _KNIGHT_FRAGMENT
    assert bold[0].new_value == "私の騎士(<b>ナイト</b>)になって？"


def test_the_final_sentence_check_restores_bold_on_a_checked_expansion():
    from mining_fixer.plan import _ensure_bold_survives_final_sentence

    target = _knight_child(1)
    expansion = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=_KNIGHT_FRAGMENT,
        new_value=_KNIGHT_BLOCK,
        default_checked=True,
        badges=("expands-sentence",),
        source_note_id=2,
    )
    writes, reason, _label = _ensure_bold_survives_final_sentence(target, [expansion])
    assert reason is None
    assert len(writes) == 1
    assert writes[0].default_checked
    assert writes[0].new_value.count("<b>ナイト</b>") == 1
    assert "私の騎士(<b>ナイト</b>)になって？" in writes[0].new_value
    assert "bold-ensured" in writes[0].badges


def test_the_final_sentence_check_never_invents_bold():
    from mining_fixer.plan import _ensure_bold_survives_final_sentence

    # Listening front: the sentence is not displayed, bold is irrelevant.
    listening = _knight_child(
        1,
        tags=("Yuuna", "listening"),
        **{"Sentence Audio": "[sound:own.mp3]"},
    )
    plain_expansion = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=_KNIGHT_FRAGMENT,
        new_value=_KNIGHT_BLOCK,
        default_checked=True,
        badges=("expands-sentence",),
        source_note_id=2,
    )
    writes, reason, _label = _ensure_bold_survives_final_sentence(listening, [plain_expansion])
    assert reason is None
    assert writes == [plain_expansion]

    # Tested word absent from both the old and the new sentence: a mis-mine
    # reported elsewhere, never a guessed bold.
    absent = _knight_child(1, Sentence="関係ない文ですこれはテストです")
    repair = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_REPAIR_SENTENCE,
        old_value="関係ない文ですこれはテストです",
        new_value="関係ない文ですこれはテストです",
        default_checked=True,
        badges=("strip-dash",),
    )
    writes, reason, _label = _ensure_bold_survives_final_sentence(absent, [repair])
    assert reason is None
    assert writes == [repair]


def test_guarded_sentence_repair_retries_without_strip_inline_readings():
    from mining_fixer.plan import _guarded_sentence_repair

    # strip-inline-readings would delete the tested word; the retry without
    # it still strips the tail arrow, in the same call.
    value = "私の騎士(ナイト)になって？➡"
    assert _guarded_sentence_repair(
        value, ("strip-arrows", "strip-inline-readings"), ("ナイト",)
    ) == ("私の騎士(ナイト)になって？", ("strip-arrows",))


def test_guarded_sentence_repair_refuses_when_the_retry_still_destroys_the_anchor():
    from mining_fixer.plan import _guarded_sentence_repair

    # Both rules would remove part of the anchor spelling: keep the text.
    value = "私の騎士(ナイト―)になって？"
    assert _guarded_sentence_repair(
        value, ("strip-inline-readings", "strip-dash"), ("ナイト―",)
    ) == (value, ())


def test_sentence_repair_write_names_the_expression_when_no_cloze_body():
    from mining_fixer.plan import _sentence_repair_write

    card = _knight_child(1, **{"cloze-body": ""})
    write, reason, detail = _sentence_repair_write(card, ("strip-inline-readings",))
    assert write is None
    assert reason == "repair-anchor-risk"
    assert detail is not None
    assert "'ナイト'" in detail


def test_sentence_has_tested_bold_recognition():
    from mining_fixer.plan import _sentence_has_tested_bold

    target = rec(
        1,
        {"Expression": "日差し", "reading": "にっさし", "furigana": "", "Sentence": "x"},
    )
    assert _sentence_has_tested_bold("私の<b>日差し</b>です", ["日差し"], target, None)
    assert not _sentence_has_tested_bold("私の<b>ぜひ</b>です", ["日差し"], target, None)

    def stub_tokenizer(_text):
        return [MorphToken("日射し", "名詞", "日射し", "にっさし")]

    # Alternate-kanji spelling recognized through the reading clause: the
    # token's reading equals the card's reading and a kanji is shared.
    assert _sentence_has_tested_bold(
        "私の<b>日射し</b>です", ["日差し", "にっさし"], target, stub_tokenizer
    )


def test_the_final_sentence_check_demotes_a_duplicated_bold_expansion():
    from mining_fixer.plan import _ensure_bold_survives_final_sentence

    target = _knight_child(1)
    expansion = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=_KNIGHT_FRAGMENT,
        new_value="私の<b>ナイト</b>と<b>ナイト</b>で会った",
        default_checked=True,
        badges=("expands-sentence",),
        source_note_id=2,
    )
    writes, reason, label = _ensure_bold_survives_final_sentence(target, [expansion])
    assert reason == "bold-anchor-lost"
    assert label == "ナイト"
    demoted = next(w for w in writes if w.op == OP_EXPAND_SENTENCE)
    assert not demoted.default_checked
    assert "bold-ensured" not in demoted.badges
    bold = [w for w in writes if w.op == OP_BOLD_CLOZE_WORD and w.default_checked]
    assert len(bold) == 1
    assert bold[0].old_value == _KNIGHT_FRAGMENT
    assert bold[0].new_value == "私の騎士(<b>ナイト</b>)になって？"


def test_the_final_sentence_check_rejects_a_correction_that_is_still_invalid():
    from mining_fixer.plan import _ensure_bold_survives_final_sentence

    # _single_bold trims the punctuation out of the second span but the
    # result still has two bolds: the enforcer must not accept it as a
    # correction, and holds the checked expansion back instead.
    target = _knight_child(1)
    expansion = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=_KNIGHT_FRAGMENT,
        new_value="<b>ナイト</b><b>ナイト></b>",
        default_checked=True,
        badges=("expands-sentence",),
        source_note_id=2,
    )
    writes, reason, label = _ensure_bold_survives_final_sentence(target, [expansion])
    assert reason == "bold-anchor-lost"
    assert label == "ナイト"
    demoted = next(w for w in writes if w.op == OP_EXPAND_SENTENCE)
    assert not demoted.default_checked
    assert demoted.new_value == "<b>ナイト</b><b>ナイト></b>"


def test_the_final_sentence_check_respects_a_listening_tags_write():
    from mining_fixer.plan import _ensure_bold_survives_final_sentence

    target = _knight_child(1, **{"Word Audio": "[sound:word.mp3]"})
    expansion = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=_KNIGHT_FRAGMENT,
        new_value=_KNIGHT_BLOCK,
        default_checked=True,
        badges=("expands-sentence",),
        source_note_id=2,
    )
    tags_write = PlannedWrite(
        note_id=1,
        field="tags",
        op=OP_ADD_TAGS,
        old_value="Yuuna",
        new_value="Yuuna listening",
        default_checked=True,
    )
    writes, reason, _label = _ensure_bold_survives_final_sentence(target, [expansion, tags_write])
    assert reason is None
    assert writes == [expansion, tags_write]


def test_mixed_inline_annotations_move_only_the_non_tested_reading():
    # Two annotations, one payload is the tested word: only the other
    # reading moves to the ruby, and the sentence keeps both parentheticals.
    cfg = {**_INLINE_RULES, "batch_regenerate_furigana": True}
    card = rec(
        1,
        {
            "Expression": "ナイト",
            "furigana": "ナイト",
            "reading": "",
            "cloze-body": "ナイト",
            "Sentence": "私の騎士(<b>ナイト</b>)と本町(ほんちゅう)で会った",
            "Sentence (furigana)": "",
            "Sentence Audio": "[sound:own.mp3]",
            "Definition": "knight",
            "Frequency": "1",
        },
    )

    def engine(sentence):
        return sentence.replace("私の騎士", "私の 騎士[きし]").replace(
            "と本町", "と 本町[ほんちょう]"
        )

    plan = build_plan([card], cfg, scope_note_ids=[1], furigana_generator=engine)
    assert not [w for w in plan.writes if w.field == "Sentence" and w.default_checked]
    rubies = [w for w in plan.writes if w.field == FURIGANA_FIELD and w.default_checked]
    assert len(rubies) == 1
    assert "ruby-reading-overridden" in rubies[0].badges
    assert "騎士[きし]" in rubies[0].new_value
    assert "本町[ほんちゅう]" in rubies[0].new_value


def test_scene_ruby_fill_restores_the_ruby_speaker_space():
    # The ruby fill path repairs with for_ruby=True: normalize-parens keeps
    # (restores) the engine token space inside the speaker tag.
    cfg = {**CFG, "sentence_repair_rules": ["normalize-parens"]}
    child = rec(
        1777400000001,
        {
            "Expression": "常磐",
            "reading": "ときわ",
            "furigana": "常磐[ときわ]",
            "cloze-body": "常磐",
            "Sentence": "（常磐）行くよ",
            "Sentence (furigana)": "",
            "Sentence Audio": "[sound:child.mp3]",
            "Definition": "tokiwa",
            "Frequency": "1",
        },
    )
    parent = rec(
        1777400000002,
        {
            "Expression": "常磐",
            "reading": "ときわ",
            "furigana": "常磐[ときわ]",
            "cloze-body": "常磐",
            "Sentence": "（常磐）行くよ",
            "Sentence (furigana)": "（常磐[ときわ]）行くよ",
            "Sentence Audio": "[sound:parent.mp3]",
            "Definition": "tokiwa",
            "Frequency": "1",
        },
    )
    plan = build_plan([child, parent], cfg, scope_note_ids=[child.note_id])
    fills = [w for w in plan.writes if w.field == FURIGANA_FIELD and w.op == OP_FILL]
    assert len(fills) == 1
    assert fills[0].new_value == "（ 常磐[ときわ]）行くよ"


# --- scope propagation to the same subtitle line (B12, issue #20) -------------


def _scene_card(nid, audio, sentence, tags=(), **overrides):
    fields = {
        "Expression": "十字路",
        "reading": "じゅうじろ",
        "Sentence": sentence,
        "Sentence (furigana)": "",
        "Sentence Audio": f" [sound:{audio}] " if audio else "",
        "Source": "[FFF] Aku no Hana - 04.mp4 (11m24s)",
        "cloze-body": "十字路",
    }
    fields.update(overrides)
    return rec(nid, fields, tags=tags)


def test_neighbour_expansion_adds_the_cards_sharing_the_scene_audio():
    from mining_fixer.plan import expand_scope_with_neighbours

    selected = _scene_card(1_000_000, "scene.mp3", "あそこの本町(ほんちゅう)通りの十字路")
    sibling = _scene_card(1_000_050, "scene.mp3", "あそこの本町(ほんちゅう)通りの<b>十字路</b>")
    other_scene = _scene_card(1_000_100, "other.mp3", "まったく別の場面の台詞です")
    scope = expand_scope_with_neighbours([selected, sibling, other_scene], CFG, [1_000_000])
    assert scope == [1_000_000, 1_000_050]


def test_neighbour_expansion_short_circuits_when_the_selection_covers_every_record():
    # Q-P1: selecting the whole deck (the batch dialog's select-all) cannot
    # add neighbours — every candidate is already a target — so the window
    # scan is skipped entirely instead of running quadratically over 20k
    # cards. Semantics are the identity either way; the scan's cost is what
    # the short-circuit removes (bench: 24.6s -> 0.00s at 8k records).
    selected = _scene_card(1_000_000, "scene.mp3", "あそこの本町通りの十字路")
    sibling = _scene_card(1_000_050, "scene.mp3", "あそこの本町通りの<b>十字路</b>")
    scope = expand_scope_with_neighbours([selected, sibling], CFG, [1_000_000, 1_000_050])
    assert scope == [1_000_000, 1_000_050]
    assert expand_scope_with_definition_duplicates(
        [selected, sibling], CFG, [1_000_000, 1_000_050]
    ) == [1_000_000, 1_000_050]


def test_neighbour_expansion_adds_siblings_of_an_already_selected_parent():
    # The candidate scans run over unselected records only (Q-P1), but a
    # selected parent must still contribute its same-line siblings — via
    # the parent index in the fragment branch and via its own iteration.
    parent = _scene_card(1_000_000, "scene.mp3", "あそこの本町通りの十字路のとこ")
    fragment = _scene_card(1_000_060, "", "あそこの本町通り")
    sibling = _scene_card(1_000_120, "scene.mp3", "あそこの本町通りの十字路のとこ")
    scope = expand_scope_with_neighbours([parent, fragment, sibling], CFG, [1_000_000, 1_000_060])
    assert scope == [1_000_000, 1_000_060, 1_000_120]


def test_neighbour_expansion_reports_progress():
    records = [
        _scene_card(1_000_000 + i * 1000, "scene.mp3", "あそこの本町通りの十字路") for i in range(3)
    ]
    seen: list[tuple[str, int, int]] = []
    expand_scope_with_neighbours(
        records,
        CFG,
        [1_000_000],
        progress=lambda label, done, total: seen.append((label, done, total)),
    )
    assert seen == [("Finding same-line neighbours", 1, 1)]


def test_prepared_sources_reports_progress():
    seen: list[tuple[str, int, int]] = []
    records = [
        _scene_card(1_000_000, "scene.mp3", "あそこの本町通りの十字路"),
        _scene_card(1_001_000, "other.mp3", "まったく別の場面の台詞です"),
    ]
    PreparedSources.build(
        records, CFG, progress=lambda label, done, total: seen.append((label, done, total))
    )
    assert seen[0] == ("Indexing deck sources", 0, 2)
    assert seen[-1] == ("Indexing deck sources", 2, 2)


# --- detection-only preview (batch dialog, QUALITY Q-C13) -------------------


def _detect_card(nid, **overrides):
    fields = {
        "Expression": "走る",
        "reading": "はしる",
        "furigana": "走[はし]る",
        "Sentence": "彼は<b>走った</b>。",
        "Sentence (furigana)": "彼[かれ]は走[はし]った。",
        "Sentence Audio": "[sound:scene.mp3]",
        "Word Audio": "[sound:word.mp3]",
        "Pitch Accent": "0",
        "Frequency": "10",
        "Picture": "<img src='p.png'>",
        "Source": "show - 01.mp4 (00:01:00)",
        "Translation": "He ran.",
        "Definition": "to run",
        "Extended definition": "",
        "Notes": "",
        "context": "",
        "Kanji Notes": "",
        "cloze-prefix": "",
        "cloze-body": "走った",
        "cloze-suffix": "",
    }
    fields.update(overrides)
    return rec(nid, fields)


DETECT_CFG = {
    **CFG,
    "batch_strip_inline_readings": True,
    "sentence_repair_rules": ["strip-arrows", "flatten-div-blocks"],
    "scene_fill_fields": ["Sentence Audio", "Picture", "Sentence (furigana)", "Translation"],
    "word_fill_fields": ["Pitch Accent", "Frequency", "Word Audio", "furigana", "reading"],
}


def test_detection_flags_each_issue_category():
    from mining_fixer.plan import detect_issues

    clean = _detect_card(1)
    variants = {
        2: _detect_card(2, **{"Sentence Audio": ""}),
        3: _detect_card(3, Source="asbplayer://blob"),
        4: _detect_card(4, **{"Sentence Audio": "[sound:yomitan_audio_1.mp3]"}),
        5: _detect_card(5, **{"Pitch Accent": ""}),
        6: _detect_card(6, Sentence="彼は走った。"),
        7: _detect_card(7, Sentence="彼は<b>走った</b>➡"),
        8: _detect_card(
            8,
            Expression="十字路",
            reading="じゅうじろ",
            furigana="十字路[じゅうじろ]",
            Sentence="あそこの本町(ほんちゅう)通りの<b>十字路</b>",
            **{"Sentence (furigana)": "あそこの本町通りの十字路", "cloze-body": "十字路"},
        ),
        9: _detect_card(9, **{"Sentence (furigana)": "全然違う文です。"}),
        10: _detect_card(10, Expression="はしる"),
        11: _detect_card(11, Definition="<div><ol></ol></div>"),
        12: _detect_card(12, Definition="<br>to run<br>"),
        13: _detect_card(13, Definition=""),
    }
    opted_out = rec(
        14, dict(_detect_card(14).fields, **{"Sentence Audio": ""}), tags=("no-autofill",)
    )
    records = [clean, *variants.values(), opted_out]
    report = detect_issues(records, DETECT_CFG)

    assert 1 not in report.flags_by_note  # complete card: no flags
    assert report.opted_out == 1
    assert 14 not in report.flags_by_note  # opted out: counted, never flagged
    assert "missing-scene-field" in report.flags_by_note[2]
    assert "blob-or-missing-source" in report.flags_by_note[3]
    assert "word-audio-scene" in report.flags_by_note[4]
    assert "empty-word-field" in report.flags_by_note[5]
    assert "bold" in report.flags_by_note[6]
    assert "sentence-noise" in report.flags_by_note[7]
    assert "bold" not in report.flags_by_note[7]  # bold itself is correct here
    assert "inline-reading" in report.flags_by_note[8]
    assert "ruby-mismatch" in report.flags_by_note[9]
    assert "expression-mismatch" in report.flags_by_note[10]
    assert "definition-shell" in report.flags_by_note[11]
    assert "definition-breaks" in report.flags_by_note[12]
    assert "blank-definition" in report.flags_by_note[13]
    # Headline counts ACTIONABLE flags only (Q-C13 v2): variants 3/4/5/13
    # carry informational-only flags (blob source, word audio, pitch
    # accent, blank definition) and stay out of cards_with_issues.
    assert report.any_flagged == len(variants)
    assert report.cards_with_issues == 8
    assert report.category_counts["missing-scene-field"] == 1
    assert report.category_counts["blob-or-missing-source"] == 1
    assert report.total == 14


def test_blank_definition_covered_by_extended_definition_is_not_flagged():
    # Owner report 2026-12-14 (本隊 card 1741723927908): plain Definition is
    # blank but Extended definition carries the gloss, and the template
    # defaults the primary definition to Extended when plain is empty — the
    # card displays its gloss either way, so blank-definition is a false
    # positive there. A shell-only Extended renders nothing and still flags.
    from mining_fixer.plan import detect_issues

    covered = _detect_card(
        15, Definition="", **{"Extended definition": "<div>中心となる部隊。</div>"}
    )
    shell_extended = _detect_card(
        16,
        Definition="",
        **{"Extended definition": '<div class="yomitan-glossary"><ol></ol></div>'},
    )
    report = detect_issues([covered, shell_extended], DETECT_CFG)
    assert 15 not in report.flags_by_note
    assert "blank-definition" in report.flags_by_note[16]


def test_detection_never_misses_a_card_the_solver_writes():
    # Q-C13 superset pin: the golden child (scene completion + bold +
    # furigana all solver-writable from its own fields' symptoms) must be
    # flagged; a solver-written repair arrow card likewise.
    from mining_fixer.plan import detect_issues

    child_report = detect_issues([CHILD], DETECT_CFG)
    assert CHILD_ID in child_report.flags_by_note

    arrow = _detect_card(21, Sentence="彼は<b>走った</b>➡")
    plan = build_plan([arrow], DETECT_CFG, scope_note_ids=[21])
    assert plan.writes  # solver really writes this card
    assert 21 in detect_issues([arrow], DETECT_CFG).flags_by_note


def test_detection_ignores_translation_only_gap():
    # Calibration (owner report 2026-12-14: detection said ~100%):
    # Translation-empty is the deck's norm (≈99% of sampled cards) and the
    # solver fills it only on correspondence (Q-D19) — not an issue.
    from mining_fixer.plan import detect_issues

    card = _detect_card(31, Translation="")
    report = detect_issues([card], DETECT_CFG)
    assert 31 not in report.flags_by_note


def test_detection_does_not_flag_protected_ruby_context():
    # Speaker context kept only in the ruby is user-authored (Q-D11): the
    # solver will not regenerate it, so detection must not flag it.
    from mining_fixer.plan import detect_issues

    card = _detect_card(
        32,
        Expression="正月",
        reading="しょうがつ",
        furigana="正月[しょうがつ]",
        Sentence="正月になったらみんなに腹いっぱい食べさせてやりたいし",
        **{
            "Sentence (furigana)": "（炭治郎）正月になったらみんなに腹いっぱい食べさせてやりたいし",
            "cloze-body": "正月",
        },
    )
    report = detect_issues([card], DETECT_CFG)
    assert "ruby-mismatch" not in report.flags_by_note.get(32, ())


def test_detection_recognizes_inflected_bold_by_stem():
    # 読む -> 読め: a correctly inflected bold shares its stem with the
    # word; detection must not flag it (the solver proves it by morphology).
    from mining_fixer.plan import detect_issues

    card = _detect_card(
        33,
        Expression="読む",
        reading="よむ",
        furigana="読[よ]む",
        Sentence="本を<b>読め</b>。",
        **{"cloze-body": "読む", "Sentence (furigana)": "本を読め。"},
    )
    report = detect_issues([card], DETECT_CFG)
    assert "bold" not in report.flags_by_note.get(33, ())


def test_detection_skips_refused_expression_shapes():
    # 気付き -> 気づき is a kanji-dropping kana preference the solver
    # refuses (Q-D12): detection must not count it as an issue.
    from mining_fixer.plan import detect_issues

    card = _detect_card(
        34,
        Expression="気付き",
        reading="きづき",
        furigana="気[き]づき",
        Sentence="彼に<b>気付き</b>を促した。",
        **{"cloze-body": "気付き", "Sentence (furigana)": "彼に気付きを促した。"},
    )
    report = detect_issues([card], DETECT_CFG)
    assert "expression-mismatch" not in report.flags_by_note.get(34, ())


def test_detection_reports_progress():
    from mining_fixer.plan import detect_issues

    seen: list[tuple[str, int, int]] = []
    detect_issues(
        [_detect_card(1), _detect_card(2)],
        DETECT_CFG,
        progress=lambda label, done, total: seen.append((label, done, total)),
    )
    assert seen[0] == ("Detecting issues", 1, 2)
    assert seen[-1] == ("Detecting issues", 2, 2)


def test_neighbour_expansion_adds_a_fragment_child_and_its_parent():
    from mining_fixer.plan import expand_scope_with_neighbours

    parent = _scene_card(2_000_000, "scene.mp3", "あそこの本町通りの十字路のとこ")
    fragment = _scene_card(2_000_060, "", "あそこの本町通り")
    unrelated = _scene_card(2_000_120, "", "まったく別の場面の断片")
    # Selecting the enriched card pulls its fragment; selecting the fragment
    # pulls its scene parent (so one card from a scene fixes the line).
    assert expand_scope_with_neighbours([parent, fragment, unrelated], CFG, [2_000_000]) == [
        2_000_000,
        2_000_060,
    ]
    assert expand_scope_with_neighbours([parent, fragment, unrelated], CFG, [2_000_060]) == [
        2_000_060,
        2_000_000,
    ]


def test_neighbour_expansion_respects_optout_and_the_time_window():
    from mining_fixer.plan import expand_scope_with_neighbours

    selected = _scene_card(3_000_000, "scene.mp3", "あそこの本町通りの十字路")
    opted_out = _scene_card(
        3_000_050, "scene.mp3", "あそこの本町通りの十字路", tags=("no-autofill",)
    )
    far_away = _scene_card(3_000_000 + 40 * 86_400_000, "scene.mp3", "あそこの本町通りの十字路")
    scope = expand_scope_with_neighbours([selected, opted_out, far_away], CFG, [3_000_000])
    assert scope == [3_000_000]


def test_propagated_rows_carry_the_scene_neighbour_badge():
    selected = _scene_card(1_000_000, "scene.mp3", "あそこの本町(ほんちゅう)通りの十字路➡")
    sibling = _scene_card(1_000_050, "scene.mp3", "あそこの本町(ほんちゅう)通りの十字路のとこ➡")
    cfg = {**CFG, "sentence_repair_rules": ["strip-arrows"]}
    plan = build_plan(
        [selected, sibling],
        cfg,
        scope_note_ids=[1_000_000, 1_000_050],
        neighbour_note_ids=[1_000_050],
    )
    neighbour_rows = [w for w in plan.writes if w.note_id == 1_000_050]
    assert neighbour_rows
    assert all("scene-neighbour" in w.badges for w in neighbour_rows)
    assert all("scene-neighbour" not in w.badges for w in plan.writes if w.note_id == 1_000_000)


def test_furigana_line_break_drift_is_regenerated():
    # Issue #26: a ruby whose base text matches the sentence but whose
    # line breaks are misplaced must not be reported as "nothing to fix".
    cfg = {**CFG, "batch_regenerate_furigana": True}
    sentence = "岡部は呼び掛ける<br>テスト"
    ruby_drift = "岡部[おかべ]は<br>呼[よ]び 掛[か]ける<br><br>テスト"
    card = rec(
        1,
        {
            "Expression": "呼び掛ける",
            "reading": "よびかける",
            "furigana": "呼び掛ける[よびかける]",
            "Sentence": sentence,
            "Sentence (furigana)": ruby_drift,
            "Sentence Audio": "[sound:x.webm]",
            "Source": "Show.mp4 (1m00s)",
            "cloze-body": "呼び掛ける",
        },
        tags=("yomitan",),
    )

    def gen(s: str) -> str:
        return "岡部[おかべ]は呼[よ]び掛[か]ける<br>テスト"

    plan = build_plan([card], cfg, scope_note_ids=[1], furigana_generator=gen)
    rubies = [w for w in plan.writes if w.field == FURIGANA_FIELD]
    assert len(rubies) == 1
    assert rubies[0].op == OP_REGENERATE_FURIGANA


class _CountingSceneMatch(SceneMatch):
    """A SceneMatch that counts equality probes (list.index compares with ==)."""

    comparisons = 0

    def __eq__(self, other: object) -> bool:
        type(self).comparisons += 1
        return super().__eq__(other)


def _scene_match(nid: int, payload: tuple) -> _CountingSceneMatch:
    return _CountingSceneMatch(
        parent=rec(nid, {"Expression": f"word{nid}"}),
        tier_gap_ms=nid,
        exact_equal=False,
        boundary_ok=True,
        fillable=1,
        fill_payload=payload,
    )


def test_best_agreement_group_rescans_no_ranking():
    # Largest group wins, and picking it must not probe SceneMatch equality:
    # list.index inside the old key did, once per group, over the whole rank.
    _CountingSceneMatch.comparisons = 0
    ranked: list[SceneMatch] = [
        _scene_match(1000 + i, (("Sentence", f"s{i}"),)) for i in range(200)
    ]
    groups: dict[tuple, list[SceneMatch]] = {m.fill_payload: [m] for m in ranked}
    payload, members = _best_agreement_group(ranked, groups)
    assert payload == ranked[0].fill_payload
    assert members[0] is ranked[0]
    assert _CountingSceneMatch.comparisons == 0


def test_best_agreement_group_ties_break_on_the_earliest_ranked_member():
    a1 = _scene_match(1, (("Sentence", "a"),))
    b1 = _scene_match(2, (("Sentence", "b"),))
    a2 = _scene_match(3, (("Sentence", "a"),))
    b2 = _scene_match(4, (("Sentence", "b"),))
    ranked: list[SceneMatch] = [a1, b1, a2, b2]
    groups: dict[tuple, list[SceneMatch]] = {
        a1.fill_payload: [a1, a2],
        b1.fill_payload: [b1, b2],
    }
    payload, members = _best_agreement_group(ranked, groups)
    assert payload == a1.fill_payload
    assert members[0] is a1


# --- prepared sources (Q-P1) ------------------------------------------------


def _deck_with_filler(count: int = 200) -> list[NoteRecord]:
    filler = [
        rec(
            10_000 + i,
            {
                "Expression": f"言葉{i}",
                "reading": f"ことば{i}",
                "Sentence": f"これは文{i}です。",
            },
        )
        for i in range(count)
    ]
    return [PARENT, CHILD, *filler]


def test_prepared_sources_are_not_rebuilt_for_a_plan(monkeypatch):
    """Reusing the index means build_plan does no deck-wide derivation."""
    records = _deck_with_filler()
    plain = build_plan(records, CFG, scope_note_ids=[CHILD_ID])
    sources = PreparedSources.build(records, CFG)
    reused = build_plan(records, CFG, scope_note_ids=[CHILD_ID], sources=sources)
    # Same decision whether or not the deck-wide work is reused.
    assert reused.writes == plain.writes

    def forbidden(*args, **kwargs):
        raise AssertionError("build_plan rebuilt the prepared sources")

    monkeypatch.setattr(PreparedSources, "build", staticmethod(forbidden))
    again = build_plan(records, CFG, scope_note_ids=[CHILD_ID], sources=sources)
    assert again.writes == plain.writes


def test_prepared_sources_apply_the_media_gate():
    """A parent whose scene media is missing is not a source, as in build_plan."""
    sources = PreparedSources.build([PARENT, CHILD], CFG, lambda name: name != AUDIO)
    assert PARENT_ID not in sources.parents_by_id
    assert PARENT_ID in PreparedSources.build([PARENT, CHILD], CFG).parents_by_id


def test_neighbour_expansion_over_prepared_sources_is_identical():
    records = _deck_with_filler()
    sources = PreparedSources.build(records, CFG)
    plain = expand_scope_with_neighbours(records, CFG, [CHILD_ID])
    reused = expand_scope_with_neighbours(records, CFG, [CHILD_ID], sources=sources)
    assert reused == plain


def test_word_group_winners_are_computed_once_per_group(monkeypatch):
    """Two cards of one word reuse one scan of their sibling group."""
    module_globals = build_plan.__globals__  # the module that owns build_plan
    real = module_globals["word_source_winners"]
    group = [
        rec(
            1,
            {
                **BASE,
                "Expression": "診察",
                "reading": "しんさつ",
                "Frequency": "",
                "Pitch Accent": "",
            },
        ),
        rec(
            2,
            {
                **BASE,
                "Expression": "診察",
                "reading": "しんさつ",
                "Frequency": "",
                "Pitch Accent": "",
            },
        ),
        rec(
            3,
            {
                **BASE,
                "Expression": "診察",
                "reading": "しんさつ",
                "Frequency": "9471",
                "Pitch Accent": "しんさつ",
            },
        ),
    ]
    cfg = {**CFG, "word_fill_fields": ["Frequency", "Pitch Accent"]}
    calls: list[int] = []

    def counting(members, fields):
        calls.append(len(members))
        return real(members, fields)

    monkeypatch.setitem(module_globals, "word_source_winners", counting)
    result = build_plan(group, cfg, scope_note_ids=[1, 2])
    assert calls == [3]  # one group, scanned once for both targets
    freq_rows = [w for w in result.writes if w.field == "Frequency"]
    assert {w.note_id for w in freq_rows} == {1, 2}


# --- slice formatting porting (QUALITY Q-D16) --------------------------------

_SLICE_RULES = [
    "flatten-div-blocks",
    "strip-arrows",
    "join-speaker-lines",
    "strip-dash",
    "strip-dash-variants",
    "strip-nbsp",
    "normalize-parens",
    "strip-inline-readings",
]
_SLICE_TARGET_SENTENCE = (
    "ど、どうか・・・\u3000いのちだけは、<br>おたすけ\u3000ください!!<br>"
    "もう\u3000<b>人びと</b>を\u3000くるしめる\u3000ことは<br>しないと\u3000ちかうか？"
)
_SLICE_TARGET_RUBY = (
    "ど、どうか・・・\u3000いのちだけは、<br>おたすけ\u3000ください!!<br>"
    "もう\u3000 人[ひと]びとを\u3000くるしめる\u3000ことは<br>しないと\u3000ちかうか？"
)
_SLICE_DONOR_SENTENCE = (
    "（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
    "（桃太郎）もう人びとをくるしめることはしないとちかうか？<br>"
    "（鬼）ちかいます！<b>にどと</b>しません!!<br>（桃太郎）ほんとうだな？"
)
_SLICE_DONOR_RUBY_MATCHING = (
    "（ 鬼[おに]）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
    "（ 桃太郎[ももたろう]）もう 人[ひと]びとをくるしめることはしないとちかうか？<br>"
    "（ 鬼[おに]）ちかいます！にどとしません!!<br>（ 桃太郎[ももたろう]）ほんとうだな？"
)
_SLICE_DONOR_RUBY_STALE = (
    "ど、どうか・・・\u3000いのちだけは、おたすけください!!<br><br>"
    "もう 人[ひと]びとをくるしめることはしないとちかうか？<br><br>"
    "ちかいます！にどとしません!!<br><br>ほんとうだな？"
)
_SLICE_TARGET_ID = 1742216763802
_SLICE_DONOR_ID = 1742216792268
_SLICE_SIBLING_ID = 1742216697425


def _slice_cfg(**overrides):
    cfg = {
        **CFG,
        "sentence_repair_rules": list(_SLICE_RULES),
        "batch_strip_inline_readings": True,
        "batch_regenerate_furigana": True,
        "batch_scene_propagation": True,
        "batch_repair_expression": True,
        "window_days": 3,
        "min_sentence_len": 6,
        "fix_neighbours": True,
        "scene_fill_fields": ["Sentence Audio", "Picture", "Sentence (furigana)"],
        "scene_replace_fields": ["Source", "Sentence"],
        "scene_optin_fields": [],
        "word_fill_fields": [],
        "never_copy_fields": [],
        "definition_fields": ["Definition", "Extended definition"],
    }
    cfg.update(overrides)
    return cfg


def _slice_engine(sentence):
    import re

    return re.sub(
        r"([\u4e00-\u9fff]+)",
        lambda match: " " + match.group(1) + "[" + match.group(1) + "]",
        sentence,
    )


def _slice_card(
    note_id,
    expression,
    reading,
    furigana,
    sentence,
    ruby,
    audio,
    *,
    mod=0,
    tags=("yomitan",),
):
    return rec(
        note_id,
        {
            "Expression": expression,
            "reading": reading,
            "furigana": furigana,
            "Sentence": sentence,
            "Sentence (furigana)": ruby,
            "Sentence Audio": f"[sound:{audio}]",
            "Picture": '<img src="pic.webp">',
            "Source": "Show S01E01.mp4 (7m43s)",
            "Definition": "gloss",
            "Extended definition": "extended gloss",
            "Translation": "",
            "Word Audio": "[sound:word.ogg]",
            "Pitch Accent": "0",
            "Frequency": "1000",
            "cloze-prefix": "",
            "cloze-body": "",
            "cloze-suffix": "",
        },
        tags=tags,
        mod=mod,
    )


def _slice_target(**overrides):
    fields = {
        "Expression": "人びと",
        "reading": "ひとびと",
        "furigana": "人[ひと]びと",
        "sentence": _SLICE_TARGET_SENTENCE,
        "ruby": _SLICE_TARGET_RUBY,
        "audio": "target_463860.mp3",
    }
    fields.update(overrides)
    return _slice_card(
        _SLICE_TARGET_ID,
        fields["Expression"],
        fields["reading"],
        fields["furigana"],
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
        mod=1797872131,
        tags=("yomitan", "Cards_For_The_Afterlife"),
    )


def _slice_donor(**overrides):
    fields = {
        "sentence": _SLICE_DONOR_SENTENCE,
        "ruby": _SLICE_DONOR_RUBY_STALE,
        "audio": "donor_463804.mp3",
    }
    fields.update(overrides)
    return _slice_card(
        _SLICE_DONOR_ID,
        "二度と",
        "にどと",
        "二度[にど]と",
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
        mod=1797872238,
        tags=("yomitan", "mining-ressource"),
    )


def _slice_sibling(**overrides):
    fields = {
        "Expression": "苦しめる",
        "reading": "くるしめる",
        "furigana": "苦[くる]しめる",
        "sentence": _SLICE_TARGET_SENTENCE.replace("<b>人びと</b>", "人びと").replace(
            "くるしめる", "<b>くるしめる</b>"
        ),
        "ruby": _SLICE_TARGET_RUBY,
        "audio": "target_463860.mp3",
    }
    fields.update(overrides)
    return _slice_card(
        _SLICE_SIBLING_ID,
        fields["Expression"],
        fields["reading"],
        fields["furigana"],
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
        mod=1797872065,
    )


_PARTIAL_TARGET_ID = 1746200123760
_PARTIAL_DONOR_ID = 1746199976852
_PARTIAL_SIBLING_ID = 1746200209510
_PARTIAL_DONOR_SENTENCE = (
    "パシフィスタのレーザーは<br>パンクのおっさんがあんたの能力を研究して作ったもんだ。<br>"
    "まさか\u3000あんたが<br>パンクのおっさんを消しに来るとは。<br>"
    "（ボルサリーノ）空白の１００年の研究は…<br>かばいきれねえよ\u3000戦桃丸君。<br>"
    "わっしは…。<br><b>社畜</b>だよ。"
)
_PARTIAL_TARGET_SENTENCE = (
    "まさか\u3000あんたが<br>パンクのおっさんを<br>消しに来るとは。<br>"
    "（ボルサリーノ）空白の１００年の研究は…<br>かばいきれねえよ\u3000戦桃丸君。<br>"
    "わっしは…。<br>🔊（ボルサリーノ）社畜だよ。<br>わっしらにも<br>"
    "この戦いは<b>有益</b>じゃねえのよ。<br>壊せば壊すほど損をする。"
)
_PARTIAL_TARGET_RUBY = (
    "まさか\u3000あんたが<br>パンクのおっさんを<br> 消[け]しに 来[く]るとは。<br>"
    "（ボルサリーノ） 空白[くうはく]の１００ 年[ねん]の 研究[けんきゅう]は…<br>"
    "かばいきれねえよ\u3000 戦[せん] 桃[もも] 丸[まる] 君[くん]。<br>"
    "わっしは…。<br>🔊（ボルサリーノ） 社畜[しゃちく]だよ。<br>わっしらにも<br>"
    "この 戦[たたか]いは 有益[ゆうえき]じゃねえのよ。<br>"
    " 壊[こわ]せば 壊[こわ]すほど 損[そん]をする。"
)
_PARTIAL_EXPECTED_SENTENCE = (
    "まさか\u3000あんたが<br>パンクのおっさんを消しに来るとは。<br>"
    "（ボルサリーノ）空白の１００年の研究は…<br>かばいきれねえよ\u3000戦桃丸君。<br>"
    "わっしは…。<br>社畜だよ。<br>わっしらにも<br>"
    "この戦いは<b>有益</b>じゃねえのよ。<br>壊せば壊すほど損をする。"
)


def _partial_target(**overrides):
    fields = {
        "sentence": _PARTIAL_TARGET_SENTENCE,
        "ruby": _PARTIAL_TARGET_RUBY,
        "audio": "target_693922.mp3",
    }
    fields.update(overrides)
    return _slice_card(
        _PARTIAL_TARGET_ID,
        "有益",
        "ゆうえき",
        "有益[ゆうえき]",
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
        mod=1798218229,
    )


def _partial_donor(**overrides):
    fields = {
        "sentence": _PARTIAL_DONOR_SENTENCE,
        "ruby": "",
        "audio": "donor_684489.mp3",
    }
    fields.update(overrides)
    return _slice_card(
        _PARTIAL_DONOR_ID,
        "社畜",
        "しゃちく",
        "社畜[しゃちく]",
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
        mod=1797585858,
    )


def _partial_sibling(**overrides):
    fields = {
        "Expression": "私等",
        "reading": "わしら",
        "furigana": "私等[わしら]",
        "sentence": _PARTIAL_TARGET_SENTENCE.replace("<b>有益</b>", "有益").replace(
            "わっしらにも", "<b>わしら</b>にも"
        ),
        "ruby": _PARTIAL_TARGET_RUBY,
        "audio": "target_693922.mp3",
    }
    fields.update(overrides)
    return _slice_card(
        _PARTIAL_SIBLING_ID,
        fields["Expression"],
        fields["reading"],
        fields["furigana"],
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
        mod=1798218229,
    )


def _slice_applied(records, plan):
    fields_by_id = {record.note_id: dict(record.fields) for record in records}
    tags_by_id = {record.note_id: set(record.tags) for record in records}
    for write in plan.writes:
        if not write.default_checked:
            continue
        if write.field == "tags":
            tags_by_id[write.note_id] = set(write.new_value.split())
        else:
            fields_by_id[write.note_id][write.field] = write.new_value
    return [
        rec(
            record.note_id,
            fields_by_id[record.note_id],
            tags=tuple(sorted(tags_by_id[record.note_id])),
            mod=record.mod,
        )
        for record in records
    ]


def test_slice_formatting_ports_cleaner_layout_and_speakers_without_overwriting_audio():
    target = _slice_target()
    donor = _slice_donor()
    cfg = _slice_cfg()
    plan = build_plan(
        [target, donor],
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
        morph_tokenizer=lambda _text: [],
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    sentence = next(write for write in rows if write.field == "Sentence")
    assert sentence.op == OP_EXPAND_SENTENCE
    assert sentence.default_checked
    assert sentence.source_note_id == donor.note_id
    assert sentence.new_value == (
        "（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "（桃太郎）もう<b>人びと</b>をくるしめることはしないとちかうか？"
    )
    assert "ports-scene-formatting" in sentence.badges
    assert "slice-formatting-ported" in sentence.badges
    assert "fragment-kept-in-scene" in sentence.badges
    assert "ruby-will-be-regenerated" in sentence.badges
    # The card keeps its own shorter audio, picture and source.
    assert not any(write.field in ("Sentence Audio", "Picture", "Source") for write in rows)
    assert "ちかいます" not in sentence.new_value
    ruby = next(write for write in rows if write.field == FURIGANA_FIELD)
    assert ruby.default_checked
    assert furigana_base_matches(ruby.new_value, sentence.new_value)

    # One run is the whole fix: re-planning after applying every checked row is empty.
    after = _slice_applied([target, donor], plan)
    again = build_plan(
        after,
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
        morph_tokenizer=lambda _text: [],
    )
    assert not again.writes


def test_slice_formatting_uses_matching_donor_ruby_without_a_generator():
    target = _slice_target()
    donor = _slice_donor(ruby=_SLICE_DONOR_RUBY_MATCHING)
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    plan = build_plan(
        [target, donor],
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    sentence = next(write for write in rows if write.field == "Sentence")
    ruby = next(write for write in rows if write.field == FURIGANA_FIELD)
    assert sentence.default_checked
    assert ruby.default_checked
    assert ruby.op == OP_EXPAND_SENTENCE
    assert ruby.new_value == (
        "（ 鬼[おに]）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "（ 桃太郎[ももたろう]）もう 人[ひと]びとをくるしめることはしないとちかうか？"
    )
    assert furigana_base_matches(ruby.new_value, sentence.new_value)
    # An empty ruby is filled with the donor slice.
    empty_target = _slice_target(ruby="")
    plan_fill = build_plan(
        [empty_target, donor],
        cfg,
        scope_note_ids=[empty_target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    fill_rows = [w for w in plan_fill.writes if w.note_id == empty_target.note_id]
    fill_ruby = next(w for w in fill_rows if w.field == FURIGANA_FIELD)
    assert fill_ruby.op == OP_FILL
    assert fill_ruby.default_checked
    assert "scene-furigana" in fill_ruby.badges


def test_slice_formatting_guards_stale_ruby_without_an_engine():
    target = _slice_target()
    donor = _slice_donor(ruby=_SLICE_DONOR_RUBY_STALE)
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    plan = build_plan(
        [target, donor],
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    sentence = next(write for write in rows if write.field == "Sentence")
    assert not sentence.default_checked
    assert "stale-fragment-furigana-risk" in sentence.badges
    assert not any(write.field == FURIGANA_FIELD for write in rows)


def test_slice_formatting_protects_user_authored_ruby_context():
    target = _slice_target(
        ruby="（ 桃太郎[ももたろう]）" + _SLICE_TARGET_RUBY,
    )
    donor = _slice_donor(ruby=_SLICE_DONOR_RUBY_MATCHING)
    plan = build_plan(
        [target, donor],
        _slice_cfg(),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
        morph_tokenizer=lambda _text: [],
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    assert not any(write.field == "Sentence" for write in rows)
    assert not any("slice-formatting-ported" in write.badges for write in rows)


def test_slice_formatting_refuses_divergent_layouts_and_prefers_selected_source():
    target = _slice_card(
        1_000_000,
        "二",
        "に",
        "二[に]",
        "一。　<br><b>二</b>。　<br>三。　<br>四。",
        "",
        "target.mp3",
    )
    donor_one = _slice_card(
        1_000_050,
        "一",
        "いち",
        "一[いち]",
        "（鬼）一。<br>二。三。四。<br>五。",
        "",
        "donor_one.mp3",
    )
    donor_two = _slice_card(
        1_000_060,
        "三",
        "さん",
        "三[さん]",
        "（桃太郎）一。二。<br>三。四。<br>六。",
        "",
        "donor_two.mp3",
    )
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    plan = build_plan(
        [target, donor_one, donor_two],
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    assert not any(write.field == "Sentence" for write in rows)
    assert any("scene slice layouts disagree" in warning for warning in plan.warnings)

    # An explicitly selected donor wins over the disagreement.
    selected = build_plan(
        [target, donor_one, donor_two],
        cfg,
        scope_note_ids=[donor_one.note_id, target.note_id],
        neighbour_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    target_rows = [write for write in selected.writes if write.note_id == target.note_id]
    sentence = next(write for write in target_rows if write.field == "Sentence")
    assert sentence.default_checked
    assert sentence.source_note_id == donor_one.note_id
    assert sentence.new_value == "（鬼）一。<br><b>二</b>。三。四。"


def test_slice_formatting_refuses_extra_spoken_words_and_dirty_donor():
    target = _slice_target()
    # Extra spoken text on the same line as the card's last word is refused.
    same_line_extra = _slice_donor(
        sentence=(
            "（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
            "（桃太郎）もう人びとをくるしめることはしないとちかうか？ちかいます！<br>"
            "（鬼）<b>にどと</b>しません!!"
        ),
        ruby="",
    )
    plan = build_plan(
        [target, same_line_extra],
        _slice_cfg(),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
        morph_tokenizer=lambda _text: [],
    )
    assert not any(w.note_id == target.note_id and w.field == "Sentence" for w in plan.writes)
    # A donor with the same dirty layout is not cleaner: nothing to port.
    same_layout = _slice_donor(
        sentence=_SLICE_TARGET_SENTENCE.replace("<b>人びと</b>", "人びと").replace(
            "くるしめる", "<b>くるしめる</b>"
        ),
        ruby=_SLICE_TARGET_RUBY,
    )
    plan_dirty = build_plan(
        [target, same_layout],
        _slice_cfg(),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
        morph_tokenizer=lambda _text: [],
    )
    assert not any(w.note_id == target.note_id and w.field == "Sentence" for w in plan_dirty.writes)


def test_slice_formatting_places_bold_when_target_has_none():
    target = _slice_target(
        sentence=_SLICE_TARGET_SENTENCE.replace("<b>人びと</b>", "人びと"),
    )
    donor = _slice_donor(ruby=_SLICE_DONOR_RUBY_MATCHING)
    plan = build_plan(
        [target, donor],
        _slice_cfg(batch_regenerate_furigana=False),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    sentence = next(w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence")
    assert sentence.default_checked
    assert "<b>人びと</b>" in sentence.new_value
    assert strip_renderable(sentence.new_value) == strip_renderable(
        sentence.new_value.replace("<b>人びと</b>", "人びと")
    )


def test_slice_formatting_partial_overlap_imports_fixed_section_and_stays_fixpoint():
    from mining_fixer.plan import _slice_formatting_improves

    target = _partial_target()
    donor = _partial_donor()
    sibling = _partial_sibling()
    cfg = _slice_cfg()
    records = [target, donor, sibling]
    plan = build_plan(
        records,
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
        morph_tokenizer=lambda _text: [],
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    sentence = next(write for write in rows if write.field == "Sentence")
    assert sentence.op == OP_EXPAND_SENTENCE
    assert sentence.default_checked
    assert sentence.source_note_id == donor.note_id
    assert sentence.new_value == _PARTIAL_EXPECTED_SENTENCE
    # Only the shared dirty section was imported: donor prefix and target
    # suffix stay, the donor bold is stripped, and target's word is the one bold.
    assert "パシフィスタ" not in sentence.new_value
    assert "🔊" not in sentence.new_value
    assert "わっしらにも" in sentence.new_value
    assert sentence.new_value.count("<b>") == 1
    assert "<b>有益</b>" in sentence.new_value
    assert "<b>社畜</b>" not in sentence.new_value
    assert "ports-scene-formatting" in sentence.badges
    assert "slice-formatting-ported" in sentence.badges
    assert "ruby-will-be-regenerated" in sentence.badges
    assert not any(write.field in ("Sentence Audio", "Picture", "Source") for write in rows)
    ruby = next(write for write in rows if write.field == FURIGANA_FIELD)
    assert ruby.default_checked
    assert furigana_base_matches(ruby.new_value, sentence.new_value)
    assert _slice_formatting_improves(target, donor, tuple(_SLICE_RULES))
    assert not _slice_formatting_improves(donor, target, tuple(_SLICE_RULES))

    # The dirty same-audio sibling is not in scope; re-planning the fixed target
    # alone must not pull it back onto the sibling's worse layout (Q-A2).
    after = _slice_applied(records, plan)
    again = build_plan(
        after,
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
        morph_tokenizer=lambda _text: [],
    )
    assert not again.writes


def test_slice_layout_detection_flags_partial_overlap_and_expands_from_donor():
    target = _partial_target()
    donor = _partial_donor()
    sibling = _partial_sibling()
    cfg = _slice_cfg()
    records = [target, donor, sibling]
    report = detect_issues([target], cfg, context_records=records)
    assert "slice-layout" in report.flags_by_note[target.note_id]
    expanded = expand_scope_with_neighbours(records, cfg, [donor.note_id])
    assert target.note_id in expanded
    assert sibling.note_id in expanded


def test_slice_formatting_partial_overlap_guards_stale_ruby():
    target = _partial_target()
    donor = _partial_donor()
    plan = build_plan(
        [target, donor],
        _slice_cfg(batch_regenerate_furigana=False),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    sentence = next(write for write in rows if write.field == "Sentence")
    assert not sentence.default_checked
    assert "stale-fragment-furigana-risk" in sentence.badges
    assert not any(write.field == FURIGANA_FIELD for write in rows)


def test_slice_formatting_marker_only_guard_and_overlap_probe_edges():
    from mining_fixer.plan import _overlap_probe_matches

    audio = "[sound:probe.mp3]"

    def card(nid, sentence, mod=0):
        return rec(
            nid,
            {
                "Expression": "語",
                "reading": "ご",
                "furigana": "語[ご]",
                "Sentence": sentence,
                "Sentence Audio": audio,
                "Picture": '<img src="p.jpg">',
                "Source": "Ep1 (1m00s)",
            },
            mod=mod,
        )

    candidate = card(100, "（鈴井）一。<br>二。", mod=10)
    marker_only_dirty = card(200, "🔊（鬼）（鈴井）一<br>。<br>二。", mod=10)
    word_extension = card(300, "（鈴井）一。<br>二。<br>前。", mod=20)
    params = {
        "window_ms": 10**12,
        "min_len": 1,
        "repair_rules": (),
        "strip_inline_enabled": False,
        "preferred_source_ids": frozenset(),
        "neighbour_set": frozenset(),
        "key_cache": {},
        "layout_cache": {},
    }
    # A sole marker-only dirtier parent is dropped; a word-extension parent is kept.
    assert not _shared_audio_matches(candidate, {"probe.mp3": [marker_only_dirty]}, **params)
    kept = _shared_audio_matches(candidate, {"probe.mp3": [word_extension]}, **params)
    assert [m.parent.note_id for m in kept] == [300]
    match = kept[0]
    assert match.exact_equal is False
    assert match.boundary_ok is True
    assert match.layout_differs is False
    # With a competing non-marker parent the deferred one stays as a candidate.
    both = _shared_audio_matches(
        candidate, {"probe.mp3": [marker_only_dirty, word_extension]}, **params
    )
    assert sorted(m.parent.note_id for m in both) == [200, 300]

    # Probe discovery works when key length equals probe_len and via suffix only.
    equal_len_index = SceneParentIndex.from_parents({900: rec(900, {"Sentence": "あいうえおか"})})
    equal_len_target = rec(1, {"Sentence": "あいうえお"})
    assert [
        m.parent.note_id
        for m in _overlap_probe_matches(
            equal_len_target, equal_len_index, window_ms=10**12, min_len=5, repair_rules=()
        )
    ] == [900]
    suffix_index = SceneParentIndex.from_parents({901: rec(901, {"Sentence": "んきくけこさ"})})
    suffix_target = rec(2, {"Sentence": "あいうえおかきくけこさ"})
    assert [
        m.parent.note_id
        for m in _overlap_probe_matches(
            suffix_target, suffix_index, window_ms=10**12, min_len=5, repair_rules=()
        )
    ] == [901]


def test_slice_layout_partial_overlap_expand_scope_suffix_and_containment():
    def audio_card(nid, sentence, audio):
        return rec(
            nid,
            {
                "Expression": "語",
                "reading": "ご",
                "furigana": "語[ご]",
                "Sentence": sentence,
                "Sentence Audio": f"[sound:{audio}]",
                "Picture": '<img src="p.jpg">',
                "Source": "Ep1 (1m00s)",
            },
        )

    selected = audio_card(1000, "まさか<br>パンクを消すとは。<br>社畜だよ。", "sel.mp3")
    dirty_suffix_target = audio_card(
        2000, "前置き。<br>まさか<br>パンクを<br>消すとは。", "target.mp3"
    )
    cfg = _slice_cfg(min_sentence_len=6)
    expanded = expand_scope_with_neighbours(
        [selected, dirty_suffix_target], cfg, [selected.note_id]
    )
    assert dirty_suffix_target.note_id in expanded

    # A candidate that merely contains the selected key is not a mutual overlap.
    contains_selected = audio_card(
        3000, "まさか<br>パンクを消すとは。<br>社畜だよ。<br>後置き。", "other.mp3"
    )
    expanded_contain = expand_scope_with_neighbours(
        [selected, contains_selected], cfg, [selected.note_id]
    )
    assert contains_selected.note_id not in expanded_contain


def test_selecting_cleaner_donor_expands_scope_to_shorter_audio_neighbours():
    target = _slice_target()
    sibling = _slice_sibling()
    donor = _slice_donor(ruby=_SLICE_DONOR_RUBY_MATCHING)
    unrelated = _slice_card(
        1742216699999,
        "別語",
        "べつご",
        "別語[べつご]",
        "まったく関係のない別の台詞です。",
        "",
        "unrelated.mp3",
    )
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    records = [target, sibling, donor, unrelated]
    expanded = expand_scope_with_neighbours(records, cfg, [donor.note_id])
    assert expanded == [donor.note_id, sibling.note_id, target.note_id]
    neighbours = [nid for nid in expanded if nid != donor.note_id]
    plan = build_plan(
        records,
        cfg,
        scope_note_ids=expanded,
        neighbour_note_ids=neighbours,
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    for note_id, expected_bold in (
        (target.note_id, "<b>人びと</b>"),
        (sibling.note_id, "<b>くるしめる</b>"),
    ):
        rows = [w for w in plan.writes if w.note_id == note_id]
        sentence = next(w for w in rows if w.field == "Sentence")
        assert sentence.default_checked
        assert sentence.source_note_id == donor.note_id
        assert expected_bold in sentence.new_value
        assert "scene-neighbour" in sentence.badges
        assert "ports-scene-formatting" in sentence.badges
    assert not any(w.note_id == donor.note_id and w.field == "Sentence" for w in plan.writes)
    assert not any(w.note_id == unrelated.note_id for w in plan.writes)
    after = _slice_applied(records, plan)
    again = build_plan(
        after,
        cfg,
        scope_note_ids=expanded,
        media_exists=lambda _name: True,
        morph_tokenizer=lambda _text: [],
    )
    assert not again.writes


def test_slice_formatting_helper_guards_and_private_writes():
    from dataclasses import replace

    from mining_fixer.plan import (
        _ruby_user_context_present,
        _slice_formatting_improves,
        _slice_formatting_writes_for,
    )

    rules = tuple(_SLICE_RULES)
    target = _slice_target()
    donor = _slice_donor(ruby=_SLICE_DONOR_RUBY_MATCHING)

    # _slice_formatting_improves branches.
    assert _slice_formatting_improves(target, donor, rules)
    assert not _slice_formatting_improves(rec(1, {"Sentence": ""}), donor, rules)
    assert not _slice_formatting_improves(target, rec(2, {"Sentence": ""}), rules)
    inline_target = rec(3, {"Sentence": "本町(ほんちゅう)通り"})
    assert not _slice_formatting_improves(inline_target, donor, rules)
    inline_donor = rec(4, {"Sentence": "前 本町(ほんちゅう)通り 後"})
    assert not _slice_formatting_improves(target, inline_donor, rules)
    clean_plain = rec(40, {"Sentence": "前本町通り！後"})
    dirty_inline = rec(41, {"Sentence": "前　本町(ほんちゅう)　通り"})
    assert not _slice_formatting_improves(dirty_inline, clean_plain, rules)
    assert not _slice_formatting_improves(
        rec(42, {"Sentence": "前　本町　通り"}),
        rec(43, {"Sentence": "前本町(ほんちゅう)通り！後"}),
        rules,
    )
    assert not _slice_formatting_improves(rec(5, {"Sentence": "あい"}), donor, rules)
    assert not _slice_formatting_improves(
        rec(6, {"Sentence": _SLICE_TARGET_SENTENCE}),
        rec(7, {"Sentence": _SLICE_TARGET_SENTENCE}),
        rules,
    )
    assert not _slice_formatting_improves(
        target, rec(8, {"Sentence": "まったく別の長い文章です"}), rules
    )
    dirty_donor = _slice_donor(
        sentence=_SLICE_TARGET_SENTENCE.replace("<b>人びと</b>", "人びと").replace(
            "くるしめる", "<b>くるしめる</b>"
        ),
        ruby=_SLICE_TARGET_RUBY,
    )
    assert not _slice_formatting_improves(target, dirty_donor, rules)

    # _ruby_user_context_present branches.
    assert not _ruby_user_context_present("", "文")
    assert not _ruby_user_context_present("あいう", "あいう")
    assert not _ruby_user_context_present("（鬼）あいう", "（鬼）あいう")
    assert _ruby_user_context_present("（鬼）あいう", "あいう")
    assert _ruby_user_context_present("！あいう", "あいう")

    from mining_fixer.normalize import norm_sentence_match, strip_speaker_tags_from_key

    def run(
        card,
        donors,
        *,
        preferred=frozenset(),
        ruby_available=False,
    ):
        projected = {
            d.note_id: replace(
                d,
                fields={
                    **d.fields,
                    "Sentence": strip_speaker_tags_from_key(norm_sentence_match(d.get("Sentence"))),
                },
            )
            for d in donors
            if d.notetype_id == card.notetype_id
        }
        kwargs = {
            "window_ms": 3 * 86_400_000,
            "min_len": 6,
            "repair_rules": rules,
            "cache": {},
            "morph_tokenizer": None,
            "parent_index": None,
            "preferred_source_ids": preferred,
            "ruby_regeneration_available": ruby_available,
            "slice_parent_index": SceneParentIndex.from_parents(projected, None),
        }
        return _slice_formatting_writes_for(
            card, {d.note_id: d for d in donors}, _slice_cfg(), **kwargs
        )

    # Early guards.
    assert run(rec(10, {"Sentence": ""}), [donor]) == ([], None)
    no_audio = replace(target, fields={**target.fields, "Sentence Audio": ""})
    assert run(no_audio, [donor]) == ([], None)
    word_media = replace(
        target, fields={**target.fields, "Sentence Audio": "[sound:yomitan_audio.mp3]"}
    )
    assert run(word_media, [donor]) == ([], None)
    inline_card = replace(target, fields={**target.fields, "Sentence": "本町(ほんちゅう)通り"})
    assert run(inline_card, [donor]) == ([], None)
    context_ruby = "（ 桃太郎[ももたろう]）" + target.get(FURIGANA_FIELD)
    context_card = replace(target, fields={**target.fields, FURIGANA_FIELD: context_ruby})
    assert run(context_card, [donor]) == ([], None)

    # Wrong-note-type donor is skipped.
    wrong_type = replace(donor, notetype_id=2)
    assert run(target, [wrong_type]) == ([], None)
    # ... including when its raw text matches and it reaches the donor loop.
    simple_target = _slice_card(
        100,
        "二",
        "に",
        "二[に]",
        "一。　<br><b>二</b>。　<br>三。　<br>四。",
        "",
        "t.mp3",
    )
    simple_donor = _slice_card(
        200,
        "一",
        "いち",
        "一[いち]",
        "一。二。三。四。五。",
        "",
        "d.mp3",
    )
    assert run(simple_target, [simple_donor])[0]
    wrong_type_simple = replace(simple_donor, notetype_id=2)
    assert run(simple_target, [wrong_type_simple]) == ([], None)

    # Stale ruby (donor ruby layout differs from the new sentence): unchecked
    # without an engine, ruby-will-be-regenerated with one.
    bad_ruby = _SLICE_DONOR_RUBY_MATCHING.replace("ど、どうか", "ど、<br>どうか", 1)
    bad_ruby_donor = _slice_donor(ruby=bad_ruby)
    writes, warning = run(target, [bad_ruby_donor])
    assert warning is None
    assert len(writes) == 1
    assert writes[0].field == "Sentence"
    assert not writes[0].default_checked
    assert "stale-fragment-furigana-risk" in writes[0].badges
    assert not any(w.field == FURIGANA_FIELD for w in writes)
    writes_regen, _ = run(target, [bad_ruby_donor], ruby_available=True)
    assert writes_regen[0].default_checked
    assert "ruby-will-be-regenerated" in writes_regen[0].badges

    # Matching donor ruby slice + tags/id badges on the real-shaped pair.
    writes_real, _ = run(target, [donor])
    sentence_real = writes_real[0]
    assert sentence_real.default_checked
    assert sentence_real.group_id == f"scene-{target.note_id}-{donor.note_id}"
    assert "added-gap:0.0h" in sentence_real.badges
    assert sentence_real.source_note_id == donor.note_id

    # Group agreement and donor selection.
    target2 = _slice_card(
        1000,
        "二",
        "に",
        "二[に]",
        "一。　<br><b>二</b>。　<br>三。　<br>四。",
        "",
        "t.mp3",
    )
    donor_a = _slice_card(
        1100,
        "一",
        "いち",
        "一[いち]",
        "（鬼）一。<br>二。三。四。<br>五。",
        "",
        "a.mp3",
    )
    donor_a2 = replace(donor_a, note_id=1200)
    donor_b = _slice_card(
        1300,
        "三",
        "さん",
        "三[さん]",
        "（桃太郎）一。二。<br>三。四。<br>六。",
        "",
        "b.mp3",
    )
    # Two agreeing donors corroborate one layout against a single divergent one.
    chosen, _ = run(target2, [donor_a, donor_a2, donor_b])
    assert chosen
    assert chosen[0].source_note_id in (donor_a.note_id, donor_a2.note_id)
    assert "（鬼）" in chosen[0].new_value
    # Preferred source wins inside the agreeing group.
    preferred, _ = run(target2, [donor_a, donor_a2], preferred=frozenset({donor_a2.note_id}))
    assert preferred[0].source_note_id == donor_a2.note_id
    # Closer donor (by absolute note-id gap) wins when both are before target.
    early_a = replace(donor_a, note_id=100)
    early_b = replace(donor_a, note_id=200)
    closest, _ = run(target2, [early_a, early_b])
    assert closest[0].source_note_id == 200
    # Two preferred groups disagreeing stay blocked.
    divergent, warning = run(
        target2,
        [donor_a, donor_a2, donor_b],
        preferred=frozenset({donor_a.note_id, donor_b.note_id}),
    )
    assert divergent == []
    assert warning == "scene slice layouts disagree — left alone"


def test_slice_formatting_expand_scope_rule_filter_and_boundaries(monkeypatch):
    from dataclasses import replace

    from mining_fixer import plan as plan_module

    captured = []

    def fake_true(target, donor, rules):
        captured.append(rules)
        return True

    monkeypatch.setattr(plan_module, "_slice_formatting_improves", fake_true)

    donor = _slice_donor()
    target = _slice_target()
    cfg_true = _slice_cfg(
        sentence_repair_rules=[
            "strip-arrows",
            "strip-inline-readings",
            "unknown-rule",
            "strip-nbsp",
        ]
    )
    cfg_true.pop("batch_strip_inline_readings")
    assert target.note_id in plan_module.expand_scope_with_neighbours(
        [target, donor], cfg_true, [donor.note_id]
    )
    assert captured[-1] == ("strip-arrows", "strip-inline-readings", "strip-nbsp")
    cfg_false = _slice_cfg(
        sentence_repair_rules=["strip-inline-readings", "strip-arrows"],
        batch_strip_inline_readings=False,
    )
    assert target.note_id in plan_module.expand_scope_with_neighbours(
        [target, donor], cfg_false, [donor.note_id]
    )
    assert captured[-1] == ("strip-arrows",)

    # Boundary cases for the empty-audio and differing-audio candidate branches.
    def card(nid, sentence, audio):
        return _slice_card(nid, "語", "ご", "語[ご]", sentence, "", audio)

    def with_audio(record, value):
        return replace(record, fields={**record.fields, "Sentence Audio": value})

    selected = card(5000, "あいうえおか", "sel.mp3")
    cfg = _slice_cfg(min_sentence_len=6)
    exact_empty = with_audio(card(5001, "あいう", "x.mp3"), "")
    short_empty = with_audio(card(5002, "あい", "x.mp3"), "")
    other_empty = with_audio(card(5003, "かきく", "x.mp3"), "")
    expanded = plan_module.expand_scope_with_neighbours(
        [selected, exact_empty, short_empty, other_empty], cfg, [selected.note_id]
    )
    assert expanded == [selected.note_id, exact_empty.note_id]

    # Selected key too short for min_len rejects an otherwise-contained fragment.
    tiny_sel = card(5100, "あいうえ", "sel2.mp3")
    tiny_empty = with_audio(card(5101, "あいう", "x.mp3"), "")
    assert plan_module.expand_scope_with_neighbours(
        [tiny_sel, tiny_empty], cfg, [tiny_sel.note_id]
    ) == [tiny_sel.note_id]

    audio_exact = card(5201, "あいう", "other.mp3")
    audio_same_len = card(5202, "あいうえおか", "other2.mp3")
    audio_other = card(5203, "かきく", "other3.mp3")
    expanded_audio = plan_module.expand_scope_with_neighbours(
        [selected, audio_exact, audio_same_len, audio_other], cfg, [selected.note_id]
    )
    assert expanded_audio == [selected.note_id, audio_exact.note_id]

    # A candidate rejected by the layout-improvement check stays out.
    refused = card(5204, "あいう", "other4.mp3")
    monkeypatch.setattr(
        plan_module,
        "_slice_formatting_improves",
        lambda target, donor, rules: target.note_id != refused.note_id,
    )
    assert plan_module.expand_scope_with_neighbours(
        [selected, refused], cfg, [selected.note_id]
    ) == [selected.note_id]


def test_slice_formatting_build_plan_guards_and_indexing(monkeypatch):
    from dataclasses import replace

    from mining_fixer import plan as plan_module
    from mining_fixer.plan import OP_EXPAND_SENTENCE, PlannedWrite

    original_slice_writes = plan_module._slice_formatting_writes_for
    donor = _slice_donor(ruby=_SLICE_DONOR_RUBY_MATCHING)
    target = _slice_target()

    # Scene propagation off: no slice helper call.
    calls = []
    monkeypatch.setattr(
        plan_module,
        "_slice_formatting_writes_for",
        lambda *args, **kwargs: calls.append(kwargs) or ([], None),
    )
    plan_module.build_plan(
        [target, donor],
        _slice_cfg(batch_scene_propagation=False),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
    )
    assert calls == []

    # Sentence not replaceable: no slice helper call, and no slice indexing.
    calls.clear()
    indexing = []
    original_from_parents = plan_module.SceneParentIndex.from_parents

    def tracking_from_parents(parents_by_id, cache=None):
        indexing.append(len(parents_by_id))
        return original_from_parents(parents_by_id, cache)

    monkeypatch.setattr(plan_module.SceneParentIndex, "from_parents", tracking_from_parents)
    plan_module.build_plan(
        [target, donor],
        _slice_cfg(scene_replace_fields=["Source"]),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
    )
    assert calls == []
    assert indexing == []

    # never_copy_fields carrying Sentence disables slice sentence replacement.
    plan_module.build_plan(
        [target, donor],
        _slice_cfg(never_copy_fields=["Sentence"]),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
    )
    assert calls == []

    # Another gap lets the index build; has_slice_targets must still be true
    # only for a replaceable non-empty scene-audio sentence.
    def index_count(records, cfg, scope=None):
        indexing.clear()
        monkeypatch.setattr(
            plan_module,
            "_slice_formatting_writes_for",
            lambda *args, **kwargs: ([], None),
        )
        plan_module.build_plan(
            records,
            cfg,
            scope_note_ids=scope or [r.note_id for r in records],
            media_exists=lambda _name: True,
        )
        return len(indexing)

    base_gap_card = _slice_card(6000, "語", "ご", "語[ご]", "別の文です。", "", "")
    gap_card = replace(base_gap_card, fields={**base_gap_card.fields, "Picture": ""})
    assert index_count([target, gap_card], _slice_cfg()) == 2
    assert index_count([target, gap_card], _slice_cfg(scene_replace_fields=["Source"])) == 1
    assert index_count([gap_card, donor], _slice_cfg(), [gap_card.note_id]) == 1
    empty_sentence_gap = replace(
        gap_card, fields={**gap_card.fields, "Sentence": "", "Sentence Audio": "[sound:a.mp3]"}
    )
    assert index_count([empty_sentence_gap, donor], _slice_cfg(), [gap_card.note_id]) == 1
    no_audio_gap = replace(
        gap_card, fields={**gap_card.fields, "Sentence Audio": "", "Picture": ""}
    )
    assert index_count([no_audio_gap, donor], _slice_cfg(), [gap_card.note_id]) == 1
    word_audio_gap = replace(
        gap_card,
        fields={**gap_card.fields, "Sentence Audio": "[sound:yomitan_audio.mp3]"},
    )
    assert index_count([word_audio_gap, donor], _slice_cfg(), [gap_card.note_id]) == 1

    # Existing checked Sentence write blocks the helper; a lone other-field
    # checked write does not.
    calls.clear()
    monkeypatch.setattr(
        plan_module,
        "_slice_formatting_writes_for",
        lambda *args, **kwargs: calls.append(kwargs) or ([], None),
    )
    sentence_row = PlannedWrite(
        note_id=target.note_id,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=target.get("Sentence"),
        new_value="（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!",
        default_checked=True,
    )
    monkeypatch.setattr(plan_module, "_scene_writes_for", lambda *a, **k: ([sentence_row], None))
    gap_target = replace(target, fields={**target.fields, "Picture": ""})
    plan_module.build_plan(
        [gap_target, donor],
        _slice_cfg(),
        scope_note_ids=[gap_target.note_id],
        media_exists=lambda _name: True,
    )
    assert calls == []
    other_row = replace(sentence_row, field="Picture", op=OP_FILL, old_value="")
    monkeypatch.setattr(plan_module, "_scene_writes_for", lambda *a, **k: ([other_row], None))
    plan_module.build_plan(
        [gap_target, donor],
        _slice_cfg(),
        scope_note_ids=[gap_target.note_id],
        media_exists=lambda _name: True,
    )
    assert len(calls) == 1

    # ruby_regeneration_available mirrors furigana_tier and generator presence.
    calls.clear()
    plan_module.build_plan(
        [target, donor],
        _slice_cfg(batch_regenerate_furigana=False),
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        furigana_generator=_slice_engine,
    )
    assert calls and calls[0]["ruby_regeneration_available"] is False

    # Divergent slice donors report the card label (empty Expression fallback).
    target2 = _slice_card(
        1000,
        "二",
        "に",
        "二[に]",
        "一。　<br><b>二</b>。　<br>三。　<br>四。",
        "",
        "t.mp3",
    )
    donor_one = _slice_card(
        1100,
        "一",
        "いち",
        "一[いち]",
        "（鬼）一。<br>二。三。四。<br>五。",
        "",
        "a.mp3",
    )
    donor_two = _slice_card(
        1200,
        "三",
        "さん",
        "三[さん]",
        "（桃太郎）一。二。<br>三。四。<br>六。",
        "",
        "b.mp3",
    )
    monkeypatch.setattr(plan_module, "_slice_formatting_writes_for", original_slice_writes)
    plan = plan_module.build_plan(
        [target2, donor_one, donor_two],
        _slice_cfg(batch_regenerate_furigana=False),
        scope_note_ids=[target2.note_id],
        media_exists=lambda _name: True,
    )
    assert any("(二)" in warning for warning in plan.warnings)


def test_slice_layout_detection_flags_cleaner_donor_in_bounded_context():
    from mining_fixer.plan import detect_issues

    target = _slice_target()
    donor = _slice_donor()
    cfg = _slice_cfg()

    own_only = detect_issues([target], cfg)
    assert "slice-layout" not in own_only.flags_by_note.get(target.note_id, ())
    with_context = detect_issues([target], cfg, context_records=[target, donor])
    assert with_context.flags_by_note[target.note_id] == ("slice-layout",)
    assert with_context.category_counts["slice-layout"] == 1
    assert with_context.cards_with_issues == 1
    assert with_context.any_flagged == 1

    dirty_donor = _slice_donor(
        sentence=_SLICE_TARGET_SENTENCE.replace("<b>人びと</b>", "人びと").replace(
            "くるしめる", "<b>くるしめる</b>"
        ),
        ruby=_SLICE_TARGET_RUBY,
    )
    assert "slice-layout" not in detect_issues(
        [target], cfg, context_records=[target, dirty_donor]
    ).flags_by_note.get(target.note_id, ())
    assert detect_issues([target], cfg, context_records=[target, donor]).flags_by_note[
        target.note_id
    ] == ("slice-layout",)
    assert "slice-layout" not in detect_issues(
        [target], {**cfg, "batch_scene_propagation": False}, context_records=[target, donor]
    ).flags_by_note.get(target.note_id, ())
    assert "slice-layout" not in detect_issues(
        [target], {**cfg, "scene_replace_fields": ["Source"]}, context_records=[target, donor]
    ).flags_by_note.get(target.note_id, ())
    assert "slice-layout" not in detect_issues(
        [target], {**cfg, "never_copy_fields": ["Sentence"]}, context_records=[target, donor]
    ).flags_by_note.get(target.note_id, ())

    from dataclasses import replace

    word_media_target = replace(
        target, fields={**target.fields, "Sentence Audio": "[sound:yomitan_audio.mp3]"}
    )
    assert "slice-layout" not in detect_issues(
        [word_media_target], cfg, context_records=[word_media_target, donor]
    ).flags_by_note.get(target.note_id, ())
    word_media_donor = replace(
        donor, fields={**donor.fields, "Sentence Audio": "[sound:yomitan_audio.mp3]"}
    )
    assert "slice-layout" not in detect_issues(
        [target], cfg, context_records=[target, word_media_donor]
    ).flags_by_note.get(target.note_id, ())
    context_ruby = "（ 桃太郎[ももたろう]）" + target.get(FURIGANA_FIELD)
    ruby_context_target = replace(target, fields={**target.fields, FURIGANA_FIELD: context_ruby})
    assert "slice-layout" not in detect_issues(
        [ruby_context_target], cfg, context_records=[ruby_context_target, donor]
    ).flags_by_note.get(target.note_id, ())
    locked = rec(
        target.note_id,
        dict(target.fields),
        tags=("no-autofill",),
        mod=target.mod,
    )
    locked_report = detect_issues([locked], cfg, context_records=[locked, donor])
    assert locked_report.opted_out == 1
    assert locked.note_id not in locked_report.flags_by_note


def test_slice_layout_detection_guards_empty_inline_and_clean_layouts():
    from dataclasses import replace

    from mining_fixer.plan import detect_issues

    cfg = {key: value for key, value in _slice_cfg().items() if key != "batch_scene_propagation"}
    donor = _slice_donor()
    target = _slice_target()
    assert (
        "slice-layout"
        in detect_issues([target], cfg, context_records=[target, donor]).flags_by_note[
            target.note_id
        ]
    )

    empty_target = replace(target, fields={**target.fields, "Sentence": ""})
    assert "slice-layout" not in detect_issues(
        [empty_target], cfg, context_records=[empty_target, donor]
    ).flags_by_note.get(target.note_id, ())

    inline_target = _slice_card(
        7000,
        "本町",
        "ほんちゅう",
        "本町[ほんちゅう]",
        "前　本町(ほんちゅう)　通り",
        "",
        "inline.mp3",
    )
    clean_donor = _slice_card(
        7001,
        "前",
        "まえ",
        "前[まえ]",
        "前本町通り！後",
        "",
        "clean.mp3",
    )
    assert "slice-layout" not in detect_issues(
        [inline_target], cfg, context_records=[inline_target, clean_donor]
    ).flags_by_note.get(inline_target.note_id, ())

    clean_target = _slice_card(
        7100,
        "本町",
        "ほんちゅう",
        "本町[ほんちゅう]",
        "前本町通り。",
        "",
        "clean-target.mp3",
    )
    assert "slice-layout" not in detect_issues(
        [clean_target], cfg, context_records=[clean_target, clean_donor]
    ).flags_by_note.get(clean_target.note_id, ())


# --- slice formatting: tagged overlap with a glued trailing self-overlap ----

_GLUED_TARGET_ID = 1743106029208
_GLUED_SIBLING_ID = 1743106103742
_GLUED_DONOR_ID = 1743106261836
_GLUED_TARGET_SENTENCE = (
    "（真人）順平は死体に<b>慣れてる</b>の？<br>どうでしょう<br>"
    "それが僕の母だったら<br>取り乱し 真人さんを<br>"
    "憎んでいたかもしれません<br>でも 僕は<br>"
    "人間の醜悪さを知っています順平は死"
)
_GLUED_SIBLING_SENTENCE = (
    "（真人）順平は死体に慣れてるの？<br>どうでしょう<br>"
    "それが僕の母だったら<br>取り乱し 真人さんを<br>"
    "憎んでいたかもしれません<br>でも 僕は<br>"
    "人間の<b>醜悪</b>さを知っています順平は死"
)
_GLUED_TARGET_RUBY = (
    "（ 真人[まさと]） 順平[じゅんぺい]は 死体[したい]に 慣[な]れてるの？<br>"
    "どうでしょう<br>それが 僕[ぼく]の 母[はは]だったら<br>"
    " 取り乱[とりみだ]し 真人[まさと]さんを<br>"
    " 憎[にく]んでいたかもしれません<br>でも 僕[ぼく]は<br>"
    " 人間[にんげん]の 醜悪[しゅうあく]さを 知[し]っています 順平[じゅんぺい]は 死[し]"
)
_GLUED_DONOR_SENTENCE = (
    "（真人）順平は死体に慣れてるの？<br>（順平）どうでしょう<br>"
    "それが僕の母だったら<br>取り乱し 真人さんを憎んでいたかもしれません<br>"
    "でも 僕は<br>人間の醜悪さを知っています<br>だから<br>"
    "他人に何も期待していないし<br>他人の死に<br>"
    "何も思うところはありませんし<br>無関心こそ<br>"
    "人間の行き着くべき<b>美徳</b>です"
)
_GLUED_DONOR_RUBY = (
    "（ 真人[まさと]） 順平[じゅんぺい]は 死体[したい]に 慣[な]れてるの？<br>"
    "（ 順平[じゅんぺい]）どうでしょう<br>それが 僕[ぼく]の 母[はは]だったら<br>"
    " 取り乱[とりみだ]し 真人[まさと]さんを 憎[にく]んでいたかもしれません<br>"
    "でも 僕[ぼく]は<br> 人間[にんげん]の 醜悪[しゅうあく]さを 知[し]っています<br>"
    "だから<br> 他人[たにん]に 何[なに]も 期待[きたい]していないし<br>"
    " 他人[たにん]の 死[し]に<br> 何[なに]も 思[おも]うところはありませんし<br>"
    " 無関心[むかんしん]こそ<br> 人間[にんげん]の 行き着[いきつ]くべき 美徳[びとく]です"
)


def _glued_tokenizer(text):
    if text == "慣れてる":
        return [
            MorphToken("慣れ", "動詞", "慣れる", "ナレ"),
            MorphToken("てる", "動詞", "てる", "テル"),
        ]
    if text == "慣れる":
        return [MorphToken("慣れる", "動詞", "慣れる", "ナレル")]
    return []


def _glued_target(**overrides):
    fields = {
        "sentence": _GLUED_TARGET_SENTENCE,
        "ruby": _GLUED_TARGET_RUBY,
        "audio": "7mvh1a4h",
    }
    fields.update(overrides)
    return _slice_card(
        _GLUED_TARGET_ID,
        "慣れる",
        "なれる",
        "慣[な]れる",
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
    )


def _glued_sibling(**overrides):
    fields = {
        "sentence": _GLUED_SIBLING_SENTENCE,
        "ruby": _GLUED_TARGET_RUBY,
        "audio": "7mvh1a4h",
    }
    fields.update(overrides)
    return _slice_card(
        _GLUED_SIBLING_ID,
        "醜悪",
        "しゅうあく",
        "醜悪[しゅうあく]",
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
    )


def _glued_donor(**overrides):
    fields = {
        "sentence": _GLUED_DONOR_SENTENCE,
        "ruby": _GLUED_DONOR_RUBY,
        "audio": "arRGf9E4",
    }
    fields.update(overrides)
    return _slice_card(
        _GLUED_DONOR_ID,
        "美徳",
        "びとく",
        "美徳[びとく]",
        fields["sentence"],
        fields["ruby"],
        fields["audio"],
        tags=("yomitan", "Cards_For_The_Afterlife"),
    )


def test_slice_formatting_repairs_target_tag_and_glued_trailing_self_overlap():
    target = _glued_target()
    sibling = _glued_sibling()
    donor = _glued_donor()
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    plan = build_plan(
        [target, donor],
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=_glued_tokenizer,
    )
    rows = [write for write in plan.writes if write.note_id == target.note_id]
    sentence = next(write for write in rows if write.field == "Sentence")
    assert sentence.op == OP_EXPAND_SENTENCE
    assert sentence.default_checked
    assert sentence.source_note_id == donor.note_id
    assert sentence.new_value == (
        "（真人）順平は死体に<b>慣れてる</b>の？<br>（順平）どうでしょう<br>"
        "それが僕の母だったら<br>取り乱し 真人さんを憎んでいたかもしれません<br>"
        "でも 僕は<br>人間の醜悪さを知っています"
    )
    assert "ports-scene-formatting" in sentence.badges
    assert "slice-formatting-ported" in sentence.badges
    assert "fragment-kept-in-scene" in sentence.badges
    assert not any(write.field in ("Sentence Audio", "Picture", "Source") for write in rows)
    ruby = next(write for write in rows if write.field == FURIGANA_FIELD)
    assert ruby.default_checked
    assert "ruby-will-be-regenerated" not in ruby.badges
    assert ruby.new_value == (
        "（ 真人[まさと]） 順平[じゅんぺい]は 死体[したい]に 慣[な]れてるの？<br>"
        "（ 順平[じゅんぺい]）どうでしょう<br>それが 僕[ぼく]の 母[はは]だったら<br>"
        " 取り乱[とりみだ]し 真人[まさと]さんを 憎[にく]んでいたかもしれません<br>"
        "でも 僕[ぼく]は<br> 人間[にんげん]の 醜悪[しゅうあく]さを 知[し]っています"
    )
    assert furigana_base_matches(ruby.new_value, sentence.new_value)

    after = _slice_applied([target, donor], plan)
    again = build_plan(
        after,
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=_glued_tokenizer,
    )
    assert not again.writes

    # The same-glued sibling sharing the shorter audio receives its own bold.
    sibling_plan = build_plan(
        [target, sibling, donor],
        cfg,
        scope_note_ids=[target.note_id, sibling.note_id],
        neighbour_note_ids=[sibling.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=_glued_tokenizer,
    )
    sibling_sentence = next(
        write
        for write in sibling_plan.writes
        if write.note_id == sibling.note_id and write.field == "Sentence"
    )
    assert sibling_sentence.default_checked
    assert sibling_sentence.source_note_id == donor.note_id
    assert sibling_sentence.new_value == (
        "（真人）順平は死体に慣れてるの？<br>（順平）どうでしょう<br>"
        "それが僕の母だったら<br>取り乱し 真人さんを憎んでいたかもしれません<br>"
        "でも 僕は<br>人間の<b>醜悪</b>さを知っています"
    )
    after_sibling = _slice_applied([target, sibling, donor], sibling_plan)
    again_sibling = build_plan(
        after_sibling,
        cfg,
        scope_note_ids=[target.note_id, sibling.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=_glued_tokenizer,
    )
    assert not again_sibling.writes


def test_slice_layout_detection_flags_glued_trailing_self_overlap_target():
    from mining_fixer.plan import detect_issues

    target = _glued_target()
    donor = _glued_donor()
    cfg = _slice_cfg()
    assert "slice-layout" not in detect_issues([target], cfg).flags_by_note.get(target.note_id, ())
    report = detect_issues([target], cfg, context_records=[target, donor])
    assert "slice-layout" in report.flags_by_note[target.note_id]


def test_slice_formatting_expansion_carries_glued_tail_target_and_sibling():
    target = _glued_target()
    sibling = _glued_sibling()
    donor = _glued_donor()
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    expanded = expand_scope_with_neighbours([target, sibling, donor], cfg, [donor.note_id])
    assert expanded == [donor.note_id, target.note_id, sibling.note_id]
    plan = build_plan(
        [target, sibling, donor],
        cfg,
        scope_note_ids=expanded,
        neighbour_note_ids=[target.note_id, sibling.note_id],
        media_exists=lambda _name: True,
        morph_tokenizer=_glued_tokenizer,
    )
    for note_id, expected_bold in (
        (target.note_id, "<b>慣れてる</b>"),
        (sibling.note_id, "<b>醜悪</b>"),
    ):
        sentence = next(
            write for write in plan.writes if write.note_id == note_id and write.field == "Sentence"
        )
        assert sentence.default_checked
        assert sentence.source_note_id == donor.note_id
        assert expected_bold in sentence.new_value
        assert "scene-neighbour" in sentence.badges
        assert "slice-formatting-ported" in sentence.badges


def test_slice_formatting_word_mined_repeated_word_inherits_speaker_and_breaks():
    # Live regression (倒産 1743250030349 -> オーナー 1743250066935): both
    # share Sentence Audio and have empty cloze-*; the target word オーナー
    # appears twice in the sentence, and the donor added （老人） and merged
    # lines with a space. The target's own <b>オーナー</b> context anchors the
    # unique occurrence so the fix ships checked in one Apply.
    audio = "[sound:ep8_293893.mp3]"
    tosan = rec(
        1743250030349,
        {
            "Expression": "倒産",
            "reading": "とうさん",
            "furigana": "倒産[とうさん]",
            "Sentence": (
                "この美術館 なくなっちゃうんですか？<br>"
                "（老人）ええ\u3000前のオーナーの会社が<b>倒産</b>して<br>"
                "あの真中オーナーに売ったんです"
            ),
            "Sentence (furigana)": (
                "この 美術館[びじゅつかん] なくなっちゃうんですか？<br>"
                "（老人） ええ\u3000 前[まえ]のオーナーの 会社[かいしゃ]が 倒産[とうさん]して<br>"
                "あの 真中[まんなか]オーナーに 売[う]ったんです"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="ep8.webp">',
            "Source": "Ep8 (4m56s)",
            "cloze-prefix": "",
            "cloze-body": "",
            "cloze-suffix": "",
        },
        tags=("Cards_For_The_Afterlife", "yomitan"),
        mod=1798559288,
    )
    owner = rec(
        1743250066935,
        {
            "Expression": "オーナー",
            "reading": "オーナー",
            "furigana": "オーナー",
            "Sentence": (
                "この美術館<br>なくなっちゃうんですか？<br>"
                "ええ\u3000前の<b>オーナー</b>の会社が<br>"
                "倒産して<br>あの真中オーナーに売ったんです"
            ),
            "Sentence (furigana)": (
                "この 美術館[びじゅつかん]<br>なくなっちゃうんですか？<br>"
                "ええ\u3000 前[まえ]のオーナーの 会社[かいしゃ]が<br>"
                " 倒産[とうさん]して—<br>あの 真中[まんなか]オーナーに 売[う]ったんです"
            ),
            "Sentence Audio": audio,
            "Picture": '<img src="ep8.webp">',
            "Source": "Ep8 (4m56s)",
            "cloze-prefix": "",
            "cloze-body": "",
            "cloze-suffix": "",
        },
        tags=("yomitan",),
        mod=1798559473,
    )
    records = [tosan, owner]
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    for selected_id in (owner.note_id, tosan.note_id):
        expanded = expand_scope_with_neighbours(records, cfg, [selected_id])
        assert set(expanded) == {tosan.note_id, owner.note_id}
        neighbours = [nid for nid in expanded if nid != selected_id]
        plan = build_plan(
            records,
            cfg,
            scope_note_ids=expanded,
            neighbour_note_ids=neighbours,
            media_exists=lambda _name: True,
        )
        sent = next(w for w in plan.writes if w.note_id == owner.note_id and w.field == "Sentence")
        assert sent.default_checked
        assert sent.source_note_id == tosan.note_id
        assert sent.new_value == (
            "この美術館 なくなっちゃうんですか？<br>"
            "（老人）ええ\u3000前の<b>オーナー</b>の会社が倒産して<br>"
            "あの真中オーナーに売ったんです"
        )
        assert "bold-retargeted-to-expression" in sent.badges
        ruby = next(
            w for w in plan.writes if w.note_id == owner.note_id and w.field == FURIGANA_FIELD
        )
        assert ruby.default_checked
        assert ruby.new_value == tosan.get(FURIGANA_FIELD)

    # One Apply is the whole fix: re-planning after applying is a no-op.
    first_plan = build_plan(
        records,
        cfg,
        scope_note_ids=[owner.note_id, tosan.note_id],
        neighbour_note_ids=[tosan.note_id],
        media_exists=lambda _name: True,
    )
    after = _slice_applied(records, first_plan)
    again = build_plan(
        after,
        cfg,
        scope_note_ids=[owner.note_id, tosan.note_id],
        neighbour_note_ids=(),
        media_exists=lambda _name: True,
    )
    assert not [w for w in again.writes if w.note_id == owner.note_id]


def test_slice_formatting_longer_donor_ports_repeated_word_by_context():
    from mining_fixer.plan import detect_issues

    donor = _slice_card(
        2001,
        "倒産",
        "とうさん",
        "倒産[とうさん]",
        (
            "この美術館 なくなっちゃうんですか？<br>"
            "（老人）ええ\u3000前のオーナーの会社が<b>倒産</b>して<br>"
            "あの真中オーナーに売ったんです<br>続きの台詞です"
        ),
        (
            "この 美術館[びじゅつかん] なくなっちゃうんですか？<br>"
            "（老人） ええ\u3000 前[まえ]のオーナーの 会社[かいしゃ]が 倒産[とうさん]して<br>"
            "あの 真中[まんなか]オーナーに 売[う]ったんです<br> 続[つづ]きの 台詞[せりふ]です"
        ),
        "donor_longer.mp3",
    )
    target = _slice_card(
        2000,
        "オーナー",
        "オーナー",
        "オーナー",
        (
            "この美術館<br>なくなっちゃうんですか？<br>"
            "ええ\u3000前の<b>オーナー</b>の会社が<br>"
            "倒産して<br>あの真中オーナーに売ったんです"
        ),
        (
            "この 美術館[びじゅつかん]<br>なくなっちゃうんですか？<br>"
            "ええ\u3000 前[まえ]のオーナーの 会社[かいしゃ]が<br>"
            " 倒産[とうさん]して<br>あの 真中[まんなか]オーナーに 売[う]ったんです"
        ),
        "target_short.mp3",
    )
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    report = detect_issues([target], cfg, context_records=[target, donor])
    assert "slice-layout" in report.flags_by_note[target.note_id]
    plan = build_plan(
        [target, donor],
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
    )
    sent = next(w for w in plan.writes if w.note_id == target.note_id and w.field == "Sentence")
    assert sent.default_checked
    assert sent.source_note_id == donor.note_id
    assert "slice-formatting-ported" in sent.badges
    assert sent.new_value == (
        "この美術館 なくなっちゃうんですか？<br>"
        "（老人）ええ\u3000前の<b>オーナー</b>の会社が倒産して<br>"
        "あの真中オーナーに売ったんです"
    )
    assert "続きの台詞です" not in sent.new_value
    after = _slice_applied([target, donor], plan)
    again = build_plan(
        after,
        cfg,
        scope_note_ids=[target.note_id],
        media_exists=lambda _name: True,
    )
    assert not again.writes


def test_slice_formatting_shared_audio_cleaner_sibling_and_context_anchor_guards():
    from mining_fixer.plan import _all_word_spans, _bold_context_anchored_sentence

    audio = "[sound:same_scene.mp3]"
    dirty_earliest = _slice_card(
        3000,
        "オーナー",
        "オーナー",
        "オーナー",
        (
            "この美術館<br>なくなっちゃうんですか？<br>"
            "ええ\u3000前の<b>オーナー</b>の会社が<br>"
            "倒産して<br>あの真中オーナーに売ったんです"
        ),
        "",
        "same_scene.mp3",
        mod=1000,
    )
    clean_later = _slice_card(
        3010,
        "倒産",
        "とうさん",
        "倒産[とうさん]",
        (
            "この美術館 なくなっちゃうんですか？<br>"
            "ええ\u3000前のオーナーの会社が<b>倒産</b>して<br>"
            "あの真中オーナーに売ったんです"
        ),
        "",
        "same_scene.mp3",
        mod=1000,
    )
    cfg = _slice_cfg(batch_regenerate_furigana=False)
    # Dirty earliest selected with equal mod receives the strictly cleaner later layout.
    plan = build_plan(
        [dirty_earliest, clean_later],
        cfg,
        scope_note_ids=[dirty_earliest.note_id],
        media_exists=lambda _name: True,
    )
    sent = next(
        w for w in plan.writes if w.note_id == dirty_earliest.note_id and w.field == "Sentence"
    )
    assert sent.default_checked
    assert sent.source_note_id == clean_later.note_id
    assert sent.new_value == (
        "この美術館 なくなっちゃうんですか？<br>"
        "ええ\u3000前の<b>オーナー</b>の会社が倒産して<br>"
        "あの真中オーナーに売ったんです"
    )
    # A clean later card is never pulled back onto a dirtier earliest sibling.
    after = _slice_applied([dirty_earliest, clean_later], plan)
    dirty_earlier = _slice_card(
        2990,
        "売る",
        "うる",
        "売[う]る",
        dirty_earliest.get("Sentence").replace("<b>オーナー</b>", "オーナー"),
        "",
        "same_scene.mp3",
        mod=1000,
    )
    clean_selected = after[1]
    assert not [
        w
        for w in build_plan(
            [dirty_earlier, clean_selected],
            cfg,
            scope_note_ids=[clean_selected.note_id],
            media_exists=lambda _name: True,
        ).writes
        if w.note_id == clean_selected.note_id and w.field == "Sentence"
    ]

    # Context anchor guards: never guess when bold is missing, foreign,
    # complex, context-free, or matches multiple occurrences.
    unbolded = _slice_card(
        3020,
        "オーナー",
        "オーナー",
        "オーナー",
        "前のオーナーの会社と真中オーナーに売った",
        "",
        audio,
    )
    assert _bold_context_anchored_sentence(clean_later.get("Sentence"), unbolded) is None

    foreign_bold = _slice_card(
        3021,
        "オーナー",
        "オーナー",
        "オーナー",
        "前の<b>会社</b>が倒産して",
        "",
        audio,
    )
    assert _bold_context_anchored_sentence(clean_later.get("Sentence"), foreign_bold) is None

    complex_bold = _slice_card(
        3022,
        "オーナー",
        "オーナー",
        "オーナー",
        "前の<b>オー<br>ナー</b>の会社",
        "",
        audio,
    )
    assert _bold_context_anchored_sentence(clean_later.get("Sentence"), complex_bold) is None
    assert _bold_context_anchored_sentence("<b>a<br>b</b>オーナー", dirty_earliest) is None

    no_context = _slice_card(3023, "オーナー", "オーナー", "オーナー", "<b>オーナー</b>", "", audio)
    assert _bold_context_anchored_sentence(clean_later.get("Sentence"), no_context) is None

    ambiguous = _slice_card(
        3024, "オーナー", "オーナー", "オーナー", "前の<b>オーナー</b>", "", audio
    )
    assert _bold_context_anchored_sentence("前のオーナーと前のオーナー", ambiguous) is None
    assert _bold_context_anchored_sentence("関係ない文章", dirty_earliest) is None

    # Ordered-subsequence fallback resolves inserted lines when unique, refuses ties.
    inserted_line_parent = (
        "前のオーナーの<br>追加されたセリフです<br>会社が倒産して真中オーナーに売った"
    )
    cand_with_after = _slice_card(
        3025,
        "オーナー",
        "オーナー",
        "オーナー",
        "前の<b>オーナー</b>の会社が倒産して",
        "",
        audio,
    )
    assert _bold_context_anchored_sentence(inserted_line_parent, cand_with_after) == (
        "前の<b>オーナー</b>の<br>追加されたセリフです<br>会社が倒産して真中オーナーに売った"
    )
    # Leading inserted line with empty-before vs non-empty-after, and empty-after context.
    assert (
        _bold_context_anchored_sentence(
            "冒頭追加の台詞<br>前のオーナーの会社が倒産して<br>真中オーナー",
            cand_with_after,
        )
        == "冒頭追加の台詞<br>前の<b>オーナー</b>の会社が倒産して<br>真中オーナー"
    )
    cand_no_before = _slice_card(
        3027,
        "オーナー",
        "オーナー",
        "オーナー",
        "<b>オーナー</b>の会社が倒産して",
        "",
        audio,
    )
    assert (
        _bold_context_anchored_sentence(
            "冒頭追加<br>オーナーの会社が倒産して真中オーナー",
            cand_no_before,
        )
        == "冒頭追加<br><b>オーナー</b>の会社が倒産して真中オーナー"
    )
    assert (
        _bold_context_anchored_sentence(
            "冒頭追加<br>前のオーナーの<br>途中追加<br>会社が倒産して真中オーナー",
            cand_with_after,
        )
        == "冒頭追加<br>前の<b>オーナー</b>の<br>途中追加<br>会社が倒産して真中オーナー"
    )
    cand_no_after = _slice_card(
        3028,
        "オーナー",
        "オーナー",
        "オーナー",
        "前の会社の<b>オーナー</b>",
        "",
        audio,
    )
    assert (
        _bold_context_anchored_sentence(
            "前の会社の<br>途中<br>オーナーだ",
            cand_no_after,
        )
        == "前の会社の<br>途中<br><b>オーナー</b>だ"
    )
    assert (
        _bold_context_anchored_sentence(
            "前の会社の<br>途中<br>オーナーと真中オーナー",
            cand_no_after,
        )
        is None
    )
    # Morph bold with morph_tokenizer=None does not raise/match; with morph_tokenizer,
    # non-empty reading distinguishes from fallback and wrong bold stays rejected.
    morph_only = _slice_card(
        3038,
        "慣れる",
        "なれる",
        "慣[な]れる",
        "死体に<b>慣れてる</b>と慣れてる人",
        "",
        audio,
    )
    assert _bold_context_anchored_sentence("死体に慣れてると慣れてる人", morph_only) is None
    assert (
        _bold_context_anchored_sentence(
            "死体に会社と慣れる",
            foreign_bold,
            morph_tokenizer=_glued_tokenizer,
        )
        is None
    )
    # Complex bold on only one side is refused cleanly.
    assert _bold_context_anchored_sentence("<b>a<br>b</b>オーナー", dirty_earliest) is None
    assert _bold_context_anchored_sentence("前のオーナー", complex_bold) is None
    # Contiguous match requires BOTH sides to match contiguously (not just one).
    # Keep total context below MIN_FRAGMENT_CHARS so the subsequence fallback stays off,
    # and make each parent occurrence match on exactly one side (only one occurrence in
    # the parent has pb.endswith(cb) or pa.startswith(ca), never both on the same one).
    one_side_tiny = _slice_card(
        3040, "オーナー", "オーナー", "オーナー", "前<b>オーナー</b>の", "", audio
    )
    assert (
        _bold_context_anchored_sentence(
            "前オーナーを別のオーナーと",
            one_side_tiny,
        )
        is None
    )

    # Reading field passed to _is_morph_match when Expression alone has no match
    # (alternate-kanji surface whose lemma != expr, matched by reading + shared kanji).
    def alt_kanji_tokenizer(text):
        if text == "日射し":
            return [MorphToken("日射し", "名詞", "日射し", "ヒザシ")]
        return []

    alt_kanji_cand = _slice_card(
        3041, "日差し", "ひざし", "日差[ひざ]し", "強い<b>日射し</b>と日射し", "", audio
    )
    assert (
        _bold_context_anchored_sentence(
            "（老人）強い日射しと日射しだ", alt_kanji_cand, morph_tokenizer=alt_kanji_tokenizer
        )
        == "（老人）強い<b>日射し</b>と日射しだ"
    )
    # Verify reading="" (falsy) fails for alternate-kanji when Expression alone can't match.
    alt_kanji_no_reading = _slice_card(
        3042, "日差し", "", "", "強い<b>日射し</b>と日射し", "", audio
    )
    assert (
        _bold_context_anchored_sentence(
            "（老人）強い日射しと日射しだ",
            alt_kanji_no_reading,
            morph_tokenizer=alt_kanji_tokenizer,
        )
        is None
    )
    # Contiguous match works even when total context is below MIN_FRAGMENT_CHARS.
    tiny_ctx = _slice_card(
        3035, "オーナー", "オーナー", "オーナー", "前の<b>オーナー</b>の", "", audio
    )
    assert (
        _bold_context_anchored_sentence("前のオーナーの真中オーナー", tiny_ctx)
        == "前の<b>オーナー</b>の真中オーナー"
    )
    # Morph bold works even when only morph_tokenizer identifies it (not in known spellings).
    # Also verify exact MIN_FRAGMENT_CHARS boundary (length 3 context enters subsequence fallback).
    exact_min_ctx = _slice_card(
        3036, "オーナー", "オーナー", "オーナー", "前の<b>オーナー</b>の", "", audio
    )
    assert (
        _bold_context_anchored_sentence("前の<br>間<br>オーナーの真中オーナー", exact_min_ctx)
        == "前の<br>間<br><b>オーナー</b>の真中オーナー"
    )
    # When one side is empty and the other is below MIN_FRAGMENT_CHARS, subsequence stays off.
    short_only_before = _slice_card(
        3037, "オーナー", "オーナー", "オーナー", "前の<b>オーナー</b>", "", audio
    )
    assert _bold_context_anchored_sentence("前の間オーナー真中オーナー", short_only_before) is None
    assert (
        _bold_context_anchored_sentence("前のオーナー会社と前のオーナー会社", cand_with_after)
        is None
    )

    # Two tying cleanest siblings disagreeing on break positions refuse to guess;
    # a strictly cleaner sibling outranks a merely-cleaner intermediate one.
    tie_a = _slice_card(3030, "a", "a", "a", "一。二。<br>三。四。", "", "tie.mp3", mod=1000)
    tie_b = _slice_card(3031, "b", "b", "b", "一。<br>二。三。四。", "", "tie.mp3", mod=1000)
    tie_target = _slice_card(
        3029, "二", "に", "二[に]", "一。<br><b>二</b>。<br>三。<br>四。", "", "tie.mp3", mod=1000
    )
    assert not [
        w
        for w in build_plan(
            [tie_target, tie_a, tie_b],
            cfg,
            scope_note_ids=[tie_target.note_id],
            media_exists=lambda _name: True,
        ).writes
        if w.note_id == tie_target.note_id and w.field == "Sentence"
    ]
    mid_clean = _slice_card(
        3032, "a", "a", "a", "一。<br>二。三。<br>四。", "", "tie.mp3", mod=1000
    )
    best_clean = _slice_card(3033, "b", "b", "b", "一。二。三。四。", "", "tie.mp3", mod=1000)
    picked = next(
        w
        for w in build_plan(
            [tie_target, mid_clean, best_clean],
            cfg,
            scope_note_ids=[tie_target.note_id],
            media_exists=lambda _name: True,
        ).writes
        if w.note_id == tie_target.note_id and w.field == "Sentence"
    )
    assert picked.source_note_id == best_clean.note_id

    # Short context (< MIN_FRAGMENT_CHARS) does not fire the subsequence fallback.
    short_ctx = _slice_card(
        3034, "オーナー", "オーナー", "オーナー", "前の<b>オーナー</b>", "", audio
    )
    assert _bold_context_anchored_sentence("前のXオーナーとオーナー", short_ctx) is None

    # HTML attribute occurrences are skipped by _all_word_spans, and morph bold anchors.
    assert _all_word_spans('<span title="オーナー">前のオーナー</span>', "オーナー") == [(21, 25)]
    assert _all_word_spans("オーナー", "") == []
    morph_cand = _slice_card(
        3026,
        "慣れる",
        "なれる",
        "慣[な]れる",
        "死体に<b>慣れてる</b>と慣れてる人",
        "",
        audio,
    )
    assert (
        _bold_context_anchored_sentence(
            "（老人）死体に慣れてると慣れてる人が言った",
            morph_cand,
            morph_tokenizer=_glued_tokenizer,
        )
        == "（老人）死体に<b>慣れてる</b>と慣れてる人が言った"
    )
