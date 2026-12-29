"""Tests for normalize.py"""

from __future__ import annotations

from mining_fixer.normalize import (
    REPAIR_RULES,
    MorphToken,
    completes_or_normalizes_expression,
    contains_speaker_tag,
    detect_inline_readings,
    effective_word_key,
    expression_is_word_like,
    extract_formatted_ruby_slice,
    extract_formatted_slice,
    furigana_base,
    furigana_base_matches,
    furigana_format_matches,
    gloss_adds_content_beyond,
    gloss_content_tokens,
    is_empty_glossary_shell,
    is_ordered_subsequence,
    kana_fold,
    layout_cleanliness,
    layout_strictly_cleaner,
    mask_furigana_literal_brackets,
    morphological_lemma_normalization,
    norm_reading,
    norm_sentence,
    norm_sentence_match,
    override_furigana_reading,
    port_overlapping_slice,
    reading_from_furigana,
    repair_sentence,
    restore_furigana_literal_brackets,
    sentence_layout_key,
    slice_alignment_key,
    strip_furigana_annotation_space,
    strip_slice_speaker_markers,
    strip_speaker_tags_from_key,
    strip_trailing_self_overlap,
    trim_definition_line_breaks,
    word_key,
)


def test_morph_token_is_frozen():
    import dataclasses

    import pytest

    token = MorphToken("表層", "名詞", "lemma", "よみ")
    for name in ("surface", "reading"):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(token, name, "別")


def test_sound_tags_and_images_removed():
    assert norm_sentence("[sound:a.webm] はい <img src=x.jpg> そうです") == "はいそうです"


def test_html_and_entities():
    assert norm_sentence("<br>ことば&nbsp;のみ</div>") == "ことばのみ"


def test_whitespace_removed_for_cjk():
    assert norm_sentence("先生は今 診察中ですので") == "先生は今診察中ですので"


def test_latin_whitespace_collapsed_not_removed():
    assert norm_sentence("a b") == "a b"
    assert norm_sentence("a  b") == "a b"


def test_cjk_spaces_dropped_even_when_the_line_has_latin():
    # A scene line with a Latin token (OK, SNS, …) used to keep every space,
    # while a pure-CJK fragment dropped them; the two keys then disagreed on
    # the same Japanese text and scene matching failed (author's 引き受ける
    # card, S03E10). Spaces beside CJK are typographic, not lexical.
    assert norm_sentence("ＯＫ 少年 君のお願い しかと引き受けた") == (
        "OK少年君のお願いしかと引き受けた"
    )
    assert norm_sentence("ａ ｂ") == "a b"
    assert norm_sentence("OK a") == "OK a"


def test_nfkc_halfwidth_katakana():
    assert norm_sentence("[ｲﾔﾎﾝ] たとえ") == "[イヤホン]たとえ"


def test_nfkc_fullwidth_round_brackets_decompose():
    assert norm_sentence("（受付）") == "(受付)"


def test_cjk_brackets_kept():
    assert norm_sentence("【怒り】") == "【怒り】"
    assert norm_sentence("⦅夢⦆") == "⦅夢⦆"


def test_punctuation_folded():
    assert norm_sentence("はい｡そうです。") == "はい.そうです."


def test_invisible_characters_removed():
    assert norm_sentence("こと\u200bば\ufeffです") == "ことばです"
    assert norm_sentence("なに\u27a1\ufe0f") == "なに➡"


def test_trailing_continuation_markers_stripped_for_matching():
    assert norm_sentence_match("先生は今 診察中ですので➡") == "先生は今診察中ですので"
    assert norm_sentence_match("まだ おかあさんのオッパイが➡") == "まだおかあさんのオッパイが"
    # interior markers survive: only the tail is stripped
    assert norm_sentence_match("➡はい") == "➡はい"


def test_kana_fold():
    assert kana_fold("シンサツ") == "しんさつ"
    assert kana_fold("ヴィルス") == "ゔぃるす"
    assert kana_fold("ジョーカー") == "じょーかー"  # long vowel kept


def test_norm_reading():
    assert norm_reading("シンサツ") == "しんさつ"
    assert norm_reading("しきゅう") == "しきゅう"


def test_reading_from_furigana_interleaved():
    # the naive "concatenate payloads" bug would give しいた
    assert reading_from_furigana("死[し]に 至[いた]る") == "しにいたる"
    assert reading_from_furigana("先[ま]ず") == "まず"
    assert reading_from_furigana("耳[みみ]を 傾[かたむ]ける") == "みみをかたむける"
    assert reading_from_furigana("大人[おとな]") == "おとな"
    assert reading_from_furigana("人々[ひとびと]") == "ひとびと"
    assert reading_from_furigana("診察[しんさつ]") == "しんさつ"


def test_reading_from_furigana_malformed():
    assert reading_from_furigana("[かんじ") is None
    assert reading_from_furigana("漢字[かん") is None
    assert reading_from_furigana("") is None


def test_reading_from_furigana_okurigana_inclusive_annotation():
    # Some Yomitan lookups annotate the whole base, bracket after the base's
    # okurigana (real card 1725239575555: Expression こらえろ mined under
    # furigana 堪える[こらえる]). The payload already spells that kana; keeping
    # the base's copy too produced えるこらえる, which silently corrupted the
    # note's word key and blocked its Word Audio fill. Count it once.
    assert reading_from_furigana("堪える[こらえる]") == "こらえる"
    assert reading_from_furigana("食べ[たべ]る") == "たべる"
    assert reading_from_furigana("こらえる[こらえる]") == "こらえる"
    # An all-kanji whole-base annotation already read correctly.
    assert reading_from_furigana("診察[しんさつ]") == "しんさつ"


def test_word_key():
    assert word_key("診察", "しんさつ") == ("診察", "しんさつ")
    assert word_key("診察", "", "診察[しんさつ]") == ("診察", "しんさつ")
    # The okurigana-inclusive annotation keeps the key aligned with the
    # dictionary-form sibling's reading (no えるこらえる).
    assert word_key("堪える", "", "堪える[こらえる]") == ("堪える", "こらえる")
    # A stale stored reading must not override the rendered ruby's reading:
    # the furigana is the oracle, so a malformed value cannot fracture the
    # word group (the live post-apply shape of card 1725239575555).
    assert word_key("堪える", "えるこらえる", "堪える[こらえる]") == ("堪える", "こらえる")
    assert word_key("", "しんさつ") is None


def test_expression_is_word_like_rejects_clauses_and_whitespace():
    assert expression_is_word_like("") is False
    assert expression_is_word_like("   ") is False
    assert expression_is_word_like("食べ る") is False
    assert expression_is_word_like("食べる。") is False
    assert expression_is_word_like("食べたいかな") is False
    # Length cap boundary: 25 accepted, 26 rejected.
    assert expression_is_word_like("あ" * 25) is True
    assert expression_is_word_like("あ" * 26) is False
    # The morph oracle rejects clause particles; a noun token does not
    # misread a surface particle character as a clause.
    particle = [MorphToken(surface="は", pos="助詞", lemma="は", reading="は")]
    assert expression_is_word_like("は", lambda _text: particle) is False
    noun = [MorphToken(surface="は", pos="名詞", lemma="は", reading="は")]
    assert expression_is_word_like("は", lambda _text: noun) is True

    # A raising or empty tokenizer falls back to the plain shape gate.
    def raising(_text):
        raise RuntimeError("no engine")

    assert expression_is_word_like("食べ", raising) is True


def test_effective_word_key_uses_the_post_repair_identity():
    """A mined inflected spelling groups under the dictionary form its
    furigana records — the identity this run's repair leaves behind
    (card 1726252908976, 2026-12-29)."""
    # 強く with 強[つよ]い/つよい becomes 強い: same group as the 強い duplicate.
    assert effective_word_key("強く", "つよい", "強[つよ]い") == ("強い", "つよい")
    # Kana completion: ひと握り under 一握[ひとにぎ]り → 一握り.
    assert effective_word_key("ひと握り", "ひとにぎり", "一握[ひとにぎ]り") == (
        "一握り",
        "ひとにぎり",
    )
    # Already the dictionary form: unchanged.
    assert effective_word_key("強い", "つよい", "強[つよ]い") == ("強い", "つよい")
    # Oracle guard: a furigana that does not describe this word never re-keys.
    assert effective_word_key("強く", "よわい", "強[つよ]い") == ("強く", "つよい")
    # With the expression-repair switch off, the mined key stands.
    assert effective_word_key("強く", "つよい", "強[つよ]い", repair_enabled=False) == (
        "強く",
        "つよい",
    )
    # No usable furigana: the raw key stands (no empty base identity).
    assert effective_word_key("強い", "つよい", "") == ("強い", "つよい")
    # A furigana base carrying sentence punctuation is a clause, not a word.
    assert effective_word_key("食べ", "たべ", "食べ、[たべ]") == ("食べ", "たべ")
    # Base exactly on the length cap (25) still qualifies; 26 does not.
    cap = "一" * 25
    over = "一" * 26
    assert effective_word_key("あ" * 25, "いち", f"{cap}[いち]") == (cap, "いち")
    assert effective_word_key("あ" * 26, "いち", f"{over}[いち]") == ("あ" * 26, "いち")


def test_effective_word_key_guards_shape_and_kana_lemma():
    # A sentence-length furigana base is a clause, never an identity.
    long_base = "一" * 26
    assert effective_word_key("短い", "いち", f"{long_base}[いち]") == ("短い", "いち")

    # A kana-only inflected verb needs the tokenizer oracle to prove its
    # lemma: no tokenizer, the mined spelling stands; with MeCab proving the
    # lemma, the dictionary form becomes the identity.
    def tokenize(text):
        assert text == "くたばって"
        return [
            MorphToken(surface="くたばっ", pos="動詞", lemma="くたばる", reading="くたばっ"),
            MorphToken(surface="て", pos="助詞", lemma="て", reading="て"),
        ]

    assert effective_word_key("くたばって", "くたばる", "くたばる[くたばる]") == (
        "くたばって",
        "くたばる",
    )
    assert effective_word_key("くたばって", "くたばる", "くたばる[くたばる]", tokenize) == (
        "くたばる",
        "くたばる",
    )
    assert morphological_lemma_normalization("くたばって", "くたばる", None) is False


def test_morphological_lemma_normalization_rejects_bad_oracles():
    base_tokens = [
        MorphToken(surface="くたばっ", pos="動詞", lemma="くたばる", reading="くたばっ"),
        MorphToken(surface="て", pos="助詞", lemma="て", reading="て"),
    ]
    assert morphological_lemma_normalization("", "くたばる", None) is False
    assert morphological_lemma_normalization("くたばって", "", None) is False
    assert (
        morphological_lemma_normalization("くたばる", "くたばる", lambda _t: base_tokens) is False
    )
    assert morphological_lemma_normalization("くたばって", "くたばる", lambda _t: []) is False
    assert (
        morphological_lemma_normalization(
            "くたばって", "くたばる", lambda _t: [MorphToken("くたばって", "名詞", "x", "x")]
        )
        is False
    )

    def raising(_text):
        raise RuntimeError("engine down")

    assert morphological_lemma_normalization("くたばって", "くたばる", raising) is False
    # Token surfaces must spell the expression.
    assert (
        morphological_lemma_normalization(
            "くたばって",
            "くたばる",
            lambda _t: [MorphToken("く", "動詞", "くたばる", "く")],
        )
        is False
    )
    # Empty lemma with a base that normalizes to an empty reading: the
    # bool(lemma) guard still rejects it.
    assert (
        morphological_lemma_normalization(
            "くたばって",
            " ",
            lambda _t: [MorphToken("くたばって", "動詞", "", "")],
        )
        is False
    )


