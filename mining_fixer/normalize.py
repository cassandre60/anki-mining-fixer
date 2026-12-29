"""Pure text normalization for Mining Fixer matching keys.

No anki/aqt imports: this module must stay importable by the headless
prototype and by tests without Anki installed.

Normalization produces *matching keys* only. Values copied into notes are
never normalized.

Field formats observed in the real collection:

- ``Sentence``: subtitle text with optional speaker/stage tags in square or
  round brackets (``[TEL](受付)``), the continuation marker ``➡``, HTML
  markup, sound tags and images.
- ``furigana``: Yomitan-style per-kanji ruby written inline as ``漢字[かんじ]``
  (base form outside, reading inside brackets), with kana/okurigana
  interleaved verbatim.
- ``reading``: plain kana (hiragana or katakana).
"""

from __future__ import annotations

import difflib
import html
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

__all__ = [
    "REPAIR_RULES",
    "MorphToken",
    "furigana_base",
    "is_empty_glossary_shell",
    "is_ordered_subsequence",
    "norm_sentence",
    "norm_sentence_match",
    "norm_word_text",
    "norm_reading",
    "reading_from_furigana",
    "repair_sentence",
    "sentence_layout_key",
    "trim_definition_line_breaks",
    "furigana_base_matches",
    "furigana_format_matches",
    "gloss_content_tokens",
    "gloss_adds_content_beyond",
    "strip_furigana_annotation_space",
    "mask_furigana_literal_brackets",
    "restore_furigana_literal_brackets",
    "word_key",
    "effective_word_key",
    "expression_is_word_like",
    "MAX_EXPRESSION_CHARS",
    "completes_or_normalizes_expression",
    "morphological_lemma_normalization",
    "strip_renderable",
    "kana_fold",
    "detect_inline_readings",
    "override_furigana_reading",
    "contains_speaker_tag",
    "extract_formatted_slice",
    "extract_formatted_ruby_slice",
    "port_overlapping_slice",
    "slice_alignment_key",
    "layout_cleanliness",
    "layout_strictly_cleaner",
    "strip_slice_speaker_markers",
    "strip_speaker_tags_from_key",
    "strip_trailing_self_overlap",
]


@dataclass(frozen=True)
class MorphToken:
    """One morphological token produced by a tokenizer (e.g. MeCab). Pure."""

    surface: str
    pos: str
    lemma: str
    reading: str


# --- removals ---------------------------------------------------------------

_SOUND_RE = re.compile(r"\[sound:[^\]]*\]", re.IGNORECASE)
_ANKI_REF_RE = re.compile(r"\[anki:[^\]]*\]", re.IGNORECASE)
_IMG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
# Zero-width/format characters that survive NFKC (CJK subtitle dumps carry
# them): ZWSP, BOM, ZWNJ, ZWJ, directional marks, variation selectors.
_INVISIBLE_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u200e\u200f\ufe00-\ufe0f]")

# --- punctuation folding ----------------------------------------------------
# Map CJK and fullwidth punctuation onto canonical ASCII forms so that
# subtitle dumps that disagree on fullwidth/halfwidth style still match.
_PUNCT_TABLE = {
    "。": ".",
    "．": ".",
    ".": ".",
    "、": ",",
    "，": ",",
    ",": ",",
    "！": "!",
    "!": "!",
    "？": "?",
    "?": "?",
    "：": ":",
    ":": ":",
    "；": ";",
    ";": ";",
}

_PUNCT_TRANSLATION = str.maketrans(_PUNCT_TABLE)

# --- trailing continuation / truncation markers -----------------------------
# Subtitle dumps end lines with a continuation arrow (➡), ellipsis or
# tildes. Strip them at the tail of a matching key so a fragment whose dump
# dropped the marker still matches the parent scene line.
_TRAILING_MARKS_RE = re.compile(r"(?:[\u27a1\u21d2\u2192\u2026\uff5e~\ufe0f\s])+$")

_WHITESPACE_RE = re.compile(r"\s+")
_LATIN_RE = re.compile(r"[A-Za-z0-9]")
#: A space that separates two alphanumeric tokens. Japanese typography puts
#: spaces next to CJK words for readability (``OK 少年``); those spaces are
#: presentation, not identity, so the matching key drops them. A Latin word
#: boundary (``a b`` vs ``ab``) stays, as does a digit boundary.
_LEXICAL_SPACE_RE = re.compile(r"(?<![A-Za-z0-9]) | (?![A-Za-z0-9])")

# Sentence-internal brackets that are load-bearing for scene identity:
# stage directions and speaker tags. Kept verbatim (after NFKC, which
# decomposes fullwidth round brackets ()() but leaves 【】 and ⦅⦆ intact).
#
# NOT removed anywhere: scene brackets, quotes, ➡, 。、 (only folded to their
# canonical forms).


def _strip_markup(text: str) -> str:
    """Remove sound tags, images, HTML tags and invisible characters."""
    if "[" in text:
        text = _SOUND_RE.sub("", text)
        text = _ANKI_REF_RE.sub("", text)
    if "<" in text:
        text = _IMG_RE.sub("", text)
        text = _TAG_RE.sub("", text)
    if "&" in text:
        text = html.unescape(text)
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE_RE.sub("", text)
    return text


_BRACKET_MASK_RE = re.compile(r"\[[^\[\]]*\]|\([^()]*\)|【[^【】]*】")


def _collapse_whitespace(text: str) -> str:
    """Keep only lexical spaces; drop typographic ones.

    Japanese typography puts spaces around CJK runs for readability
    (``OK 少年``, ``お願い しかと``); those spaces carry no meaning and must
    not decide whether two scene sentences match. A space between two Latin
    or digit tokens *is* lexical (``a b`` never matches ``ab``), so it is
    kept. Bracket payloads (``[TEL]``, ``(受付)``) are masked before the
    Latin test so speaker tags on Japanese lines do not flip the rule.
    """
    probe = _BRACKET_MASK_RE.sub("", text)
    if not _LATIN_RE.search(probe):
        return _WHITESPACE_RE.sub("", text)
    return _LEXICAL_SPACE_RE.sub("", _WHITESPACE_RE.sub(" ", text)).strip()


def norm_sentence(text: str) -> str:
    """Normalization used for the scene-containment key (brackets kept)."""
    return _collapse_whitespace(_strip_markup(text).translate(_PUNCT_TRANSLATION))


def norm_sentence_match(text: str) -> str:
    """Like :func:`norm_sentence`, plus trailing continuation-marker strip.

    The mining export leaves a stray ``>`` glued to a bolded word
    (``<b>芸者&gt;</b>``), so the child's sentence and its parent's differ by
    one character and containment fails — 85 cards in the newest 300 had no
    audio-bearing parent for exactly this reason (author-reported 芸者,
    ハマり, ギャンブル依存症). Angle brackets carry no meaning in these
    sentences, so the *matching key* drops them; stored values are never
    touched.
    """
    return _TRAILING_MARKS_RE.sub("", norm_sentence(text)).replace(">", "").replace("<", "")


_LAYOUT_BOLD_RE = re.compile(r"</?(?:b(?=[ >])|strong(?=[ >]))[^>]*>", re.IGNORECASE)
_LAYOUT_BREAK_RE = re.compile(
    r"(?:[ \t]*\r?\n[ \t]*)?<br\s*/?>(?:[ \t]*\r?\n[ \t]*)?", re.IGNORECASE
)


def sentence_layout_key(text: str) -> str:
    """Layout-preserving key for comparing line breaks and speaker formatting.

    Strips per-card bold tags (``<b>``/``<strong>`` — never ``<br>``) and
    normalizes ``<br>`` / newline variants to ``\\n`` while keeping exact line
    break positions, speaker tags and punctuation intact. Two siblings whose
    only difference is which word is bolded share the same key. Pure.
    """
    s = _LAYOUT_BOLD_RE.sub("", text or "")
    s = _LAYOUT_BREAK_RE.sub("\n", s)
    s = re.sub(r"\r\n|\r", "\n", s)
    return s.strip()


_KANA_KANJI_HINT_RE = re.compile(
    r"[\u3041-\u3096\u30a1-\u30fa\u3400-\u4dbf\u4e00-\u9fff\u3005\u3006]"
)
_SCENE_INSERTION_TAG_RUN_RE = re.compile(r"^(?:(?:\([^()]{1,16}\)|\[[^\[\]]{1,16}\])[ \t]*)+$")
_SCENE_INSERTION_WORD_RE = re.compile(
    r"[\u3041-\u3096\u30a1-\u30fa\u3400-\u4dbf\u4e00-\u9fff\u3005\u3006A-Za-z]"
)


def _scene_insertion_is_plausible(inserted: str) -> bool:
    """True when an inserted key span can be a speaker tag or missed line.

    A same-audio sibling may legitimately add a speaker tag (``(夢子)``,
    possibly Latin) or a missed line (kana/kanji content). Arbitrary inserted
    symbols or digits (a corrupted ``²`` NFKC-folds to ``2``) are not scene
    content and must not make the sibling look like the fuller clip. Pure.
    """
    text = inserted.strip()
    if not text:
        return False
    if _KANA_KANJI_HINT_RE.search(text):
        return True
    return bool(
        _SCENE_INSERTION_TAG_RUN_RE.fullmatch(text) and _SCENE_INSERTION_WORD_RE.search(text)
    )


def is_ordered_subsequence(short: str, long: str) -> bool:
    """True when ``long`` only adds plausible scene content to ``short``.

    Used only on siblings that already share a non-word ``Sentence Audio``
    file, so inserting speaker tags or missing lines in the middle of a
    block (e.g. ``（鈴井）``) still counts as preserving all of ``short``
    while conflicting edits are refused. Every inserted span must be a
    speaker/source tag or carry kana/kanji content: a stray symbol or digit
    (``²`` folds to ``2`` under NFKC) is junk, not a missed line, and must
    never let a corrupted sibling overwrite a clean card. Requires at least
    one contiguous 3-char match when ``len(short) >= 4`` (and exact
    containment for shorter strings) so scattered single-character
    coincidences are rejected. Pure.
    """
    if not short or len(short) >= len(long):
        return False
    if len(short) < 4:
        return short in long
    short_pos = 0
    inserted: list[str] = []
    for char in long:
        if short_pos < len(short) and char == short[short_pos]:
            if inserted and not _scene_insertion_is_plausible("".join(inserted)):
                return False
            inserted.clear()
            short_pos += 1
        else:
            inserted.append(char)
    if short_pos != len(short):
        return False
    if inserted and not _scene_insertion_is_plausible("".join(inserted)):
        return False
    return (
        difflib.SequenceMatcher(None, short, long, autojunk=False)
        .find_longest_match(0, len(short), 0, len(long))
        .size
        >= 3
    )


def norm_word_text(text: str) -> str:
    """Normalization for the word-identity key (Expression)."""
    return norm_sentence(text)


