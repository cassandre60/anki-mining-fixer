"""The Reviewer control's pure rules: status mapping, HTML, bridge parsing."""

from __future__ import annotations

from mining_fixer import reviewer_status as rs
from mining_fixer.batch import allowed_ops, default_ops, select
from mining_fixer.matching import NoteRecord
from mining_fixer.normalize import MorphToken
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


def test_a_word_duplicate_fix_is_named_on_the_chip():
    # Owner report 2026-12-16: a reviewer Fix on the donor card writes its
    # same-word duplicate too (Q-D18), so the chip must name that card
    # before the click instead of claiming a one-card fix.
    plan = Plan(writes=(w(2, "Definition", OP_FILL),))
    selection = select(plan, default_ops({}))
    status = rs.status_from_plan(plan, selection, 1, word_duplicates=(2,))
    assert status.state is rs.State.NEEDS
    assert status.label == "Fix 1 same-word duplicate"
    assert status.writes == 1
    assert "1 same-word duplicate" in status.detail


def test_card_and_word_duplicate_are_named_together():
    plan = Plan(writes=(w(1, "Definition", OP_FILL), w(2, "Definition", OP_FILL)))
    selection = select(plan, default_ops({}))
    status = rs.status_from_plan(plan, selection, 1, word_duplicates=(2,))
    assert status.state is rs.State.NEEDS
    assert status.label == "Fix this card + 1 same-word duplicate"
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