def test_completes_or_normalizes_expression_refuses_non_shapes():
    assert completes_or_normalizes_expression("ひと握り", "一握り") == (True, "completion")
    assert completes_or_normalizes_expression("倍にして", "倍にする") == (True, "normalization")
    # Kanji-dropping kana preference and different-kanji substitution stay refused.
    assert completes_or_normalizes_expression("気付き", "気づき") == (False, "")
    assert completes_or_normalizes_expression("美味い", "上手い") == (False, "")
    # Same kanji set and first character, different order: still refused.
    assert completes_or_normalizes_expression("花火水", "花水火") == (False, "")
    # Empty expression/base and differing initial kana are refused.
    assert completes_or_normalizes_expression("", "") == (False, "")
    assert completes_or_normalizes_expression("火", "") == (False, "")
    assert completes_or_normalizes_expression("あ花", "い花") == (False, "")


# --- repair_sentence (bulk-fix dimension 2) ---------------------------------
#
# Fixtures are real Sentence values from the configured deck (census
# 2026-11-15): multi-line subtitle dumps joined with <br>, line-tail arrows,
# ideographic beat spaces, bold markup in the middle of it all.

ALL_RULES = REPAIR_RULES

# Real Sentence value (note 1793400721969, 淀む): a styled subtitle source
# nested the sentence in dozens of empty <div> wrappers that render as the
# four visible lines. Owner report 2026-11-17.
_DIV_SENTENCE = (
    "奥の方に泉を発見しました!<br>残念ながら出口はまだ見つかりません!<br>"
    "<div><div><div><br><div><div><div><div><div></div></div><div><div></div>"
    "</div><div><div></div></div><div><div></div></div><div><div></div></div>"
    "<div><div></div></div><div><div></div></div></div><div><div><div></div>"
    "</div><div><div></div></div><div><div></div></div><div><div></div></div>"
    "<div><div>その泉の水...なら泣きいろ紫色なんです</div></div></div></div></div>"
    "</div></div></div><div><div><div><div><div><div><div><div>それもひどく<b>よどん</b>"
    "だ</div></div></div></div></div></div></div></div>"
)
_DIV_EXPECTED = (
    "奥の方に泉を発見しました!<br>残念ながら出口はまだ見つかりません!<br><br>"
    "その泉の水...なら泣きいろ紫色なんです<br>それもひどく<b>よどん</b>だ"
)


def test_repair_flattens_nested_div_blocks():
    # 39 <div> wrappers, four visible lines: the block structure becomes the
    # <br> line breaks it stood for; the bold passes through untouched.
    new, applied = repair_sentence(_DIV_SENTENCE, ALL_RULES)
    assert applied == ("flatten-div-blocks",)
    assert new == _DIV_EXPECTED
    assert "<div" not in new
    # Second pass is a no-op (one run fixes a card).
    assert repair_sentence(new, ALL_RULES) == (new, ())


def test_repair_flatten_keeps_inline_parts_and_bold():
    text = "<div><div>一つ目<b>語</b> 二つ目</div></div>"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("flatten-div-blocks",)
    assert new == "一つ目<b>語</b> 二つ目"


def test_repair_flatten_drops_layout_whitespace_between_blocks():
    text = "<div>\n  <div>前</div>\n  <div>後</div>\n</div>"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("flatten-div-blocks",)
    assert new == "前<br>後"


def test_repair_flatten_keeps_existing_trailing_breaks_and_literal_angle_text():
    # Existing <br> tokens are not synthesized block-boundary markers, so
    # the trailing-break cleanup leaves them in place.
    assert repair_sentence("<div>あ</div><br>", ("flatten-div-blocks",)) == (
        "あ<br><br>",
        ("flatten-div-blocks",),
    )
    # A literal > in text ends a non-tag token; it still counts as visible
    # text before the next block opens.
    assert repair_sentence("<div>x><div>あ</div>", ("flatten-div-blocks",)) == (
        "x><br>あ",
        ("flatten-div-blocks",),
    )


def test_repair_strips_line_tail_arrows():
    text = "あしたの朝刊の見出しは<br>こうニャ！➡"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("strip-arrows",)
    assert new == "あしたの朝刊の見出しは<br>こうニャ！"


def test_repair_keeps_the_line_breaks_and_spacing_it_does_not_ship():
    # Owner decision 2026-11-15: <br> line breaks and spacing are the
    # sentence's pause structure and stay exactly as mined — see BULK_FIX.md.
    text = "俺は弱くて 誰も助けらんなかった<br>それどころか 伏黒を殺し<b>かけた</b>"
    assert repair_sentence(text, ALL_RULES) == (text, ())


def test_repair_keeps_midline_arrows():
    # f:X→Y is mathematical notation, not a continuation marker.
    text = "任意の<br>xεXに対してただひとつのyεYが対応しているとき，関数f:X→Yが定まったといい，"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ()
    assert new == text


def test_repair_strips_stray_horizontal_bars():
    # Owner report 2026-11-20: the Mining cards' Sentences carried the stray
    # horizontal bar (U+2015) — `strip-dash` removes it; idempotent; other
    # rule classes do not fire on the bar alone.
    text = "あ\u2015い\u2015<br>う"
    new, applied = repair_sentence(text, ("strip-dash",))
    assert applied == ("strip-dash",)
    assert new == "あい<br>う"
    assert repair_sentence(new, ("strip-dash",)) == (new, ())
    # A run of bars and a bar mid-line are the same character to the rule.
    assert repair_sentence("a\u2015b\u2015\u2015c", ("strip-dash",)) == ("abc", ("strip-dash",))
    # With the rule off or unlisted, the bar stays.
    assert repair_sentence("あ\u2015い", ()) == ("あ\u2015い", ())
    assert repair_sentence("あ\u2015い", ("strip-arrows", "join-speaker-lines")) == (
        "あ\u2015い",
        (),
    )
    # A bar in other text classes the rule does not run on is not touched.
    assert repair_sentence("あ\u2015い", ("flatten-div-blocks",)) == ("あ\u2015い", ())


def test_repair_strips_line_tail_dash_variants_only():
    # Owner census 2026-12-07: em/en dashes and box-drawing bars at line tails
    # are the same continuation noise as U+2015; a mid-line dash is real.
    text = "変顔だったら\u2014<br>もっと眉毛をこうしてさ"
    new, applied = repair_sentence(text, ("strip-dash-variants",))
    assert applied == ("strip-dash-variants",)
    assert new == "変顔だったら<br>もっと眉毛をこうしてさ"
    assert repair_sentence(new, ("strip-dash-variants",)) == (new, ())

    # A tail run and an end-of-value dash are removed.
    assert repair_sentence("あ\u2013\u2013", ("strip-dash-variants",)) == (
        "あ",
        ("strip-dash-variants",),
    )
    assert repair_sentence("あ\u2500<br>い", ("strip-dash-variants",)) == (
        "あ<br>い",
        ("strip-dash-variants",),
    )

    # A mid-line dash (dialogue / quote) is kept.
    assert repair_sentence("「\u2014\u2014本日は」", ("strip-dash-variants",)) == (
        "「\u2014\u2014本日は」",
        (),
    )
    assert repair_sentence("２つ下\u2013\u2013１６歳", ("strip-dash-variants",)) == (
        "２つ下\u2013\u2013１６歳",
        (),
    )

    # With the rule unlisted, the tail dash stays.
    assert repair_sentence("あ\u2014<br>い", ()) == ("あ\u2014<br>い", ())


def test_repair_strips_two_and_three_em_dashes_at_line_tails():
    # Owner report 2026-12-20, card 1739565353435: one episode's subtitle dump
    # uses the two-em dash (U+2E3A) as the same line-tail continuation marker,
    # and eight cards of that scene kept it because the character class did
    # not list it.
    text = (
        "自分が 生きてるのか<br>死んでるのかも分からないまま\u2e3a<br>"
        "命が<b>尽きる</b>のを ただ待っていた"
    )
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("strip-dash-variants",)
    assert new == (
        "自分が 生きてるのか<br>死んでるのかも分からないまま<br>"
        "命が<b>尽きる</b>のを ただ待っていた"
    )
    assert repair_sentence(new, ALL_RULES) == (new, ())

    # The three-em dash (U+2E3B) is the same family; a mid-line one is real.
    assert repair_sentence("あ\u2e3b", ("strip-dash-variants",)) == (
        "あ",
        ("strip-dash-variants",),
    )
    assert repair_sentence("「\u2e3a本日は」", ("strip-dash-variants",)) == (
        "「\u2e3a本日は」",
        (),
    )


def test_repair_strips_nbsp_entities_and_unicode_nbsp():
    # Non-breaking spaces (&nbsp; and \u00a0) dumped during web/subtitle mining
    # are noise: strip adjacent to Japanese/punctuation, convert to single space
    # between Latin/digits. Idempotent.
    text = "彼女は&nbsp;毎朝<b>いつも</b><br>食べながら<b>遊ぶ&nbsp;</b>"
    new, applied = repair_sentence(text, ("strip-nbsp",))
    assert applied == ("strip-nbsp",)
    assert new == "彼女は毎朝<b>いつも</b><br>食べながら<b>遊ぶ</b>"
    assert repair_sentence(new, ("strip-nbsp",)) == (new, ())

    # Between Latin/digits: converts to single space
    assert repair_sentence("Episode&nbsp;3", ("strip-nbsp",)) == ("Episode 3", ("strip-nbsp",))
    assert repair_sentence("Part\u00a0\u00a01", ("strip-nbsp",)) == ("Part 1", ("strip-nbsp",))

    # At line boundaries and with unicode \u00a0
    assert repair_sentence("&nbsp;おいしい\u00a0", ("strip-nbsp",)) == ("おいしい", ("strip-nbsp",))

    # With the rule unlisted, nbsp stays untouched
    assert repair_sentence("あ&nbsp;い", ("strip-dash", "strip-arrows")) == ("あ&nbsp;い", ())


def test_repair_keeps_bold_markup_around_a_tail_arrow():
    text = "俺は弱くて 誰も助けらんなかった<br>それどころか 伏黒を殺し<b>かけた</b>➡"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("strip-arrows",)
    assert new == "俺は弱くて 誰も助けらんなかった<br>それどころか 伏黒を殺し<b>かけた</b>"


def test_repair_br_variants_and_vs16_arrow():
    new, applied = repair_sentence("一つ目<br/>二つ目<BR />三つ目➡", ALL_RULES)
    assert applied == ("strip-arrows",)
    assert new == "一つ目<br/>二つ目<BR />三つ目"
    new, applied = repair_sentence("一つ目➡️<br>二つ目", ALL_RULES)  # arrow + VS16
    assert applied == ("strip-arrows",)
    assert new == "一つ目<br>二つ目"