def strip_renderable(text: str) -> str:
    """Plain-text rendering of a field value (for junk detection/preview)."""
    return _collapse_whitespace(_strip_markup(text).translate(_PUNCT_TRANSLATION))


_KANA_FOLD_TABLE = str.maketrans({chr(c): chr(c - 0x60) for c in range(0x30A1, 0x30F7)})


def kana_fold(text: str) -> str:
    """Katakana (U+30A1-U+30F6) to hiragana by code-point offset.

    Does not fold the long-vowel mark (ー) or dakuten: folding those merges
    distinct words (おばさん/おばあさん, か/が).
    """
    return text.translate(_KANA_FOLD_TABLE)


def norm_reading(text: str) -> str:
    """Normalization for readings: markup strip, NFKC, katakana -> hiragana."""
    return kana_fold(_collapse_whitespace(_strip_markup(text).translate(_PUNCT_TRANSLATION)))


# --- furigana ---------------------------------------------------------------

_KANJI_RE = re.compile(r"[㐀-\u4dbf\u4e00-\u9fff\u3005\u3006]")
_FURIGANA_BRACKET_RE = re.compile(r"\[([^\[\]]*)\]")
_FURIGANA_ANNOTATION_RE = re.compile(r"\[[^\[\]]*\]")
#: Whitespace padding inside a ruby reading annotation (``[ TV]``,
#: ``[ うけつけ]``) that the reading engine (Japanese Support) injects; the
#: deck convention has no padding inside ``[ ]``. Bug 1.
_FURIGANA_ANNOTATION_PADDING_RE = re.compile(r"\[\s*([^\[\]]*?)\s*\]")

#: A trailing kana run of a ruby segment (``堪える`` -> ``える``). An
#: okurigana-inclusive annotation puts the bracket after the *whole* base
#: (``堪える[こらえる]``), so its payload already contains that run and the
#: base's copy must not be emitted again (``えるこらえる``). This marker and
#: :func:`reading_from_furigana` pair; the deck's per-kanji ruby
#: (``堪[こら]える``) has no kana before the bracket and is unaffected.
_KANA_TAIL_RE = re.compile(r"[ぁ-ゖァ-ヺー]+$")


def strip_furigana_annotation_space(furigana: str) -> str:
    """Strip padding whitespace inside ``[...]`` reading annotations.

    Generated-ruby cleanup only: base text and reading are unchanged, so
    :func:`furigana_base_matches` is unaffected. ``[ TV]`` -> ``[TV]``,
    ``漢字[ かんじ]`` -> ``漢字[かんじ]``. Unbalanced brackets are left as
    is. Pure; idempotent.
    """
    return _FURIGANA_ANNOTATION_PADDING_RE.sub(lambda m: "[" + m.group(1) + "]", furigana or "")


def mask_furigana_literal_brackets(sentence: str) -> tuple[str, dict[str, str]]:
    """Swap each ``[...]`` span of a Sentence for an engine-safe placeholder.

    The reading engine (Japanese Support's MeCab wrapper) annotates kanji
    *inside* a literal sentence bracket span, producing nested brackets
    (``[、 良[よ]いものを 楽[たの]しみ ]``) that the deck's ruby grammar and
    :func:`furigana_base_matches` cannot parse — the ruby is then rejected
    and a stale ruby survives. Literal spans (translator insertions such as
    ``[ハウワーゥ ]``, source tags like ``[TEL]``) must pass through the
    engine untouched: each is replaced by a private-use character absent
    from the sentence, then restored verbatim by
    :func:`restore_furigana_literal_brackets`. Pure; no spans returns the
    input unchanged and an empty map.
    """
    used = set(sentence)
    next_cp = 0xE000
    literals: dict[str, str] = {}
    parts: list[str] = []
    last = 0
    for match in _FURIGANA_BRACKET_RE.finditer(sentence):
        placeholder = chr(next_cp)
        while placeholder in used:
            next_cp += 1
            placeholder = chr(next_cp)
        next_cp += 1
        parts.append(sentence[last : match.start()])
        parts.append(placeholder)
        literals[placeholder] = match.group(0)
        last = match.end()
    parts.append(sentence[last:])
    return "".join(parts), literals


def restore_furigana_literal_brackets(generated: str, literals: Mapping[str, str]) -> str:
    """Put literal ``[...]`` spans back after the reading engine ran.

    Inverse of :func:`mask_furigana_literal_brackets`; a missing placeholder
    (the engine mangled it) simply disappears so the Q-D11 base check rejects
    the output instead of writing a corrupted ruby. Pure.
    """
    for placeholder, literal in literals.items():
        generated = generated.replace(placeholder, literal)
    return generated


def reading_from_furigana(furigana: str) -> str | None:
    """Derive a plain reading from Yomitan-style inline ruby.

    Walks the string left-to-right: kanji runs disappear (their reading is
    the following bracket payload), brackets dissolve into their payload,
    bare kana survives. ``死[し]に 至[いた]る`` -> ``しにいたる``.

    An okurigana-inclusive annotation (the bracket follows the whole base,
    ``堪える[こらえる]``) is read as its payload alone -> ``こらえる``: the
    payload already spells the base's trailing kana, so keeping the base's
    copy as well would duplicate it (``えるこらえる``), corrupting the note's
    word identity and blocking every word-level sibling fill. Per-kanji ruby
    (``堪[こら]える``) is unchanged.

    Returns ``None`` when the markup is malformed (unbalanced brackets) or
    the payload contains characters a reading cannot have (kanji or Latin
    beyond the long-vowel mark, the ・ separator and iteration marks).
    """
    if not furigana.strip():
        return None
    if furigana.count("[") != furigana.count("]"):
        return None
    out: list[str] = []
    pos = 0
    for match in _FURIGANA_BRACKET_RE.finditer(furigana):
        base = furigana[pos : match.start()]
        payload = match.group(1)
        tail = _KANA_TAIL_RE.search(base)
        if tail is not None and payload.endswith(tail.group(0)):
            base = base[: tail.start()]
        out.append(_KANJI_RE.sub("", base))
        out.append(payload)
        pos = match.end()
    out.append(_KANJI_RE.sub("", furigana[pos:]))
    reading = "".join(out)
    reading = kana_fold(
        _WHITESPACE_RE.sub("", _strip_markup(reading).translate(_PUNCT_TRANSLATION))
    )
    if not reading:
        return None
    # A reading may contain kana, the long-vowel mark, the middle dot and
    # iteration marks only.
    if not re.fullmatch(r"[ぁ-ゖー・ヽヾ]+", reading):
        return None
    return reading


def word_key(expression: str, reading: str, furigana: str = "") -> tuple[str, str] | None:
    """Word-identity key: (normalized expression, normalized reading).

    The note's own ``furigana`` is the reading oracle — it is the ruby the
    deck renders, so it is the reading the card actually shows. When it is
    well-formed its derived reading wins, even over a non-empty ``reading``
    field that contradicts it: a stale or malformed stored value must not
    fracture the word group and silently block every word-level sibling fill
    (QUALITY Q-D20). With no usable furigana the normalized ``reading`` is
    used, as before. Returns ``None`` when no usable expression exists
    (empty or sentence-length values are the caller's decision).
    """
    expr = norm_word_text(expression)
    if not expr:
        return None
    derived = reading_from_furigana(furigana or "")
    if derived:
        return (expr, kana_fold(derived))
    return (expr, norm_reading(reading))


_KANJI_HINT_RE = re.compile(r"[㐀-䶿一-鿿]")
#: Conservative word-vs-clause gate for expression-derived repairs and
#: identities (QUALITY Q-D3/Q-D12): whitespace or sentence punctuation
#: reject immediately, clause endings are refused, length is capped to
#: allow legitimate long compound words (ベーコンチーズバーガー) while
#: keeping full sentences out.
MAX_EXPRESSION_CHARS = 25
_CLAUSE_PUNCT_RE = re.compile(r"[。、，．,.!?！？…]")
_KATAKANA_WORD_RE = re.compile(r"^[ァ-ヴー・]+$")
_CLAUSE_ENDINGS_RE = re.compile(
    r"(?:たいかな|ようになりたい|かもしれない|だろう|でしょうか|ですね|ですよ)$"
)


def expression_is_word_like(
    expression: str,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
) -> bool:
    """Could this Expression be a single mined word or compound?

    Rejects whitespace, sentence punctuation, obvious clause endings, and
    anything longer than ``MAX_EXPRESSION_CHARS``. Legitimate long words
    (such as katakana compounds like ベーコンチーズバーガー) are accepted.
    """
    text = (expression or "").strip()
    if not text:
        return False
    if any(ch.isspace() for ch in text):
        return False
    if _CLAUSE_PUNCT_RE.search(text):
        return False
    if _CLAUSE_ENDINGS_RE.search(text):
        return False
    if morph_tokenizer is not None:
        try:
            tokens = morph_tokenizer(text)
            if tokens:
                has_clause_particles = any(
                    tok.pos in ("助詞", "助動詞")
                    and tok.surface in ("は", "が", "を", "たい", "かな", "だろう")
                    for tok in tokens
                )
                if has_clause_particles:
                    return False
                if all(tok.pos in ("名詞", "接頭詞", "接尾辞", "記号") for tok in tokens):
                    return len(text) <= MAX_EXPRESSION_CHARS
        except Exception:
            pass
    if _KATAKANA_WORD_RE.match(text):
        return len(text) <= MAX_EXPRESSION_CHARS
    return len(text) <= MAX_EXPRESSION_CHARS


def completes_or_normalizes_expression(expression: str, base: str) -> tuple[bool, str]:
    """Check if base is a valid kanji completion or dictionary lemma normalization.

    Returns (is_valid, kind) where kind is "completion" or "normalization".
    - "completion": base adds kanji that expression wrote in kana (ひと握り → 一握り).
    - "normalization": base is the uninflected dictionary headword sharing the same
      kanji stem in identical order (倍にして → 倍にする, 決まってる → 決まる).
    Refuses kanji-dropping kana preference (気付き → 気づき), different-kanji
    substitutions (美味い → 上手い), and reversed kanji order (花火 → 火花).
    """
    expr_kanji = _KANJI_HINT_RE.findall(expression)
    base_kanji = _KANJI_HINT_RE.findall(base)
    set_expr = set(expr_kanji)
    set_base = set(base_kanji)

    # 1. Kanji completion: base strictly extends expression's kanji set
    if set_expr < set_base:
        return True, "completion"
    if not expression:
        return False, ""
    if not base:
        return False, ""
    # 2. Inflection normalization: same kanji set in the same order, sharing the initial stem
    if set_expr != set_base:
        return False, ""
    if expr_kanji != base_kanji:
        return False, ""
    if expression[0] == base[0]:
        return True, "normalization"
    return False, ""


