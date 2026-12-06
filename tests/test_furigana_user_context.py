"""User-authored ruby context inserted anywhere in Sentence (furigana) is kept.

Bug 無口: `regenerate_furigana` rebuilt ruby and silently deleted extra
hand-added content inserted mid-ruby (not prefix/suffix, not a speaker tag),
because `norm_sent in norm_base` was false. Q-D11 says user-authored ruby
context on unedited sentences is never clobbered. Punctuation-only mining
junk is still regenerated.
"""

from __future__ import annotations

from test_golden_scene import CFG

from mining_fixer.matching import NoteRecord
from mining_fixer.plan import (
    FURIGANA_FIELD,
    OP_REGENERATE_FURIGANA,
    build_plan,
)

REGEN_CFG = {**CFG, "batch_regenerate_furigana": True}


def _card(sentence: str, furigana: str) -> NoteRecord:
    return NoteRecord(
        note_id=1,
        notetype_id=0,
        fields={
            "Expression": "",
            "reading": "",
            "furigana": "",
            "Sentence": sentence,
            "Sentence (furigana)": furigana,
        },
    )


def _generator(value: str):
    def generate(_sentence: str) -> str:
        return value

    return generate


def test_regeneration_protects_user_authored_context_inserted_mid_ruby():
    sentence = "けど どんなヤツかは知らないよ<br>あいつ 無口だからさ"
    clean_ruby = "けどどんなヤツかは 知[し]らないよ<br>あいつ 無口[むくち]だからさ"
    current_ruby = "けどどんなヤツかは 知[し]らないよ<br>んなっ…<br>あいつ 無口[むくち]だからさ"
    plan = build_plan(
        [_card(sentence, current_ruby)],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator(clean_ruby),
    )
    assert not any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
    assert not any(w.field == FURIGANA_FIELD and w.default_checked for w in plan.writes)
    assert not any(w.field == "Sentence" and w.default_checked for w in plan.writes)


def test_regeneration_still_removes_punctuation_only_mining_junk_mid_ruby():
    sentence = "このたび こども美術展において"
    plan = build_plan(
        [_card(sentence, "この‐たび こども美術展において")],
        REGEN_CFG,
        scope_note_ids=[1],
        furigana_generator=_generator("この[この]たびこども 美術展[びじゅつてん]において"),
    )
    assert any(w.op == OP_REGENERATE_FURIGANA for w in plan.writes)