def test_repair_is_idempotent():
    texts = [
        "あしたの朝刊の見出しは<br>こうニャ！➡",
        "「絶」\u3000念オーラを完全に絶つ技<br>自身の気配を消したり<br><b>疲労回復</b>に効果がある➡",
        _DIV_SENTENCE,
    ]
    for text in texts:
        once, _ = repair_sentence(text, ALL_RULES)
        twice, applied_twice = repair_sentence(once, ALL_RULES)
        assert twice == once, text
        assert applied_twice == (), text


def test_repair_noop_on_clean_or_empty_text():
    assert repair_sentence("きれいな文。", ALL_RULES) == ("きれいな文。", ())
    assert repair_sentence("", ALL_RULES) == ("", ())
    # Whitespace-only values are left exactly as they are (is_empty gate).
    assert repair_sentence("   ", ALL_RULES) == ("   ", ())


def test_repair_joins_a_line_break_after_a_speaker_tag():
    # Owner report: "(荒木)<br>相手が あなたなら…" — the break is the
    # subtitle's wrapping, not the speech. join merges the tag into the next
    # line, so normalize-parens then converts the now-inline pair (issue #16).
    text = "日野君も ここに来てるんだ?<br>(荒木)<br>相手が あなたなら守秘義務も<br>もありませんよ。"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens", "join-speaker-lines")
    assert "（荒木）相手が" in new
    # A long parenthesised aside is not a speaker tag: its break survives the
    # join, and the pair is converted to Japanese style.
    long_line = "これは(とても長い補足の文章でここはタグではない)<br>続き。"
    new2, applied2 = repair_sentence(long_line, ALL_RULES)
    assert applied2 == ()
    assert new2 == long_line


def test_repair_join_does_not_cross_a_blank_line():
    # A tag followed by a blank line (<br><br>) is its own stanza, not a
    # wrapped line. Joining only one of the two breaks left the second, so a
    # second run joined again and never converged (owner requirement: one run
    # fixes a card; a second is a no-op). Real value, note 1744221774736.
    # The speaker tag stays as mined (issue #16).
    text = "微かな望みさえ見えない<br>(So dark)<br><br>手を伸ばしても届かない"
    new, applied = repair_sentence(text, ALL_RULES)
    # normalize-parens converts the speaker tag (issue #16).
    assert applied == ("normalize-parens",)
    assert new == "微かな望みさえ見えない<br>（So dark）<br><br>手を伸ばしても届かない"
    # A single break after the tag still joins.
    new, applied = repair_sentence("微かな<br>(So dark)<br>手を", ALL_RULES)
    assert applied == ("normalize-parens", "join-speaker-lines")
    assert new == "微かな<br>（So dark）手を"
    # Without normalize-parens the ASCII branch of the join limit is used;
    # a seven-character tag is still a speaker tag (the 2026-12-20 audit
    # found a {1,4} mutant survived because only the full-width branch was
    # exercised).
    new, applied = repair_sentence("(So dark)<br>手を", ("join-speaker-lines",))
    assert applied == ("join-speaker-lines",)
    assert new == "(So dark)手を"


def test_repair_join_keeps_the_break_after_a_mid_line_parenthetical():
    # A short paren at the END of a text line — (test)<br> — is not a
    # speaker/stage tag alone on a line: its break is real and must survive
    # the join (owner report 2026-11-26; the 浮く card with (test) added).
    text = (
        "(ヒロミ)最近 ヤナギハラさんが一人なの 知ってた?(test)<br>"
        "(悟)えっ 美里が?<br>"
        "(ヒロミ)あの給食費のことがあってから<br>"
        "みんなから<b>浮いちゃってる</b>みたい。"
    )
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == (
        "（ヒロミ）最近 ヤナギハラさんが一人なの 知ってた?(test)<br>"
        "（悟）えっ 美里が?<br>"
        "（ヒロミ）あの給食費のことがあってから<br>"
        "みんなから<b>浮いちゃってる</b>みたい。"
    )


def test_repair_unknown_rules_are_ignored():
    new, applied = repair_sentence("前➡<br>後", ("strip-arrows", "nonsense"))
    assert applied == ("strip-arrows",)
    assert new == "前<br>後"


# --- normalize-parens (speaker parens -> Japanese style, issue #16) -----------
#
# Subtitle dumps write Sentences with generic (half-width) speaker parens where
# the Japanese style — full-width `（）` — is wanted (owner report: the 浮く
# card, speaker (ヒロミ)). The rule converts speaker/stage tags (short
# parenthesised names, the repo's speaker-paren notion) to `（name）`; pairs
# that are not speaker tags (longer than 16 chars, nested or unbalanced, or
# used inline for other purposes) stay as mined. Unbalanced or nested pairs
# are left as-is.


def test_normalize_parens_converts_speaker_tag_to_japanese_style():
    text = "(葉子)"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == "（葉子）"
    # Idempotent: the converted value is the fixpoint.
    assert repair_sentence(new, ALL_RULES) == (new, ())


def test_normalize_parens_leaves_inline_parens_as_is():
    # A parenthesised pair inside the sentence (not a speaker tag alone on a
    # line) is left untouched.
    text = "あの歌(葉子)を聞いた"
    assert repair_sentence(text, ALL_RULES) == (text, ())


def test_normalize_parens_converts_speaker_tag_among_other_lines():
    text = "あの歌を聞いた<br>(ヒロミ)"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == "あの歌を聞いた<br>（ヒロミ）"


def test_normalize_parens_converts_speaker_tag_prefixing_a_line():
    # The real defect (note 1738961231466, the 浮く card): the speaker tag
    # opens the line and the dialogue follows on the same line —
    # ``(ヒロミ)最近...`` — so it must convert, not only a tag that fills the
    # whole line.
    text = "(ヒロミ)最近 ヤナギハラさんが一人なの 知ってた?"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == "（ヒロミ）最近 ヤナギハラさんが一人なの 知ってた?"


def test_normalize_parens_leaves_long_speaker_as_is():
    # A parenthesised name longer than the speaker-paren limit (16 chars) is
    # not a speaker tag and stays as mined.
    text = "(とても長い補足の文章でここはタグではない)"
    assert repair_sentence(text, ALL_RULES) == (text, ())


def test_normalize_parens_plain_limit_is_sixteen_characters():
    # The limit is inclusive: a 16-character name is a speaker tag, a
    # 17-character one is not. Both sides of the boundary are pinned; the
    # 2026-12-20 audit found the 16/17 mutants survived.
    for visible, changes in ((16, True), (17, False)):
        name = "あ" * visible
        text = "(" + name + ")本文"
        new, applied = repair_sentence(text, ALL_RULES)
        assert (applied == ("normalize-parens",)) is changes, visible
        assert new == ("（" + name + "）本文" if changes else text), visible
        assert repair_sentence(new, ALL_RULES) == (new, ())


def test_normalize_parens_ruby_limit_measures_visible_not_markup():
    # Ruby readings inflate the raw inner text: ``[か]`` adds three characters
    # that render as nothing. The 16/17 boundary is on the visible name, not
    # on the annotated form; both sides are pinned.
    for visible, changes in ((16, True), (17, False)):
        name = "あ" * visible + "[か]"
        text = "(" + name + ")本文"
        new, applied = repair_sentence(text, ALL_RULES, for_ruby=True)
        assert (applied == ("normalize-parens",)) is changes, visible
        assert new == ("（" + name + "）本文" if changes else text), visible
        assert repair_sentence(new, ALL_RULES, for_ruby=True) == (new, ())


def test_contains_speaker_tag_is_the_shared_speaker_paren_notion():
    # Detection is anywhere in the line (the planner's ruby user-context
    # guards), unlike the repair, which only rewrites a line-opening run.
    assert contains_speaker_tag("(ヒロミ)おはよう")
    assert contains_speaker_tag("あの歌(葉子)を聞いた")
    assert not contains_speaker_tag("(とても長い補足の文章でここはタグではない)")
    assert not contains_speaker_tag("本文だけ")
    # In the ruby layer the visible name is what the 16-character limit
    # measures: [reading] markup must not hide a real speaker tag. Ruby mode
    # is explicit: the plain default keeps the raw-length rule.
    ruby_tag = "（６ 年生[ねんせい] 女子[じょし]）"
    assert contains_speaker_tag(ruby_tag, for_ruby=True)
    assert not contains_speaker_tag(ruby_tag)
    assert not contains_speaker_tag("（" + "あ" * 17 + "[か]）", for_ruby=True)


def test_normalize_parens_ruby_keeps_a_padding_only_tag_shape():
    # A tag that is only padding is never length-refused: its inner shape is
    # kept (the same rule as a padding-only plain tag), only the parens
    # become Japanese-style.
    text = "(   )本文"
    new, applied = repair_sentence(text, ALL_RULES, for_ruby=True)
    assert applied == ("normalize-parens",)
    assert new == "（   ）本文"


def test_normalize_parens_leaves_unbalanced_as_is():
    text = "あの(浮くを思い出した"
    assert repair_sentence(text, ALL_RULES) == (text, ())


def test_normalize_parens_converts_fullwidth_open_with_western_close():
    # Mixed pair: full-width open + old-western close. The early-out must not
    # require ASCII "(" — `_SPEAKER_TAG_RE` already accepts `[)）]`.
    text = "（葉子)"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == "（葉子）"
    # Idempotent: the converted value is the fixpoint.
    assert repair_sentence(new, ALL_RULES) == (new, ())


def test_normalize_parens_converts_speaker_after_square_source_tag():
    # Real defect (bug 2, case b): a western speaker paren after a square
    # source tag. ``[TV](好美)`` -> ``[TV]（好美）``; square tag kept.
    text = "[TV](好美) 毎日 殺されるんじゃ"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == "[TV]（好美） 毎日 殺されるんじゃ"
    assert repair_sentence(new, ALL_RULES) == (new, ())
    # Mixed paren styles after a square source tag convert too.
    assert repair_sentence("[TEL](受付) 患者", ALL_RULES)[0] == "[TEL]（受付） 患者"
    assert repair_sentence("[TV]（好美) ずっと", ALL_RULES)[0] == "[TV]（好美） ずっと"
    assert repair_sentence("[TV](好美） ずっと", ALL_RULES)[0] == "[TV]（好美） ずっと"
    # A square source tag alone is not followed by a speaker tag; it must
    # stay untouched (and not try to read a match that is None). A literal
    # paren elsewhere gets past the rule's early-out.
    for text in ("[TV]本文(注)", "[TV]<span>(注)"):
        assert repair_sentence(text, ALL_RULES) == (text, ())