def morphological_lemma_normalization(
    expression: str,
    base: str,
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None,
) -> bool:
    """True when MeCab proves ``expression`` inflects to dictionary ``base``.

    Kana-only verbs have no kanji stem for the spelling checks above. The
    injected offline tokenizer is the oracle: its first verb token must carry
    the expression's surface, and its lemma must equal ``base``. Pure.
    """
    if not expression:
        return False
    if not base:
        return False
    if expression == base:
        return False
    if morph_tokenizer is None:
        return False
    try:
        tokens = list(morph_tokenizer(expression))
    except Exception:
        return False
    if not tokens or tokens[0].pos != "動詞":
        return False
    if "".join(token.surface for token in tokens) != expression:
        return False
    lemma = tokens[0].lemma.strip()
    return bool(lemma) and kana_fold(norm_reading(lemma)) == kana_fold(norm_reading(base))


def effective_word_key(
    expression: str,
    reading: str,
    furigana: str = "",
    morph_tokenizer: Callable[[str], Sequence[MorphToken]] | None = None,
    *,
    repair_enabled: bool = True,
) -> tuple[str, str] | None:
    """Word-identity key after this run's own Expression repair (Q-A2/Q-D12).

    ``repair_expression`` rewrites a surface ``Expression`` to the dictionary
    form its own ``furigana`` records (強く → 強い), which changes the card's
    ``word_key`` mid-Apply. Grouping scope expansion, planner word groups and
    duplicate donors by the pre-repair spelling would leave dictionary-form
    duplicates for a second run (owner report 2026-12-29, card 1726252908976),
    so every grouping uses this key: the furigana base when it differs from
    the mined spelling, is headword-shaped (length cap, no sentence
    punctuation), the furigana describes this word (derived reading equals
    the normalized reading — the Q-D12 oracle guard), and the shape checks
    pass (kanji completion/normalization, or a MeCab-verified kana lemma).
    The repair *write* itself stays guarded by the full planner checks;
    grouping is the same identity the planner's groups use everywhere.
    With ``repair_enabled`` false no rewrite is owed and the raw key stands.
    """
    key = word_key(expression, reading, furigana)
    if key is None:
        return key
    if not repair_enabled:
        return key
    expr_plain = strip_renderable(expression).strip()
    base = furigana_base(furigana)
    if not base:
        return key
    if not expression_is_word_like(base):
        return key
    derived = reading_from_furigana(furigana)
    if derived is None:
        return key
    if derived != norm_reading(reading):
        return key
    if _KANJI_HINT_RE.search(base):
        valid, _kind = completes_or_normalizes_expression(expr_plain, base)
        if not valid:
            return key
    elif not morphological_lemma_normalization(expr_plain, base, morph_tokenizer):
        return key
    return word_key(base, reading, furigana) or key


def furigana_base(furigana: str) -> str:
    """Base text of a Yomitan-style inline ruby value (``一握[ひとにぎ]り``).

    Bracket payloads stripped, markup removed, whitespace squeezed —
    ``一握[ひとにぎ]り`` → ``一握り``. Returns ``""`` for an unusable value:
    empty, unbalanced brackets (the engine mangled it), HTML ``<ruby>``/
    ``<rt>`` markup (the ``<rt>`` payload is a reading, not base text; left
    in it would corrupt the base into ``温あたためる``) or nothing left
    outside the annotations. Pure; the Expression-repair oracle reads the
    dictionary form out of the note's own furigana with this.
    """
    if not (furigana or "").strip():
        return ""
    lowered = furigana.lower()
    if "<ruby" in lowered or "<rt" in lowered:
        return ""
    if furigana.count("[") != furigana.count("]"):
        return ""
    base = _FURIGANA_ANNOTATION_RE.sub("", furigana)
    return _WHITESPACE_RE.sub("", strip_renderable(base))


def furigana_base_matches(generated: str, sentence: str) -> bool:
    """True when a generated furigana value carries exactly the sentence.

    The deck's ruby convention is per-kanji bracket annotations
    (``漢字[かんじ]``); Japanese Support's reading engine emits the same
    shape. The guard: the generated value's base text — bracket readings
    stripped, markup removed, whitespace squeezed — must equal the
    sentence's plain text (square-bracket speaker tags such as ``[TEL]``
    are stripped on the sentence side by the same convention). Unbalanced
    brackets mean the engine mangled the text; that is a mismatch too.
    Pure.
    """
    if (generated or "").count("[") != (generated or "").count("]"):
        return False
    base = _FURIGANA_ANNOTATION_RE.sub("", generated or "")
    plain_sentence = _FURIGANA_ANNOTATION_RE.sub("", sentence or "")
    return _WHITESPACE_RE.sub("", strip_renderable(base)) == _WHITESPACE_RE.sub(
        "", strip_renderable(plain_sentence)
    )


def furigana_format_matches(ruby: str, sentence: str) -> bool:
    """True when the ruby's line-break layout matches the sentence's.

    The ruby carries per-kanji readings in brackets and extra inter-word
    spacing that the sentence does not, so those are stripped first: only the
    base characters and ``<br>``/newline break markers remain. The character
    counts of the content between consecutive breaks are then compared —
    identical break placement yields identical counts, while a misplaced,
    added or dropped break does not. This is what catches the "line breaks
    messed up" defect that ``furigana_base_matches`` (which ignores all
    whitespace) cannot see. Pure.
    """

    def _segments(text: str) -> list[int]:
        text = _FURIGANA_ANNOTATION_RE.sub("", text or "")
        # Treat <br> (and newlines) as the only break markers; protect them
        # from the markup stripper below.
        text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
        # Strip the remaining markup (sound tags, images, bold spans, ...) so a
        # bolded word does not masquerade as a break-position difference.
        if "[" in text:
            text = _SOUND_RE.sub("", text)
            text = _ANKI_REF_RE.sub("", text)
        if "<" in text:
            text = _IMG_RE.sub("", text)
            text = _TAG_RE.sub("", text)
        if "&" in text:
            text = html.unescape(text)
        text = unicodedata.normalize("NFKC", text)
        text = _INVISIBLE_RE.sub("", text)
        # Drop every other whitespace run so inter-word spacing in the ruby
        # does not masquerade as a break.
        text = re.sub(r"[^\S\n]+", "", text)
        return [len(seg) for seg in text.split("\n")]

    return _segments(ruby) == _segments(sentence)


#: Tags whose presence alone carries no information: a field holding only
#: these (the Yomitan glossary shell `<div class="yomitan-glossary"><ol></ol>
#: </div>` and its variants) renders nothing.
_CONTAINER_TAG_RE = re.compile(
    r"</?(?:div|ol|ul|li|span|p|br|table|tbody|thead|tr|td|th|b|i|u|s|em|strong"
    r"|font|small|big|sub|sup|h[1-6]|dl|dt|dd)\b[^>]*>",
    re.IGNORECASE,
)


def is_empty_glossary_shell(value: str) -> bool:
    """True when a definition field holds only empty container markup.

    The deck's Yomitan exports leave shells such as
    ``<div class="yomitan-glossary"><ol></ol></div>`` when a dictionary
    entry had no body — invisible on the card, but they count as *occupied*
    (QUALITY Q-D1), so they also block the word-fill. Clearing one loses
    nothing: the rendered text is empty before and after.

    Never true when the value is already blank (nothing to clean) or when it
    holds media (``[sound:...]``, ``<img>``, ``[anki:...]``) or any visible
    text — a real definition is never touched. Pure.
    """
    text = value or ""
    if not text.strip():
        return False
    if _SOUND_RE.search(text) or _ANKI_REF_RE.search(text) or _IMG_RE.search(text):
        return False
    residue = html.unescape(_CONTAINER_TAG_RE.sub("", text))
    return not residue.replace("\u00a0", " ").strip()


# --- definition edge line breaks --------------------------------------------
#
# Owner ask 2026-11-29: a `Definition` value that begins or ends with a line
# break (``<br>`` variants or a literal newline) carries a stray blank line on
# the card, so those edge breaks are removed. A break *between* two visible
# lines is the definition's own structure and stays exactly as mined. The
# rewrite is markup-only: the rendered text is unchanged (a blank edge renders
# as nothing), which the function verifies before returning a new value.

_LINE_BREAK_TOKEN = r"(?:<br\s*/?>|\r\n|\r|\n)"
_LEADING_LINE_BREAK_RE = re.compile(rf"\A(?:\s*{_LINE_BREAK_TOKEN})+\s*", re.IGNORECASE)
_TRAILING_LINE_BREAK_RE = re.compile(rf"\s*(?:{_LINE_BREAK_TOKEN}\s*)+\Z", re.IGNORECASE)


def trim_definition_line_breaks(value: str) -> str:
    """Remove leading and trailing line breaks from a Definition value.

    The mining export can leave a ``Definition`` wrapped in stray breaks
    (``<br>いっぱく【一白】<br>``); the blank line above/below the gloss is
    noise. Every edge break is removed together with the whitespace beside it
    (``<br>``, ``<br/>``, ``<br />`` and literal newlines), while an internal
    break survives:

    - ``"<br>foo<br>"`` -> ``"foo"``
    - ``"\\nfoo\\n"`` -> ``"foo"``
    - ``"foo<br>bar"`` -> unchanged (internal break is structure)

    Returns ``value`` unchanged when no line break sits at an edge, when the
    value is blank, or when the rewrite would change the rendered text
    (:func:`strip_renderable` equality). Media and markup inside the value are
    preserved. Pure; idempotent.
    """
    text = value or ""
    if not text.strip():
        return text
    trimmed = _LEADING_LINE_BREAK_RE.sub("", text)
    trimmed = _TRAILING_LINE_BREAK_RE.sub("", trimmed)
    if trimmed != text and strip_renderable(trimmed) != strip_renderable(text):
        return text
    return trimmed


# --- gloss content tokens (duplicate-Definition redundancy) -----------------
#
# The template renders `Extended definition` as the primary meaning while the
# plain `Definition` is empty, so copying a duplicate's plain gloss into the
# empty field demotes the Extended gloss to the card's hidden detail section.
# That demotion is only worth making when the duplicate gloss carries content
# the Extended gloss does not already carry (QUALITY Q-D18) — e.g. the 赤い
# duplicate's "I-adjective, is-red" against a Jitendex Extended gloss that
# already lists "adjective … red crimson scarlet …" adds nothing. The
# comparison is token-set inclusion, deliberately conservative: a donor is
# redundant only when *every* content token it carries already appears in the
# Extended gloss. Inclusion is only meaningful within a script, so a novel
# token counts as added content only in a script the Extended gloss itself
# uses (`gloss_adds_content_beyond`): Latin words can never appear in a
# Japanese-only gloss, and their absence there proves nothing about what
# they mean (owner report 2026-12-20, note 1741723764412 — "last year
# (colloquial)" over a Daijirin gloss).

_BRACKET_READING_RE = re.compile(r"\[[^\[\]]*\]")
_LATIN_WORD_RE = re.compile(r"[a-z]+")
_CJK_RUN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_MIN_GLOSS_TOKEN_CHARS = 3


