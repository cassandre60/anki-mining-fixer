"""Property invariants for the subtitle-repair rule pipeline."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from mining_fixer.normalize import (
    REPAIR_RULES,
    detect_inline_readings,
    repair_sentence,
    strip_renderable,
)

TOKENS = [
    "あ",
    "漢字",
    "テスト",
    "a",
    " ",
    "　",
    "(",
    ")",
    "（",
    "）",
    "[",
    "]",
    "【",
    "】",
    "本町(ほんちゅう)",
    "（スピーカー）(６年生女子)",
    "(ヒロミ)",
    "（常磐[ときわ]）",
    "[TV](好美)",
    "➡",
    "→",
    "⇒",
    "―",
    "—",
    "–",
    "─",
    "<br>",
    "<br/>",
    "<div>",
    "</div>",
    "<b>",
    "</b>",
    "<hr>",
    "&nbsp;",
    "\n",
    "。",
    "！",
    "？",
    "…",
    "「",
    "」",
    "笑",
    "（笑）",
    "（注）",
    "（とても長い補足の文章でここはタグではない）",
]

TEXT = st.lists(st.sampled_from(TOKENS), max_size=12).map("".join)
RULES = st.lists(st.sampled_from(REPAIR_RULES), unique=True).map(tuple)
INLINE_TOKENS = [
    "本町",
    "(ほんちゅう)",
    "（ほんちょう）",
    "(笑)",
    "(て)",
    "<b>",
    "</b>",
    " ",
    "<br>",
    "あ",
    "漢字",
    "[TV]",
    "[たん]",
    "テスト",
    "。",
    "・",
    "ー",
    "!",
    "a",
]
INLINE_TEXT = st.lists(st.sampled_from(INLINE_TOKENS), max_size=10).map("".join)


@settings(max_examples=200, deadline=None)
@given(text=INLINE_TEXT)
def test_detect_inline_readings_is_idempotent(text: str) -> None:
    cleaned, _annotations = detect_inline_readings(text)
    assert detect_inline_readings(cleaned) == (cleaned, [])


@settings(max_examples=200, deadline=None)
@given(text=TEXT, rules=RULES)
def test_repair_sentence_is_idempotent(text: str, rules: tuple[str, ...]) -> None:
    once, applied = repair_sentence(text, rules)
    twice, applied_again = repair_sentence(once, rules)
    assert twice == once, (text, rules, applied, applied_again)
    assert applied_again == ()
    assert len(applied) == len(set(applied))


@settings(max_examples=200, deadline=None)
@given(text=TEXT)
def test_flatten_div_blocks_preserves_visible_text(text: str) -> None:
    new, _applied = repair_sentence(text, ("flatten-div-blocks",))
    assert strip_renderable(new) == strip_renderable(text)


def test_detect_inline_readings_removes_adjacent_readings_in_one_call() -> None:
    # Regression from the property: the second reading is adjacent to the
    # first, not to a kanji run, so one pass left it for the next call.
    cleaned, annotations = detect_inline_readings("本町(ほんちゅう)(ほんちゅう)")
    assert cleaned == "本町"
    assert [ann["reading"] for ann in annotations] == ["ほんちゅう", "ほんちゅう"]
    assert detect_inline_readings(cleaned) == (cleaned, [])


def test_repair_sentence_completes_exposed_tail_cleanup_in_one_call() -> None:
    # Regression from the property: strip-dash removes the trailing bar and
    # exposes the arrow at the line tail for strip-arrows. The old single
    # pass returned "➡" with only strip-dash badged; the next call emptied it.
    rules = ("strip-arrows", "strip-dash")
    new, applied = repair_sentence("➡―", rules)
    assert new == ""
    assert applied == ("strip-dash", "strip-arrows")
    assert repair_sentence(new, rules) == (new, ())