def test_normalize_parens_converts_a_run_of_consecutive_speaker_tags():
    # Owner report 2026-12-20, card 1787959009852 (note 1787959009851):
    # ``（スピーカー）(６年生女子)給食の時間です。`` — two speaker tags open
    # the line, the second in western parens. Only the first tag was
    # converted, and because it was already full-width the repair reported
    # no change at all, so Apply never touched the card. Every tag in a
    # line-opening run converts; a pair after spoken text has begun, and a
    # too-long pair inside a run, stay as mined.
    text = "（スピーカー）(６年生女子)給食の時間です。<br>皆さん<br>しっかり手を洗いましょう。"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == text.replace("(６年生女子)", "（６年生女子）")
    assert repair_sentence(new, ALL_RULES) == (new, ())
    for given, expected in (
        ("(ヒロミ)(悟)え?", "（ヒロミ）（悟）え?"),
        ("[TV](好美)(受付)毎日", "[TV]（好美）（受付）毎日"),
        ("(ヒロミ) (悟)え?", "（ヒロミ） （悟）え?"),
        ("（スピーカー）(６年生女子)給食", "（スピーカー）（６年生女子）給食"),
    ):
        new, applied = repair_sentence(given, ALL_RULES)
        assert applied == ("normalize-parens",), given
        assert new == expected, given
        assert repair_sentence(new, ALL_RULES) == (new, ()), given
    # The run ends where spoken text begins: a later inline pair is not a tag.
    text = "(ヒロミ)最近(葉子)を聞いた"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == "（ヒロミ）最近(葉子)を聞いた"
    # A too-long pair inside a run stays; the tag before it still converts.
    text = "(ヒロミ)(とても長い補足の文章でここはタグではない)本文"
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == "（ヒロミ）(とても長い補足の文章でここはタグではない)本文"


def test_normalize_parens_run_matches_a_generated_reference():
    # Property: in a line-opening run of 1-4 short tags (either paren style,
    # adjacent or space-separated), every tag converts to full-width and the
    # result is the fixpoint. The reference is built by construction, not by
    # re-running the code under test.
    from hypothesis import given
    from hypothesis import strategies as st

    alphabet = st.sampled_from("あいうえお漢字ＡＢ６ ")
    tag = st.builds(
        lambda inner, pair: pair[0] + inner + pair[1],
        st.text(alphabet=alphabet, min_size=1, max_size=8).filter(lambda s: s.strip()),
        st.sampled_from([("(", ")"), ("（", "）"), ("（", ")"), ("(", "）")]),
    )
    separator = st.sampled_from(["", " "])

    @given(st.lists(st.tuples(tag, separator), min_size=1, max_size=4))
    def check(pairs):
        run_plain = "".join(tag_text + sep for tag_text, sep in pairs)
        # Normalise the trailing separator of the last tag away.
        expected_run = "".join(
            "（" + tag_text[1:-1].strip(" \t") + "）" + sep for tag_text, sep in pairs
        )
        # The construction above re-derives inners from the generated string;
        # inners have no leading/trailing padding by construction except the
        # optional space alphabet, which plain-Sentence conversion strips.
        new, _applied = repair_sentence(run_plain + "本文です", ALL_RULES)
        assert new == expected_run + "本文です"
        assert repair_sentence(new, ALL_RULES) == (new, ())

    check()


def test_normalize_parens_ruby_run_counts_visible_not_raw_length():
    # Owner report 2026-12-20, card 1787959009852: the ruby layer carries
    # ``(６ 年生[ねんせい] 女子[じょし])`` — 18 raw chars, 7 visible. The
    # 16-char speaker limit must measure the visible name, not the
    # ``[reading]`` markup, and a run converts in the ruby too. A name whose
    # visible length passes the limit still stays.
    value = (
        "（スピーカー）(６ 年生[ねんせい] 女子[じょし]) 給食[きゅうしょく]の "
        "時間[じかん]です。<br> 皆[みな]さん<br>しっかり 手[て]を 洗[あら]いましょう。"
    )
    new, applied = repair_sentence(value, ALL_RULES, for_ruby=True)
    assert applied == ("normalize-parens",)
    assert new == value.replace(
        "(６ 年生[ねんせい] 女子[じょし])", "（６ 年生[ねんせい] 女子[じょし]）"
    )
    assert repair_sentence(new, ALL_RULES, for_ruby=True) == (new, ())
    long_value = "(とても長い補足の文章でここはタグではない[たぐ])本文"
    assert repair_sentence(long_value, ALL_RULES, for_ruby=True) == (long_value, ())


def test_normalize_parens_strips_padding_inside_speaker_tag():
    # Owner report 2026-12-15: `（ 光彦）蘭さん` must be `（光彦）蘭さん`.
    # The padding just inside a speaker tag's parens is mining layout, not
    # content — in the plain Sentence (the ruby field is the opposite
    # convention: `test_normalize_parens_ruby_keeps_the_engine_space`).
    # Full-width, western and mixed pairs all strip it; the converted
    # value is the fixpoint.
    for text, expected in (
        ("（ 光彦）蘭さん", "（光彦）蘭さん"),
        ("( 光彦)蘭さん", "（光彦）蘭さん"),
        ("（光彦 ）蘭さん", "（光彦）蘭さん"),
    ):
        new, applied = repair_sentence(text, ALL_RULES)
        assert applied == ("normalize-parens",), text
        assert new == expected, text
        assert repair_sentence(new, ALL_RULES) == (new, ())
    # The real scene sentence (note 1743779085441): only the padding goes.
    text = (
        "（ 光彦）蘭さん<br>実は <b>折り入って</b>ご相談したいことがあるんですが<br>"
        "明日 会っていただけませんか？<br>（蘭）ええ　いいけど<br>"
        "（ 光彦）時間と場所は 後ほど"
    )
    new, applied = repair_sentence(text, ALL_RULES)
    assert applied == ("normalize-parens",)
    assert new == text.replace("（ 光彦）", "（光彦）")
    assert repair_sentence(new, ALL_RULES) == (new, ())


def test_normalize_parens_ruby_keeps_the_engine_space():
    # Owner report 2026-12-17, card 1785866845929 (安い): the ruby line
    # ``（常磐[ときわ]）`` renders badly; Japanese Support emits
    # ``（ 常磐[ときわ]）`` — it prefixes every annotated token with a
    # space — and the 2026-12-15 padding strip, correct for the plain
    # Sentence, must not remove that space in the ruby. A ruby already
    # stripped by the 2026-12-15..16 builds regains it; the engine form
    # is the fixpoint. Padding elsewhere inside the parens still goes,
    # and an unannotated name (no engine space) stays tight.
    for text, expected in (
        ("（常磐[ときわ]） 行[い]くよ", "（ 常磐[ときわ]） 行[い]くよ"),
        ("（ 常磐[ときわ]） 行[い]くよ", "（ 常磐[ときわ]） 行[い]くよ"),
        ("（桃子[ももこ]） 今日[きょう]ヒマ？", "（ 桃子[ももこ]） 今日[きょう]ヒマ？"),
        ("（ 光彦[みつひこ]） 蘭[らん]さん", "（ 光彦[みつひこ]） 蘭[らん]さん"),
        ("(常磐[ときわ])行くよ", "（ 常磐[ときわ]）行くよ"),
        ("（常磐[ときわ] ）行くよ", "（ 常磐[ときわ]）行くよ"),
        ("[TV](好美[よしみ]) 毎日", "[TV]（ 好美[よしみ]） 毎日"),
        ("（ カナミ） 帰宅部[きたくぶ]で", "（カナミ） 帰宅部[きたくぶ]で"),
        ("（カナミ） 帰宅部[きたくぶ]で", "（カナミ） 帰宅部[きたくぶ]で"),
    ):
        new, applied = repair_sentence(text, ALL_RULES, for_ruby=True)
        assert new == expected, text
        if new == text:
            assert applied == (), text
        else:
            assert applied == ("normalize-parens",), text
        # Idempotent: the converted value is the fixpoint.
        assert repair_sentence(new, ALL_RULES, for_ruby=True) == (new, ()), text


def test_normalize_parens_with_rule_off():
    text = "(葉子)"
    assert repair_sentence(text, ()) == (text, ())


def test_speaker_paren_helpers_default_to_plain_sentence_mode():
    from mining_fixer.normalize import (
        _SPEAKER_TAG_RE,
        _normalize_parens,
        _speaker_tag_to_fullwidth,
    )

    match = _SPEAKER_TAG_RE.match("(常磐[ときわ])")
    assert match is not None
    assert _speaker_tag_to_fullwidth(match) == "（常磐[ときわ]）"
    assert _normalize_parens("(常磐[ときわ])行く") == "（常磐[ときわ]）行く"


def test_repair_sentence_defaults_to_plain_parens_not_ruby_spacing():
    text = "(常磐[ときわ])行く"
    assert repair_sentence(text, ALL_RULES) == (
        "（常磐[ときわ]）行く",
        ("normalize-parens",),
    )


# --- furigana_base_matches (bulk-fix dimension 3) ----------------------------


def test_furigana_base_matches_the_sentence_it_annotates():
    # Japanese Support's own format: per-kanji bracket ruby, <br> kept.
    # mecab trims the shared tail, so 見出し[みだし] comes out 見出[みだ]し.
    generated = "あしたの朝刊の 見出[みだ]しは<br>こうニャ！"
    assert furigana_base_matches(generated, "あしたの朝刊の見出しは<br>こうニャ！")


def test_furigana_base_ignores_whitespace_and_the_engines_spacing_quirks():
    # mecab prefixes annotated groups with a space; the guard squeezes it.
    assert furigana_base_matches(" 表面[ひょうめん]が  白い", "表面が白い")


def test_furigana_base_masks_speaker_brackets_on_the_sentence_side():
    # [TEL] is a speaker tag, not a reading: stripped on both sides.
    generated = "[TEL]もしもし[もしもし]"
    assert furigana_base_matches(generated, "[TEL]もしもし")


def test_furigana_base_rejects_a_mangled_generation():
    assert not furigana_base_matches("見[", "見出し")
    assert not furigana_base_matches("全然違うテキスト", "見出しはこうニャ！")
    assert not furigana_base_matches("", "見出し")


def test_furigana_format_matches_tracks_break_layout_not_spacing_or_readings():
    assert furigana_format_matches(
        "あしたの 見出[みだ]しは<br>こうニャ！", "あしたの見出しは<br>こうニャ！"
    )
    assert not furigana_format_matches(
        "あしたの 見出[みだ]しは<br>こうニャ！", "あしたの見出しはこうニャ！"
    )
    assert not furigana_format_matches(
        "あしたの 見出[みだ]しは こうニャ！", "あしたの見出しは<br>こうニャ！"
    )


def test_furigana_format_matches_strips_markup_entities_and_media_fragments():
    assert furigana_format_matches("<b>漢[かん]字</b>", "漢字")
    assert furigana_format_matches("漢[かん]字&amp;", "漢字&")
    assert furigana_format_matches("漢[かん]字[sound:a[b]]", "漢字")


# --- is_empty_glossary_shell (empty-definition cleanup) ----------------------

JUNK_SHELL = '<div style="text-align: left;" class="yomitan-glossary"><ol></ol></div>'


def test_empty_glossary_shell_detects_the_yomitan_shell():
    assert is_empty_glossary_shell(JUNK_SHELL)
    assert is_empty_glossary_shell("<div class='g'><ol><li>&nbsp;</li></ol></div>")


def test_empty_glossary_shell_never_matches_real_content():
    # A real definition, however wrapped, is never touched.
    assert not is_empty_glossary_shell(
        '<div class="yomitan-glossary"><ol><li>しんさつ【診察】医者が調べること</li></ol></div>'
    )
    assert not is_empty_glossary_shell("しんさつ【診察】")
    # Media inside the shell is information: never cleared.
    assert not is_empty_glossary_shell("[sound:def.webm]")
    assert not is_empty_glossary_shell('<div class="g"><img src="x.jpg"></div>')
    # An already-empty value is nothing to clean.
    assert not is_empty_glossary_shell("")
    assert not is_empty_glossary_shell("   ")