def gloss_content_tokens(value: str) -> frozenset[str]:
    """Rendered content tokens of a gloss, for redundancy comparison.

    Markup is stripped and bracketed readings dropped (``人力[じんりき]``
    contributes ``人力``, not its reading); Latin words count at three or
    more letters (``I-adjective, is-red`` -> ``{adjective, red}``); a CJK run
    contributes its character bigrams (a lone character contributes itself).
    Tags become separators first: a Yomitan gloss list stores one gloss per
    ``<li>``, and stripping the tags without a separator would fuse the
    glosses into a single token. Pure.
    """
    spaced = _TAG_RE.sub(" ", value or "")
    text = unicodedata.normalize("NFKC", strip_renderable(spaced)).lower()
    text = _BRACKET_READING_RE.sub("", text)
    tokens = {word for word in _LATIN_WORD_RE.findall(text) if len(word) >= _MIN_GLOSS_TOKEN_CHARS}
    for run in _CJK_RUN_RE.findall(text):
        if len(run) == 1:
            tokens.add(run)
        else:
            tokens.update(run[i : i + 2] for i in range(len(run) - 1))
    return frozenset(tokens)


def _gloss_token_is_cjk(token: str) -> bool:
    return bool(_CJK_RUN_RE.search(token))


def gloss_adds_content_beyond(value: str, extended_tokens: frozenset[str]) -> bool:
    """True when `value` carries a content token `extended_tokens` lacks.

    A novel token counts only in a script the Extended gloss also uses:
    Latin tokens never occur in a Japanese-only gloss (and CJK bigrams
    never occur in an English-only one), so cross-script novelty is a
    vocabulary mismatch, not evidence the donor gloss adds anything —
    the two glosses may simply be translations of each other. Pure.
    """
    extended_has_cjk = any(_gloss_token_is_cjk(token) for token in extended_tokens)
    extended_has_latin = any(not _gloss_token_is_cjk(token) for token in extended_tokens)
    for token in gloss_content_tokens(value) - extended_tokens:
        if _gloss_token_is_cjk(token):
            if extended_has_cjk:
                return True
        elif extended_has_latin:
            return True
    return False


# --- sentence repair (bulk-fix dimension 2: subtitle noise) -----------------
#
# The configured deck's Sentence fields are subtitle dumps: a continuation
# arrow (➡ / → / ⇒) at a line tail marks "the line continues". The census of
# 2026-11-15 found such arrows in 0.4% of the deck's 17,589 notes (<br> in
# 72.1%, padding runs in 0.3%). The owner decision of 2026-11-15 keeps the
# shipped scope to the arrows: `<br>` line breaks and spacing are the
# sentence's pause structure and stay exactly as mined — the future
# direction is deriving the breaks from the audio itself (BULK_FIX.md,
# "Audio-aligned line breaks"). Repair rewrites ONLY the noise it ships;
# bold markup, sound tags, images, brackets and every spoken character pass
# through untouched.

REPAIR_RULES = (
    "flatten-div-blocks",
    "strip-arrows",
    "join-speaker-lines",
    "strip-dash",
    "strip-dash-variants",
    "strip-nbsp",
    "normalize-parens",
    "strip-inline-readings",
)

#: The stray horizontal bar (U+2015) the Mining cards' Sentences carry — the
#: owner's 2026-11-20 report: the character is present in the cards and is
#: unwanted. `strip-dash` removes it in the Sentence field; `RUBY_EXCLUDED_RULES`
#: carries that scope so every caller that rewrites the ruby
#: ("Sentence (furigana)") leaves it alone (the ruby is the sentence's
#: furigana layer and must describe the sentence the card ends up with —
#: Q-D15).
_DASH_RE = re.compile("\u2015+")

#: Line-tail dash variants: em dash (U+2014), en dash (U+2013), box-drawing
#: horizontal (U+2500) and the two-/three-em dashes (U+2E3A / U+2E3B) used as
#: a continuation marker at the end of a subtitle line (owner census
#: 2026-12-07: 128 such tails in the configured deck, plus 43 legitimate
#: mid-line dashes that must stay). Only a run immediately before a line break
#: or the end of the value is removed; a mid-line dash is kept. The two-em
#: dash joined the family on the owner's 2026-12-20 report (card 1739565353435:
#: one episode's dump used U+2E3A and eight cards of that scene kept it).
_DASH_VARIANT_TAIL_RE = re.compile(
    "[\u2013\u2014\u2500\u2e3a\u2e3b]+(?=[ \t]*(?:<br\\s*/?>|\n|$))", re.IGNORECASE
)
RUBY_EXCLUDED_RULES = frozenset({"strip-dash", "strip-dash-variants"})

_LATIN_NBSP_LATIN = re.compile(r"([A-Za-z0-9])(?:&nbsp;|\u00a0)+([A-Za-z0-9])", re.IGNORECASE)
_NBSP_RE = re.compile(r"&nbsp;|\u00a0", re.IGNORECASE)


def _strip_nbsp(text: str) -> str:
    s = _LATIN_NBSP_LATIN.sub(r"\1 \2", text)
    return _NBSP_RE.sub("", s)


# --- paren style normalization ------------------------------------------------
#
# Subtitle dumps and mining tools sometimes carry generic (half-width) speaker
# parens where the Japanese style — full-width `（）` — is wanted (issue #16:
# the 浮く card, speaker (ヒロミ)). The `normalize-parens` rule rewrites a
# speaker/stage tag — a short parenthesised name that opens a line, the repo's
# speaker-paren notion — to full-width. A short pair used for some other
# purpose inside the sentence, and unbalanced or nested pairs, stay as mined.
# The transform is idempotent.

#: A speaker/stage tag opening a line: a short parenthesised name, either
#: style (plan._bold_repair's speaker tiers, QUALITY Q-D11). The tag may be
#: the whole line or the line's opening prefix (``(ヒロミ)おはよう``).
_SPEAKER_TAG_RE = re.compile(r"[ \t]*[（(][^()（）\n]{1,16}[)）]")

#: The short-name limit, on the *visible* name. In the ruby layer the raw
#: inner text carries ``[reading]`` markup (``６ 年生[ねんせい] 女子[じょし]``
#: is 18 raw chars, 7 visible — owner report 2026-12-20, card 1787959009852),
#: so the ruby pattern admits any length and :func:`_is_speaker_tag` applies
#: this limit to the visible name instead.
_SPEAKER_TAG_LIMIT = 16
_RUBY_SPEAKER_TAG_RE = re.compile(r"[ \t]*[（(][^()（）\n]+[)）]")

#: A square source tag opening a line, before a speaker/stage paren pair —
#: ``[TV](好美)``, ``[TEL](受付)`` (square tag kept verbatim; only the
#: western paren pair is normalized). Case (b) of bug 2.
_SOURCE_TAG_RE = re.compile(r"[ \t]*\[[^\[\]\n]*\]")

#: A speaker name in the ruby layer whose first token is kanji-initial and
#: annotated (``常磐[ときわ]``, ``炭[たん] 治郎[じろう]``): Japanese Support
#: prefixes every annotated token with a space, so the engine's own form
#: carries that space just inside the opening paren.
_RUBY_ANNOTATED_NAME_RE = re.compile(r"[㐀-\u4dbf\u4e00-\u9fff\u3005\u3006][^ \t\[]*\[[^\[\]]*\]")


def _ruby_speaker_inner(inner: str) -> str:
    """Inner text of a speaker tag in the ruby layer, engine spacing restored.

    Japanese Support prefixes every annotated token with a space, so a
    kanji-initial annotated name carries one just inside the opening paren
    (``（ 常磐[ときわ]）``; owner report 2026-12-17, card 1785866845929):
    it is ensured here, other inner padding is dropped, and a name that
    is only padding keeps its shape.
    """
    core = inner.strip(" \t")
    if not core:
        return inner
    if _RUBY_ANNOTATED_NAME_RE.match(core):
        return " " + core
    return core


def _speaker_tag_to_fullwidth(match: re.Match[str], for_ruby: bool = False) -> str:
    """Replacement for :data:`_SPEAKER_TAG_RE`: the pair -> full-width.

    In the plain Sentence, padding just inside the parens (``（ 光彦）``,
    ``( 光彦)``) is mining layout, not content (owner report 2026-12-15,
    card 1743779085441): it is stripped. In the ruby layer the padding
    rule is the engine's instead — see :func:`_ruby_speaker_inner`
    (owner report 2026-12-17, card 1785866845929). A name that is only
    padding keeps its shape in both modes.
    """
    pair = match.group(0)
    lead = len(pair) - len(pair.lstrip(" \t"))
    inner = pair[lead + 1 : -1]
    if for_ruby:
        inner = _ruby_speaker_inner(inner)
    else:
        stripped = inner.strip(" \t")
        if stripped:
            inner = stripped
    return pair[:lead] + "（" + inner + "）"


def _is_speaker_tag(pair: str, for_ruby: bool) -> bool:
    """Whether a matched paren pair is a speaker tag under the length limit.

    The plain pattern already caps the raw inner text at the limit. The ruby
    pattern is uncapped (readings inflate it), so the limit is applied to the
    visible name — ``[reading]`` annotations removed. A padding-only inner
    keeps its shape in both modes and is never length-refused.
    """
    if not for_ruby:
        return True
    lead = len(pair) - len(pair.lstrip(" \t"))
    visible = _FURIGANA_ANNOTATION_RE.sub("", pair[lead + 1 : -1])
    return not visible.strip(" \t") or len(visible) <= _SPEAKER_TAG_LIMIT


def contains_speaker_tag(text: str, *, for_ruby: bool = False) -> bool:
    """True when ``text`` contains a speaker/stage tag anywhere in the line.

    The single source of the repo's speaker-paren notion: callers that need
    to *detect* a tag (the ruby user-context guards in ``plan``) use this
    instead of re-embedding the pattern. ``for_ruby`` applies the ruby rule —
    the 16-character limit measures the visible name, not its ``[reading]``
    markup. This is detection only; :func:`repair_sentence` still rewrites
    only a line-opening run.
    """
    pattern = _RUBY_SPEAKER_TAG_RE if for_ruby else _SPEAKER_TAG_RE
    return any(_is_speaker_tag(match.group(0), for_ruby) for match in pattern.finditer(text))


