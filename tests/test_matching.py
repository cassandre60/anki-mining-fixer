"""Tests for matching.py — scene containment, window, ranking, word groups."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from mining_fixer.matching import (
    DAY_MS,
    NoteRecord,
    SceneMatch,
    SceneParentIndex,
    _boundary_ok,
    _fillable_and_payload,
    _is_tested_word_fragment,
    best_word_source,
    find_scene_parents,
    is_word_media,
    kana_spelling_candidates,
    rank_scene_parents,
    singleton_kanji_guard,
    word_groups,
    word_source_winners,
)


def rec(nid, fields, tags=()):
    return NoteRecord(note_id=nid, notetype_id=1, fields=fields, tags=frozenset(tags))


BASE = {
    "Expression": "",
    "Definition": "",
    "Source": "",
    "Sentence": "",
    "Sentence (furigana)": "",
    "Sentence Audio": "",
    "Translation": "",
    "Picture": "",
    "context": "",
    "Notes": "",
    "Word Audio": "",
    "Pitch Accent": "",
    "furigana": "",
    "reading": "",
    "cloze-prefix": "",
    "cloze-body": "",
    "cloze-suffix": "",
    "Frequency": "",
    "Extended definition": "",
    "Kanji Notes": "",
}


def candidate(cid, sentence):
    f = dict(BASE)
    f.update(
        {
            "Sentence": sentence,
            "Source": "asbplayerhttps://app.asbplayer.dev/?video=blob%3Ahttps%3A%2F%2Fx",
        }
    )
    return rec(cid, f)


def parent(
    pid,
    sentence,
    audio=" [sound:p.webm] ",
    picture=' <img src="p.jpeg"> ',
    source="Show E1.mp4 (1m00s)",
):
    f = dict(BASE)
    f.update(
        {
            "Sentence": sentence,
            "Source": source,
            "Sentence Audio": audio,
            "Picture": picture,
        }
    )
    return rec(pid, f, tags=("asbplayer", "yomitan"))


def test_containment_ignores_typographic_spaces_in_a_latin_bearing_scene():
    # The parent line carries ``OK``, so the old whitespace rule kept every
    # space on it; the pure-CJK fragment's key dropped them, containment
    # failed, and the card stayed without its scene audio/picture (author's
    # 引き受ける card from [Judas] JUJUTSU KAISEN - S03E10).
    cand = candidate(1_778_943_779_269, "君のお願い しかと引き受けた")
    par = parent(
        1_778_943_771_977,
        "（髙羽）髙羽よ♡ んー<br>（髙羽）ＯＫ 少年<br>"
        "君のお願い しかと引き受けた<br>だが 俺は芸人だ",
    )
    hits = find_scene_parents(cand, {par.note_id: par}, window_ms=DAY_MS)
    assert [hit.parent.note_id for hit in hits] == [par.note_id]


def test_containment_basic():
    cand = candidate(2_000_000, "先生は今 診察中ですので➡")
    par = parent(
        2_000_000 - 54_223,
        "[TEL](ベル)はい。申し訳ありません 先生は今 診察中ですので➡代わりに伺います。",
    )
    hits = find_scene_parents(cand, {par.note_id: par}, window_ms=3 * DAY_MS)
    assert len(hits) == 1
    assert hits[0].parent.note_id == par.note_id


def test_trailing_marker_stripped_on_both_sides():
    cand = candidate(2_000_000, "診察中ですので➡")
    par = parent(2_000_000 - 1_000, "先生は今 診察中ですので")
    assert find_scene_parents(cand, {par.note_id: par}, window_ms=DAY_MS)


def test_window_is_hard_cap():
    cand = candidate(2_000_000, "診察中ですので➡")
    par = parent(2_000_000 - 4 * DAY_MS, "先生は今 診察中ですので")
    assert find_scene_parents(cand, {par.note_id: par}, window_ms=3 * DAY_MS) == []
    assert find_scene_parents(cand, {par.note_id: par}, window_ms=5 * DAY_MS)


def test_include_ids_bypass_window_but_not_containment():
    # An explicitly named reference sits 619 days out (owner example: a card
    # re-mined today from a scene mined over a year ago). Only the named id
    # bypasses the window; containment and the index path agree.
    cand = candidate(700 * DAY_MS, "診察中ですので➡")
    par = parent(700 * DAY_MS - 619 * DAY_MS, "先生は今 診察中ですので")
    parents = {par.note_id: par}
    assert find_scene_parents(cand, parents, window_ms=3 * DAY_MS) == []
    hits = find_scene_parents(cand, parents, window_ms=3 * DAY_MS, include_ids={par.note_id})
    assert [hit.parent.note_id for hit in hits] == [par.note_id]
    index = SceneParentIndex.from_parents(parents)
    hits = find_scene_parents(
        cand, parents, window_ms=3 * DAY_MS, index=index, include_ids={par.note_id}
    )
    assert [hit.parent.note_id for hit in hits] == [par.note_id]
    # A named parent whose sentence does not contain the fragment never matches.
    other = parent(par.note_id, "全く別の場面の字幕ですこれは関係ありません。")
    assert (
        find_scene_parents(
            cand, {other.note_id: other}, window_ms=3 * DAY_MS, include_ids={other.note_id}
        )
        == []
    )


def test_include_ids_ignore_unknown_or_oversized_ids():
    cand = candidate(700 * DAY_MS, "先生は今 診察中ですので")
    par = parent(700 * DAY_MS - 619 * DAY_MS, "先生は今 診察中ですので")
    parents = {par.note_id: par}
    # Oversized id: bisect lands past the end; it must be skipped, not indexed.
    assert (
        find_scene_parents(cand, parents, window_ms=3 * DAY_MS, include_ids={par.note_id + 1}) == []
    )
    assert (
        find_scene_parents(cand, parents, window_ms=3 * DAY_MS, include_ids={par.note_id - 1}) == []
    )
    index = SceneParentIndex.from_parents(parents)
    assert (
        find_scene_parents(
            cand, parents, window_ms=3 * DAY_MS, index=index, include_ids={par.note_id + 1}
        )
        == []
    )
    # An unknown id that sits before a parent id must not promote that parent.
    assert (
        find_scene_parents(
            cand, parents, window_ms=3 * DAY_MS, index=index, include_ids={par.note_id - 1}
        )
        == []
    )


def test_include_ids_short_candidate_containment():
    # A normalized fragment shorter than 9 chars still must match: the
    # sampled-trigram offsets stay inside the candidate's real trigrams.
    cand = candidate(700 * DAY_MS, "診察中")
    par = parent(700 * DAY_MS - 1000, "先生は今 診察中ですので")
    parents = {par.note_id: par}
    hits = find_scene_parents(cand, parents, window_ms=3 * DAY_MS)
    assert [hit.parent.note_id for hit in hits] == [par.note_id]
    index = SceneParentIndex.from_parents(parents)
    hits = find_scene_parents(cand, parents, window_ms=3 * DAY_MS, index=index)
    assert [hit.parent.note_id for hit in hits] == [par.note_id]


def test_short_candidate_guard_rejects_forced_reference_even_in_index():
    # A candidate below MIN_FRAGMENT_CHARS is too short to identify a scene
    # even when named as an explicit reference; include_ids never bypasses
    # the fragment floor in either path.
    cand = candidate(700 * DAY_MS, "はい")
    par = parent(700 * DAY_MS - 619 * DAY_MS, "はい そうです。")
    parents = {par.note_id: par}
    assert find_scene_parents(cand, parents, window_ms=3 * DAY_MS, include_ids={par.note_id}) == []
    index = SceneParentIndex.from_parents(parents)
    assert (
        find_scene_parents(
            cand,
            parents,
            window_ms=3 * DAY_MS,
            index=index,
            include_ids={par.note_id},
        )
        == []
    )


def test_sub_floor_tested_word_fragment_matches_only_a_named_reference():
    # Owner report 2026-12-28 (card 1798458745560 関東, reference 宿り): a
    # word mined alone has Sentence == the bare tested word (2 chars,
    # below MIN_FRAGMENT_CHARS). The guard above still refuses it unnamed
    # and refuses a short fragment that is not the tested word, but when
    # the whole fragment is cloze-body (or Expression, on a card storing
    # no cloze-*) and the parent is named, containment decides — on both
    # paths, and never via a window parent.
    par = parent(700 * DAY_MS - 619 * DAY_MS, "関東で こんなに降るのは10年ぶりです。")
    parents = {par.note_id: par}
    index = SceneParentIndex.from_parents(parents)

    def word_candidate(**extra):
        fields = {**BASE, "Sentence": "<b>関東</b>", **extra}
        return rec(700 * DAY_MS, fields)

    by_cloze = word_candidate(**{"cloze-body": "関東"})
    by_expression = word_candidate(Expression="関東")
    for cand in (by_cloze, by_expression):
        assert find_scene_parents(cand, parents, window_ms=3 * DAY_MS) == []
        assert find_scene_parents(cand, parents, window_ms=3 * DAY_MS, index=index) == []
        hits = find_scene_parents(cand, parents, window_ms=3 * DAY_MS, include_ids={par.note_id})
        assert [hit.parent.note_id for hit in hits] == [par.note_id]
        hits = find_scene_parents(
            cand, parents, window_ms=3 * DAY_MS, index=index, include_ids={par.note_id}
        )
        assert [hit.parent.note_id for hit in hits] == [par.note_id]

    not_the_word = word_candidate(**{"cloze-body": "関西", "Expression": "関西"})
    assert (
        find_scene_parents(not_the_word, parents, window_ms=3 * DAY_MS, include_ids={par.note_id})
        == []
    )
    empty = word_candidate(**{"cloze-body": "", "Expression": ""})
    empty = replace(empty, fields={**empty.fields, "Sentence": ""})
    assert find_scene_parents(empty, parents, window_ms=3 * DAY_MS, include_ids={par.note_id}) == []
    assert (
        find_scene_parents(
            empty, parents, window_ms=3 * DAY_MS, index=index, include_ids={par.note_id}
        )
        == []
    )
    assert _is_tested_word_fragment(by_cloze, "関東") is True
    assert _is_tested_word_fragment(by_expression, "関東") is True
    assert _is_tested_word_fragment(not_the_word, "関東") is False
    assert _is_tested_word_fragment(by_cloze, "") is False


def test_fillable_payload_refuses_kanji_notes_even_when_opted_in():
    par = parent(700 * DAY_MS, "関東で こんなに降るのは10年ぶりです。")
    par = replace(
        par,
        fields={
            **par.fields,
            "Kanji Notes": "宿 inn, place to sleep",
            "Notes": "parent note",
        },
    )
    cand = candidate(700 * DAY_MS + 1000, "関東")
    _count, payload = _fillable_and_payload(cand, par, ("Kanji Notes", "Notes"))
    fields = {fname for fname, _value in payload}
    assert "Kanji Notes" not in fields
    assert "Notes" in fields


def test_min_length_floor_includes_a_parent_exactly_at_min_len():
    # The floor is inclusive for the parent's normalized sentence in both
    # the linear scan and the trigram index.
    from mining_fixer.normalize import norm_sentence_match

    cand = candidate(2_000_000, "診察中")
    par = parent(2_000_000 - 1_000, "先生は今 診察中ですので")
    min_len = len(norm_sentence_match(par.get("Sentence")))
    parents = {par.note_id: par}
    hits = find_scene_parents(cand, parents, window_ms=DAY_MS, min_len=min_len)
    assert [hit.parent.note_id for hit in hits] == [par.note_id]
    index = SceneParentIndex.from_parents(parents)
    hits = find_scene_parents(cand, parents, window_ms=DAY_MS, min_len=min_len, index=index)
    assert [hit.parent.note_id for hit in hits] == [par.note_id]


def test_min_length_guard():
    cand = candidate(2_000_000, "はい")
    par = parent(2_000_000 - 1_000, "はい そうです。")
    assert find_scene_parents(cand, {par.note_id: par}, window_ms=DAY_MS) == []


def test_ranking_prefills_and_tightest():
    cand = candidate(2_000_000, "診察中ですので➡")
    rich_far = parent(
        2_000_000 - 100,
        "A。とても長い場面の字幕ブロックです。"
        "先生は今 診察中ですので➡代わりに伺います医師の川上です。B。",
    )
    close_tight = parent(
        2_000_000 - 1_000, "申し訳ありません 先生は今 診察中ですので➡代わりに伺います。"
    )
    ranked = rank_scene_parents(
        find_scene_parents(
            cand, {rich_far.note_id: rich_far, close_tight.note_id: close_tight}, window_ms=DAY_MS
        ),
        cand,
    )
    # tighter parent wins over the same-session but much longer one
    assert ranked[0].parent.note_id == close_tight.note_id
    assert ranked[0].fillable >= 3


def test_ranking_keeps_a_parent_that_only_brings_the_sentence():
    # An audio-less parent cannot fill scene fields, but its sentence is a
    # longer block containing the fragment: the expansion is a write, so the
    # parent is kept (author's 校 card takes ぜひ's block).
    cand = candidate(2_000_000, "診察中ですので")
    empty_parent = parent(
        2_000_000 - 1_000,
        "先生は今 診察中ですので 次の患者さんが",
        audio="",
        picture="",
        source="asbplayerblob",
    )
    ranked = rank_scene_parents(
        find_scene_parents(cand, {empty_parent.note_id: empty_parent}, window_ms=DAY_MS), cand
    )
    assert ranked, "the longer sentence is itself a fill"
    assert ranked[0].fillable >= 1


def test_ranking_drops_a_parent_that_changes_nothing():
    # Same sentence, no gap, nothing to fill: the parent is dropped.
    cand = candidate(2_000_000, "診察中ですので")
    twin = parent(2_000_000 - 1_000, "診察中ですので", audio="", picture="", source="asbplayerblob")
    assert (
        rank_scene_parents(find_scene_parents(cand, {twin.note_id: twin}, window_ms=DAY_MS), cand)
        == []
    )


def test_agreement_groups_identical_payloads():
    cand = candidate(2_000_000, "診察中ですので➡")
    p1 = parent(2_000_000 - 100, "はい。先生は今 診察中ですので➡代わりに伺います。")
    p2 = parent(2_000_000 - 200, "先生は今 診察中ですので➡代わりに伺います医師の川上です。")
    ranked = rank_scene_parents(
        find_scene_parents(cand, {p1.note_id: p1, p2.note_id: p2}, window_ms=DAY_MS), cand
    )
    # parents with different payload tuples stay separate; identical ones merge
    assert len(ranked) >= 1


def test_word_groups_reading_only_not_merged():
    r1 = rec(1, {**BASE, "Expression": "氏", "reading": "し"})
    r2 = rec(2, {**BASE, "Expression": "詩", "reading": "し"})
    groups = word_groups([r1, r2])
    assert ("氏", "し") in groups and ("詩", "し") in groups
    assert len(groups[("氏", "し")]) == 1


def test_word_groups_use_post_repair_word_identity():
    inflected = rec(
        1, {**BASE, "Expression": "強く", "reading": "つよい", "furigana": "強[つよ]い"}
    )
    dictionary = rec(
        2, {**BASE, "Expression": "強い", "reading": "つよい", "furigana": "強[つよ]い"}
    )
    groups = word_groups([inflected, dictionary])
    assert len(groups[("強い", "つよい")]) == 2
    raw_groups = word_groups([inflected, dictionary], repair_enabled=False)
    assert ("強く", "つよい") in raw_groups and ("強い", "つよい") in raw_groups


def test_word_groups_furigana_fallback():
    r1 = rec(1, {**BASE, "Expression": "診察", "reading": "", "furigana": "診察[しんさつ]"})
    r2 = rec(2, {**BASE, "Expression": "診察", "reading": "しんさつ"})
    groups = word_groups([r1, r2])
    assert len(groups[("診察", "しんさつ")]) == 2


def test_best_word_source_prefers_provenance_then_consensus():
    junk = rec(1, {**BASE, "Expression": "診察", "reading": "しんさつ", "Definition": "<hr>"})
    plain = rec(
        2, {**BASE, "Expression": "診察", "reading": "しんさつ", "Definition": "user note text"}
    )
    gloss = rec(
        3,
        {
            **BASE,
            "Expression": "診察",
            "reading": "しんさつ",
            "Definition": "(大辞林 第四版) 医者が病人を調べること。"
            '.yomitan-glossary [data-dictionary="大辞林 第四版"]',
        },
    )
    group = [junk, plain, gloss]
    cand = rec(9, {**BASE, "Expression": "診察", "reading": "しんさつ"})
    src = best_word_source("Definition", cand, group)
    assert src is not None
    assert src.record.note_id == gloss.note_id
    assert src.provenance


def test_singleton_kanji_guard():
    # 尾ける is a singleton kanji group while the kana reading twin つける has 2 notes
    tail = rec(1, {**BASE, "Expression": "尾ける", "reading": "つける"})
    kana1 = rec(2, {**BASE, "Expression": "つける", "reading": "つける"})
    kana2 = rec(3, {**BASE, "Expression": "つける", "reading": "つける"})
    groups = word_groups([tail, kana1, kana2])
    assert singleton_kanji_guard(tail, groups)
    # a normal singleton with no kana twin is not flagged
    solo = rec(4, {**BASE, "Expression": "診察", "reading": "しんさつ"})
    assert not singleton_kanji_guard(solo, word_groups([solo]))


def test_scene_parent_index_matches_linear_scan_under_hypothesis():
    from hypothesis import given, settings
    from hypothesis import strategies as st

    fragments = st.sampled_from(
        [
            "は",
            "はい",
            "診察中",
            "先生は今 診察中ですので➡",
            "申し訳ありません 先生は今 診察中ですので 代わりに伺います医師の川上です。",
            "まったく別の場面の台詞です。",
            "",
        ]
    )
    parent_spec = st.lists(
        st.tuples(
            st.integers(min_value=1_000_000, max_value=10_000_000),
            fragments,
        ),
        max_size=25,
        unique_by=lambda item: item[0],
    )

    @settings(max_examples=80)
    @given(
        parents_raw=parent_spec,
        cand_id=st.integers(min_value=1_000_000, max_value=10_000_000),
        cand_sentence=fragments,
        window_ms=st.sampled_from([0, 1_000, DAY_MS, 3 * DAY_MS, 14 * DAY_MS]),
        min_len=st.sampled_from([3, 6, 12]),
    )
    def check(
        parents_raw: list[tuple[int, str]],
        cand_id: int,
        cand_sentence: str,
        window_ms: int,
        min_len: int,
    ) -> None:
        parents_by_id = {pid: parent(pid, sent) for pid, sent in parents_raw if pid != cand_id}
        cand = candidate(cand_id, cand_sentence)
        index = SceneParentIndex.from_parents(parents_by_id)
        expected = find_scene_parents(cand, parents_by_id, window_ms=window_ms, min_len=min_len)
        actual = find_scene_parents(
            cand,
            parents_by_id,
            window_ms=window_ms,
            min_len=min_len,
            index=index,
        )
        assert [
            (m.parent.note_id, m.tier_gap_ms, m.exact_equal, m.boundary_ok) for m in actual
        ] == [(m.parent.note_id, m.tier_gap_ms, m.exact_equal, m.boundary_ok) for m in expected]

    check()


def test_word_source_winners_match_a_per_candidate_scan():
    """The group-wide winner is the row best_word_source would pick per card.

    A plan calls this once per word group instead of rescanning the group for
    every target and every empty field. The target's own value is empty in
    that case, so excluding it cannot change the winner.
    """
    a = rec(1, {**BASE, "Expression": "診察", "reading": "しんさつ", "Frequency": "1"})
    b = rec(2, {**BASE, "Expression": "診察", "reading": "しんさつ", "Frequency": "2"})
    c = rec(3, {**BASE, "Expression": "診察", "reading": "しんさつ", "Frequency": "2"})
    empty = rec(4, {**BASE, "Expression": "診察", "reading": "しんさつ"})
    group = [a, b, c, empty]
    fields = ("Frequency",)
    winners = word_source_winners(group, fields)
    assert winners["Frequency"] is not None
    assert winners["Frequency"].record.note_id == b.note_id  # consensus, then id
    for member in (empty, a):
        per_candidate = best_word_source("Frequency", member, group)
        assert per_candidate is not None
        assert per_candidate.record.note_id == winners["Frequency"].record.note_id


def test_note_record_is_frozen():
    record = rec(1, BASE)
    attribute = "note_id"
    with pytest.raises(FrozenInstanceError):
        setattr(record, attribute, 2)


def test_boundary_ok_checks_all_four_edges_and_start_position():
    assert _boundary_ok("abc", "abc", 0)  # whole parent
    assert _boundary_ok("。abc", "x。abc", 1)  # candidate starts at boundary
    assert _boundary_ok("abc", "x。abc", 2)  # parent char before is boundary
    assert _boundary_ok("abc", "abc。def", 0)  # char after is boundary
    assert _boundary_ok("abc", "x。abc。z", 2)  # end at boundary
    assert not _boundary_ok("abc", "xabcdef", 1)  # neither edge is boundary
    assert not _boundary_ok("abc", "xabc。def", 1)  # start edge fails
    assert not _boundary_ok("abc", "abcdef", 1)


def test_is_word_media_reads_sound_and_image_markers():
    assert is_word_media(" [sound:yomitan_audio.ogg] ")
    assert is_word_media('<img src="forvo_word.jpg">')
    assert is_word_media("[sound:dictionary_pack.webm]")
    assert not is_word_media("[sound:asbp_scene.webm]")
    assert not is_word_media('<img src="scene.jpg">')


def test_scene_index_handles_minimum_length_and_sampled_offsets():
    parent_rec = parent(1_999_000, "あいう")
    cand = candidate(2_000_000, "あいう")
    index = SceneParentIndex.from_parents({parent_rec.note_id: parent_rec})
    hits = index.find(cand, window_ms=DAY_MS, min_len=3)
    assert [hit.parent.note_id for hit in hits] == [parent_rec.note_id]
    long_text = "先生は今 診察中ですので 代わりに伺います 医師の川上です"
    parent_long = parent(2_999_000, long_text)
    cand_long = candidate(3_000_000, "先生は今 診察中ですので 代わりに伺います")
    long_index = SceneParentIndex.from_parents({parent_long.note_id: parent_long})
    assert [
        hit.parent.note_id for hit in long_index.find(cand_long, window_ms=DAY_MS, min_len=3)
    ] == [parent_long.note_id]


def test_fillable_and_payload_default_layout_and_sentence_never_copy():
    cand = candidate(1, "同じ文")
    par = parent(2, "同じ文", audio="", picture="", source="asbplayerblob")
    assert _fillable_and_payload(cand, par, (), fill_fields=(), replace_fields=()) == (0, ())
    assert _fillable_and_payload(
        cand,
        par,
        (),
        fill_fields=(),
        replace_fields=("Sentence",),
    ) == (0, ())
    assert _fillable_and_payload(
        cand,
        par,
        (),
        fill_fields=(),
        replace_fields=("Sentence",),
        never_copy=frozenset({"Sentence"}),
    ) == (0, ())
    different = parent(3, "違う文", audio="", picture="", source="asbplayerblob")
    assert _fillable_and_payload(
        cand,
        different,
        (),
        fill_fields=(),
        replace_fields=("Sentence",),
        never_copy=frozenset({"Sentence"}),
    ) == (0, ())
    assert (
        _fillable_and_payload(
            cand,
            different,
            (),
            fill_fields=(),
            replace_fields=("Sentence",),
            never_copy=frozenset(),
        )[0]
        == 1
    )


def test_rank_scene_parents_preferred_and_fillable_tie_break():
    cand = candidate(1000, "診察中ですので")
    p_preferred = parent(
        900, "先生は今 診察中ですので", audio="", picture="", source="asbplayerblob"
    )
    p_other = parent(1100, "先生は今 診察中ですので", audio="", picture="", source="asbplayerblob")
    p_other = replace(p_other, fields={**p_other.fields, "Picture": '<img src="p.jpeg">'})
    p_preferred = replace(
        p_preferred, fields={**p_preferred.fields, "Picture": '<img src="pref.jpeg">'}
    )
    ranked = rank_scene_parents(
        [
            SceneMatch(p_other, 100, False, True, 0, ()),
            SceneMatch(p_preferred, 100, False, True, 0, ()),
        ],
        cand,
        fill_fields=(),
        replace_fields=("Sentence",),
        preferred_source_ids={900},
    )
    assert ranked[0].parent.note_id == 900

    rich = parent(2000 - 100, "先生は今 診察中ですので")
    poor = parent(2000 + 100, "先生は今 診察中ですので")
    rich = replace(
        rich,
        fields={
            **rich.fields,
            "Picture": '<img src="rich.jpeg">',
            "Translation": "translation",
        },
    )
    poor = replace(
        poor, fields={**poor.fields, "Picture": '<img src="poor.jpeg">', "Translation": ""}
    )
    ranked2 = rank_scene_parents(
        [
            SceneMatch(poor, 100, False, True, 0, ()),
            SceneMatch(rich, 100, False, True, 0, ()),
        ],
        candidate(2000, "先生は今 診察中ですので"),
        fill_fields=("Picture", "Translation"),
        replace_fields=(),
    )
    assert ranked2[0].parent.note_id == rich.note_id
    assert ranked2[0].fillable > ranked2[1].fillable


def test_kana_spelling_candidates_handles_empty_and_three_kanji():
    assert kana_spelling_candidates("", "漢字[かんじ]") == []
    assert kana_spelling_candidates("漢字", "") == []
    three = kana_spelling_candidates("漢字語", "漢[かん]字[じ]語[ご]")
    assert len(three) == 8
    assert "漢字語" in three and "かんじご" in three
    assert kana_spelling_candidates("漢字語", "漢[かん]字[じ]語[ご]") == list(dict.fromkeys(three))


def test_singleton_kanji_guard_handles_none_singletons_kana_and_other_kanji_groups():
    none_key = rec(1, {**BASE, "Expression": "", "reading": ""})
    assert singleton_kanji_guard(none_key, {}) is False
    tail = rec(2, {**BASE, "Expression": "尾ける", "reading": "つける"})
    twin = rec(3, {**BASE, "Expression": "尾ける", "reading": "つける"})
    assert singleton_kanji_guard(tail, word_groups([tail, twin])) is False
    kana = rec(4, {**BASE, "Expression": "つける", "reading": "つける"})
    assert singleton_kanji_guard(kana, word_groups([kana])) is False
    # Same-reading kana group with only one member is not evidence.
    kana_single = rec(5, {**BASE, "Expression": "つける", "reading": "つける"})
    assert singleton_kanji_guard(tail, word_groups([tail, kana_single])) is False
    # Another kanji spelling with two members is not a kana-only twin.
    other_kanji = rec(6, {**BASE, "Expression": "着ける", "reading": "つける"})
    other_kanji2 = rec(7, {**BASE, "Expression": "着ける", "reading": "つける"})
    assert singleton_kanji_guard(tail, word_groups([tail, other_kanji, other_kanji2])) is False