def test_empty_glossary_shell_never_clears_markup_holding_media_attributes():
    assert not is_empty_glossary_shell('<div data-media="[sound:a.webm]"></div>')
    assert not is_empty_glossary_shell('<div data-media="[anki:ref]"></div>')


# --- trim_definition_line_breaks (definition edge cleanup) -------------------


def test_trim_definition_removes_leading_and_trailing_breaks():
    assert trim_definition_line_breaks("<br>いっぱく【一白】<br>") == "いっぱく【一白】"
    assert trim_definition_line_breaks("<br/>しんさつ【診察】") == "しんさつ【診察】"
    assert trim_definition_line_breaks("しんさつ【診察】<br />") == "しんさつ【診察】"
    assert trim_definition_line_breaks("\nしんさつ【診察】\n") == "しんさつ【診察】"
    # Every edge break goes, together with the whitespace beside it.
    assert trim_definition_line_breaks("<br>\n<br>  gloss  <br>\n") == "gloss"


def test_trim_definition_keeps_internal_breaks_and_untouched_values():
    # A break between two visible lines is the definition's own structure.
    assert trim_definition_line_breaks("line one<br>line two") == "line one<br>line two"
    assert trim_definition_line_breaks("line one\nline two") == "line one\nline two"
    # No edge break at all: the value is returned byte-identically, even when
    # it has surrounding whitespace.
    assert trim_definition_line_breaks("  gloss  ") == "  gloss  "
    assert trim_definition_line_breaks("") == ""
    assert trim_definition_line_breaks("   ") == "   "


def test_trim_definition_preserves_markup_and_media():
    assert trim_definition_line_breaks("<b>gloss</b><br>") == "<b>gloss</b>"
    assert trim_definition_line_breaks("<br>[sound:def.webm]") == "[sound:def.webm]"
    assert trim_definition_line_breaks('<br><img src="x.jpg">') == '<img src="x.jpg">'


def test_trim_definition_is_idempotent():
    once = trim_definition_line_breaks("<br>いっぱく【一白】<br>")
    assert trim_definition_line_breaks(once) == once


# --- gloss_content_tokens (duplicate-Definition redundancy, Q-D18) --------


def test_gloss_content_tokens_drop_short_latin_and_markup():
    # "I" and "is" are below the length floor; markup renders away and the
    # comparison is case-insensitive.
    assert gloss_content_tokens("I-adjective, is-red") == frozenset({"adjective", "red"})
    assert gloss_content_tokens("<div>RED</div> gloss") == frozenset({"red", "gloss"})
    assert gloss_content_tokens("") == frozenset()


def test_gloss_content_tokens_use_cjk_bigrams_and_drop_bracket_readings():
    tokens = gloss_content_tokens("人力[じんりき]を超えた不思議な力。")
    assert "人力" in tokens
    assert "を超" in tokens
    # The bracketed reading is annotation, not gloss content.
    assert "じん" not in tokens
    assert "りき" not in tokens
    # A lone CJK character still contributes itself.
    assert gloss_content_tokens("赤、") == frozenset({"赤"})


def test_gloss_adds_content_beyond_is_script_aware():
    # Same-script novelty counts; a subset adds nothing.
    english_extended = gloss_content_tokens("adjective red crimson scarlet")
    assert gloss_adds_content_beyond("bright red", english_extended) is True
    assert gloss_adds_content_beyond("I-adjective, is-red", english_extended) is False
    japanese_extended = gloss_content_tokens("今の年の前の年。昨年。")
    assert gloss_adds_content_beyond("去年の正月", japanese_extended) is True
    assert gloss_adds_content_beyond("今の年の前の年。昨年。", japanese_extended) is False
    # Cross-script novelty proves nothing in either direction: the
    # vocabularies cannot overlap (note 1741723764412, 去年).
    assert gloss_adds_content_beyond("last year (colloquial)", japanese_extended) is False
    assert gloss_adds_content_beyond("赤色である。", english_extended) is False
    # A mixed-script Extended gloss (e.g. Jitendex: English gloss plus
    # Japanese examples) can still be added to in either script.
    mixed_extended = gloss_content_tokens("red 「赤い花」")
    assert gloss_adds_content_beyond("bright red", mixed_extended) is True
    assert gloss_adds_content_beyond("赤い実", mixed_extended) is True


# --- furigana_base (bulk-fix dimension 4: the Expression-repair oracle) -------


def test_furigana_base_extracts_the_dictionary_form():
    # The real ひと握り card: the mined spelling is the surface form, the
    # furigana records the dictionary form the Yomitan lookup resolved to.
    assert furigana_base("一握[ひとにぎ]り") == "一握り"


def test_furigana_base_strips_markup_and_squeezes_whitespace():
    assert furigana_base(" 表面[ひょうめん]が  白い ") == "表面が白い"


def test_furigana_base_is_empty_for_unusable_values():
    assert furigana_base("") == ""
    assert furigana_base("見[") == ""  # unbalanced: the writer mangled it
    assert furigana_base("[ひとにぎり]") == ""  # nothing outside the brackets


def test_furigana_base_refuses_html_ruby_markup():
    # HTML ruby is not the deck's bracket convention: its <rt> payload is a
    # reading, so leaving it in would corrupt the base (温あたためる).
    assert furigana_base("<ruby>温<rt>あたた</rt></ruby>める") == ""
    assert furigana_base("温<rt>あたた</rt>める") == ""


def test_kana_fold_matches_codepoint_spec_across_katakana_boundaries():
    from hypothesis import given
    from hypothesis import strategies as st

    alphabet = st.sampled_from(
        [
            *(chr(c) for c in range(0x30A0, 0x30FB)),  # katakana block including ゠, ァ..ヶ, ヷ..ー
            *(chr(c) for c in range(0x3041, 0x3097)),  # hiragana
            "漢",
            "A",
            " ",
        ]
    )

    @given(st.text(alphabet=alphabet, max_size=60))
    def check(text: str) -> None:
        expected = "".join(chr(ord(c) - 0x60) if 0x30A1 <= ord(c) <= 0x30F6 else c for c in text)
        assert kana_fold(text) == expected

    check()


# --- inline subtitle readings (issue #9) -------------------------------------


def test_detect_inline_readings_strips_annotation_and_reports_reading():
    sentence = "あそこの本町(ほんちゅう)通り…"
    cleaned, anns = detect_inline_readings(sentence)
    assert cleaned == "あそこの本町通り…"
    assert anns == [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]


def test_detect_inline_readings_leaves_non_reading_parens():
    sentence = "あの歌(笑)を聞いた"
    cleaned, anns = detect_inline_readings(sentence)
    assert cleaned == sentence
    assert anns == []


def test_detect_inline_readings_multiple_annotations():
    sentence = "本町(ほんちゅう)と本町(ほんちょう)通り"
    cleaned, anns = detect_inline_readings(sentence)
    assert cleaned == "本町と本町通り"
    assert [a["reading"] for a in anns] == ["ほんちゅう", "ほんちょう"]
    assert [a["occurrence"] for a in anns] == [1, 2]


def test_detect_inline_readings_tracks_repeated_base_after_a_prefix():
    cleaned, anns = detect_inline_readings("あ本町(ほんちょう)本町(ほんちゅう)")
    assert cleaned == "あ本町本町"
    assert [a["occurrence"] for a in anns] == [1, 2]


def test_detect_inline_readings_katakana_payload_normalized():
    sentence = "本町(ホンチュウ)通り"
    cleaned, anns = detect_inline_readings(sentence)
    assert cleaned == "本町通り"
    assert anns[0]["reading"] == "ほんちゅう"


def test_override_furigana_reading_merges_spans():
    generated = "あそこの 本[ほん]町[ちょう]通り…"
    cleaned = "あそこの 本町通り…"
    anns = [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]
    result = override_furigana_reading(generated, cleaned, anns)
    assert result is not None
    assert "本町[ほんちゅう]" in result
    assert "通り" in result


def test_override_furigana_reading_single_span():
    generated = "あそこの 本町[ほんちょう]通り…"
    cleaned = "あそこの 本町通り…"
    anns = [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]
    result = override_furigana_reading(generated, cleaned, anns)
    assert result is not None
    assert "本町[ほんちゅう]" in result


def test_override_furigana_reading_returns_none_on_misalignment():
    generated = "あそこの 本町通り[ほんちょうどおり]…"
    cleaned = "あそこの 本町通り…"
    anns = [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]
    result = override_furigana_reading(generated, cleaned, anns)
    assert result is None


def test_override_furigana_reading_returns_none_when_base_missing():
    generated = "あそこの 通り…"
    cleaned = "あそこの 通り…"
    anns = [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]
    result = override_furigana_reading(generated, cleaned, anns)
    assert result is None


def test_override_furigana_reading_rejects_empty_inputs_and_missing_base_alignment():
    anns = [{"base": "本町", "reading": "ほんちょう", "occurrence": 1}]
    assert override_furigana_reading("本町[ほんちょう]", "本町", []) is None
    assert override_furigana_reading("", "本町", anns) is None
    assert override_furigana_reading("本町[ほんちょう]", "", anns) is None
    # A generated value that does not contain the base never gets a reading.
    assert override_furigana_reading("あいう", "あ本町", anns) is None


def test_override_furigana_reading_rejects_malformed_empty_bracket_prefix():
    anns = [{"base": "漢", "reading": "かん", "occurrence": 1}]
    assert override_furigana_reading("[]漢[かん]", "漢", anns) is None


def test_override_furigana_reading_targets_repeated_occurrence_and_span_suffix():
    second = [{"base": "本町", "reading": "ほんちょう", "occurrence": 2}]
    assert (
        override_furigana_reading("本町と本町", "本町と本町", second) == "本町と 本町[ほんちょう]"
    )
    first = [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]
    assert override_furigana_reading("本町通り", "本町通り", first) == "本町[ほんちゅう]通り"


def test_override_furigana_reading_validates_base_match():
    generated = "あそこの 本[ほん]町[ちょう]通り…"
    cleaned = "あそこの 本町通り…"
    anns = [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]
    result = override_furigana_reading(generated, cleaned, anns)
    assert result is not None
    from mining_fixer.normalize import furigana_base_matches

    assert furigana_base_matches(result, cleaned)


def test_override_furigana_reading_merges_a_space_split_engine_span():
    # Japanese Support spaces its tokens, splitting a compound name across two
    # annotated spans (炭[たん] 治郎[じろう]) or leaving a reading next to a
    # plain fragment (禰豆 子[こ]). The span merge must find the base across
    # that whitespace; 144 of the deck's 322 inline-reading cards failed
    # exactly here before the space-collapsed match.
    generated = "( 炭[たん] 治郎[じろう])すみませんが 竹[たけ]を 頂[いただ]けますか?"
    cleaned = "(炭治郎)すみませんが 竹を 頂けますか?"
    anns = [{"base": "炭治郎", "reading": "たんじろう", "occurrence": 1}]
    result = override_furigana_reading(generated, cleaned, anns)
    assert result is not None
    # The engine's own spacing elsewhere is untouched: only the annotated
    # spans merge, and the leading space after the bracket stays.
    assert result == "( 炭治郎[たんじろう])すみませんが 竹[たけ]を 頂[いただ]けますか?"