def _convert_line_opening_run(part: str, for_ruby: bool) -> str:
    """Convert every tag in a line-opening speaker run to full-width.

    A run is an optional square source tag (``[TV]…``, kept verbatim) followed
    by one or more speaker tags, adjacent or space-separated, before any
    spoken text: ``（スピーカー）(６年生女子)給食…`` converts both tags
    (owner report 2026-12-20, card 1787959009852 — converting only the first
    left the second western, and because the first was already full-width
    the repair saw no change and Apply never wrote the card). Conversion
    stops at the first non-tag, so a pair after spoken text has begun, and a
    too-long pair inside the run, stay as mined.
    """
    pattern = _RUBY_SPEAKER_TAG_RE if for_ruby else _SPEAKER_TAG_RE
    prefix = ""
    rest = part
    source = _SOURCE_TAG_RE.match(rest)
    if source is not None:
        after = rest[source.end() :]
        first = pattern.match(after)
        if first is not None and _is_speaker_tag(first.group(0), for_ruby):
            prefix = source.group(0)
            rest = after
    converted: list[str] = []
    while True:
        match = pattern.match(rest)
        if match is None or not _is_speaker_tag(match.group(0), for_ruby):
            break
        converted.append(_speaker_tag_to_fullwidth(match, for_ruby))
        rest = rest[match.end() :]
    if not converted:
        return part
    return prefix + "".join(converted) + rest


def _normalize_parens(text: str, for_ruby: bool = False) -> str:
    """Convert line-opening speaker/stage tags to Japanese-style parens.

    Runs per line (``<br>`` / newline separated). A line that opens with a
    speaker/stage tag run (short parenthesised names, either style — the
    repo's speaker-paren notion) has every tag in the run rewritten to
    ``（name）``; a short pair used for some other purpose inside the
    sentence, and unbalanced or nested pairs, stay as mined. Inner padding
    follows the field: stripped in the plain Sentence, engine token spacing
    in the ruby (``for_ruby``), whose length limit measures the visible
    name. Idempotent. Pure.
    """
    if "(" not in text and "（" not in text:
        return text
    parts = re.split(r"(<br\s*/?>|\n)", text, flags=re.IGNORECASE)
    out: list[str] = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append(part)
            continue
        out.append(_convert_line_opening_run(part, for_ruby))
    return "".join(out)


# A continuation arrow only ever marks "the line continues", so it is
# stripped only at a line tail — immediately before a <br>, a newline or the
# end of the value. The same glyphs in mid-line positions are real notation
# (関数f:X→Y) and are never touched.
_ARROW_TAIL_RE = re.compile(
    "[\u2192\u21d2\u27a1]+\ufe0f?(?=[ \t]*(?:<br\\s*/?>|\n|$))", re.IGNORECASE
)
# A speaker/stage tag ALONE on a line — ``(荒木)``, ``(葉子)`` — followed by
# a line break: the break is the subtitle's wrapping, not the speech (owner
# report: "(荒木)<br>相手が あなたなら..."). The tag must OPEN its line; a
# short parenthetical at the END of a text line (``...知ってた?(test)<br>``)
# is not a speaker tag, so that break is real and kept (owner report
# 2026-11-26).
_SPEAKER_LINE_BREAK_RE = re.compile(
    r"(^|<br\s*/?>|\n)[ \t]*(\([^()\n]{1,12}\)|（[^（）\n]{1,12}）)[ \t]*<br\s*/?>"
    r"(?![ \t\r\n]*<br\s*/?>)",
    re.IGNORECASE | re.MULTILINE,
)


# A styled subtitle source (.vtt/.srt) nests the sentence in empty <div>
# wrappers that render as the line breaks they stand for. Whitespace between
# block tags is HTML's own layout, not content (dropped before the rewrite).
_DIV_TRAILING_SPACE_RE = re.compile(r"(</?div[^>]*>)\s+", re.IGNORECASE)
_DIV_LEADING_SPACE_RE = re.compile(r"\s+(</?div[^>]*>)", re.IGNORECASE)
_TAG_TOKEN_RE = re.compile(r"(<[^>]*>)")
_VISIBLE_TEXT_RE = re.compile(r"<[^>]*>")


def _tag_name(token: str) -> str:
    """Lower-case element name of a markup token (``<BR/>`` -> ``br``)."""
    inner = token[1:].lstrip("/").rstrip(">").strip()
    inner = inner.split()[0] if inner else ""
    return inner.rstrip("/").lower()


def _flatten_div_blocks(text: str) -> str:
    """Replace nested ``<div>`` wrappers with plain ``<br>`` line breaks.

    A subtitle source (a styled ``.vtt``/``.srt``) can nest the sentence in
    dozens of empty ``<div>`` wrappers. They render as the line breaks they
    stand for, but they bloat the field and confuse every later pass (author:
    淀む — 100+ tags for four visible lines). A block boundary becomes
    ``<br>``, existing ``<br>`` are kept, and every spoken character and the
    bold markup pass through untouched. A final check refuses the rewrite if
    it would drop any visible character. Idempotent. Pure.
    """
    if "<div" not in text.lower():
        return text
    collapsed = _DIV_TRAILING_SPACE_RE.sub(r"\1", text)
    collapsed = _DIV_LEADING_SPACE_RE.sub(r"\1", collapsed)
    out: list[str] = []
    boundary: list[bool] = []  # True when this entry is a <br> added at a block edge
    pending = False  # a visible text run is open with no line break yet
    for token in _TAG_TOKEN_RE.split(collapsed):
        if not token:
            continue
        if token.startswith("<") and token.endswith(">"):
            name = _tag_name(token)
            if name == "div":
                if pending:
                    out.append("<br>")
                    boundary.append(True)
                    pending = False
                continue
            out.append(token)
            boundary.append(False)
            if name == "br":
                pending = False
            continue
        out.append(token)
        boundary.append(False)
        if token.strip():
            pending = True
    # A block closing at the very end left a break for no line: drop it.
    while out and boundary[-1] and out[-1] == "<br>":
        out.pop()
        boundary.pop()
    flattened = "".join(out)
    if _VISIBLE_TEXT_RE.sub("", flattened) != _VISIBLE_TEXT_RE.sub("", collapsed):
        return text  # never lose a visible character; keep the original instead
    return flattened


def _repair_pass(s: str, wanted: tuple[str, ...], for_ruby: bool) -> tuple[str, list[str]]:
    """Run the configured repair rules once, in their fixed order."""
    applied: list[str] = []
    if "flatten-div-blocks" in wanted:
        flattened = _flatten_div_blocks(s)
        if flattened != s:
            applied.append("flatten-div-blocks")
            s = flattened
    if "strip-arrows" in wanted:
        stripped = _ARROW_TAIL_RE.sub("", s)
        if stripped != s:
            applied.append("strip-arrows")
            s = stripped
    if "normalize-parens" in wanted:
        normalized = _normalize_parens(s, for_ruby)
        if normalized != s:
            applied.append("normalize-parens")
            s = normalized
    if "join-speaker-lines" in wanted:
        joined = _SPEAKER_LINE_BREAK_RE.sub(r"\1\2", s)
        if joined != s:
            applied.append("join-speaker-lines")
            s = joined
    if "strip-dash" in wanted:
        stripped = _DASH_RE.sub("", s)
        if stripped != s:
            applied.append("strip-dash")
            s = stripped
    if "strip-dash-variants" in wanted:
        stripped = _DASH_VARIANT_TAIL_RE.sub("", s)
        if stripped != s:
            applied.append("strip-dash-variants")
            s = stripped
    if "strip-nbsp" in wanted:
        stripped = _strip_nbsp(s)
        if stripped != s:
            applied.append("strip-nbsp")
            s = stripped
    if "strip-inline-readings" in wanted:
        cleaned, _anns = detect_inline_readings(s)
        if cleaned != s:
            applied.append("strip-inline-readings")
            s = cleaned
    return s, applied


def repair_sentence(
    text: str, rules: Iterable[str], *, for_ruby: bool = False
) -> tuple[str, tuple[str, ...]]:
    """Repair subtitle noise in a ``Sentence`` value (pure).

    ``for_ruby`` marks the text as the ``Sentence (furigana)`` layer: every
    caller that repairs the ruby passes it (the parameter twin of
    ``RUBY_EXCLUDED_RULES``), so ``normalize-parens`` applies the reading
    engine's token spacing instead of the plain Sentence's strip.

    Config-driven rule list. The shipped rule set is exactly:

    - ``flatten-div-blocks`` — replace nested ``<div>`` wrappers with the
      ``<br>`` line breaks they stand for (runs first: it can expose a
      line-tail arrow or a speaker tag for the rules below);
    - ``strip-arrows`` — remove continuation arrows only at line tails;
    - ``normalize-parens`` — convert speaker/stage tags (short
      parenthesised names, the repo's speaker-paren notion) to the
      Japanese-style full-width ``（name）`` — every tag in a line-opening
      run, not only the first (``（スピーカー）(６年生女子)…`` converts
      both; owner report 2026-12-20, card 1787959009852) — with
      field-scoped inner padding: in ``Sentence`` padding just inside the
      parens is stripped (``（ 光彦）`` -> ``（光彦）``, owner report
      2026-12-15); in the ruby (``for_ruby``) the reading engine's token
      space after ``（`` before a kanji-initial annotated name is kept and
      restored when missing (``（常磐[ときわ]）`` -> ``（ 常磐[ときわ]）``,
      owner report 2026-12-17, card 1785866845929), other inner padding
      dropped, and the 16-char limit measures the visible name rather than
      its ``[reading]`` markup; pairs that are not speaker tags (longer
      than 16 visible chars, nested or unbalanced) stay as mined
      (issue #16; runs before ``join-speaker-lines`` so a tag is converted
      while it is still alone on its line).
    - ``join-speaker-lines`` — join a short speaker tag to its line;
    - ``strip-dash`` — remove the stray horizontal bars (U+2015) the Mining
      cards' Sentences carry (owner report 2026-11-20); the strip is
      Sentence-field scoped — callers that repair the ruby exclude it
      (``RUBY_EXCLUDED_RULES``).
    - ``strip-dash-variants`` — remove em/en dashes, box-drawing bars and the
      two-/three-em dashes (U+2014 / U+2013 / U+2500 / U+2E3A / U+2E3B) only
      at line tails, where they are the same continuation marker (owner
      census 2026-12-07; U+2E3A added on the owner's 2026-12-20 report, card
      1739565353435); a mid-line dash is real notation and stays. Like
      ``strip-dash`` it is Sentence-field scoped.

    ``<br>`` line breaks and spacing are otherwise deliberately NOT rewritten
    (owner decision 2026-11-15; ``flatten-div-blocks`` is the owner's
    2026-11-17 addition and only converts block *tags*, never a ``<br>``).
    Unknown rule names are ignored here and warned about by the planner.
    Rules repeat in their fixed order until a pass changes nothing, so a
    cleanup that exposes another rule's input (``strip-dash`` exposing a tail
    arrow for ``strip-arrows``) is finished in the same call. Returns
    ``(new_text, applied_rules)``; ``applied_rules`` is empty when nothing
    changed and lists each applied rule once. The transformation is idempotent.
    """
    if not (text or "").strip():
        return text, ()
    wanted = tuple(rules)
    applied: list[str] = []
    s = text
    # One cleanup can expose work for a rule that already ran: strip-dash
    # turns ``➡―`` into a line-tail arrow for strip-arrows, and removing an
    # inline reading can expose a tail arrow or dash. Repeat the fixed pass
    # until it changes nothing so one call is the whole repair (idempotent).
    # Twice the rule count is ample: each pass must consume a distinct rule's
    # effect, and no rule can run forever on a finite string.
    for _ in range(len(REPAIR_RULES) * 2):
        updated, pass_applied = _repair_pass(s, wanted, for_ruby)
        if not pass_applied:
            break
        s = updated
        for rule in pass_applied:
            if rule not in applied:
                applied.append(rule)
    if not applied:
        return text, ()
    return s, tuple(applied)