def test_a_duplicated_bold_is_a_front_defect():
    # Note 1735489962122 (勝つ): two bold words on the front (<b>勝つ</b> and a
    # later <b>発想</b>) — the highlighted word is ambiguous as mined, so the
    # de-duplication repair belongs on the question side (owner correction
    # 2026-12-15: a correct first bold does not excuse the second).
    sentence = (
        "<b>勝つ</b>算段があるのか？<br>くそ痛いてえけど<br>チェンソーになる<br>"
        "あの悪魔 何だか知らねえが<br>俺のチェンソーに ビビってやがる<br>"
        "悪魔みたいな<b>発想</b>じゃな"
    )
    target = record(
        {
            "Expression": "勝つ",
            "Sentence": sentence,
            "reading": "かつ",
            "furigana": "勝[か]つ",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_BOLD_CLOZE_WORD,
        old_value=sentence,
        new_value=sentence.replace("<b>発想</b>", "発想"),
        default_checked=True,
        badges=("bold-normalized-to-one",),
    )
    assert rs.front_is_broken(target, [row])
    status = status_for(Plan(writes=(row,)), target=target)
    assert status.state is rs.State.NEEDS
    assert status.front is True
    assert rs.should_show_on_question(status) is True


def test_a_whitespace_only_stray_bold_cleanup_is_answer_side():
    # Note 1732043821004 (死に方, card 1732043821005): the stored Sentence
    # bolds a single space (`<b> </b>`) ahead of the correctly bolded mined
    # word. The bold-normalized-to-one repair only strips whitespace-only
    # tags, which render nothing, so the question side is already readable
    # as mined — unlike a stray bold on a visible word.
    sentence = "気分<b> </b>悪いな<br>裏切り者の寄せ集めチームか<br>ろくな<b>死に方</b>しねえぞ"
    target = record(
        {
            "Expression": "死に方",
            "Sentence": sentence,
            "reading": "しにかた",
            "furigana": "死[し]に 方[かた]",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_BOLD_CLOZE_WORD,
        old_value=sentence,
        new_value=sentence.replace("<b> </b>", " "),
        default_checked=True,
        badges=("bold-normalized-to-one",),
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])
    status = status_for(Plan(writes=(row,)), target=target)
    assert status.state is rs.State.NEEDS
    assert status.front is False
    assert rs.should_show_on_question(status) is False


def test_a_visible_stray_bold_before_the_word_is_a_front_defect():
    # Retention for the whitespace-only exemption: a stray bold carrying
    # visible text is a front defect wherever it sits, including before a
    # correctly bolded mined word.
    sentence = "<b>発想</b>じゃな<br><b>勝つ</b>算段があるのか？"
    target = record(
        {
            "Expression": "勝つ",
            "Sentence": sentence,
            "reading": "かつ",
            "furigana": "勝[か]つ",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_BOLD_CLOZE_WORD,
        old_value=sentence,
        new_value=sentence.replace("<b>発想</b>", "発想"),
        default_checked=True,
        badges=("bold-normalized-to-one",),
    )
    assert rs.front_is_broken(target, [row])


def _migaku_morph(text: str):
    # Faithful to the bundled-MeCab tokenization of 磨いていた.
    if text == "磨いていた":
        return [
            MorphToken("磨い", "動詞", "磨く", "ミガイ"),
            MorphToken("て", "助詞", "て", "テ"),
            MorphToken("い", "動詞", "いる", "イ"),
            MorphToken("た", "助動詞", "た", "タ"),
        ]
    return []


def test_an_inflected_bold_recognized_by_morph_is_answer_side():
    # Note 1746128230158 (磨く): the single visible bold is 磨いていた, an
    # inflected form of the tested word, so the front already highlights
    # the mined word as mined. Judged with the planner's morph oracle the
    # bold row is answer-side cleanup; without a tokenizer the verdict
    # stays conservative (dictionary spellings only).
    sentence = "歯を<b>磨いていた</b>んです<br>歯ぐらい誰だって磨くでしょ"
    target = record(
        {
            "Expression": "磨く",
            "reading": "みがく",
            "furigana": "磨[みが]く",
            "Sentence": sentence,
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_BOLD_CLOZE_WORD,
        old_value=sentence,
        new_value=sentence.replace("<b>磨いていた</b>", "磨いていた").replace(
            "磨くでしょ", "<b>磨く</b>でしょ"
        ),
        default_checked=True,
        badges=("bold-normalized-to-one",),
    )
    assert rs.front_is_broken(target, [row])
    assert not rs.front_is_broken(target, [row], morph_tokenizer=_migaku_morph)
    status = rs.status_from_plan(
        Plan(writes=(row,)),
        select(Plan(writes=(row,)), default_ops({})),
        1,
        target=target,
        morph_tokenizer=_migaku_morph,
    )
    assert status.state is rs.State.NEEDS
    assert status.front is False
    assert rs.should_show_on_question(status) is False


def test_an_inflected_bold_matched_by_reading_is_answer_side():
    # The morph verdict must use the card's own reading: this tokenizer
    # identifies 磨いていた as 磨く only through the reading (its lemma
    # is the kana reading, not the Expression), and the card carries no
    # furigana to fall back on.
    sentence = "歯を<b>磨いていた</b>んです"
    target = record(
        {
            "Expression": "磨く",
            "reading": "みがく",
            "Sentence": sentence,
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_BOLD_CLOZE_WORD,
        old_value=sentence,
        new_value=sentence.replace("<b>磨いていた</b>", "磨いていた").replace(
            "んです", "<b>磨く</b>んです"
        ),
        default_checked=True,
        badges=("bold-normalized-to-one",),
    )

    def mock_tok(text: str):
        if text == "磨いていた":
            return [
                MorphToken("磨い", "動詞", "みがく", "ミガイ"),
                MorphToken("て", "助詞", "て", "テ"),
                MorphToken("い", "動詞", "いる", "イ"),
                MorphToken("た", "助動詞", "た", "タ"),
            ]
        return []

    assert not rs.front_is_broken(target, [row], morph_tokenizer=mock_tok)


def test_a_duplicated_inflected_bold_is_still_a_front_defect():
    # Retention for the morph exemption: a second visible bold renders
    # alongside the tested word wherever the (morph-recognized) first
    # bold sits, so de-duplication stays a front defect (Q-A12).
    sentence = "歯を<b>磨いていた</b>んです<br>悪魔みたいな<b>発想</b>じゃな"
    target = record(
        {
            "Expression": "磨く",
            "reading": "みがく",
            "furigana": "磨[みが]く",
            "Sentence": sentence,
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_BOLD_CLOZE_WORD,
        old_value=sentence,
        new_value=sentence.replace("<b>発想</b>", "発想"),
        default_checked=True,
        badges=("bold-normalized-to-one",),
    )
    assert rs.front_is_broken(target, [row], morph_tokenizer=_migaku_morph)


def test_a_complete_correctly_bold_sentence_is_not_a_front_defect_for_extra_scene():
    sentence = (
        "（夜）ラヘルも感じてるよね？<br>（ラヘル）えっ？<br>ええ<br>"
        "（夜）なんだろう？この光<br><b>体</b>の中から<br>力が湧いてくるみたいだ"
    )
    target = record(
        {
            "Expression": "体",
            "Sentence": sentence,
            "reading": "からだ",
            "furigana": "体[からだ]",
        }
    )
    expanded = sentence.replace("（夜）ラヘル", "（夜）あっ ラヘル", 1)
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=expanded,
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])
    assert not rs.should_show_on_question(status_for(Plan(writes=(row,)), target=target))


def test_expression_scene_expansion_with_only_a_reading_insertion_is_answer_side():
    sentence = "（クォント）気分悪いな<br>裏切り者の寄せ集めチームか<br><b>ろくな</b>死に方しねえぞ"
    target = record(
        {
            "Expression": "碌な",
            "Sentence": sentence,
            "reading": "ろくな",
            "furigana": "碌な[ろくな]",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            "（クォント）気分 悪(わり)いな<br>"
            "裏切り者の寄せ集めチームか<br><b>ろくな</b>死に方しねえぞ"
        ),
    )
    assert not rs.front_is_broken(target, [row])


def test_a_truncated_correctly_bold_sentence_still_marks_the_front_broken():
    sentence = "無銭<b>飲食</b>で"
    target = record({"Expression": "飲食", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            "(ドアが開く音)(警官) お待たせしました｡<br>"
            "おかあさんが 人形町の飲食店で<br>無銭<b>飲食</b>で逮捕されました｡"
        ),
    )
    assert rs.front_is_broken(target, [row])


def test_a_complete_sentence_with_trailing_scene_lines_is_answer_side():
    # Note 1792677735046 (こめかみ): the stored front is one complete,
    # correctly bold sentence; the expansion only appends the following
    # scene lines. That is enrichment, not a fragment repair.
    sentence = "俺はすぐに深々とため息をつき、<b>こめかみ</b>を指で押さえながら小さく首を振った。"
    target = record({"Expression": "こめかみ", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            sentence
            + "<br>倫太郎: 「そうか、それが運命石の扉の選択か」"
            + "<br>別れの合い言葉を最後に、懐にしまった。"
        ),
        default_checked=True,
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])
    status = status_for(Plan(writes=(row,)), target=target)
    assert status.state is rs.State.NEEDS
    assert status.front is False
    assert rs.should_show_on_question(status) is False


def test_a_complete_sentence_gaining_a_backchannel_line_is_answer_side():
    # Note 1739217195419 (地盤): the stored front is a complete exchange; the
    # expansion only inserts a backchannel/speaker line and line breaks.
    sentence = (
        "どうして 名前を変えたんですか？<br>"
        "妻のお父さんは その<b>地盤</b>を引き継ぐ形で市議になった｡"
    )
    target = record({"Expression": "地盤", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            "どうして 名前を変えたんですか？<br>へぇ…｡<br>（八代）"
            "妻のお父さんは その<b>地盤</b>を引き継ぐ形で<br>市議になった｡"
        ),
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])


def test_a_line_break_only_expansion_is_answer_side():
    sentence = "（夜）なんだろう？この光<br><b>体</b>の中から力が湧いてくるみたいだ"
    target = record(
        {
            "Expression": "体",
            "Sentence": sentence,
            "reading": "からだ",
            "furigana": "体[からだ]",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=sentence.replace("この光<br>", "この光<br><br>", 1),
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])


def test_a_complete_sentence_rewritten_by_an_expansion_still_marks_the_front():
    # Conservative retention: only an insert-only expansion of a complete
    # sentence is enrichment. One that rewrites stored text stays front-side.
    sentence = "俺は<b>こめかみ</b>を指で押さえた。"
    target = record({"Expression": "こめかみ", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value="俺は<b>こめかみ</b>を指で押した。",
    )
    assert rs.front_is_broken(target, [row])


def test_a_complete_sentence_with_reformatted_brackets_is_answer_side():
    # Same shape as note 1792677735046, plus a paren-width rewrite: the raw
    # diff is no longer insert-only, but the stored sentence is preserved
    # under normalization and already ends at a sentence boundary.
    sentence = "(八代)妻のお父さんは その<b>地盤</b>を引き継ぐ形で市議になった｡"
    target = record({"Expression": "地盤", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            "（八代）妻のお父さんは その<b>地盤</b>を引き継ぐ形で<br>市議になった｡"
            "<br>そのタイミングで名前も変えたんだ｡"
        ),
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])


def test_a_cloze_trio_rendered_bold_complete_sentence_is_answer_side():
    # No stored bold, but the template rebuilds it from a complete cloze
    # trio, so the rendered front is already correctly bold.
    sentence = "俺はすぐに深々とため息をつき、こめかみを指で押さえながら小さく首を振った。"
    target = record(
        {
            "Expression": "こめかみ",
            "Sentence": sentence,
            "cloze-prefix": "俺はすぐに深々とため息をつき、",
            "cloze-body": "こめかみ",
            "cloze-suffix": "を指で押さえながら小さく首を振った。",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=sentence + "<br>倫太郎: 「そうか」<br>懐にしまった。",
    )
    assert not rs.front_is_broken(target, [row])


def test_a_clause_completion_still_marks_the_front_broken():
    # The stored sentence ends mid-clause (で); completing it is a repair,
    # not enrichment, even though the expansion only appends text.
    sentence = "その<b>地盤</b>を引き継ぐ形で"
    target = record({"Expression": "地盤", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value="その<b>地盤</b>を引き継ぐ形で市議になった｡",
    )
    assert rs.front_is_broken(target, [row])


def test_a_fragment_at_the_end_of_an_expansion_still_marks_the_front():
    # Prepending context does not complete a sentence-final fragment: the
    # stored front still ends mid-clause, at the expansion's own end.
    sentence = "その<b>地盤</b>を引き継ぐ形で"
    target = record({"Expression": "地盤", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value="前置きです｡<br>その<b>地盤</b>を引き継ぐ形で",
    )
    assert rs.front_is_broken(target, [row])


def test_a_clause_completed_past_a_speaker_tag_still_marks_the_front():
    # An inserted speaker tag after the fragment is not a sentence boundary:
    # the following text completes the clause, so the front is broken.
    sentence = "その<b>地盤</b>を引き継ぐ形で"
    target = record({"Expression": "地盤", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value="その<b>地盤</b>を引き継ぐ形で（八代）市議になった｡",
    )
    assert rs.front_is_broken(target, [row])


def test_complete_sentences_gaining_boundary_text_stay_answer_side():
    # Metamorphic sweep over the false-front class: a correctly bold,
    # sentence-final front stays answer-side when surrounding scene text is
    # added before/after it, in any formatting variant.
    cases = [
        (
            "俺は<b>こめかみ</b>を指で押さえた。",
            "前置きです。<br>俺は<b>こめかみ</b>を指で押さえた。",
        ),
        (
            "俺は<b>こめかみ</b>を指で押さえた。",
            "俺は<b>こめかみ</b>を指で<br>押さえた。<br>続きです。",
        ),
        (
            "彼は<b>地盤</b>を築いた｡",
            "彼は <b>地盤</b>を築いた｡<br>農村部にも築いた｡",
        ),
    ]
    for old, new in cases:
        expression = "こめかみ" if "こめかみ" in old else "地盤"
        target = record({"Expression": expression, "Sentence": old})
        row = PlannedWrite(
            note_id=1, field="Sentence", op=OP_EXPAND_SENTENCE, old_value=old, new_value=new
        )
        assert not rs.front_is_broken(target, [row]), (old, new)


def test_a_hesitation_inserted_inside_a_finite_sentence_is_answer_side():
    # Note 1740083446249 (行く行く): the stored front correctly bolds ゆくゆく
    # and ends 院長夫人 with no terminal punctuation (subtitle style, every
    # scene sibling alike); the expansion only rewraps one line and inserts
    # the hesitation んっ before そして. The card's own front is complete as
    # mined, so the emergency question-side control stays answer-side.
    sentence = (
        "父が病院の理事長になるのは時間の問題だし<br>そしたら あなたもすぐに外科部長<br>"
        "<b>ゆくゆく</b>は院長<br>そして 私は院長夫人"
    )
    target = record(
        {
            "Expression": "行く行く",
            "Sentence": sentence,
            "reading": "ゆくゆく",
            "furigana": "行[ゆ]く 行[ゆ]く",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            "父が病院の理事長になるのは<br>時間の問題だし<br>そしたら あなたもすぐに外科部長<br>"
            "<b>ゆくゆく</b>は院長<br>んっ そして 私は院長夫人"
        ),
        default_checked=True,
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])
    status = status_for(Plan(writes=(row,)), target=target)
    assert status.state is rs.State.NEEDS
    assert status.front is False
    assert rs.should_show_on_question(status) is False


def test_insert_only_expansions_into_a_finite_sentence_stay_answer_side():
    # Metamorphic sweep over the insert-only class (note 1740083446249): a
    # correctly bold sentence that already ends finitely is complete as
    # mined, so an expansion preserving every stored character stays
    # answer-side whatever words it inserts — hesitation sounds or a whole
    # inserted line alike. A token-list fix cannot pass the material line.
    sentence = "俺はすぐに深々とため息をつき、<br><b>こめかみ</b>を押さえたんだ"
    target = record({"Expression": "こめかみ", "Sentence": sentence})
    cases = [
        sentence.replace("<br><b>", f"<br>{token} <b>", 1) for token in ("んっ", "えっと", "うーん")
    ]
    cases.append(sentence.replace("<br><b>", "<br>彼は静かに立ち上がった。<br><b>", 1))
    for new_value in cases:
        row = PlannedWrite(
            note_id=1,
            field="Sentence",
            op=OP_EXPAND_SENTENCE,
            old_value=sentence,
            new_value=new_value,
        )
        assert row.new_value != row.old_value
        assert not rs.front_is_broken(target, [row]), (sentence, new_value)


def test_a_speaker_tag_prepend_is_answer_side():
    # Note 1747138594429 (踏みにじる): the stored front is a complete
    # multi-line utterance ending in んだ (no terminal punctuation, the
    # subtitle norm); the expansion only prepends the speaker tag.
    sentence = (
        "あの村の連中は<br>全員 頭がおかしい<br>土足で他人の人生を<br><b>踏みにじる</b>もんなんだ"
    )
    target = record({"Expression": "踏みにじる", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value="（釘崎）" + sentence,
    )
    assert not rs.front_is_broken(target, [row])


def test_a_stage_direction_insertion_is_answer_side():
    sentence = "（夜）なんだろう？この光<br><b>体</b>の中から力が湧いてくるみたいだ"
    target = record(
        {
            "Expression": "体",
            "Sentence": sentence,
            "reading": "からだ",
            "furigana": "体[からだ]",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=sentence.replace("（夜）", "（夜）(ドアが開く音)", 1),
    )
    assert not rs.front_is_broken(target, [row])


def test_a_finite_ending_at_the_expansion_end_is_answer_side():
    sentence = "土足で他人の人生を<br><b>踏みにじる</b>もんなんだ"
    target = record({"Expression": "踏みにじる", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value="前置きです｡<br>" + sentence,
    )
    assert not rs.front_is_broken(target, [row])


def test_an_object_fragment_at_the_expansion_end_still_marks_the_front():
    # Ending in を (an object awaiting its verb) is a fragment even at the
    # expansion's end with a boundary before it.
    sentence = "<b>土足</b>で他人の人生を"
    target = record({"Expression": "土足", "Sentence": sentence})
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value="前置きです｡<br>" + sentence,
    )
    assert rs.front_is_broken(target, [row])


def test_a_mid_sentence_speaker_tag_with_formatting_rewrites_is_answer_side():
    # Note 1735563869593 (恋人): the expansion inserts the speaker tag
    # mid-block, rewraps <div> to <br>, and moves the space out of the bold
    # (<b>恋人 </b> -> <b>恋人</b> ). Under the containment key every change
    # except the speaker tag folds away; the stored front is complete.
    sentence = (
        "はした金じゃあ 仲間は売れんよ?<div><br>これは お金じゃありません。<br>"
        "ここにいる皆さんの<br>父や母<br>おばあちゃん おじいちゃん<br>"
        "兄弟 姉妹 <b>恋人 </b>奥さんの<br>目 です。</div>"
    )
    target = record(
        {
            "Expression": "恋人",
            "Sentence": sentence,
            "reading": "こいびと",
            "furigana": "恋人[こいびと]",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            "はした金じゃあ 仲間は売れんよ?<br>（マキマ）これは お金じゃありません。<br>"
            "ここにいる皆さんの<br>父や母<br>おばあちゃん おじいちゃん<br>"
            "兄弟 姉妹 <b>恋人</b> 奥さんの<br>目 です。"
        ),
        default_checked=True,
    )
    assert row.new_value != row.old_value
    assert not rs.front_is_broken(target, [row])
    status = status_for(Plan(writes=(row,)), target=target)
    assert status.state is rs.State.NEEDS
    assert status.front is False
    assert rs.should_show_on_question(status) is False


def test_a_mid_sentence_material_rewrite_still_marks_the_front_broken():
    # Same shape as above, but the expansion also rewrites stored material
    # (目です -> 目でした): formatting folding must not hide a real rewrite
    # of a complete sentence behind the speaker-tag insertion.
    sentence = (
        "はした金じゃあ 仲間は売れんよ?<div><br>これは お金じゃありません。<br>"
        "ここにいる皆さんの<br>父や母<br>おばあちゃん おじいちゃん<br>"
        "兄弟 姉妹 <b>恋人 </b>奥さんの<br>目 です。</div>"
    )
    target = record(
        {
            "Expression": "恋人",
            "Sentence": sentence,
            "reading": "こいびと",
            "furigana": "恋人[こいびと]",
        }
    )
    row = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value=sentence,
        new_value=(
            "はした金じゃあ 仲間は売れんよ?<br>（マキマ）これは お金じゃありません。<br>"
            "ここにいる皆さんの<br>父や母<br>おばあちゃん おじいちゃん<br>"
            "兄弟 姉妹 <b>恋人</b> 奥さんの<br>目 でした。"
        ),
    )
    assert rs.front_is_broken(target, [row])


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


def test_expression_reading_and_scene_neighbour_work_is_answer_side():
    target = record(
        {
            "Expression": "碌な",
            "Sentence": (
                "（クォント）気分悪いな<br>裏切り者の寄せ集めチームか<br>"
                "<b>ろくな</b>死に方しねえぞ"
            ),
            "Definition": "not worth anything",
            "reading": "",
            "furigana": "ろくな",
        }
    )
    plan = Plan(
        writes=(
            w(1, "reading", OP_FILL, badges=("reading-derived-from-furigana",)),
            w(2, "Sentence", OP_BOLD_CLOZE_WORD, badges=("scene-neighbour",)),
        )
    )
    status = status_for(plan, neighbours=(2,), target=target)

    assert status.state is rs.State.NEEDS
    assert status.writes == 2
    assert status.front is False
    assert rs.should_show(status) is True
    assert rs.should_show_on_question(status) is False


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


def test_the_flagged_control_names_self_and_neighbours():
    """Q-A15/T86: the fast back-card check produces a clickable answer-side
    status naming this card and/or its same-line neighbours."""
    self_status = rs.flagged(7, self_needs=True)
    assert self_status.state is rs.State.NEEDS
    assert self_status.label == "Fix this card"
    assert self_status.clickable is True
    assert self_status.front is False
    assert rs.should_show(self_status) is True
    assert rs.should_show_on_question(self_status) is False
    html = rs.render_control(self_status)
    assert "onclick=\"pycmd('mining_fixer:reviewer:fix:7')\"" in html
    assert "quick check flagged work" in html

    neighbour_status = rs.flagged(7, self_needs=False, neighbour_notes=2)
    assert neighbour_status.label == "Fix 2 neighbours"
    both = rs.flagged(7, self_needs=True, neighbour_notes=1)
    assert both.label == "Fix this card + 1 neighbour"
    clean = rs.flagged(7, self_needs=False, neighbour_notes=0)
    assert clean.state is rs.State.CLEAN
    assert rs.render_control(clean) == ""


def test_the_clean_control_is_hidden():
    assert rs.render_control(rs.Status(rs.State.CLEAN, 7, "Nothing to fix ✓")) == ""


def test_the_checking_control_is_visible_and_disabled():
    """Owner decision 2026-12-30 (T86): the back shows 'Checking…' inside the
    button while the fast quick check runs; it is never clickable."""
    status = rs.checking(7)
    assert status.label == "Checking…"
    assert status.clickable is False
    assert rs.should_show(status) is True
    assert rs.should_show_on_question(status) is False
    html = rs.render_control(status)
    assert "Checking…" in html
    assert " disabled" in html
    assert "onclick" not in html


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


def test_the_update_js_does_not_inject_over_another_notes_control():
    js = rs.render_update_js(7, rs.Status(rs.State.NEEDS, 7, "Fix this card"))
    assert 'if(el){if(el.dataset.nid==="7")el.outerHTML=' in js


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