def test_override_furigana_reading_refuses_to_split_one_reading():
    # 本町通り[ほんちょうどおり] is one engine reading: cutting 本町 out of it
    # would need the engine's reading of the base — a guess, so it is refused.
    generated = "あそこの 本町通り[ほんちょうどおり]"
    cleaned = "あそこの 本町通り"
    anns = [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]
    assert override_furigana_reading(generated, cleaned, anns) is None


def test_detect_inline_readings_keeps_the_bold_markup_it_finds():
    # The subtitle bolds the word it annotates: <b>赤犬</b>(あかいぬ). The
    # annotation goes, the bold stays (markup-only change).
    sentence = "海軍大将 <b>赤犬</b>(あかいぬ)は<br>その恨みを利用した"
    cleaned, anns = detect_inline_readings(sentence)
    assert cleaned == "海軍大将 <b>赤犬</b>は<br>その恨みを利用した"
    assert anns == [{"base": "赤犬", "reading": "あかいぬ", "occurrence": 1}]
    # Idempotent: a cleaned sentence has nothing left to strip.
    assert detect_inline_readings(cleaned) == (cleaned, [])


def test_detect_inline_readings_accepts_full_width_parentheses():
    cleaned, anns = detect_inline_readings("あそこの本町（ほんちゅう）通り")
    assert cleaned == "あそこの本町通り"
    assert anns == [{"base": "本町", "reading": "ほんちゅう", "occurrence": 1}]


def test_detect_inline_readings_refuses_a_single_kanji_run():
    # A one-kanji run plus a short kana pair is almost always a fragment of a
    # longer name in this deck (三浦 -> 浦(みうら), 都樹子 -> 子(つきこ)), not
    # that character's own reading: it stays exactly as mined.
    sentence = "浦(みうら)さんは元気?"
    assert detect_inline_readings(sentence) == (sentence, [])


def test_kana_payload_bounds_and_accepted_ranges():
    from mining_fixer.normalize import _is_kana_payload, _kana_payload_ok

    assert _is_kana_payload("あ")
    assert _is_kana_payload("\u3040")
    assert _is_kana_payload("\u309f")
    assert _is_kana_payload("ア")
    assert _is_kana_payload("\u30a0")
    assert _is_kana_payload("\u30ff")
    assert _is_kana_payload("ー・ゝゞヽヾ")
    assert not _is_kana_payload("")
    assert not _is_kana_payload("漢")
    assert _kana_payload_ok("かな", 5)
    assert not _kana_payload_ok("か", 5)
    assert not _kana_payload_ok("", 5)
    assert not _kana_payload_ok("かな", 1)
    assert _kana_payload_ok("かなかな", 2)
    # The three-kana-per-kanji bound is inclusive.
    assert _kana_payload_ok("かなかなかな", 2)
    assert not _kana_payload_ok("かなかなかなか", 2)


def test_strip_furigana_annotation_space_bug1():
    # Japanese Support pads token boundaries; strip padding inside [ ] readings.
    assert strip_furigana_annotation_space("[ TV]") == "[TV]"
    assert strip_furigana_annotation_space("[ TEL]（ベル）") == "[TEL]（ベル）"  # noqa: E501
    assert strip_furigana_annotation_space("漢字[ かんじ]") == "漢字[かんじ]"
    assert (
        strip_furigana_annotation_space(" 星野[ほしの] 好美[よしみ]")
        == " 星野[ほしの] 好美[よしみ]"
    )
    assert strip_furigana_annotation_space("[TV] ずっと") == "[TV] ずっと"
    assert strip_furigana_annotation_space("あの[") == "あの["  # unbalanced untouched
    # idempotent
    once = strip_furigana_annotation_space("[ TV] 漢[ かん]")
    assert strip_furigana_annotation_space(once) == once == "[TV] 漢[かん]"


def test_furigana_literal_bracket_spans_are_masked_and_restored():
    # Literal bracket spans such as translator insertions must reach the
    # reading engine as opaque placeholders, so it cannot build nested
    # brackets inside them; restoring puts the exact spans back.
    sentence = "あなたの妻 [ハウワーゥ ]は、自由に食べ [、良いものを楽しみ ]なさい。"
    masked, literals = mask_furigana_literal_brackets(sentence)
    assert "[" not in masked and "]" not in masked
    assert len(literals) == 2
    assert restore_furigana_literal_brackets(masked, literals) == sentence
    assert mask_furigana_literal_brackets("括弧なし") == ("括弧なし", {})
    assert restore_furigana_literal_brackets("生成", {}) == "生成"
    # A sentence already carrying a private-use placeholder character must
    # still round-trip: the masker skips characters already in the sentence.
    with_pua = "\ue000 妻 [ハウワーゥ ]"
    masked_pua, literals_pua = mask_furigana_literal_brackets(with_pua)
    assert "\ue000" in masked_pua
    assert restore_furigana_literal_brackets(masked_pua, literals_pua) == with_pua


def test_furigana_base_matches_with_literal_bracket_spans_preserved():
    sentence = "妻 [ハウワーゥ ]は、食べ [、良いものを楽しみ ]なさい。"
    generated = "妻[つま] [ハウワーゥ ]は、 食[た]べ [、良いものを楽しみ ]なさい。"
    assert furigana_base_matches(generated, sentence)
    assert furigana_format_matches(generated, sentence)


def test_sentence_layout_key_preserves_breaks_and_ignores_bold():
    a = "（鈴井）借金があったんだ<br>また借金が増えて<br>沼を<b>泳いでる</b>ような気分だった"
    b = "（鈴井）借金があったんだ<br>また借金が<b>増えて</b><br>沼を泳いでるような気分だった"
    c = "（鈴井）借金があったんだ<br>また借金が増えて沼を<b>泳いでる</b>ような気分だった"
    assert sentence_layout_key(a) == sentence_layout_key(b)
    assert sentence_layout_key(a) != sentence_layout_key(c)
    assert sentence_layout_key("甲\n<br/>乙") == sentence_layout_key("甲<br>乙")


def test_is_ordered_subsequence_detects_middle_insertions_and_rejects_conflicts():
    full = "(鈴井)学園を辞めるよ(夢子)え?(鈴井)借金があったんだ早乙女芽亜里に500万円"
    missing_speaker = "(鈴井)学園を辞めるよ(夢子)え?借金があったんだ早乙女芽亜里に500万円"
    missing_line = "(鈴井)学園を辞めるよ借金があったんだ早乙女芽亜里に500万円"
    conflict = "(鈴井)学園を辞めるよ(夢子)え?貯金があったんだ早乙女芽亜里に500万円"
    assert is_ordered_subsequence(missing_speaker, full)
    assert is_ordered_subsequence(missing_line, full)
    assert not is_ordered_subsequence(full, full)
    assert not is_ordered_subsequence(conflict, full)
    # Scattered single characters across unrelated text are rejected.
    assert not is_ordered_subsequence("あいうえ", "あxxxいyyyうzzzえ")
    # A stray symbol/digit or punctuation-only insertion is junk, not a missed
    # line: a corrupted same-audio sibling must not look like the fuller clip.
    clean = "この家の構造をよく知りあの時間に誰にも怪しまれずに家じゅうを歩き回れた人物はただ1人"
    assert not is_ordered_subsequence(clean, clean.replace("はただ", "は2ただ"))
    assert not is_ordered_subsequence(clean, clean.replace("はただ", "は。ただ"))
    # Other boundary shapes cover each insertion-plausibility branch: a bare
    # Latin run or punctuation-only tag is junk, whitespace is not content,
    # while a kana insertion (middle or trailing) and a Latin speaker tag pass.
    assert not is_ordered_subsequence("abcdef", "abc def")
    assert not is_ordered_subsequence("abcdef", "abcxyzdef")
    assert not is_ordered_subsequence("abcdef", "abc(?)def")
    assert is_ordered_subsequence("abcdef", "abc前def")
    assert is_ordered_subsequence("abcdef", "abcdef前")
    assert is_ordered_subsequence("試験会場へ行く", "試験会場へ(So dark)行く")
    # Short strings take exact containment; from four characters on, an
    # insertion is allowed only when a contiguous three-character match
    # remains. A trailing junk insertion is checked after the walk, and long
    # repeated runs must not be treated as difflib junk.
    assert is_ordered_subsequence("あい", "あいう")
    assert is_ordered_subsequence("あいうえ", "あいうかえ")
    assert not is_ordered_subsequence("abcdef", "abcdef-")
    assert is_ordered_subsequence("ああああ", "か" + "あ" * 200)


_TATARO_RULES = ("strip-arrows", "strip-nbsp", "normalize-parens")
_TATARO_TARGET = (
    "ど、どうか・・・\u3000いのちだけは、<br>おたすけ\u3000ください!!<br>"
    "もう\u3000<b>人びと</b>を\u3000くるしめる\u3000ことは<br>しないと\u3000ちかうか？"
)
_TATARO_DONOR = (
    "ど、どうか・・・\u3000いのちだけは、おたすけください!!<br><br>"
    "もう人びとをくるしめることはしないとちかうか？<br><br>"
    "ちかいます！<b>にどと</b>しません!!<br><br>ほんとうだな？"
)
_TATARO_DONOR_SPEAKERS = (
    "（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
    "（桃太郎）もう人びとをくるしめることはしないとちかうか？<br>"
    "（鬼）ちかいます！<b>にどと</b>しません!!<br>（桃太郎）ほんとうだな？"
)


def test_extract_formatted_slice_matches_contiguous_span_and_preserves_layout():
    sliced = extract_formatted_slice(_TATARO_DONOR, _TATARO_TARGET, _TATARO_RULES)
    assert sliced == (
        "ど、どうか・・・\u3000いのちだけは、おたすけください!!<br><br>"
        "もう人びとをくるしめることはしないとちかうか？"
    )
    # Equal normalized text is refused in strict mode (shared-audio rules own it).
    donor = "沼を<b>泳いでる</b><br>気分だった"
    target = "沼を泳いでる気分だった"
    assert extract_formatted_slice(donor, target) is None
    assert extract_formatted_slice(donor, target, strict=False) == "沼を泳いでる<br>気分だった"


def test_extract_formatted_slice_refuses_ambiguous_and_boundary_misses():
    # The target key occurs twice: never guess which occurrence.
    assert extract_formatted_slice("同じことは同じこと", "同じこと") is None
    # Interior span without boundaries is refused; punctuation boundaries pass.
    assert extract_formatted_slice("前あいう後", "あいう") is None
    assert extract_formatted_slice("。あいう！", "あいう") == "あいう"
    # A donor shorter than the target cannot contain it.
    assert extract_formatted_slice("あいう", "あいうえお") is None
    # Very short keys are ignored before slicing.
    assert extract_formatted_slice("あいうえお", "あい", min_chars=3) is None