# --- inline subtitle readings (issue #9) -------------------------------------


def _kana_payload_ok(payload: str, kanji_len: int) -> bool:
    if not payload or len(payload) < 2:
        return False
    if kanji_len < 2:
        return False
    return not len(payload) > 3 * kanji_len


def _is_kana_payload(payload: str) -> bool:
    if not payload:
        return False
    return all(
        ("\u3040" <= ch <= "\u309f") or ("\u30a0" <= ch <= "\u30ff") or ch in "ー・ゝゞヽヾ"
        for ch in payload
    )


_INLINE_ANNOTATION_RE = re.compile(
    # A kanji run, optionally followed by the deck's own bold markup — the
    # subtitle bolds the word it annotates (``<b>槍</b>(やり)``) — then at most
    # one whitespace, then the parentheses (ASCII or full-width).
    r"([\u4e00-\u9fff\u3400-\u4dbf\u3005\u3006]+)"
    r"((?:</?b>|<b\b[^>]*>)*)"
    r"(\s?)[\(\uff08]([^)\uff09]*)[\)\uff09]"
)


def detect_inline_readings(sentence: str) -> tuple[str, list[dict]]:
    """Split a Sentence into its cleaned text and its inline reading annotations.

    Repeated until no adjacent annotation remains (``本町(ほんちゅう)(ほんちゅう)``
    removes both in one call); see :func:`_detect_inline_readings_once` for
    the candidate rules.
    """
    if not sentence:
        return "", []
    annotations: list[dict] = []
    cleaned = sentence
    for _ in range(len(sentence)):
        updated, pass_annotations = _detect_inline_readings_once(cleaned)
        if not pass_annotations:
            break
        annotations.extend(pass_annotations)
        cleaned = updated
    return cleaned, annotations


def _detect_inline_readings_once(sentence: str) -> tuple[str, list[dict]]:
    """One detection pass over ``sentence``.

    Split a Sentence into its cleaned text and its inline reading annotations.

    Subtitle dumps annotate names and places with their show-specific reading
    in parentheses (``本町(ほんちゅう)``: ほんちゅう here, ほんちょう in the
    dictionary). The parenthetical is a reading aid, not spoken text, so it is
    removed from the sentence and returned as an annotation for the ruby
    override (issue #9).

    A candidate is a **maximal kanji run** followed by a parenthetical:

    - the parenthesis is *adjacent* — at most one whitespace character may sit
      between the run and the paren, and the deck's own bold markup
      (``<b>槍</b>(やり)``) is allowed and kept (the annotation wraps the word
      the subtitle bolds); anything else — ``<br>``, punctuation, kana —
      breaks adjacency and leaves the paren alone;
    - the payload is kana only (hiragana, katakana, ``ー``, ``・``, iteration
      marks), normalized with :func:`norm_reading` (NFKC, katakana →
      hiragana); ``(笑)`` writes a kanji and is refused;
    - the payload is **at least two kana** and no longer than three per kanji:
      a one-kana aside (``(て)``) is refused as too short to be a reading, and
      an over-long payload is refused as an aside rather than a reading;
    - the run is **at least two kanji**: a one-kanji run followed by a short
      kana pair is, in the configured deck, almost always a *fragment of a
      longer name* (三浦 → ``浦(みうら)``, 都樹子 → ``子(つきこ)``) rather than
      a reading of that single character, so it stays as mined.

    Both ASCII ``()`` and Japanese ``（）`` pairs are accepted. Never touched:
    speaker/stage tags at a line start (``(荒木)``), parentheticals after kana
    or punctuation, ``(笑)``-style asides, and anything not immediately after
    a kanji run. Ambiguous or malformed candidates are left in place — never
    guessed. The transformation is idempotent. Pure.
    """
    if not sentence:
        return sentence or "", []

    annotations: list[dict] = []
    cleaned_parts: list[str] = []
    last = 0
    for match in _INLINE_ANNOTATION_RE.finditer(sentence):
        kanji = match.group(1)
        markup = match.group(2)
        payload_raw = match.group(4)
        payload_norm = kana_fold(norm_reading(payload_raw))
        if not _is_kana_payload(payload_norm):
            continue
        if not _kana_payload_ok(payload_norm, len(kanji)):
            continue
        cleaned_parts.append(sentence[last : match.start()])
        cleaned_parts.append(kanji + markup)
        annotations.append({"base": kanji, "reading": payload_norm})
        last = match.end()
    cleaned_parts.append(sentence[last:])
    cleaned = "".join(cleaned_parts)

    cursor = 0
    for ann in annotations:
        base = ann["base"]
        idx = cleaned.find(base, cursor)
        if idx == -1:
            ann["occurrence"] = 1
            continue
        ann["occurrence"] = cleaned[:idx].count(base) + 1
        cursor = idx + len(base)

    return cleaned, annotations


def strip_inline_readings(sentence: str) -> tuple[str, list[dict]]:
    return detect_inline_readings(sentence)


def override_furigana_reading(
    generated: str, cleaned_sentence: str, annotations: list[dict]
) -> str | None:
    if not generated or not annotations or not cleaned_sentence:
        return None

    spans: list[tuple[str, str | None]] = []
    buf = ""
    i = 0
    n = len(generated)
    while i < n:
        ch = generated[i]
        if ch == "[":
            k = generated.find("]", i)
            if k == -1:
                buf += generated[i:]
                break
            reading = generated[i + 1 : k]
            stripped_buf = buf.rstrip(" ")
            leading = buf[: len(buf) - len(stripped_buf)]
            if " " in stripped_buf:
                space_idx = stripped_buf.rfind(" ")
                plain = leading + stripped_buf[: space_idx + 1]
                base = stripped_buf[space_idx + 1 :]
            else:
                plain = leading
                base = stripped_buf
            if plain:
                spans.append((plain, None))
            if base:
                spans.append((base, reading))
            buf = ""
            i = k + 1
        else:
            buf += ch
            i += 1
    if buf:
        spans.append((buf, None))

    recon = "".join((f"{b}[{r}]" if r is not None else b) for b, r in spans)
    if recon != generated:
        return None

    result_spans = list(spans)
    for ann in annotations:
        base = ann["base"]
        reading = ann["reading"]
        occ = int(ann.get("occurrence", 1))

        # Japanese Support inserts ASCII spaces before kanji tokens, splitting
        # multi-kanji compounds (e.g. "炭[たん] 治郎[じろう]", "禰豆 子[こ]").
        # Match against the space-collapsed base text while keeping a map back
        # to (span_index, offset_in_span).
        compact_chars: list[str] = []
        char_map: list[tuple[int, int]] = []
        for si, (span_base, _span_reading) in enumerate(result_spans):
            for ci, ch in enumerate(span_base):
                if ch == " ":
                    continue
                compact_chars.append(ch)
                char_map.append((si, ci))
        compact_text = "".join(compact_chars)

        start = -1
        pos = 0
        count = 0
        while True:
            idx = compact_text.find(base, pos)
            if idx == -1:
                break
            count += 1
            if count == occ:
                start = idx
                break
            pos = idx + 1
        if start == -1:
            return None
        end = start + len(base)

        first_si, first_ci = char_map[start]
        last_si, last_ci = char_map[end - 1]
        # Never split inside an annotated ruby span (e.g. 本町通り[ほんちょうどおり]):
        # splitting a single reading across partial kanji would require guessing.
        if first_ci != 0 and result_spans[first_si][1] is not None:
            return None
        if last_ci != len(result_spans[last_si][0]) - 1 and result_spans[last_si][1] is not None:
            return None

        new_spans: list[tuple[str, str | None]] = list(result_spans[:first_si])
        if first_ci > 0:
            prefix = result_spans[first_si][0][:first_ci]
            if prefix:
                if not prefix.endswith((" ", ">")):
                    prefix += " "
                new_spans.append((prefix, None))
        new_spans.append((base, reading))
        if last_ci < len(result_spans[last_si][0]) - 1:
            suffix = result_spans[last_si][0][last_ci + 1 :]
            if suffix:
                new_spans.append((suffix, None))
        new_spans.extend(result_spans[last_si + 1 :])
        result_spans = new_spans

    result = "".join((f"{b}[{r}]" if r is not None else b) for b, r in result_spans)
    if not furigana_base_matches(result, cleaned_sentence):
        return None
    return result


# --- scene slice formatting transfer ----------------------------------------
#
# A card mined from a shorter audio clip than its same-scene neighbour holds
# the same words with raw subtitle line wrapping (`<br>` mid-clause and
# full-width padding spaces). When the neighbour's Sentence was hand-edited
# into clean paragraphs, the overlapping words can inherit that formatting
# without touching the card's own audio, extra lines or tested word bold.

_BOLD_ONLY_RE = re.compile(r"</?(?:b|strong)(?=[\s>/])[^>]*>", re.IGNORECASE)
_LAYOUT_BREAK_RE = re.compile(
    r"(?:[ \t]*\r?\n[ \t]*)?<br\s*/?>(?:[ \t]*\r?\n[ \t]*)?", re.IGNORECASE
)
_SENTENCE_END_CHARS = frozenset("。！？.!?…‥」』）)｡")
_TRAILING_MARK_CHARS = frozenset("\u27a1\u21d2\u2192\u2026\uff5e~\ufe0f")
_SLICE_BOUNDARY_CHARS = frozenset("。、！？!?「」『』（）()【】….,:;")
_ENTITY_TOKEN_RE = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);")
_KEY_SPEAKER_TAG_RE = re.compile(r"\([^()\n]{1,16}\)")
_SPEAKER_ICON_RE = re.compile(r"[\U0001F507-\U0001F50A]")
_LINE_BREAK_TOKEN_RE = re.compile(r"<br\s*/?>|\r\n|\r|\n", re.IGNORECASE)


def _key_text_only(key: str) -> str:
    """Removal of short speaker tags from a normalized matching key."""
    return _KEY_SPEAKER_TAG_RE.sub("", key or "")


def strip_slice_speaker_markers(key: str) -> str:
    """Remove short speaker tags and speaker icons from a matching key.

    Slice matching treats a speaker icon (🔊 etc.) as the same kind of
    presentation marker as ``（ボルサリーノ）``: the fixed section of a card
    may carry the icon while the donor line does not (or vice versa), and the
    overlap must still align. Pure.
    """
    return _SPEAKER_ICON_RE.sub("", _key_text_only(key or ""))


def slice_alignment_key(text: str, rules: Iterable[str] = ()) -> str:
    """Normalized, repaired slice key with speaker markers removed. Pure."""
    cleaned = _strip_bold_markup(text)
    if rules:
        cleaned, _applied = repair_sentence(cleaned, tuple(rules))
    return strip_slice_speaker_markers(norm_sentence_match(cleaned))


def _key_tag_layout(key: str) -> tuple[str, Counter[tuple[int, str]]]:
    """The key's text without speaker tags and each tag's text offset."""
    source = key or ""
    text_parts: list[str] = []
    tags: Counter[tuple[int, str]] = Counter()
    position = 0
    text_offset = 0
    for match in _KEY_SPEAKER_TAG_RE.finditer(source):
        segment = source[position : match.start()]
        text_parts.append(segment)
        text_offset += len(segment)
        tags[(text_offset, match.group(0))] += 1
        position = match.end()
    text_parts.append(source[position:])
    return "".join(text_parts), tags


def _slice_matches_target(slice_key: str, target_key: str) -> bool:
    """True when a donor slice preserves the target's text and own tags.

    Extra short speaker tags appearing only in the donor are ignored, while
    a tag owned by the target must survive at the same text offset in the
    slice. Pure.
    """
    if slice_key == target_key:
        return True
    slice_text, slice_tags = _key_tag_layout(slice_key)
    target_text, target_tags = _key_tag_layout(target_key)
    if slice_text != target_text:
        return False
    return bool(all(slice_tags[tag] >= count for tag, count in target_tags.items()))


def strip_speaker_tags_from_key(text: str) -> str:
    """Remove short parenthesised speaker/stage tags from a matching key.

    ``（鬼）`` and ``（桃太郎）`` survive ``norm_sentence_match`` as
    ``(鬼)`` / ``(桃太郎)``; stripping them lets a donor carrying inserted
    speaker tags match a target that has only the spoken words. Pure.
    """
    return _key_text_only(text)


def _trailing_self_overlap_length(key: str) -> int:
    """Length of a unique conservative trailing self-overlap, else 0.

    A mining dump can glue the beginning of the next line onto the end of
    the current one (``...知っています順平は死`` where ``順平は死`` is the
    card's own opening). Only an exact prefix copy that is at least two
    characters, strictly shorter than the remaining prefix, free of
    punctuation/whitespace and unique among candidate lengths qualifies.
    Pure.
    """
    text = _key_text_only(key)
    length = len(text)
    candidates: list[int] = []
    for overlap in range(2, (length - 1) // 2 + 1):
        suffix = text[-overlap:]
        if suffix != text[:overlap]:
            continue
        if any(ch.isspace() or ch in _SLICE_BOUNDARY_CHARS for ch in suffix):
            continue
        candidates.append(overlap)
    return candidates[0] if len(candidates) == 1 else 0


def strip_trailing_self_overlap(key: str) -> str:
    """Remove a conservative trailing self-overlap artifact from a key.

    The trailing copy of the key's own prefix is stripped for matching and
    projection; an ambiguous or ordinary repeated ending is returned
    untouched. The key keeps any speaker tags it carried. Pure.
    """
    overlap = _trailing_self_overlap_length(key)
    if not overlap:
        return key
    text = _key_text_only(key)
    suffix = text[len(text) - overlap :]
    if not key.endswith(suffix):
        return key
    return key[:-overlap]


def _slice_candidate_keys(target_key: str, min_chars: int) -> tuple[str, ...]:
    """Matching keys to try for a target: full first, then overlap prefix."""
    floor = max(min_chars, 1)
    prefix_key = strip_trailing_self_overlap(target_key)
    if len(prefix_key) < floor:
        return ()
    if prefix_key == target_key:
        return (target_key,)
    return (target_key, prefix_key)


_MARKUP_SKIP_RE = re.compile(
    r"\[sound:[^\]]*\]|\[anki:[^\]]*\]|<img\b[^>]*>|<[^>]+>|"
    r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);",
    re.IGNORECASE,
)
_HALFWIDTH_KATAKANA = frozenset(
    chr(code) for code in range(0xFF61, 0xFFA0) if code not in (0xFF9E, 0xFF9F)
)
_HALFWIDTH_MARKS = "\uff9e\uff9f"


def _strip_bold_markup(text: str) -> str:
    return _BOLD_ONLY_RE.sub("", text or "")


def _visible_layout_line(line: str) -> str:
    visible = _TAG_RE.sub("", line or "")
    if "&" in visible:
        visible = html.unescape(visible)
    return _INVISIBLE_RE.sub("", visible)


def layout_cleanliness(text: str, rules: Iterable[str] = ()) -> tuple[int, int, int]:
    """Structural noise of a ``Sentence`` layout: smaller is cleaner.

    Returns ``(mid_clause_breaks, breaks, padding_spaces)`` after stripping
    bold markup (formatting only) and applying the configured repair rules so
    subtitle noise is compared equally. A mid-clause break is a single line
    break whose preceding visible text does not end a sentence; raw subtitle
    dumps wrap mid-clause, while hand-cleaned cards keep breaks at sentence or
    paragraph boundaries. Pure.
    """
    s = _strip_bold_markup(text)
    if rules:
        s, _applied = repair_sentence(s, tuple(rules))
    normalized = _LAYOUT_BREAK_RE.sub("\n", s)
    normalized = re.sub(r"\r\n|\r", "\n", normalized)
    break_count = normalized.count("\n")
    lines = normalized.split("\n")
    mid_clause = 0
    spaces = 0
    for index, line in enumerate(lines):
        visible = _visible_layout_line(line)
        spaces += sum(1 for ch in visible if ch.isspace())
        if index > 0 and visible.strip():
            previous = _visible_layout_line(lines[index - 1]).rstrip()
            if previous and previous[-1] not in _SENTENCE_END_CHARS:
                mid_clause += 1
    return (mid_clause, break_count, spaces)


def layout_strictly_cleaner(donor: str, target: str, rules: Iterable[str] = ()) -> bool:
    """True when ``donor``'s layout strictly dominates ``target``'s.

    Partial order over :func:`layout_cleanliness`: every component must be no
    worse and at least one strictly better. Strict dominance is acyclic, so a
    ported card can never be ported back on a later pass (QUALITY Q-A2).
    """
    donor_metrics = layout_cleanliness(donor, rules)
    target_metrics = layout_cleanliness(target, rules)
    return all(donor_metrics[i] <= target_metrics[i] for i in range(3)) and any(
        donor_metrics[i] < target_metrics[i] for i in range(3)
    )


def _text_clusters(text: str, start: int, end: int) -> list[tuple[str, int, int]]:
    clusters: list[tuple[str, int, int]] = []
    index = start
    while index < end:
        next_index = index
        next_index += 1
        if (
            text[index] in _HALFWIDTH_KATAKANA
            and next_index < end
            and text[next_index] in _HALFWIDTH_MARKS
        ):
            next_index += 1
        clusters.append((text[index:next_index], index, next_index))
        index = next_index
    return clusters


def _raw_spans_for_sentence(text: str) -> list[tuple[str, int, int]]:
    spans: list[tuple[str, int, int]] = []
    position = 0
    for match in _MARKUP_SKIP_RE.finditer(text):
        spans.extend(_text_clusters(text, position, match.start()))
        token = match.group(0)
        if token.startswith("&"):
            decoded = html.unescape(token)
            if decoded:
                spans.append((decoded, match.start(), match.end()))
        position = match.end()
    spans.extend(_text_clusters(text, position, len(text)))
    return spans


def _raw_spans_for_ruby(text: str) -> list[tuple[str, int, int]] | None:
    spans: list[tuple[str, int, int]] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "[":
            try:
                close = text.index("]", index)
            except ValueError:
                return None
            if spans:
                previous_char, previous_start, _previous_end = spans[-1]
                spans[-1] = (previous_char, previous_start, close + 1)
            index = close
            index += 1
        elif char == "<":
            try:
                close = text.index(">", index)
            except ValueError:
                return None
            index = close
            index += 1
        elif char == "&":
            match = _ENTITY_TOKEN_RE.match(text, index)
            if match is None:
                spans.append((char, index, index + 1))
                # A lone '&' is literal text, not an entity.
                index += 1
            else:
                spans.append((html.unescape(match.group(0)), index, match.end()))
                index = match.end()
        else:
            next_index = index
            next_index += 1
            if (
                char in _HALFWIDTH_KATAKANA
                and next_index < length
                and text[next_index] in _HALFWIDTH_MARKS
            ):
                next_index += 1
            spans.append((text[index:next_index], index, next_index))
            index = next_index
    return spans


def _normalized_entries(
    spans: list[tuple[str, int, int]], source_text: str | None = None
) -> list[tuple[str, int, int]] | None:
    entries: list[tuple[str, int, int]] = []
    for piece, start, end in spans:
        normalized = unicodedata.normalize("NFKC", piece)
        for char in normalized:
            if _INVISIBLE_RE.fullmatch(char):
                continue
            char = char.translate(_PUNCT_TRANSLATION)
            entries.append((char, start, end))
    joined = "".join(char for char, _, _ in entries)
    probe = _BRACKET_MASK_RE.sub("", joined)
    if not _LATIN_RE.search(probe):
        entries = [entry for entry in entries if not entry[0].isspace()]
    else:
        collapsed: list[tuple[str, int, int]] = []
        index = 0
        while index < len(entries):
            char, start, end = entries[index]
            if char.isspace():
                run_end = index
                while run_end < len(entries) and entries[run_end][0].isspace():
                    run_end += 1
                previous = collapsed[-1] if collapsed else None
                following = entries[run_end] if run_end < len(entries) else None
                if (
                    previous is not None
                    and following is not None
                    and re.fullmatch(r"[A-Za-z0-9]", previous[0])
                    and re.fullmatch(r"[A-Za-z0-9]", following[0])
                ):
                    collapsed.append((" ", start, end))
                index = run_end
            else:
                collapsed.append(entries[index])
                index += 1
        entries = collapsed
    while entries and entries[-1][0] in _TRAILING_MARK_CHARS:
        entries.pop()
    entries = [entry for entry in entries if entry[0] not in "<>"]
    if source_text is not None and "".join(char for char, _, _ in entries) != norm_sentence_match(
        source_text
    ):
        return None
    return entries


def _slice_span_for_key(
    entries: list[tuple[str, int, int]], target_key: str
) -> tuple[int, int] | None:
    donor_key = "".join(char for char, _, _ in entries)
    if donor_key.count(target_key) != 1:
        return None
    first = donor_key.find(target_key)
    end = first + len(target_key)
    start_ok = (
        first == 0
        or target_key[0] in _SLICE_BOUNDARY_CHARS
        or donor_key[first - 1] in _SLICE_BOUNDARY_CHARS
    )
    end_ok = (
        end == len(donor_key)
        or target_key[-1] in _SLICE_BOUNDARY_CHARS
        or donor_key[end] in _SLICE_BOUNDARY_CHARS
    )
    if not (start_ok and end_ok):
        return None
    return entries[first][1], entries[end - 1][2]