def test_extract_formatted_slice_ports_speaker_tags_and_refuses_extra_spoken_words():
    target_plain = (
        "ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "もう人びとをくるしめることはしないとちかうか？"
    )
    sliced = extract_formatted_slice(_TATARO_DONOR_SPEAKERS, target_plain, _TATARO_RULES)
    assert sliced == (
        "（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "（桃太郎）もう人びとをくるしめることはしないとちかうか？"
    )
    # Extra spoken text inside the line slice is not a speaker annotation:
    # the slice is refused rather than pulling in spoken words the audio lacks.
    assert (
        extract_formatted_slice(
            "（鬼）あいう（桃太郎）えお！かきくけこ", "あいうえお！", _TATARO_RULES
        )
        is None
    )
    # Speaker tags are only removable in a donor; a target tag is not dropped
    # by the optional-speaker-tag fallback.
    assert extract_formatted_slice("（鬼）あいうえお", "（鬼）あいうえお", strict=False) == (
        "（鬼）あいうえお"
    )
    assert strip_speaker_tags_from_key("(鬼)あいう(桃太郎)えお") == "あいうえお"
    long_tag = "(12345678901234567)あ"
    assert strip_speaker_tags_from_key(long_tag) == long_tag
    assert strip_slice_speaker_markers("🔊(鬼)あいう(桃太郎)えお") == "あいうえお"
    assert strip_slice_speaker_markers(long_tag) == long_tag
    assert slice_alignment_key("（鬼）<b>あ</b>い<br>う", _TATARO_RULES) == "あいう"


_PARTIAL_DONOR = (
    "パシフィスタのレーザーは<br>パンクのおっさんがあんたの能力を研究して作ったもんだ。<br>"
    "まさか\u3000あんたが<br>パンクのおっさんを消しに来るとは。<br>"
    "（ボルサリーノ）空白の１００年の研究は…<br>かばいきれねえよ\u3000戦桃丸君。<br>"
    "わっしは…。<br><b>社畜</b>だよ。"
)
_PARTIAL_TARGET = (
    "まさか\u3000あんたが<br>パンクのおっさんを<br>消しに来るとは。<br>"
    "（ボルサリーノ）空白の１００年の研究は…<br>かばいきれねえよ\u3000戦桃丸君。<br>"
    "わっしは…。<br>🔊（ボルサリーノ）社畜だよ。<br>わっしらにも<br>"
    "この戦いは<b>有益</b>じゃねえのよ。<br>壊せば壊すほど損をする。"
)


def test_slice_formatting_port_overlapping_slice_replaces_only_shared_section():
    result = port_overlapping_slice(_PARTIAL_DONOR, _PARTIAL_TARGET, _TATARO_RULES)
    assert result is not None
    new_target, target_overlap, donor_slice = result
    assert donor_slice == (
        "まさか\u3000あんたが<br>パンクのおっさんを消しに来るとは。<br>"
        "（ボルサリーノ）空白の１００年の研究は…<br>"
        "かばいきれねえよ\u3000戦桃丸君。<br>わっしは…。<br>社畜だよ。"
    )
    assert target_overlap.endswith("🔊（ボルサリーノ）社畜だよ。")
    assert new_target == (
        "まさか\u3000あんたが<br>パンクのおっさんを消しに来るとは。<br>"
        "（ボルサリーノ）空白の１００年の研究は…<br>"
        "かばいきれねえよ\u3000戦桃丸君。<br>わっしは…。<br>社畜だよ。<br>"
        "わっしらにも<br>この戦いは有益じゃねえのよ。<br>壊せば壊すほど損をする。"
    )
    assert "🔊" not in new_target
    assert "パシフィスタ" not in new_target
    assert "<b>" not in new_target
    assert layout_strictly_cleaner(donor_slice, target_overlap, _TATARO_RULES)

    # The opposite orientation: the target continues past the donor.
    donor = "まさか<br>パンクを消すとは。<br>社畜だよ。"
    target = "前置き。<br>まさか<br>パンクを<br>消すとは。"
    reverse = port_overlapping_slice(donor, target)
    assert reverse is not None
    reverse_target, reverse_overlap, reverse_slice = reverse
    assert reverse_target == "前置き。<br>まさか<br>パンクを消すとは。"
    assert reverse_overlap == "まさか<br>パンクを<br>消すとは。"
    assert reverse_slice == "まさか<br>パンクを消すとは。"


def test_slice_formatting_overlap_boundary_edges():
    from mining_fixer.normalize import _overlap_boundary_ok

    assert _overlap_boundary_ok("あいう", 0, 3)
    assert _overlap_boundary_ok(".あい", 1, 3)
    assert _overlap_boundary_ok("あ.い", 1, 3)
    assert _overlap_boundary_ok("あ.い", 0, 1)
    assert _overlap_boundary_ok("あ.い", 0, 2)
    assert not _overlap_boundary_ok("あいう", 1, 2)
    # A valid overlap of exactly min_chars is accepted (not rejected at the floor).
    exact = port_overlapping_slice("前。あい。", "あい。う", min_chars=3)
    assert exact is not None
    # Either span boundary alone is not enough: the donor edge must be safe too.
    assert port_overlapping_slice("かあいうえお", "あいうえお。か") is None
    assert port_overlapping_slice("あいうえおか", "か。あいうえお") is None


def test_slice_formatting_port_overlapping_slice_refuses_ambiguity_and_containment():
    assert port_overlapping_slice("あいうえお", "かきくけこ") is None
    assert port_overlapping_slice("あいうえお", "あいうえお") is None
    assert port_overlapping_slice("前あいうえお後", "あいうえお") is None
    assert port_overlapping_slice("（鬼）あいうえおかき", "あいうえお", min_chars=4) is None
    # Symmetric length-two prefix/suffix matches are ambiguous, never guessed.
    assert port_overlapping_slice("。a。", "a。a", min_chars=2) is None
    # A strict partial overlap leaves at least one character outside the
    # overlap on each side: a shorter card ending at the min_chars floor is
    # not ported as a whole-sentence overlap (the off-by-one +1 mutant would
    # return a slice here).
    assert port_overlapping_slice("あいう。えお", "あいう") is None
    # The boundary guard refuses a partial slice cut inside a word.
    assert port_overlapping_slice("まさかあんたが", "あんたがどうか", min_chars=3) is None
    assert port_overlapping_slice("あいうえお", "あいうえお", min_chars=6) is None
    # Configured repairs apply to the overlap slice before it is imported.
    repaired = port_overlapping_slice(
        "前。<br>あ➡<br>いう。", "あ<br>いう。<br>後。", ("strip-arrows",)
    )
    assert repaired is not None
    assert "➡" not in repaired[0]
    assert repaired[0].endswith("<br>後。")


def test_extract_formatted_ruby_slice_repairs_with_ruby_rules():
    # The ruby layer keeps the reading engine's token space inside a
    # speaker tag (Q-D15): repair_sentence must run with for_ruby=True, not
    # the plain Sentence padding strip.
    target_key = norm_sentence_match("（鬼）あいう")
    assert (
        extract_formatted_ruby_slice("（鬼[おに]）あいう", target_key, ("normalize-parens",))
        == "（ 鬼[おに]）あいう"
    )


def test_layout_cleanliness_partial_order_dominates_without_cycles():
    donor_slice = (
        "ど、どうか・・・\u3000いのちだけは、おたすけください!!<br><br>"
        "もう人びとをくるしめることはしないとちかうか？"
    )
    assert layout_cleanliness(_TATARO_TARGET, _TATARO_RULES) == (2, 3, 6)
    assert layout_cleanliness(donor_slice, _TATARO_RULES) == (0, 2, 1)
    assert layout_strictly_cleaner(donor_slice, _TATARO_TARGET, _TATARO_RULES)
    assert not layout_strictly_cleaner(_TATARO_TARGET, donor_slice, _TATARO_RULES)
    assert not layout_strictly_cleaner(donor_slice, donor_slice, _TATARO_RULES)
    assert layout_cleanliness("文です。<br>次です。") == (0, 1, 0)
    assert layout_cleanliness("文です<br>次です") == (1, 1, 0)
    assert layout_cleanliness("文です<br><br>次です") == (0, 2, 0)
    # Equal components on the non-strict side still dominate when another
    # component is strictly better; equal triples do not.
    assert layout_strictly_cleaner("文です。<br>次です。", "文です　<br>次です。")
    assert not layout_strictly_cleaner("文です。<br>次です。", "文です。<br>次です。")
    # Bold tags do not affect layout cleanliness.
    assert layout_cleanliness("文<b>です</b><br>次") == layout_cleanliness("文です<br>次")
    # HTML entities in the visible line decode before space counting.
    assert layout_cleanliness("A&nbsp;B<br>い") == (1, 1, 1)
    # Half-width katakana + voiced mark clusters map to folded characters.
    assert extract_formatted_slice("ｶﾞｷﾞｸﾞ！<br>あいう", "ガギグ") == "ｶﾞｷﾞｸﾞ"
    from mining_fixer.normalize import _text_clusters

    assert _text_clusters("あﾞ", 0, 2) == [("あ", 0, 1), ("ﾞ", 1, 2)]
    assert _text_clusters("ｶ", 0, 1) == [("ｶ", 0, 1)]


def test_extract_formatted_ruby_slice_keeps_annotations_and_rejects_bad_shape():
    donor_ruby = (
        "（ 鬼[おに]）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "（ 桃太郎[ももたろう]）もう 人[ひと]びとをくるしめることはしないとちかうか？<br>"
        "（ 鬼[おに]）ちかいます！にどとしません!!"
    )
    target_key = norm_sentence_match(
        "（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "（桃太郎）もう人びとをくるしめることはしないとちかうか？"
    )
    sliced = extract_formatted_ruby_slice(donor_ruby, target_key)
    assert sliced == (
        "（ 鬼[おに]）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "（ 桃太郎[ももたろう]）もう 人[ひと]びとをくるしめることはしないとちかうか？"
    )
    assert furigana_base_matches(sliced, target_key)
    assert extract_formatted_ruby_slice("（ 鬼[おに）あいう", target_key) is None
    assert extract_formatted_ruby_slice(donor_ruby, "存在しない文章") is None
    # A slice ending on an annotated character keeps its closing bracket.
    assert extract_formatted_ruby_slice("漢字[かんじ]！<br>あいう", "漢字") == "漢字[かんじ]"
    # Ruby entities decode for matching while the raw slice stays verbatim.
    assert extract_formatted_ruby_slice("A&amp;B[あ]！<br>x", "A&B") == "A&amp;B[あ]"
    assert extract_formatted_ruby_slice("&", "&") == "&"
    assert extract_formatted_ruby_slice("<b>あ[あ]</b>", "あ") == "あ[あ]"
    assert extract_formatted_ruby_slice("漢字[かんじ", "漢字") is None
    assert extract_formatted_ruby_slice("<あ", "あ") is None