def _line_start_offset(text: str, position: int) -> int:
    start = 0
    for match in _LINE_BREAK_TOKEN_RE.finditer(text):
        if match.end() <= position:
            start = match.end()
        else:
            break
    return start


def _line_end_offset(text: str, position: int) -> int:
    for match in _LINE_BREAK_TOKEN_RE.finditer(text):
        if match.start() >= position:
            return match.start()
    return len(text)


def _slice_span_at_line_end(
    source_text: str,
    entries: list[tuple[str, int, int]],
    target_key: str,
) -> tuple[int, int] | None:
    """Exact occurrence whose raw span ends at the source line end.

    Ruby readings are kept verbatim, so a target slice that stops at a line
    break inside a longer donor ruby fails the boundary check. Verifying the
    expanded raw slice's base against the key keeps that fallback exact.
    """
    donor_key = "".join(char for char, _, _ in entries)
    if donor_key.count(target_key) != 1:
        return None
    first = donor_key.find(target_key)
    start_ok = (
        first == 0
        or target_key[0] in _SLICE_BOUNDARY_CHARS
        or donor_key[first - 1] in _SLICE_BOUNDARY_CHARS
    )
    if not start_ok:
        return None
    end = first + len(target_key)
    raw_start = entries[first][1]
    raw_end = _line_end_offset(source_text, entries[end - 1][2])
    sliced = source_text[raw_start:raw_end]
    spans = _raw_spans_for_ruby(sliced)
    if spans is None:
        return None
    slice_entries = _normalized_entries(spans)
    if slice_entries is None:
        return None
    slice_key = "".join(char for char, _, _ in slice_entries)
    if slice_key != target_key:
        return None
    return raw_start, raw_end


def _slice_span_with_optional_speaker_tags(
    source_text: str,
    entries: list[tuple[str, int, int]],
    target_key: str,
) -> tuple[int, int] | None:
    donor_key = "".join(char for char, _, _ in entries)
    tag_mask = [False] * len(donor_key)
    for match in _KEY_SPEAKER_TAG_RE.finditer(donor_key):
        for index in range(match.start(), match.end()):
            tag_mask[index] = True
    keep_indices = [index for index in range(len(entries)) if not tag_mask[index]]
    stripped = "".join(entries[index][0] for index in keep_indices)
    target_text = _key_text_only(target_key)
    if stripped.count(target_text) != 1:
        return None
    first = stripped.find(target_text)
    end = first + len(target_text)
    first_entry = keep_indices[first]
    last_entry = keep_indices[end - 1]
    raw_start = _line_start_offset(source_text, entries[first_entry][1])
    raw_end = _line_end_offset(source_text, entries[last_entry][2])
    sliced = source_text[raw_start:raw_end]
    slice_key = norm_sentence_match(sliced)
    if not _slice_matches_target(slice_key, target_key):
        return None
    return raw_start, raw_end


def extract_formatted_slice(
    donor_sentence: str,
    target_sentence: str,
    rules: Iterable[str] = (),
    *,
    strict: bool = True,
    min_chars: int = 3,
) -> str | None:
    """The raw layout slice of ``donor_sentence`` matching ``target_sentence``.

    Both sides have bold markup stripped and the configured repair rules
    applied, then the target's matching key is located once in the donor's
    and the donor's raw characters for that span are returned (keeping
    ``<br>`` breaks, paragraph breaks and spacing). ``strict`` requires the
    donor to carry extra context outside the slice (a longer same-scene clip);
    equal-text layout differences stay with the existing shared-audio rules.
    A target carrying a conservative trailing self-overlap artifact (see
    :func:`strip_trailing_self_overlap`) may match its prefix key; target-owned
    speaker tags must survive while donor-only tags are ignored. Refuses
    ambiguity, missing boundaries and any slice whose matching key differs
    from the target's. Pure.
    """
    donor_clean = _strip_bold_markup(donor_sentence)
    target_clean = _strip_bold_markup(target_sentence)
    if rules:
        donor_clean, _applied = repair_sentence(donor_clean, tuple(rules))
        target_clean, _applied = repair_sentence(target_clean, tuple(rules))
    target_key = norm_sentence_match(target_clean)
    donor_key = norm_sentence_match(donor_clean)
    candidate_keys = _slice_candidate_keys(target_key, min_chars)
    if not candidate_keys:
        return None
    entries = _normalized_entries(_raw_spans_for_sentence(donor_clean), donor_clean)
    if entries is None:
        return None
    for candidate_key in candidate_keys:
        if strict and len(donor_key) <= len(candidate_key):
            continue
        # Prefer the speaker-tag-inclusive line slice when it is exact; a
        # plain contiguous hit is the fallback (interior spans inside a line).
        span = _slice_span_with_optional_speaker_tags(donor_clean, entries, candidate_key)
        if span is None:
            span = _slice_span_for_key(entries, candidate_key)
        if span is None:
            continue
        sliced = donor_clean[span[0] : span[1]]
        if not _slice_matches_target(norm_sentence_match(sliced), candidate_key):
            continue
        return sliced
    return None


def _slice_alignment_view(
    source_text: str,
) -> tuple[list[tuple[str, int, int]], list[int], str]:
    """Normalized entries, non-marker indices, and marker-stripped key."""
    entries = _normalized_entries(_raw_spans_for_sentence(source_text), source_text)
    assert entries is not None
    key = "".join(char for char, _, _ in entries)
    marker_mask = [False] * len(key)
    for match in _KEY_SPEAKER_TAG_RE.finditer(key):
        for index in range(match.start(), match.end()):
            marker_mask[index] = True
    for index, char in enumerate(key):
        if _SPEAKER_ICON_RE.fullmatch(char):
            marker_mask[index] = True
    keep_indices = [index for index in range(len(entries)) if not marker_mask[index]]
    stripped = "".join(entries[index][0] for index in keep_indices)
    return entries, keep_indices, stripped


def _slice_raw_span(
    entries: list[tuple[str, int, int]],
    keep_indices: list[int],
    start: int,
    end: int,
) -> tuple[int, int]:
    return entries[keep_indices[start]][1], entries[keep_indices[end - 1]][2]


def _overlap_boundary_ok(key: str, start: int, end: int) -> bool:
    start_ok = (
        start == 0 or key[start] in _SLICE_BOUNDARY_CHARS or key[start - 1] in _SLICE_BOUNDARY_CHARS
    )
    end_ok = (
        end == len(key)
        or key[end - 1] in _SLICE_BOUNDARY_CHARS
        or key[end] in _SLICE_BOUNDARY_CHARS
    )
    return start_ok and end_ok


def port_overlapping_slice(
    donor_sentence: str,
    target_sentence: str,
    rules: Iterable[str] = (),
    *,
    min_chars: int = 3,
) -> tuple[str, str, str] | None:
    """Import a fixed section shared by two mutually overlapping clips.

    Neither sentence contains the other, so the standard containment slice
    cannot fire: one card carries extra words before the shared section and
    the other carries extra words after it. The longest boundary-safe overlap
    where the target's prefix is the donor's suffix (or the target's suffix is
    the donor's prefix) is replaced in the target with the donor's raw slice.
    Short speaker tags and speaker icons align away, so the donor's fixed
    section replaces the target's overlap verbatim. The target's unrelated
    prefix/suffix stays untouched.

    Returns ``(new_target, target_overlap_raw, donor_slice_raw)`` after bold
    markup is stripped and configured repairs are applied, or ``None`` when
    there is no strict partial overlap or the match is ambiguous. Pure.
    """
    donor_clean = _strip_bold_markup(donor_sentence)
    target_clean = _strip_bold_markup(target_sentence)
    if rules:
        donor_clean, _applied = repair_sentence(donor_clean, tuple(rules))
        target_clean, _applied = repair_sentence(target_clean, tuple(rules))
    donor_entries, donor_keep, donor_key = _slice_alignment_view(donor_clean)
    target_entries, target_keep, target_key = _slice_alignment_view(target_clean)
    floor = max(min_chars, 1)
    max_len = min(len(target_key), len(donor_key)) - 1
    if max_len < floor:
        return None
    for length in range(max_len, floor - 1, -1):
        candidates: list[tuple[int, int, int, int]] = []
        # Target prefix == donor suffix (this clip starts inside the donor).
        donor_start = len(donor_key) - length
        if target_key[:length] == donor_key[donor_start:] and (
            _overlap_boundary_ok(target_key, 0, length)
            and _overlap_boundary_ok(donor_key, donor_start, len(donor_key))
        ):
            candidates.append((0, length, donor_start, len(donor_key)))
        # Target suffix == donor prefix (this clip continues past the donor).
        target_start = len(target_key) - length
        if target_key[target_start:] == donor_key[:length] and (
            _overlap_boundary_ok(target_key, target_start, len(target_key))
            and _overlap_boundary_ok(donor_key, 0, length)
        ):
            candidates.append((target_start, len(target_key), 0, length))
        if len(candidates) > 1:
            return None
        if not candidates:
            continue
        target_start, target_end, donor_start, donor_end = candidates[0]
        raw_start, raw_end = _slice_raw_span(target_entries, target_keep, target_start, target_end)
        donor_raw_start, donor_raw_end = _slice_raw_span(
            donor_entries, donor_keep, donor_start, donor_end
        )
        target_overlap = target_clean[raw_start:raw_end]
        donor_slice = donor_clean[donor_raw_start:donor_raw_end]
        new_target = target_clean[:raw_start] + donor_slice + target_clean[raw_end:]
        return new_target, target_overlap, donor_slice
    return None


def extract_formatted_ruby_slice(
    donor_ruby: str,
    target_key: str,
    rules: Iterable[str] = (),
) -> str | None:
    """The raw ruby slice of ``donor_ruby`` whose base matches ``target_key``.

    Ruby ``[reading]`` annotations are kept attached to their base character
    and do not take part in matching. Callers verify the slice against the
    final sentence with ``furigana_base_matches`` / ``furigana_format_matches``
    before writing it. Pure.
    """
    cleaned = donor_ruby or ""
    if rules:
        cleaned, _applied = repair_sentence(cleaned, tuple(rules), for_ruby=True)
    spans = _raw_spans_for_ruby(cleaned)
    if spans is None:
        return None
    entries = _normalized_entries(spans)
    if entries is None:
        return None
    span = _slice_span_for_key(entries, target_key)
    if span is None:
        span = _slice_span_at_line_end(cleaned, entries, target_key)
    if span is None:
        return None
    return cleaned[span[0] : span[1]]