def test_slice_formatting_normalize_edge_branches():
    from mining_fixer.normalize import (
        _line_end_offset,
        _line_start_offset,
        _normalized_entries,
        _raw_spans_for_ruby,
        _raw_spans_for_sentence,
        _slice_span_for_key,
        _slice_span_with_optional_speaker_tags,
    )

    # Half-width cluster scans in ruby and sentence spans.
    assert _raw_spans_for_ruby("ｶﾞ") == [("ｶﾞ", 0, 2)]
    assert _raw_spans_for_ruby("あﾞ") == [("あ", 0, 1), ("ﾞ", 1, 2)]
    assert _raw_spans_for_ruby("ｶ") == [("ｶ", 0, 1)]
    assert _raw_spans_for_sentence("&amp;") == [("&", 0, 5)]
    assert _raw_spans_for_sentence("A<br>B") == [("A", 0, 1), ("B", 5, 6)]

    def keys(text: str) -> str:
        entries = _normalized_entries(_raw_spans_for_sentence(text))
        assert entries is not None
        return "".join(char for char, _, _ in entries)

    # Latin whitespace collapse keeps only a single space between alnum runs.
    assert keys("A B") == "A B"
    assert keys(" A") == "A"
    assert keys("A ") == "A"
    assert keys("A ,B") == "A,B"
    assert keys(", B") == ",B"
    assert keys("A !") == "A!"
    # Trailing continuation marks are dropped; invisible chars vanish; punct folds.
    assert keys("A➡") == "A"
    assert keys("A\u200b。") == "A."
    assert _normalized_entries(_raw_spans_for_sentence("A"), "B") is None

    whole = _normalized_entries(_raw_spans_for_sentence("あいう"))
    assert whole is not None
    assert _slice_span_for_key(whole, "あいう") == (0, 3)
    assert _slice_span_for_key(whole, "あい") is None
    assert _slice_span_for_key(whole, "いう") is None
    leading = _normalized_entries(_raw_spans_for_sentence("前。あいう"))
    assert leading is not None
    assert _slice_span_for_key(leading, ".あいう") == (1, 5)
    previous_boundary = _normalized_entries(_raw_spans_for_sentence("。あいう"))
    assert previous_boundary is not None
    assert _slice_span_for_key(previous_boundary, "あいう") == (1, 4)
    trailing = _normalized_entries(_raw_spans_for_sentence("あいう！か"))
    assert trailing is not None
    assert _slice_span_for_key(trailing, "あいう!") == (0, 4)
    assert _slice_span_for_key(trailing, "あいう") == (0, 3)
    mid = _normalized_entries(_raw_spans_for_sentence("あ。いう！か"))
    assert mid is not None
    assert _slice_span_for_key(mid, "いう!") == (2, 5)
    # Exactly one boundary must pass, not either-or.
    assert (
        _slice_span_for_key(
            _normalized_entries(_raw_spans_for_sentence("。あいう後")) or [], "あいう"
        )
        is None
    )
    assert (
        _slice_span_for_key(
            _normalized_entries(_raw_spans_for_sentence("前あいう！")) or [], "あいう"
        )
        is None
    )
    # Duplicate occurrences are refused rather than guessed.
    duplicate = _normalized_entries(_raw_spans_for_sentence("あいあい"))
    assert duplicate is not None
    assert _slice_span_for_key(duplicate, "あい") is None

    # Line-start/end offset edge equality.
    assert _line_start_offset("前<br>あ", 5) == 5
    assert _line_end_offset("<br>あ", 0) == 0
    assert _line_end_offset("あ<br>い", 1) == 1

    # Speaker-tag fallback: unique stripped match, duplicate stripped match.
    speaker_source = "（鬼）あいう"
    speaker_entries = _normalized_entries(_raw_spans_for_sentence(speaker_source))
    assert speaker_entries is not None
    assert _slice_span_with_optional_speaker_tags(speaker_source, speaker_entries, "あいう") == (
        0,
        6,
    )
    duplicate_source = "（鬼）あい（桃太郎）あい"
    duplicate_entries = _normalized_entries(_raw_spans_for_sentence(duplicate_source))
    assert duplicate_entries is not None
    assert (
        _slice_span_with_optional_speaker_tags(duplicate_source, duplicate_entries, "あい") is None
    )
    # A slice starting exactly after a line break keeps the break out.
    assert extract_formatted_slice("前<br>（鬼）。いう", "。いう", _TATARO_RULES) == "（鬼）。いう"
    assert extract_formatted_slice("前。<br>あいう（鬼）えお", "あいうえお") == "あいう（鬼）えお"
    assert extract_formatted_slice("あいう！かきく", "あいう！") == "あいう！"
    assert extract_formatted_slice("あいう！かきく", "あいう") == "あいう"
    assert extract_formatted_slice("あいう", "", min_chars=0) is None
    assert extract_formatted_slice("あいう", "あいう", min_chars=3, strict=False) == "あいう"
    assert extract_formatted_slice("あいう！えお", "あいう") == "あいう"
    assert extract_formatted_slice("（鬼）あいうえお", "あいうえお") == "（鬼）あいうえお"
    assert extract_formatted_slice("（鬼）あいう（桃太郎）あいう", "あいう") is None


_SELF_OVERLAP_RULES = (
    "strip-arrows",
    "strip-inline-readings",
    "strip-nbsp",
    "normalize-parens",
)
_SELF_OVERLAP_TARGET = (
    "（真人）順平は死体に<b>慣れてる</b>の？<br>どうでしょう<br>"
    "それが僕の母だったら<br>取り乱し 真人さんを<br>憎んでいたかもしれません<br>"
    "でも 僕は<br>人間の醜悪さを知っています順平は死"
)
_SELF_OVERLAP_DONOR = (
    "（真人）順平は死体に慣れてるの？<br>（順平）どうでしょう<br>"
    "それが僕の母だったら<br>取り乱し 真人さんを憎んでいたかもしれません<br>"
    "でも 僕は<br>人間の醜悪さを知っています<br>だから<br>"
    "他人に何も期待していないし<br>他人の死に<br>何も思うところはありません"
)


def test_extract_formatted_slice_preserves_target_tag_and_trailing_self_overlap():
    assert extract_formatted_slice(
        _SELF_OVERLAP_DONOR, _SELF_OVERLAP_TARGET, _SELF_OVERLAP_RULES
    ) == (
        "（真人）順平は死体に慣れてるの？<br>（順平）どうでしょう<br>"
        "それが僕の母だったら<br>取り乱し 真人さんを憎んでいたかもしれません<br>"
        "でも 僕は<br>人間の醜悪さを知っています"
    )
    # A donor-only speaker tag may be ignored, but the target's own tag must
    # survive at the same text offset, and ambiguity stays refused.
    target_tagged = "（真人）あいうえお"
    assert (
        extract_formatted_slice(
            "（真人）あいう<br>（順平）えお<br>かきく", target_tagged, _SELF_OVERLAP_RULES
        )
        == "（真人）あいう<br>（順平）えお"
    )
    assert (
        extract_formatted_slice(
            "（順平）あいう<br>（真人）えお<br>かきく",
            target_tagged,
            _SELF_OVERLAP_RULES,
        )
        is None
    )
    assert (
        extract_formatted_slice(
            "あいう<br>（順平）えお<br>かきく", target_tagged, _SELF_OVERLAP_RULES
        )
        is None
    )
    # Self-overlap candidates keep the strictness floor on the matched key.
    assert extract_formatted_slice("あいうえ<br>かきく", "あいうえあい", min_chars=4) == "あいうえ"
    assert extract_formatted_slice("あいう<br>かきく", "あいうあい", min_chars=5) is None
    assert extract_formatted_slice("あいう、えおか", "あいう", min_chars=3) == "あいう"
    assert (
        extract_formatted_slice("あいうえお<br>かきくけこ", "あいうえおあい", min_chars=5)
        == "あいうえお"
    )
    assert extract_formatted_slice("あいう<br>かきく", "あいう", min_chars=4, strict=False) is None
    # A boundary-bearing or ambiguous trailing copy is not stripped: the donor
    # must not match just its shorter prefix.
    assert extract_formatted_slice("あ、いX！かきくけこ", "あ、いXあ、い", min_chars=3) is None
    assert (
        extract_formatted_slice("あいあいX！かきくけこ", "あいあいXあいあい", min_chars=3) is None
    )


def test_slice_formatting_self_overlap_key_helpers_guard_edges():
    from mining_fixer.normalize import _slice_candidate_keys, _slice_matches_target

    assert strip_trailing_self_overlap("(真人)あいうえおあい") == "(真人)あいうえお"
    assert strip_trailing_self_overlap("あいXあい") == "あいX"
    assert strip_trailing_self_overlap("あいあい") == "あいあい"
    assert strip_trailing_self_overlap("あいあいXあいあい") == "あいあいXあいあい"
    assert strip_trailing_self_overlap("あ、いXあ、い") == "あ、いXあ、い"
    assert strip_trailing_self_overlap("あ いXあ い") == "あ いXあ い"
    assert strip_trailing_self_overlap("(鬼)あいXあい(桃)") == "(鬼)あいXあい(桃)"
    assert _slice_candidate_keys("あいう", 3) == ("あいう",)
    assert _slice_candidate_keys("あいうえおあい", 5) == ("あいうえおあい", "あいうえお")
    assert _slice_candidate_keys("あい", 3) == ()
    assert _slice_matches_target("(真人)あいうえお", "(真人)あいうえお")
    assert _slice_matches_target("(真人)あいう(順平)えお", "(真人)あいうえお")
    assert not _slice_matches_target("(順平)あいうえお", "(真人)あいうえお")
    assert not _slice_matches_target("(真人)あいうえお", "(真人)あいうえX")


def test_extract_formatted_ruby_slice_line_boundary_fallback():
    donor_ruby = "前置き。漢字[かんじ]です<br>次[つぎ]の行"
    assert (
        extract_formatted_ruby_slice(donor_ruby, norm_sentence_match("漢字です"))
        == "漢字[かんじ]です"
    )
    assert (
        extract_formatted_ruby_slice(
            "漢字[かんじ]です<br>次[つぎ]の行", norm_sentence_match("漢字です")
        )
        == "漢字[かんじ]です"
    )
    assert (
        extract_formatted_ruby_slice(donor_ruby, norm_sentence_match("。漢字です"))
        == "。漢字[かんじ]です"
    )
    assert (
        extract_formatted_ruby_slice(
            "前置き。漢字[かんじ]です漢字[かんじ]です<br>次", norm_sentence_match("漢字です")
        )
        is None
    )
    assert (
        extract_formatted_ruby_slice("前置き。漢字[かんじ]です次", norm_sentence_match("漢字です"))
        is None
    )


def test_layout_cleanliness_lexicographic_allows_space_merged_lines():
    cleaned = (
        "この美術館 なくなっちゃうんですか？<br>"
        "（老人）ええ\u3000前のオーナーの会社が倒産して<br>"
        "あの真中オーナーに売ったんです"
    )
    raw = (
        "この美術館<br>なくなっちゃうんですか？<br>"
        "ええ\u3000前のオーナーの会社が<br>倒産して<br>"
        "あの真中オーナーに売ったんです"
    )
    assert layout_cleanliness(cleaned) == (1, 2, 2)
    assert layout_cleanliness(raw) == (3, 4, 1)
    assert layout_strictly_cleaner(cleaned, raw)
    assert not layout_strictly_cleaner(raw, cleaned)
    # Break count still dominates padding spaces when mid-clause breaks tie.
    assert layout_strictly_cleaner("一。 二。", "一。<br>二。")
    assert not layout_strictly_cleaner("一。<br>二。", "一。 二。")
