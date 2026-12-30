# Mining Fixer — Quality Rules (Invariants)

Answers: *what properties must remain true?*
`TEST_STRATEGY.md` answers how each one is mechanically verified.
An invariant may not be relaxed inside a coding session; change this file
first, with the reason.

## Data safety

- **Q-D1 — Fills only touch empty fields.** A field with any non-whitespace
  content is never written by a `fill` (`old_value == ""`); markup-only values
  like `<hr>` count as occupied. When `reading` is empty and no sibling fills it,
  the note's own `furigana` field serves as a self-contained oracle
  (`reading_from_furigana`, badge `reading-derived-from-furigana`), filling
  `reading` with the derived kana reading without needing sibling cards (the
  derivation must spell the annotated base exactly once — Q-D20).
  `cloze-*` and `Extended definition` belong to `FIELD_NEVER_COPY` and are
  never copied from sibling cards. Plain `Definition` is also in
  `FIELD_NEVER_COPY` for the generic fill, with one dedicated exception: an
  empty plain `Definition` may be filled from the newest duplicate of the same
  word (Q-D18). Empty container markup in definition fields (`<ol></ol>`) is
  cleared solely by `strip_empty_glossary` (Q-D13), and a leading/trailing
  line break in `Definition` is trimmed solely by `trim_definition_breaks`
  (Q-D17).
- **Q-D2 — Nine approved non-empty writes, each information-preserving.**
  `replace_source` (blob URL is logged), `expand_sentence` (the card's mined
  fragment survives: the scene matcher proved it is contained in the new
  sentence — `cloze-*` holds it too on a sentence-mined card — Q-D16),
  `bold_cloze_word` (rendered text unchanged),
  `repair_sentence` (only configured noise classes change, Q-D10),
  `regenerate_furigana` (the ruby layer must still carry the sentence's
  characters, Q-D11), `repair_expression` (the new spelling is the note's own
  furigana base, cross-checked against its reading field, Q-D12; the old
  spelling survives in the run log, Q-D7), `strip_empty_glossary` (only a
  definition that renders as nothing, Q-D13), `trim_definition_breaks`
  (markup-only: only the edge line-break run of `Definition` changes and the
  rendered text is unchanged, Q-D17), `add_tags` (superset only —
  this is also the op that writes the clean-run `applied_tag`, Q-C11).
  `OPS_TOUCHING_NONEMPTY` is the single source of
  truth and a test asserts no other op writes a non-empty value.
- **Q-D3 — Bold is markup-only, word-like and unique.** A bold write is
  emitted only when `strip_renderable(new) == strip_renderable(old)`;
  verified per write. When an existing bold span wraps the tested word plus
  surrounding non-word punctuation or delimiters (e.g. `<b>とんでもない></b>`
  or `<b>芸者&gt;</b>`), the outer punctuation is trimmed outside the bold tags
  (`<b>とんでもない</b>>`, `<b>芸者</b>&gt;`), preserving the exact occurrence
  the existing bold already sits on even when the word repeats elsewhere in the
  sentence (badge `bold-trimmed-punctuation`). The word is found in five
  tiers: the `cloze-body` (the mined word), the `Expression` verbatim, a
  reading-derived mixed-kana surface form — leading kanji in kana
  (鬱病 → うつ病) or trailing (後程 → 後ほど, note 1743779171814, whose
  same-audio neighbour port shipped guarded until both splits were
  generated), furigana per-kanji
  spellings (類い希 → 類いまれ), or an inflected / alternate-kanji form
  identified via morphological analysis (淀む → <b>よどん</b>, 日差し →
  <b>日射し</b>, 読む → <b>読め</b>; badge `bold-added-to-inflected-form`,
  config key `batch_bold_inflected`). The auxiliary tail after the tested
  stem is one closed inventory — inflection, conjunctive て/で, conditional ば
  (MeCab splits `思えば` as `思え`+`ば` with `ば` tagged `助詞`), voice and
  aspect auxiliaries — defined once (`_morph_tail_is_auxiliary`) and shared
  by recognition, Tier-5 placement, anchoring and the over-extension guard,
  contracted and uncontracted spellings alike (てる/でる = て+いる/て+ある;
  notes 1737389630752 and 1746128230158, whose `磨いていた` bold must not be
  moved merely because MeCab tokenizes it as て+いる+た). Tier selection uses the existing
  precedence and still refuses **several distinct candidates**
  (`cloze-word-ambiguous`, never a guess *which word*); within the **chosen candidate**,
  a repeated word no longer blocks bold repair — **bold the first safe
  occurrence in reading order** after subtitle-noise repair, preserving rendered
  text, preserving an occurrence safely outside HTML markup, and ending with
  **exactly one bold** on the tested word. This is a deterministic tie-break,
  not a claim that the first occurrence is proven to be the studied one; no
  note data is invented to disambiguate. Owner change 2026-12-06 (was: every
  tier required exactly one occurrence; several occurrences were
  `cloze-word-ambiguous`).
  A stored `cloze-body` is trusted only when it does not run past the
  tested word: it is distrusted — never bolded, never recognized as an
  existing bold span — when it strictly contains a tested spelling or is
  strictly contained by one (note 1778943771977: body `しかと引` for
  確と/しかと, where `引` belongs to the following verb `引き受ける`), or
  when morphological analysis proves it continues past the tested token
  with a content token. Distrust falls through to the lower tiers; when
  none can prove the bold span the card is reported
  `cloze-body-overextended`, never guessed. Inconclusive tokenizations
  (a compound split internally, `響き渡る`) keep trusting the body —
  this is not the rejected token-count oracle above.
  A single already-bold inflected tested word (e.g. contracted progressive
  <b>演じてる</b> for 演じる, alongside an unbolded 演じる elsewhere) is already
  correct and not rewritten; the auxiliary `てる`, which the bundled MeCab
  tags `動詞`/lemma `てる`, counts as an auxiliary tail in `_is_morph_match`.
  Expression-derived tiers require the Expression to be
  *word-like* — no whitespace, no sentence punctuation, clause patterns
  rejected, and character count capped (`MAX_EXPRESSION_CHARS`, 25) while
  accepting legitimate long compound words like ベーコンチーズバーガー; a clause-like
  value (漢字は読めるようになりたいかな) is reported (`expression-not-word-like`),
  never bolded. A MeCab token-count oracle was tried on 2026-11-21 and
  rejected on deck evidence: it refused legitimate compound verbs and
  dictionary expressions (響き渡る, いろいろあって) while the deck's
  full-sentence Expressions are listening placeholders (B11), so the
  heuristic stays. Cards whose
  template front is audio-only are skipped entirely — the sentence is not
  displayed: either a `listening` tag with usable audio, or no
  `Definition`/`Extended definition`/`Frequency` with `Sentence Audio`
  present (`plan.is_listening_front`, verified against the template). Several
  distinct candidates, unsafe occurrences, and complex/non-simple bold markup
  (`_has_complex_bold_markup`) remain `cloze-word-ambiguous` / left alone,
  never guessed. **Final-sentence invariant (owner report 2026-12-21, card
  1777325498865 / note 1777325498863):** whatever writes `Sentence` — bold
  repair, subtitle repair, a scene expansion, a word-anchored recovery — the
  sentence the plan leaves behind must still carry exactly one bold on the
  tested word whenever the word is provably in it and the front shows the
  sentence. Expansion repair therefore runs through the Q-D10 anchor guard:
  a repair that would remove a tested-word occurrence is refused for that
  rule (`strip-inline-readings` first), never applied over a placed bold.
  An inline annotation whose payload *is* a tested-word spelling
  (`騎士(ナイト)` for ナイト) is that word, not a reading of its base: it is
  never stripped and never moved into the ruby. As a backstop independent
  of every producer, `_ensure_bold_survives_final_sentence` re-checks each
  target's final sentence before tags are planned: it places a missing
  bold markup-only, or holds the offending checked write (with its paired
  audio/ruby) back unchecked as `bold-anchor-lost` rather than shipping a
  bold-less card. Listening fronts, complex bold markup, and cards whose
  word occurs nowhere are untouched — the invariant never invents a bold.
  The word is located under **width folding**: a subtitle dump can
  carry half-width katakana (`ｽﾍﾟｸﾄﾗﾑ`) where the mined word and its furigana
  are full-width (`スペクトラム`), so the match is made on the NFKC-folded
  text while the bold wraps the sentence's own characters (author's
  自閉症すぺくとらむ: the bold had stayed on another card's このたび).
  The ruby pairing (`normalize.furigana_base_matches`) deliberately does
  **not** fold: the ruby's base characters must render exactly what the
  `Sentence` shows.
- **Q-D4 — Sentence and Sentence (furigana) are atomic.** Both come from the
  same parent; a furigana fill paired with a guarded expansion ships
  unchecked (`stale-fragment-furigana-risk`). This *text unit* is also the
  batch's atomic unit: a batch either rewrites the sentence together with its
  ruby or leaves both alone. Audio, picture and source do not depend on the
  sentence text, so they remain independent fills even when the sentence
  rewrite is not enabled. `Translation` is the exception: it is text *of*
  the sentence, so it follows the correspondence rule in Q-D19, not this
  independence.
- **Q-D5 — Tags only grow.** The tag write is a union with the live tag set:
  `new ⊇ live ⊇ old`. Reserved tags never propagate: `marked`, `leech`,
  `optout_tag` (`no-autofill`), `applied_tag` (`auto-filled`).
- **Q-D6 — No bookkeeping tags.** Audit/working state lives in deck/row
  structure and run logs, not in tag names the user did not ask for.
- **Q-D7 — Every write carries its old value in a run log.** Undo depends on
  it; the audit builder emits the same for dry runs.
- **Q-D8 — Junk is never a source.** Doubled-reading pitch-accent artefacts,
  attribution-only values, `<hr>`-only fields and placeholder values are
  excluded across all scene and word fills (including word-anchored scene
  recovery). Definitions are never copied by the generic paths
  (`FIELD_NEVER_COPY`); the one exception is the empty-plain-`Definition`
  duplicate fill (Q-D18), which also runs every donor through
  `eligible_source`.
- **Q-D9 — Media is verified on disk** before a media fill is offered; a
  missing file drops the row with a warning instead of writing a dead
  reference. A quoted `<img src>` is read whole
  (`fieldconfig.image_files`/`applier`), so a Yomitan picture named with an
  apostrophe (`The_Ancient_Magus'_Bride_...webp`) is checked by its real
  filename — not a truncated one that would look missing.
- **Q-D10 — Sentence repair touches only configured noise.** The
  `repair_sentence` op rewrites a note's own `Sentence` and nothing else,
  and only through the rules configured in `sentence_repair_rules`. The
  shipped rule set is `flatten-div-blocks` (a styled `.vtt`/`.srt` nests the
  sentence in empty `<div>` wrappers that render as the line breaks they
  stand for — 淀む: 39 wrappers for four visible lines; a block boundary
  becomes `<br>`, existing `<br>` are kept, whitespace between block tags is
  dropped as layout, and a final check refuses the rewrite if it would lose
  a visible character; owner addition 2026-11-17), `strip-arrows`
  (continuation arrows at line tails;
  mid-line glyphs such as `f:X→Y` are real notation and stay) and
  `join-speaker-lines` (a short speaker/stage tag that **opens** its line —
  ``(荒木)``, ``(葉子)`` — loses the line break that follows it; a short
  parenthetical at the end of a text line (``…知ってた?(test)<br>``) is
  not a speaker tag, so its break is real and is kept (owner report
  2026-11-26); longer parenthesised text keeps its break too, so a real
  aside is never joined) and
  `strip-dash` (the stray horizontal bar — U+2015, the "―" — the Mining
  cards' Sentences carried; owner report 2026-11-20). The strip is
  **Sentence-field-only**: `plan._ruby_repair_rules` excludes `strip-dash`
  from every ruby ("Sentence (furigana)") call site, so the ruby and every
  other field keep the bar — "only inside the sentence field, not
  everywhere". Added also: `strip-dash-variants` (em dash U+2014, en dash
   U+2013, box-drawing U+2500 and the two-/three-em dashes U+2E3A / U+2E3B
   used as the same line-tail continuation marker — 128 such tails in the
   2026-12-07 census; **tail-anchored only**, so a mid-line dash such as
   `「——本日は」` stays as mined; owner report 2026-12-07, issue #51; the
   two-em dash added on the owner's 2026-12-20 report, card 1739565353435,
   where one episode's dump used U+2E3A and eight cards of that scene kept
   it because the class did not list the character — the planner queues no
   row when a rule changes nothing, so the dash survived silently;
   Sentence-field scoped like `strip-dash`).
   Added also: `strip-nbsp` (non-breaking spaces — `&nbsp;` and
  `\u00a0` — dumped during web/subtitle mining; converts to a single space
  between Latin/digit tokens, strips when adjacent to CJK or Japanese
  punctuation; unlike `strip-dash`, applies to both `Sentence` and its ruby
  `Sentence (furigana)`; owner addition 2026-11-21).
   Added also: `normalize-parens` (speaker/stage tags — short parenthesised
   names, the repo's speaker-paren notion — are rewritten to the
   Japanese-style full-width `（name）`, including a mixed pair
   full-width-open + old-western-close `（name)`, a line-opening tag
   after a square source tag `[TV](name)`/`[TEL](name)` → `[TV]（name）`
   with the square tag kept verbatim, every tag in a line-opening run
   converts — not only the first (`（スピーカー）(６年生女子)…` → both
   full-width; owner report 2026-12-20, card 1787959009852; in the ruby the
   16-char limit measures the visible name, not its `[reading]` markup) —
   and inner padding field-scoped:
   stripped in the plain `Sentence` (`（ 光彦）` → `（光彦）`; owner
   report 2026-12-15), while in the ruby the reading engine's token
   space after `（` before a kanji-initial annotated name is kept and
   restored when missing (`（常磐[ときわ]）` → `（ 常磐[ときわ]）`;
   owner report 2026-12-17, card 1785866845929 — the 2026-12-15 strip
   wrongly generalised to the ruby), other inner ruby padding dropped;
   pairs that are not speaker tags
   (longer than 16 visible chars, nested or unbalanced) stay as mined; owner
   addition 2026-11-25, issue #16) and `strip-inline-readings` (a subtitle's
   show-specific kana reading after a kanji run leaves the sentence together
   with its ruby override — Q-C10; the rule is skipped entirely when no ruby
   can carry the reading, and `batch_strip_inline_readings` is the escape
   hatch).
  `<br>` line breaks and spacing are otherwise deliberately NOT rewritten —
  they are the sentence's pause structure (owner decision 2026-11-15;
  `flatten-div-blocks` only converts block *tags*, never an existing `<br>`;
  the recorded future direction is deriving breaks from the audio,
  BULK_FIX.md). Unknown
  rule names are warned about and ignored. A repair write is never issued
  when another `Sentence` write (expansion or bold) is queued for the same
  note, and it is dropped when it would remove a tested-word spelling
  (the `cloze-body`, or on a cloze-less card an Expression-derived
  spelling). The rules repeat in fixed order until a pass
  changes nothing, so a cleanup that exposes another rule's input
  (`strip-dash` exposing a tail arrow for `strip-arrows`) finishes in the
  same call; the transformation is idempotent. By owner
  decision (2026-11-16) the dimension runs by default: the tool fixes on
  its own (`batch_repair_sentence: true`, rules `flatten-div-blocks`,
  `strip-arrows`, `join-speaker-lines`, `strip-dash`, `strip-dash-variants`,
  `strip-nbsp`, `normalize-parens`, `strip-inline-readings`); the
  config key remains the escape hatch to switch it off, and every guard
  above still applies.
- **Q-D11 — Furigana regeneration uses Japanese Support as the only
  oracle.** The `regenerate_furigana` op rewrites `Sentence (furigana)`
  from the note's own Sentence through the installed Japanese Support
  add-on's reading engine; the planner never generates ruby itself and the
  add-on's public entry (which refuses non-empty destinations) is bypassed
  only to reach its MeCab/Kakasi reading, which is the same engine that
  entry uses. Guards: the generator input is the Sentence the plan will
  actually leave behind — the **checked** Sentence write (a repair/expansion/
  bold row feeds its `new_value`; a guarded, unchecked expansion never
  applies and must not feed the generator, or the ruby is built for a
  sentence the card does not end up with); no other `Sentence (furigana)`
  write may be queued for the note (a scene fill owns the field first); an
  empty engine result or a raised engine error becomes a reported
  `furigana-generation-failed` reason, never a write; and the generated
  ruby's base text must carry exactly the sentence's characters
  (`normalize.furigana_base_matches`), else `furigana-base-mismatch` and no
  write. Padding whitespace inside `[...]` reading annotations injected by
  the reading engine (`[ TV]`, `[ うけつけ]`, `[ TEL]`; Japanese Support
  pads token boundaries) is stripped on output
  (`normalize.strip_furigana_annotation_space`, applied to both
  `regenerate_furigana` output and the `Sentence (furigana)` repair pass);
  base text, readings and `furigana_base_matches` are unaffected. Literal
  square-bracket spans in the Sentence (`[ハウワーゥ ]`,
  `[、良いものを楽しみ ]`, `[TEL]`) are masked to engine-safe placeholders
  before the reading engine and restored verbatim afterwards
  (`normalize.mask_furigana_literal_brackets` /
  `restore_furigana_literal_brackets`): MeCab would otherwise annotate kanji
  inside the span, nesting brackets (`[、 良[よ]い… ]`) and failing the base
  guard, leaving a stale foreign ruby in place (card 1767467621713).
  Unreachable engine (headless, add-on missing) is reported once per
  run. The engine is the controller at `reading.mecab` inside the add-on
  package (its `__init__` imports the `reading` submodule; the package has no
  `mecab` attribute — looking only at the package silently disabled the whole
  dimension until 2026-11-17). If a sentence completion shipped expecting a
  rebuilt ruby (`ruby-will-be-regenerated`) and the engine produced nothing,
  the completion is demoted (`stale-fragment-furigana-risk`) rather than
  leaving the old ruby under the new text.
  **Protection for user-authored ruby context (owner report 2026-11-21):**
  On unedited sentences, a non-empty `Sentence (furigana)`
  is never overwritten as stale when it carries user-authored context —
  speaker tags on the back omitted from the front (`ruby_speaker and not sent_speaker`,
  e.g. `（炭治郎）`) or enclosing context (`norm_sentence_match(sentence) in norm_sentence_match(base)`).
  Enclosing context also covers real inserted user content, not just
  prefix/suffix: when `norm_sentence_match(base)` keeps every sentence
  character in order *and* adds inserted kana/kanji (a hint/aside, e.g.
  an extra `んなっ…` line in ruby; bug 無口), it is protected too;
  punctuation-only mining junk (`‐`/`-`, `…`, `【…】`, `×`) still
  regenerates (`_has_inserted_user_context`).
  A queued *own* small change to `Sentence` in the same run does not count as
  "edited" and does not switch the guard off: markup-only `bold_cloze_word`
  (rendered text unchanged) and noise-removal `repair_sentence` leave
  user-authored ruby context intact (owner report: manually trimmed `Sentence`
  + hints kept in `Sentence (furigana)`); the sentence is checked against what
  the plan will actually leave behind. Only a scene `expand_sentence`
  (genuinely rewrites `Sentence`) disables it, and the inline-reading override
  (Q-C10, `allow_override`) always rebuilds.
  The user intentionally omits speaker tags from the front so as not to
  reveal the answer, while keeping them on the back for character voice;
  blind regeneration must never clobber that hand-crafted context.
  **The one exception is an inline-reading override (Q-C10):** when the
  sentence carried a show-specific reading, the ruby *must* be rebuilt
  (`allow_override`) — a ruby that already describes the sentence is
  otherwise left alone, which is what kept `本町[ほんちょう]` in place while
  `(ほんちゅう)` left the sentence (issue #20, root cause 4). A regenerated
  value equal to the current field is never written.
  By owner decision (2026-11-16) it
  runs by default (`batch_regenerate_furigana: true`); the config key remains
  the escape hatch, and every guard above still applies.
- **Q-D12 — Expression repair is self-oracled, completion and lemma normalization,
  on by default.** The `repair_expression` op rewrites a note's own `Expression`
  to the base text of its own `furigana` field: Yomitan records the
  dictionary form the lookup resolved to (ひと握り mined under furigana
  `一握[ひとにぎ]り` → 一握り; 倍にして under `倍[ばい]にする` → 倍にする). No dictionary
  seam and no hand-written kana→kanji table — the note itself is the oracle.
  Guards, each a reported reason instead of a guess: `reading_from_furigana(furigana)`
  must equal the note's normalized `reading` field (the furigana must describe *this*
  word); for a spelling change the base must differ from the Expression, be word-like
  (the Q-D3 gate), and lead to either a **kanji completion** (the base's kanji set
  strictly extends the Expression's and contains kanji: ひと握り → 一握り,
  とっておき → 取って置き), an **inflection normalization to dictionary lemma with
  kanji** (identical kanji set in identical order sharing the initial stem:
  倍にして → 倍にする, 決まってる → 決まる), or a **kana-only inflected verb
  normalization**. In the last class the base contains no kanji, but injected offline
  morphological tokenization must prove that the expression's first verb token has
  lemma equal to the base (くたばって → くたばる); no kana conjugation table or
  dictionary guess is used. A kanji-dropping kana preference (気付き → 気づき) or
  different-kanji substitution (美味い → 上手い) remains refused and reported
  (`expression-repair-not-a-kanji-completion`), never written.
  Separately, a **markup-only** rewrite is approved when the raw `Expression`
  differs from its rendered plain form, the rendered spelling already equals
  the furigana base, no spelling change is owed, and
  `strip_renderable(new) == strip_renderable(old)`; HTML wrappers such as
  `<b><span style="font-weight: 400;">思う</span></b>` become `思う`, with the
  old raw value kept in the run log. A kanji/reading spelling change is never
  combined with markup cleanup to smuggle past the spelling guards above.
  Separately, a **speaker-paren-only** rewrite is approved for a
  sentence-shaped `Expression` — one that is not word-like (the Q-D3 gate),
  e.g. a full sentence mined into `Expression`
  (`（スピーカー）(６年生女子)給食の時間です。<br>…`; owner report 2026-12-20,
  card 1787959009852): when `normalize-parens` is among the configured
  sentence repair rules, the approved `repair_expression` op, badged
  `normalize-parens`, rewrites every western/mixed speaker pair in a
  line-opening run to full-width exactly as in `Sentence` (Q-D10), and
  changes nothing else — no other repair rule and no spelling change. The
  cloze-body occurrence count on rendered plain text must not change (else
  reported `expression-repair-anchor-risk`, never written); the write is deferred
  while a word-level write is queued like every expression write, never
  combines with a spelling or markup rewrite in the same write (those paths
  keep priority), and is detected as `expression-mismatch`. Removing
  `normalize-parens` from `sentence_repair_rules`, or
  `batch_repair_expression: false`, switches it off.
  `furigana_base` also treats HTML `<ruby>`/`<rt>` markup as an unusable oracle
  (its `<rt>` text would corrupt the base into `温あたためる`). The write is deferred
  when a word-level write is queued for the note — those values come from the old
  spelling's word group and must not land in the same run as the rewrite (F2 risk 4).
  By owner decision (2026-11-16, "I want things to be easy", confirmed 2026-11-18)
  it runs by default like every other dimension — automatic mode, no options to tick;
  `batch_repair_expression` remains the escape hatch to switch it off, and every
  rewrite is previewed old → new and undone from the run log like every other write.

- **Q-D14 — A mis-mined sentence is recovered by the word, never by the
  episode's mood.** When a card has a non-empty `Sentence`, is still missing
  its `Sentence Audio` (Q-D16), and its own `Sentence` contains none of the
  word's spellings (including the card's own `Expression` surface and
  morphological lemmas, e.g. `着なさい` for `着る`) (the author's 類い希: the
  wrong subtitle block was mined), the scene is recovered by anchoring on the
  **word**, with every guard from the author's own cards:
  - cards with an empty `Sentence` (kanji-only cards) never enter word-anchored
    recovery;
  - the spelling candidates come from the note's own furigana — every mix of
    "kanji kept / kanji written in kana" (`類い希` → 類いまれ, たぐい希, …);
  - the `Source` must name an episode, or — strictly for a bare blob link
    (`is_blob_source`, never empty sources or book/web URLs) inside `±window_days`
    — every matching candidate card must agree on **one** identifiable episode;
  - each candidate must occur **exactly once** in a same-episode,
    audio-bearing card's sentence (short pure-kana candidates under 4 characters
    require a kanji or exact morphological token match so substrings inside
    unrelated words never fire);
  - at least **two** same-episode cards must match, and their sentences must
    be byte-identical or **nested** (the same block at different clips) — the
    tighter clip wins; a genuinely different scene is refused;
  - **same-word containment fallback (owner report 2026-12-30, card
    1773854432334 / note 1773854432330):** a mis-mined card whose own
    `Sentence` is contained in a same-word sibling's fuller `Sentence` (same
    effective word identity, same non-empty `Source`, within `±window_days`)
    whose sentence carries the tested word is recovered from that sibling
    even when the sibling has no scene audio and the `Source` is not a
    timestamped episode; the expansion bolds the tested word and stays
    checked (`expands-sentence`, `source-note:<id>`). The containment proof
    replaces the episode+audio agreement for this shape; a different or
    empty `Source`, an unrelated block, an empty target `Sentence`, or a
    target that already carries the word still refuse;
  - the write is checked (`recovered-sentence`, `word-in-sentence` badges),
    cleans both the recovered sentence and its paired ruby with the configured
    repair rules, checks `eligible_source` on every scene fill (Q-D8), and
    fills the card's empty audio/picture/source in the same run (demoted
    together with the sentence if `stale-fragment-furigana-risk` fires).
- **Q-D13 — Empty definition shells are cleared, never copied over.**
  `Definition` and `Extended definition` belong to `FIELD_NEVER_COPY` for the
  generic fill: the add-on never copies definitions from sibling cards as part
  of scene or word completion. The `strip_empty_glossary` op clears a
  definition field only when it holds nothing but empty container markup (the
  Yomitan `<ol></ol>` shell) — the rendered text is empty before and after, so
  nothing is lost, and a second run is a no-op. Any media (`[sound:...]`,
  `<img>`, `[anki:...]`) or any
  visible character means no write: a real definition is never touched
  (`normalize.is_empty_glossary_shell`, pure). The shell is non-empty raw, so
  the duplicate fill (Q-D18) never overwrites it; the Apply's fixpoint clears
  the shell first and fills the now-empty plain `Definition` from the newest
  duplicate in the same Apply.
- **Q-D15 — A ruby always describes the sentence the card ends up with.** The
  ruby is *derived* from the sentence, so a `Sentence (furigana)` value that
  does not carry the final Sentence's characters
  (`normalize.furigana_base_matches`) is never written **checked** — whether it
  came from a parent's payload, a moment group, a recovered scene or the
  reading engine. The scene payload fill is the path this guards: it copies a
  parent's ruby into an empty child ruby, and when the child's own sentence is
  a different block the parent's ruby annotates text the card does not show
  (author's どなた, 日取り). The invariant runs per target *before* the
  regeneration tier decides, so a dropped ruby is regenerated correctly
  instead of being blocked by a bad one (a guarded row, already demoted to
  unchecked, is left for the reason it carries). Verified by
  `test_a_foreign_ruby_is_never_copied_onto_a_different_sentence` and the
  scene audit (C class 0 with the reading engine).
- **Q-D16 — A card that receives the scene's audio also receives the scene's
  text.** A card missing its `Sentence Audio` is completed from the scene
  source: its `Sentence` becomes the parent's whole block (the card's word
  bolded, `expand_sentence`), so the text and the clip describe the same
  speech. This is the general form of the word-mined fragment: a card mined
  as one word keeps only its fragment in `cloze-*` (the tested word), so the
  old "fragment must be recoverable from `cloze-*`" guard refused every
  completion it should have made (author's 正道: a two-line fragment playing
  the parent 出来's 14.8 s nine-line scene clip). The fragment is information-
  preserved because the scene matcher requires the card's sentence to be
  **contained** in the parent's, so the completion can never lose it
  (`fragment-kept-in-scene`; `fragment-kept-in-cloze` when `cloze-*`
  reconstructs it). Containment is judged on matching keys only: a space
  beside CJK is typographic and ignored even when the line carries a Latin
  token (`ＯＫ 少年`), while a space between two Latin/digit tokens is
  lexical and kept (`a b` never matches `ab`). Without that symmetry a
  pure-CJK fragment failed to match an `ＯＫ`-bearing scene (author's
  引き受ける card, S03E10) and was wrongly reported `no-parent-that-fills`;
  the captured pair is in the real-card fixture.
  **Anchor fallback (issue #10):** the tested word need not live in
  `cloze-body`. A hand-corrected scene sibling completes a card that stores
  no `cloze-*` (word-mined style: the word is bolded inside `Sentence` and
  `cloze-prefix/body/suffix` are empty). `_expansion_anchor` requires a word
  occurring **exactly once** in the parent's sentence — `cloze-body`, then
  `Expression`, then placeable spellings (`_placeable_bold_candidates`, with
  the morphological inflected / nominalized fallback) — never the parent's
  own `<b>` span; the single bold on the expanded `Sentence` is retargeted
  to the target's own word (badge `bold-retargeted-to-expression`), and the
  corrected `Sentence (furigana)` ships only when its base matches the final
  sentence (`furigana_base_matches`) or the ruby tier rebuilds it in the
  same plan. A scene sibling's hand-corrected values are the scene's source
  of truth for other same-scene cards; `Extended definition` and `cloze-*`
  are still never copied, and plain `Definition` is copied only by the
  empty-duplicate rule (Q-D18), never as part of scene completion; word- and
   lookup-scoped fields (`Notes`, `context`, `Kanji Notes`) are never
   propagated either — a scene sibling studies a *different* word, and
   `Kanji Notes` is the dictionary entry for **that** word's kanji, so copying
   it writes another word's data (owner report 2026-12-17). The
   `scene_optin_fields` escape hatch ships empty
   (`test_scene_completion_never_copies_word_scoped_lookup_fields`), and the
   payload builder refuses `Kanji Notes` outright
   (`matching.SCENE_NEVER_COPY_FIELDS`) even when a stale config lists it —
   the owner's dev-install `meta.json` predated this decision and still
   opted it in, so styling 関東 from 宿り copied 宿's Kanji Notes onto
   it (run log 2026-12-28 13:15;
   `test_kanji_notes_are_never_scene_copied_even_when_opted_in`). The
   `Notes`/`context` opt-in mechanic stays (it ships off; its tests pin
   it), but no config may write a sibling's `Kanji Notes`; a target
  whose sentence is neither
  the old fragment nor contained in the corrected sentence, or that was
  itself hand-edited in a conflicting way, is skipped with a reason; one
  Apply is the whole fix and a second Apply writes nothing (Q-A2).
  **Shared-audio speaker & layout porting:** when siblings share a non-word
  `Sentence Audio` file, a source that preserves every character of the
  target in order — including mid-sentence speaker tags or missed lines
  (`normalize.is_ordered_subsequence`, with repairable subtitle noise like
  tail arrows stripped before comparing so uncleaned siblings never look
  richer; every inserted span must be a speaker/source tag or carry
  kana/kanji content, so a lone stray symbol or digit such as `²` is never
  treated as a missed line) — extends that target with bold retargeted
  (preserving a valid single existing bolded conjugation in `Sentence`,
  e.g. `増えて`); when
  normalized text already matches and only line breaks/formatting differ
  (`normalize.sentence_layout_key`), the explicitly selected source ports its
  layout onto its added `scene-neighbour`s (`ports-scene-formatting`),
  guarded by `NoteRecord.mod` so an older unedited card never overwrites a
  more recently edited sibling. The selected card itself also receives that
  layout from a same-audio sibling (owner report 2026-12-23, cards
  1741289345884 -> 1741289433540: applying to the broken card inherited
  nothing, because the port only flowed selected -> neighbour). The
  earliest-created sibling of the scene (the first card mined from it) is
  its layout anchor: note ids never change, so fixpoint passes cannot
  oscillate, and outlier layouts on later siblings (an inconsistent dump)
  cannot outvote the reference (owner report 2026-12-23, fifth act: a
  third outlier layout on 無しで made the unique-other guard refuse the
  port and the card again reported "nothing to fix"). Checked tier first:
  when every sibling edited *strictly after* the candidate agrees on one
  layout different from its own, that layout is offered; disambiguating
  newer edits are never ignored. Otherwise the anchor layout is offered
  when it differs from the candidate's; a candidate that is itself the
  earliest-created card (or already holds a strictly cleaner layout than the
  earliest sibling) never receives in reverse. When neither newer agreement nor
  an earlier anchor applies, a strictly cleaner same-audio sibling whose
  cleanest layout is unique is offered so equal-`mod` manual line cleanups on
  later-created siblings still port. The receiving port
  ships **checked** (badged `neighbour-modified-more-recently` when the
  anchor is older) when its source group is trusted — the candidate is
  the card the user pointed at and every surface previews the exact write
  before applying; unchecked it was invisible to the reviewer/batch paths
  and read as "nothing to fix" (third act). A competing payload group
  still diverges unchecked, and neighbour ports keep the `mod` demotion.
  An equal-`mod` source stays divergent against a competing payload
  group. When a word-mined card (`cloze-*` empty) already carries a valid
  single `<b>` span whose word appears more than once in the parent/donor
  sentence (owner report 2026-12-29, 倒産 1743250030349 → オーナー
  1743250066935), `_bold_context_anchored_sentence` locates the unique
  matching occurrence via its surrounding speaker-marker-free text instead of
  failing with `fragment-not-recoverable`, refusing ambiguity or missing
  context without guessing. Paired
  `Sentence (furigana)` must match both
  base text and line-break layout (`furigana_format_matches`) before being
  copied, else it is regenerated in the same pass.
  **Slice formatting porting (owner reports 2026-12-21 / 2026-12-24, cards
  1742216763802 / 1742216792268 / 1743106029208):** a card that owns its own
  (shorter) `Sentence Audio` is never expanded onto a longer neighbour's
  block, but when a longer same-scene neighbour inside the window holds the
  card's own words (after configured repairs, once, contiguous or with only
  short parenthesised speaker tags inserted — `normalize.extract_formatted_slice`
  refuses ambiguity, missing boundaries and missing keys) in a **strictly
  cleaner layout** (`normalize.layout_strictly_cleaner`: lexicographic strict
  order over `layout_cleanliness` `(mid_clause_breaks, breaks, padding_spaces)`,
  so joining lines with a space — e.g. `この美術館<br>なくなっちゃう…` →
  `この美術館 なくなっちゃう…` — still dominates despite the added space while
  remaining strictly acyclic) the overlapping text inherits
  that layout: speakers/paragraph breaks come along, while the card keeps its
  own audio, its extra lines are excluded and its own tested word is bolded
  (`slice-formatting-ported`, `ports-scene-formatting`). Speaker tags are
  compared by ownership: donor-only short tags are ignored, while a tag the
  target owns must survive at the same text offset in the slice. **Mutual
  partial overlap (owner report 2026-12-25, cards 1746200123760 / 1746199976852):**
  when neither sentence contains the other — one clip carries extra words
  before the shared section and the other extra words after — the longest
  boundary-safe overlap where the target prefix equals the donor suffix (or
  target suffix equals donor prefix) is found by
  `normalize.port_overlapping_slice`; short speaker tags and speaker icons
  (🔊) are stripped for alignment (`strip_slice_speaker_markers`), the
  donor's fixed overlapping slice replaces the target's overlap verbatim
  (donor bold stripped, target's extra lines and audio kept, target's own
  tested word bolded in the final sentence, duplicate target markers inside
  the replaced section not carried over), and the donor must still strictly
  dominate the target's overlap layout. Ambiguous, non-overlapping,
  contained, boundaryless or short overlaps are refused, never guessed. The
  projected `SceneParentIndex` is probed with both ends of the target's
  alignment key for donor discovery; scope expansion and `slice-layout`
  detection cover the same shape. A same-audio parent that only adds speaker
  markers while carrying a strictly dirtier layout is held back when it is
  the sole candidate (dropped, so a cleaned card cannot be pulled back onto
  it — `_shared_audio_matches`); a competing non-dirty parent keeps it as a
  divergent candidate, and the sole-candidate drop keeps a single-target
  Apply at a fixpoint even while the sibling is out of scope.
  A target whose matching key ends in a conservative trailing self-overlap artifact —
  an exact copy of its own opening prefix (`normalize.strip_trailing_self_overlap`:
  at least two characters, strictly shorter than the remaining prefix, free of
  boundary/whitespace characters and unique among candidate lengths; the live
  card 1743106029208 ``…知っています順平は死``) — first tries its full key and
  then the stripped prefix key, with the strict donor-length guard checked on
  the matched candidate key; ambiguity, ordinary repeated endings and
  boundary-bearing copies are refused rather than guessed. A dirty or equal
  layout donor, or a donor that would add spoken words, is refused — never
  guessed; equal-text layout differences stay with the shared-audio rule.
  User-authored ruby context (Q-D11) blocks the port; a donor ruby slice
  matching the final sentence base and layout copies checked (`scene-furigana`
  when filling an empty field; a slice ending at a source line break before
  extra donor lines is accepted only when the expanded raw slice's base
  matches the key exactly), else the ruby tier regenerates it in the same
  plan when the engine is available (`ruby-will-be-regenerated`), or the
  sentence write ships unchecked (`stale-fragment-furigana-risk`). Disagreeing
  cleaner donors are reported (`scene slice layouts disagree — left alone`),
  never guessed; an explicitly selected source wins. Scope expansion adds
  shorter-audio neighbours whose overlap would be ported (a projected
  `SceneParentIndex` matches targets after tags and conservative trailing
  overlap are removed), so one Apply from the
  cleaned card fixes
  them too; cleanliness dominance is strict and acyclic, so a second Apply is
  a no-op (Q-A2).
  Verified by `test_expansion_inherits_hand_corrected_sentence_when_cloze_body_empty`,
  `test_selected_card_ports_formatting_and_speakers_to_same_audio_neighbours`,
  `test_selected_card_receives_formatting_from_newer_same_audio_sibling`,
  `test_both_selected_cards_port_formatting_from_the_newer_one`,
  `test_selected_card_receiving_is_refused_when_newer_siblings_disagree`,
  `test_selected_card_receiving_requires_a_strictly_newer_source`,
  `test_receiving_source_beats_older_layout_majority_carrying_a_payload`,
  `test_receiving_picks_the_newest_of_two_newer_siblings_sharing_a_layout`,
  `test_receiving_from_a_far_sibling_is_trusted_as_exact_text`,
  `test_shared_audio_receiving_requires_a_selected_candidate_with_known_mod`,
  `test_selected_card_receiving_from_an_older_sibling_ships_checked`,
  `test_selected_card_receiving_refuses_two_older_layouts`,
  `test_receiving_is_a_no_op_when_newer_sibling_shares_the_candidate_layout`,
  `test_equal_mod_receiving_stays_divergent_against_a_payload_majority`,
  `test_receiving_port_is_stable_across_fixpoint_passes`,
  `test_slice_formatting_ports_cleaner_layout_and_speakers_without_overwriting_audio`,
  `test_slice_formatting_uses_matching_donor_ruby_without_a_generator`,
  `test_slice_formatting_guards_stale_ruby_without_an_engine`,
  `test_slice_formatting_protects_user_authored_ruby_context`,
  `test_slice_formatting_refuses_divergent_layouts_and_prefers_selected_source`,
  `test_slice_formatting_refuses_extra_spoken_words_and_dirty_donor`,
  `test_slice_formatting_places_bold_when_target_has_none`,
  `test_selecting_cleaner_donor_expands_scope_to_shorter_audio_neighbours`,
  `test_slice_formatting_repairs_target_tag_and_glued_trailing_self_overlap`,
  `test_slice_layout_detection_flags_glued_trailing_self_overlap_target`,
  `test_slice_formatting_expansion_carries_glued_tail_target_and_sibling`,
  `test_slice_formatting_port_overlapping_slice_replaces_only_shared_section`,
  `test_slice_formatting_port_overlapping_slice_refuses_ambiguity_and_containment`,
  `test_slice_formatting_partial_overlap_imports_fixed_section_and_stays_fixpoint`,
  `test_slice_layout_detection_flags_partial_overlap_and_expands_from_donor`,
  `test_slice_formatting_partial_overlap_guards_stale_ruby`,
  `test_extract_formatted_slice_*`, `test_layout_cleanliness_*`,
  `test_slice_formatting_self_overlap_key_helpers_guard_edges`,
  `test_extract_formatted_ruby_slice_*`,
  `test_earliest_created_sibling_anchors_layout_against_an_outlier`,
  `test_earliest_created_card_never_receives_layout_in_reverse`,
  `test_slice_formatting_word_mined_repeated_word_inherits_speaker_and_breaks`,
  `test_slice_formatting_longer_donor_ports_repeated_word_by_context`, and
  `test_slice_formatting_shared_audio_cleaner_sibling_and_context_anchor_guards`.
  The morphological anchor's reading clause mirrors `_is_morph_match` (token
  reading equals the card's reading **and** a kanji is shared with the
  `Expression` — never reading-only): an alternate spelling whose lemma is
  its own surface (後程 → 後ほど, 日差し → 日射し) anchors on that evidence
  in `_existing_bold_anchor` and in `_expansion_anchor`'s fallback alike
  (note 1743779171814, `PLAN_VERSION` 17).
  Two pairing rules keep the card whole:
  - a completion that would strand a fragment ruby ships checked only when
    the parent carries a matching ruby **or** the furigana tier will rebuild
    it in the same plan (`ruby-will-be-regenerated`, Q-D11/Q-D15); otherwise
    it is `stale-fragment-furigana-risk` and ships unchecked;
  - **convergence:** the audio completion runs only while the card is still
    missing its scene audio. The run fills that audio, so the next run sees
    a card that already owns its scene and leaves its sentence alone. A card
    whose `Sentence Audio` differs from a longer neighbour's is never expanded
    onto that neighbour's block (its audio and picture are never overwritten);
    the shared-audio speaker/layout rules above still apply when siblings share
    the same clip. The cloze anchor must still be placeable (once, or inside
    the card's own fragment). It still receives all other applicable repairs:
    subtitle noise cleaning (arrows, div blocks, speaker lines, Q-D10),
    furigana regeneration (Q-D11), bold repair (Q-D3), word-level fills, and
    expression spelling repair (Q-D12).
    The cross-run cascade (a card completed in one pass becoming a scene parent
    for a neighbour) is resolved in the **same Apply** by the fixpoint controller
    (`collection_io.apply_plan_to_fixpoint`, QUALITY Q-A2).
  Verified by `test_a_jidoujisho_clip_is_scene_audio_and_completes_the_card`,
  `test_a_stale_fragment_ruby_is_regenerated_when_the_engine_is_available`,
  `test_a_completed_sentence_is_never_expanded_again`, and the 正道 replay.
- **Q-D17 — A definition's edge line breaks are trimmed, markup-only.**
  Owner ask 2026-11-29: a `Definition` value that starts or ends with a line
  break (`<br>`, `<br/>`, `<br />` or a literal newline) shows a stray blank
  line on the card. `trim_definition_breaks` removes the leading/trailing run
  (with the whitespace beside it) and nothing else:
  - the field is `Definition` only — `Extended definition` keeps its breaks
    (owner decision 2026-11-29);
  - a break between two visible lines is the definition's own structure and
    stays exactly as mined;
  - the rewrite is markup-only and guarded per write by
    `strip_renderable(new) == strip_renderable(old)`, so no visible character,
    media reference or markup span is lost;
  - a field already owned by another checked write (the empty-glossary clear)
    is skipped, so one field never carries two competing rows;
  - the trim is idempotent, so a second Apply writes nothing (Q-A2).
  Verified by `test_a_definition_with_edge_line_breaks_is_trimmed`,
  `test_only_the_plain_definition_field_is_trimmed`,
  `test_a_definition_with_only_internal_breaks_is_kept`,
  `test_definition_trim_is_idempotent`, and
  `test_a_shell_definition_with_an_edge_break_is_cleared_once`.
- **Q-D18 — An empty plain `Definition` is filled from the newest duplicate.**
  Owner ask 2026-12-09 (the 縁 card, note 1796829009791): duplicate mines of
  one word can disagree — a card mined before Yomitan's definition landed has
  an empty `Definition` while an earlier or later card of the same word holds
  the gloss. The rule, implemented by
  `plan._duplicate_definition_write`:
  - only a raw-empty plain `Definition` is filled (`is_empty`); a non-empty
    value, including an empty-glossary shell, is never overwritten. A shell is
    cleared first by Q-D13, and the same Apply's fixpoint then fills the
    now-empty field;
  - the donor is a duplicate only when it has the same note type and the same
    `word_key` (`Expression` + `reading`, with the existing `furigana`
    fallback when `reading` is blank). Scene, sentence, mining date and the
    donor's scope membership are not consulted;
  - among eligible duplicates the most recently mined one wins: note ids are
    millisecond creation timestamps, so the highest id is the deterministic
    newest. A newer duplicate with an empty, junk-only or shell definition is
    skipped in favour of the next newest usable one;
  - when the target's own `Extended definition` already carries a usable
    gloss (passes `eligible_source`), a donor whose gloss adds **no content
    beyond it** is skipped in favour of the next newest donor: while plain
    `Definition` is empty the template renders `Extended definition` as the
    primary meaning, so filling plain from a redundant donor would demote
    the fuller gloss to the hidden detail section while adding nothing
    (owner report: note 1732041617880, 赤い — the only duplicate's
    `I-adjective, is-red` against its Jitendex Extended gloss listing
    *adjective … red, crimson, scarlet, vermilion*). Redundancy is token-set
    inclusion over the rendered glosses (`normalize.gloss_content_tokens`:
    Latin words of 3+ letters, CJK character bigrams, bracket readings
    dropped) — conservative by construction: a donor carrying any content
    token the Extended gloss lacks still fills, checked, exactly as before;
    a shell/junk `Extended definition` renders nothing and never blocks the
    fill. The same gate sits in `_duplicate_definition_donor`, so scope
    expansion never adds a card the rule would leave unfixed. Added content
    is judged script-aware (`normalize.gloss_adds_content_beyond`): a novel
    token counts only in a script the Extended gloss itself uses, because
    Latin tokens can never appear in a Japanese-only gloss and CJK bigrams
    never in an English-only one — cross-script novelty is a vocabulary
    mismatch, not evidence of added content (owner report 2026-12-20:
    note 1741723764412, 去年 — the newest duplicate's Japanese gloss was
    correctly skipped as redundant, then the older duplicate's English
    `last year (colloquial)` filled over the card's Daijirin Extended
    gloss; with plain left blank the template renders that gloss);
  - every donor value passes `eligible_source` (Q-D8), and the copied value
    is edge-trimmed with `trim_definition_line_breaks`, so the next pass has
    no leftover trim (Q-A2);
  - `Extended definition` is never copied by this rule or any other;
  - the donor is never written; the fill lands only on target notes. A target
    is either selected or **added by scope expansion**
    (`plan.expand_scope_with_definition_duplicates`): selecting any card of
    the word adds its same-note-type duplicates whose `Definition` is
    raw-empty **or holds only an empty-glossary shell** and for which a donor
    can be named, so one Apply on any duplicate fixes the broken one. A
    shell duplicate is fillable in the same Apply: the targeted shell is
    cleared in pass 1 (Q-D13) and the fixpoint fills the now-empty field in
    pass 2, exactly as a selected shell card already behaved — the expansion
    predicate must not be stricter than the solver it expands to (owner
    report 2026-12-16: fixing note 1744829889727 left same-word note
    1750435145095, whose `Definition` was a shell, untouched until a second
    Apply targeted it — the cross-run cascade Q-A2 forbids). The expansion
    is computed over the growing target set until it is closed under both
    expansions (Q-C12), named in the scope label, and badges every row of
    the added card `word-duplicate`;
  - the only switch is the GUI setting `batch_copy_definition` (Settings →
    Fixing, default on). A stale `Definition` entry in a legacy
    `never_copy_fields` list is ignored, so an old user config can never
    silently disable the shipped default. The shipped
    `never_copy_fields` keeps only `Extended definition`.
  The Reviewer path (back-card status plan + click plan) is narrowed
  to one local `window_days` band around the current card and its
  same-subtitle-line neighbours only, with no word-mate fetch and
  `expand_definition_duplicates=False` (owner decision 2026-12-30, T86/T87,
  after the old ±2-band + word-mate reviewer read took seconds). The Browser
  selection, deck preview and batch dialog keep the same-word duplicate
  expansion and the earlier Q-D18 rule (owner decision 2026-12-16); within
  the Reviewer's local scope the click plan still names any neighbour it
  will write and `Fixed ✓` counts every card written.
  Owner-verified in a live Anki session, 2026-12-10: selecting a
  complete duplicate previewed and applied the fill to its blank sibling.
  Verified by
  `test_an_empty_definition_is_filled_from_the_newest_duplicate` (the 縁
  example: 1758826213607 beats 1728590093237),
  `test_a_non_empty_definition_is_never_overwritten_by_a_duplicate`,
  `test_extended_definition_is_never_copied_from_a_duplicate`,
  `test_the_newest_duplicate_without_a_usable_definition_is_skipped`,
  `test_a_duplicate_of_another_note_type_is_not_a_donor`,
  `test_a_same_expression_with_another_reading_is_not_a_duplicate`,
  `test_a_copied_definition_is_trimmed_and_the_next_pass_is_a_no_op`,
  `test_the_duplicate_definition_fill_can_be_switched_off_in_settings`,
  `test_a_stale_definition_entry_in_never_copy_fields_is_ignored`,
  `test_selecting_a_duplicate_adds_the_empty_definition_card_to_the_scope`,
  `test_the_duplicate_scope_expansion_only_adds_cards_the_rule_would_fill`,
  `test_the_duplicate_scope_expansion_is_off_with_the_settings_switch`,
  `test_a_duplicate_added_by_scope_carries_the_word_duplicate_badge`,
  `test_a_shell_definition_is_cleared_then_filled_on_the_next_pass`,
  `test_selecting_a_duplicate_adds_the_shell_definition_card_to_the_scope`,
  `test_a_duplicate_definition_that_adds_nothing_over_the_extended_gloss_is_not_copied`
  (the 赤い replica: no row, and the scope expansion does not add the card),
  `test_a_redundant_newest_duplicate_is_skipped_for_an_informative_older_one`,
  `test_a_shell_extended_definition_does_not_block_the_duplicate_fill`,
  `test_a_cross_script_duplicate_does_not_fill_over_a_japanese_extended_gloss`
  (the 去年 replica: no row, and the scope expansion does not add the card),
  `test_a_single_cross_script_duplicate_does_not_fill_over_the_extended_gloss`
  (both script directions), and
  the `test_gloss_content_tokens_*` / `test_gloss_adds_content_beyond_is_script_aware`
  tokenizer cases in `tests/test_normalize.py`,
  the reviewer bounded-read wiring in `tests/test_background_plan.py`,
  the chip naming in `tests/test_reviewer_status.py`, and the
  preview wiring in `tests/test_preview_scope.py`.
- **Q-D19 — A translation is copied only for the sentence the card ends up
  with.** Owner report 2026-12-12 (the 続き card, note 1730490184572): the
  card owns its 5.3 s scene clip and its three-line `Sentence`, while its
  scene parent's sentence and 7.9 s clip carry a fourth line; the parent's
  whole `Translation` — including the translation of that extra line — was
  filled anyway, because the plan treated translation as an independent
  fill. It is not: a translation is text *of* a sentence. The rule,
  implemented in `plan._scene_writes_for`:
  - an empty `Translation` may be filled from the scene parent only when
    the parent's sentence **corresponds** to the sentence the card ends up
    with: either the two sentences are equal under the effective scene key
    (`plan._effective_scene_key` — configured subtitle-noise repairs and
    inline readings removed, then the matching normalization, so width and
    parenthesis style (`(チセ)` vs `（チセ）`), punctuation style, bold
    markup, line breaks and trailing noise fold away, while any difference
    in spoken words does not), or a **checked** `expand_sentence` to that
    parent ships in the same plan, making the parent's sentence the card's
    sentence;
  - otherwise there is **no `Translation` row at all** — not a demoted one:
    a guarded or absent expansion, or a card keeping its own audio under
    Q-D16, means the parent's translation would describe lines and audio
    the card does not have, so it is never written by the preview, the
    batch, or the Reviewer control. If the user applies the expansion
    alone, the same Apply's fixpoint re-plans on the exact match and fills
    the translation then (Q-A2);
  - the word-anchored recovery (Q-D14) satisfies the rule by construction:
    it writes the representative's sentence, checked, in the same plan, so
    the representative's translation describes the recovered sentence;
  - `Picture` and `Source` keep their Q-D4 independence; `Sentence Audio`
    keeps its Q-D16 pairing with the expansion.
  Verified by `test_translation_fill_and_notes_optin` (checked expansion —
  corresponding), `test_a_translation_is_filled_for_a_true_neighbour_with_only_paren_style_perturbed`
  (perturbed presentation still corresponds),
  `test_a_translation_is_not_filled_from_a_longer_parent_sentence_the_card_keeps`
  (own audio, longer parent) and
  `test_a_translation_is_not_filled_when_the_sentence_expansion_is_guarded`.

- **Q-D20 — A furigana-derived `reading` spells the annotated base exactly
  once.** Owner report 2026-12-17 (card 1725239575555, こらえろ → 堪える): the
  note's own furigana may annotate the **whole base**, bracket after its
  okurigana (`堪える[こらえる]`), not only each kanji run (`堪[こら]える`).
  `reading_from_furigana` must read such an annotation as its payload alone
  (`こらえる`), never keep the base's trailing kana as well (`えるこらえる`).
  The derived value is the note's word identity (`word_key` = normalized
  `Expression` + `reading`), and word-level sibling fills — `Word Audio`,
  `Frequency`, `Pitch Accent`, `furigana`, `reading` — only join cards whose
  keys match exactly. A duplicated kana therefore silently gives the card a
  key no sibling shares, so its word audio is never copied even though an
  enriched dictionary-form sibling holds it; `repair_expression` compounds
  the defect by normalizing the Expression while leaving the malformed
  reading in place. Because the furigana is the ruby the deck renders, it is
  authoritative for word identity: `word_key` uses its derived reading even
  when a non-empty `reading` field contradicts it (the two normally agree, so
  only a stale/derived anomaly changes), and the stale value is never
  overwritten because fills only touch empty fields (Q-D1). That also heals a
  card already carrying the malformed value from an earlier Apply. Both
  annotation shapes are pinned in `tests/test_normalize.py`
  (`reading_from_furigana`,
  `test_reading_from_furigana_okurigana_inclusive_annotation`, `word_key`) and
  end to end in `tests/test_plan.py`
  (`test_surface_mined_card_joins_its_dictionary_form_sibling_for_word_audio`:
  the pure fixpoint reaches `Word Audio` from the sibling; and
  `test_a_stale_derived_reading_does_not_block_the_word_audio_fill`: the
  already-applied malformed reading still joins the group and is itself left
  untouched). Per-kanji ruby keeps its existing reading (the interleaved
  cases in the same test file).

## Correctness of decisions

- **Q-C1 — Never guess.** Ambiguity becomes a visible `reason` or `warning`:
  `no-parent-that-fills`, `cloze-word-ambiguous`, `cloze-word-not-in-sentence`,
  divergent parents. No tie is resolved by choosing one of several plausible
  values, **except** Q-D3 bold repair's explicit deterministic rule: after
  choosing a unique candidate word, a repeated occurrence is placed on the
  **first safe occurrence in reading order**, markup-only; *several distinct
  candidates* remain `cloze-word-ambiguous`, never guessed.
- **Q-C2 — Scope is a hard cap.** Scene parents are searched only inside the
  temporal window (default ±3 days, `MAX_WINDOW_MS` ceiling). A miss is
  reported; the window is never widened silently. The one exception is not
  silent: a reference card the user names explicitly for a run (Browser:
  "fix selection using reference card") bypasses the window for that run
  only, is badged `explicit-reference` on every row it sources, and still
  owes sentence containment and every other guard — only the distance is
  waived, by the user's own pointing, never by the planner's widening. The
  fragment floor (`MIN_FRAGMENT_CHARS`) is waived the same way, for the
  named parent only (owner report 2026-12-28, card 1798458745560: a bare
  tested word mined alone — `関東`, 2 chars — could never identify its
  scene, so naming 宿り did nothing): a sub-floor fragment whose whole
  text is the tested word (`cloze-body`, or `Expression` on a card storing
  no `cloze-*`) is checked against the named parent(s) only, never against
  window parents; any other sub-floor fragment (including an empty one)
  still matches nothing, and containment plus the expansion-anchor guards
  still decide for that parent. The
  user may name the reference by Card ID, Note ID, or exact first-field
  (`Expression`) text; expression naming is accepted only when exactly one
  note of the configured note type matches, otherwise the match count is
  reported and no reference is planned (never guessed).
- **Q-C3 — Determinism.** The same records and config produce the same writes,
  in the same order (`(note_id, field, op)`); `PLAN_VERSION` is bumped when
  plan meaning changes.
- **Q-C4 — The preview is the truth (per-row dialog); the batch preview
  detects.** The per-row preview dialog shows exactly what the applier
  writes for its closure-stable scope: `build_plan` output is the only
  input to both. The one deliberate widening is the Q-A2 closure check:
  cards this run's own writes join to the scope are fixed in the same
  Apply, still only with default-selected rows and never a row the user
  unchecked (owner decision 2026-12-29 — a preview that certifies a
  smaller world than the next run sees is the misleading case Q-A2
  forbids). The batch dialog
  is the deliberate exception (owner decision 2026-12-14, Q-C13): its
  preview only *detects* issues, and the exact plan is built at Fix time —
  the apply report, not the detection counts, is the exact record there.
- **Q-C5 — Opt-out is respected.** A note tagged `optout_tag` is never a
  target; it may still be a *source*, and is badged when used.
- **Q-C6 — The Browser selection is the target set, never the source set.**
  Only selected notes (and, with the default expansions, their
  same-subtitle-line neighbours and same-word empty-`Definition` duplicates —
  Q-C12/Q-D18) are written; notes of the configured deck remain eligible
  as parent/word sources within the bounded read (Q-P1 item 8: time bands
  around the selection plus targeted word-mate fetches; scene sources are
  exact by Q-C2). Duplicates are dropped, the user's order
  is preserved, foreign note types and ids that no longer resolve are
  reported rather than silently dropped. A reference card named for a run
  (Q-C2) is the deliberate mirror image: a *source* the user singled out,
  loaded by id (or by a unique first-field/Expression match) whatever its
  age, and never pulled into the target set by the neighbour/duplicate
  expansions unless the user also selected it.
- **Q-C7 — A scene source is only trusted when it is unambiguous and close.**
  If several parents would write *different* payloads, no parent is auto-chosen:
  the rows ship unchecked with a `divergent-parents` badge and a warning. A
  containment match further away than `scene_auto_gap_hours` (default 6) from
  the child ships unchecked with `far-from-source`; a byte-identical sentence
  is self-verifying and is trusted regardless of distance. Batch runs send
  every such note to review instead of writing it. Wrong-source data would be
  wrong in a way no later check could detect, so it is never guessed. The
  exception is a source the user named outright: an `explicit-reference`
  parent (Q-C2) ships checked despite distance and despite unnamed parents
  disagreeing, because the user — not the planner — resolved the choice;
  it is badged on every row so the preview still shows whose word did this.
- **Q-C8 — Nothing is written without explicit acceptance.** Rows are
  `default_checked` only when every guard passed; the user still has to press
  Apply.
- **Q-C9 — Batch runs ask for no decisions.** A bulk run resolves its own
  guard policy and writes only what is provably safe:
  - **Source confidence** (`divergent-parents`, `far-from-source`) — a
    source that other parents disagree with is not written: the rows it
    proposed are dropped (the note is *left alone* with the reason when
    they were its only rows). Two corroborations lift the demotion, both
    taken from the author's own cards: **two or more parents writing
    byte-identical payloads** (自閉症 ← 自負 plus a second agreeing sibling),
    and **nested sentences** — competing parents whose sentences are the
    same subtitle block at different clips (one contains the other), where
    the tighter pick wins. Genuinely different scenes still demote.
    Because the guard is about the *source*, it does not freeze the card's
    own work — a card whose scene siblings disagree still gets its bold,
    its arrows stripped and its furigana rebuilt.
  - **Text safety** (`cloze-anchor-not-unique`, `stale-fragment-furigana-risk`,
    `paired-with-expansion`) — exactly the text unit is dropped; the note's
    independent scene fields (audio, picture) are still filled. A
    `Translation` whose sentence does not correspond (Q-D19) is dropped with
    the text unit — at plan time there is no row for the batch to select —
    never filled from a parent whose text the card will not carry.
  - A note with nothing safe to write is reported as *left alone* with a
    reason, never as a question. The preview report lists them all.
  - **The batch default includes both information-preserving replaces**
    (sentence completion and blob-source replacement) so the tool completes
    cards instead of merely filling blanks; `batch_expand_sentence` and
    `batch_replace_source` turn each off. Both keep their information: the
    mined fragment survives (in `cloze-*`, and always inside the new scene
    sentence — Q-D16), the blob URL is written to the run
    log before the write. The subtitle-noise repair runs by default too
    (`batch_repair_sentence`, default true); rows of a disabled tier
    make the note count as excluded by policy. The Expression repair
    likewise runs by default (owner decision 2026-11-16;
    `batch_repair_expression` is the escape hatch, Q-D12).
- **Q-C10 — An inline reading is stripped only when the ruby can carry it;
  the sentence/ruby pair is one operation (issue #9).** A subtitle's
  show-specific reading — `本町(ほんちゅう)` — is a reading aid, not spoken
  text: it leaves the `Sentence`, and the annotation's kana replace the
  engine's reading of exactly that span in `Sentence (furigana)`
  (`本町[ほんちゅう]`, never `本町[ほんちょう]`).
  - **Detection is conservative** (`normalize.detect_inline_readings`): a
    maximal kanji run, optionally followed by the deck's own `<b>` markup,
    then at most one whitespace, then a parenthesised **kana-only** payload
    of at least two kana and at most three per kanji. A one-kanji run is
    refused (in this deck it is almost always a truncated name fragment:
    `浦(みうら)` from 三浦), as are `(笑)`-style kanji asides, Latin, and
    anything not adjacent. Both `()` and `（）` are accepted. Detection
    repeats until no annotation remains, so adjacent readings
    (`本町(ほんちゅう)(ほんちゅう)`) are both removed in one call; idempotent.
  - **The span merge is alignment-exact**: the base may be split by the
    engine's own spacing (`炭[たん] 治郎[じろう]`) and is merged; a base that
    would cut *inside* one engine reading
    (`本町通り[ほんちょうどおり]`) is refused rather than guessed. Every other
    span stays byte-identical, and the result must still pass
    `furigana_base_matches`.
  - **All-or-nothing**: with no reading engine, the furigana tier off, no
    ruby write, or a refused override, the sentence is **not** stripped —
    the annotation is the only record of the show-specific reading. The note
    is reported as `inline-reading-no-ruby`; unrelated repairs (bold,
    arrows, fills) still apply.
  - **One Sentence write**: when bold or a scene expansion owns the field,
    the strip rides in that write (badges `strip-inline-readings` /
    `expanded-strip-inline-readings`), never as a second competing row.
  - A parenthetical is not part of the scene's identity: the matching key of
    a card carrying one is computed on the annotation-free text, or the
    scene would stop matching its own siblings (issue #20).
- **Q-C11 — The `applied_tag` means "the add-on is finished with this card".**
  It is written at the very end of one Apply, only for notes that the run
  *touched* and that ended with nothing left to do: no residual row, no
  guarded (unchecked) row, no reported reason, and no row the user declined.
  A half-fixed card is never tagged, so the tag can be trusted as a filter
  ("hide cards already fixed"). It is a hint, never a reason to skip
  planning: correctness stays value-based (Q-A2), and the whole deck is
  never re-scanned (Q-P1). `no-autofill` remains the permanent lock (Q-C5).
- **Q-C12 — Scope may grow to the same subtitle line and the same-word
  definition gap, and only those (B12, Q-D18).**
  With `fix_neighbours` on (the default) the target set is the selection plus
  its **same-line neighbours** inside `±window_days` (capped by
  `MAX_WINDOW_MS`, Q-C2):
  - cards sharing a non-word `Sentence Audio` file with a selected card;
  - unenriched fragments whose normalized `Sentence` is contained in a
    selected audio-bearing card's block (or an *identical* sentence when
    both are unenriched);
  - the audio-bearing scene parent of a selected fragment, and that parent's
    own same-line siblings.
  Same-word and same-episode-only neighbours are deliberately **not**
  included *by the scene expansion*: a card of the same word is never added
  merely for sharing the word. The one separate growth is
  `plan.expand_scope_with_definition_duplicates` (Q-D18), which adds the
  selection's same-note-type duplicates whose plain `Definition` is raw-empty
  or an empty-glossary shell and for which a donor can be named. That
  expansion alternates with the neighbour expansion over the growing
  target set until the set is closed under both (see Q-C12), is independent
  of `fix_neighbours`, and runs in the Browser/deck
  preview **and** the batch detection alike (owner decision 2026-12-16;
  the Reviewer path is narrowed to its local neighbours without word-mate
  fetch by T86, 2026-12-30). `optout_tag` cards are never added (Q-C5). Propagated
  notes are named in the scope label ("N neighbour(s) added from the same
  subtitle line" / "N same-word duplicate(s) added to fill an empty
  Definition") and every one of their rows carries the `scene-neighbour` or
  `word-duplicate` badge, so nothing arrives unexplained (Q-C4). For an
  explicit selection (Reviewer card, Browser selection, batch scope) the
  two expansions alternate over the growing target set until it is closed
  under both (`collection_io._expand_scope_closure`): a duplicate pulled
  in from outside the scene window brings its own same-line neighbours,
  and a neighbour brings its fillable duplicates, so re-probing the
  preview from any member expands to a subset of the previewed scope.
  Without the closure, fixing twin A left twin B's neighbour for a second
  run when B was reviewed next — the Fix button reappeared minutes after
  Fixed ✓ (owner report 2026-12-26, card 1729105678019: neighbour
  1729105755553's `Notes` fillable only once B held the donor value).
  The newest-notes preview (no explicit selection) keeps the one-step
  expansions of the selection itself. Every word grouping — duplicate
  expansion, planner word groups, duplicate donors — uses each card's
  post-repair identity (`normalize.effective_word_key`: the furigana
  base when it differs, is word-shaped and describes the word), so an
  `Expression` this run repairs joins its dictionary-form duplicates to
  the closed scope before the first pass (Q-A2 identity cascades, card
  1726252908976, 2026-12-29). The bounded read is closure-stable: it
  fetches ±2-band intervals around each root (merged when near, never
  one min-to-max span across far-apart roots), word-mates by both
  spellings, and—when closure reaches a card whose band was never
  fetched—only that card's own band, alternating with closure until a
  round adds nothing (owner report 2026-12-29: a 116-day scope read 172
  days / 9,197 notes through the span form). Later passes of one Apply
  re-plan the *same* (closed) scope with both expansions off; when a
  pass writes nothing the controller re-runs closure once over the
  in-memory snapshot and adopts any growth (Q-A2), fetching only the
  added cards' bands/mates, so the target set cannot certify a smaller
  world than the next probe.
- **Q-C13 — Batch preview detects; solving fires only on agree (owner
  decision 2026-12-14).** Opening the batch dialog runs
  `plan.detect_issues` over the selected notes' own fields only — pure,
  engine-free checks (empty fields, blob sources, bold state, sentence
  noise, inline readings, ruby/expression mismatch against the card's
  own oracles, definition shells/breaks/blanks). It never scene-matches,
  picks word winners, or calls the reading/morphology engines: the
  expensive solving runs only when the user presses Fix, under the
  progress bar, and the apply report is the exact outcome.
  Detection is a **superset** over self-evident, solver-writable
  conditions: it may flag cards the solver then leaves alone or
  protects (user-authored ruby context, morph-only-correct bolds,
  plain-text rubies, refused expression shapes), but it must not miss a
  card whose own fields show a condition the solver can write.
  Cross-card-only conditions (a fragment under borrowed audio, tag-only
  unions) are discovered at solve time; detection never gates the solve
  scope — Fix always plans the whole selection. The one preview exception
  is the batch window's bounded slice-layout candidate: with context
  records from the same bounded window used for neighbour naming, a
  selected card is flagged `slice-layout` when a longer same-scene
  neighbour's matching slice is strictly cleaner
  (`normalize.extract_formatted_slice` / `layout_cleanliness`) under the
  Q-D16 guards that need no engine (scene propagation and `Sentence`
  replacement enabled, the card's own non-word scene audio, no inline
  readings, no user-authored ruby context, a non-clean layout, and an
  audio-bearing donor inside the window). It is pure record logic and a
  superset — divergence, bold anchoring, and ruby availability still
  decide at Fix — so the window can name the work before the user agrees
  (owner report 2026-12-23, card 1742216763802 said "no issues detected"
  while that candidate was already in the bounded window). The preview
  also names the same-line neighbour cards solving will plan for,
  computed at preview time by the neighbour expansion over the bounded
  window around the selection (pure record logic, no solving; the
  duplicate expansion and the Q-C12 closure run at solve time over the
  wider bounded read, so a far duplicate's neighbours are named by the
  solve-time scope label rather than here): pressing
  Fix must never be blind to which other cards it may write (owner
  report 2026-12-15, cards 1743779085442/1743779171814). Opted-out notes are
  counted, never flagged. Measured: whole-deck detection is a ~1s pure
  pass at 17.7k synthetic cards (vs ~8s engine-free full plan, ~20s on
  the author's deck with engines), plus the selected-records read.
  Calibration (2026-12-14, read-only 2,000-note deck samples): the first
  cut flagged ~100% of cards — `Translation`-empty alone is 89–99% of
  the deck and is not an actionable issue (solver fills it only on
  correspondence, Q-D19), so detection excludes it from
  missing-scene-field. Flags split into ACTIONABLE categories (drive
  the headline count) and INFORMATIONAL ones
  (empty word fields, blank definition, blob source, word-audio scene:
  real gaps, fixable only when a sibling/source carries the value —
  shown, never counted as issues). The Fix button is not gated on the
  actionable count (owner report 2026-12-15), and a clean selection points
  at solving neighbours; when only informational gaps are flagged (`any_flagged
  > 0`, `cards_with_issues == 0`), the headline and list heading label them as
  gaps needing a sibling rather than saying "No issues detected" over a
  non-empty list (`report.detection_title`, `report.detection_list_heading`,
  owner report 2026-12-17, 殺気 screenshot). Every clean/informational
  claim is scoped to the selected cards' **own fields**: the dialog title
  and detection report say full cross-card scene checks run at Fix, so a
  clean selection can still change at Fix time — layout ported from a
  same-line sibling, for example (owner report 2026-12-23, cards
  1741289345884 -> 1741289433540) — and a detected own-field issue can
  still turn out unfixable at Fix (no scene parent, disagreeing sources).
  A blank plain `Definition` whose
  `Extended definition` carries a gloss is not flagged at all: the
  template defaults the primary definition to `Extended definition`
  when plain is empty, so the card displays its gloss either way
  (owner report 2026-12-14, 本隊 card 1741723927908; the Q-D18 duplicate
  fill remains a solver-side write). Actionable checks mirror the
  solver's own guards where pure: protected user-authored ruby context
  (Q-D11) is not a mismatch, inflected bolds sharing the word's stem
  are not bold issues, and expression flags cover only the shapes the
  solver accepts without morphology (markup-only cleanup, kanji
  completion, kanji-sequence inflection). After calibration the
  actionable headline is 89%/92% on older/recent samples vs the
  solver's whole-deck pass-1 preview at 83% (fixpoint-final touches
  more, e.g. shell-clear-then-trim cascades — detection counts
  conditions, ≈ fixpoint-final writes, not pass-1 rows). Verified by
  `test_detection_wording_scopes_claims_to_own_fields` and
  `test_detection_report_states_own_fields_scope_and_fix_time_checks`.

## Apply behaviour

- **Q-A1 — Per-note atomicity.** If any accepted row of a note is stale at
  apply time, *no* row of that note is written; the note is reported as
  `changed since preview`.
- **Q-A2 — One run is the whole fix; a second run writes nothing.** The first
  Apply must leave the collection at a fixpoint: a second Apply finds
  **zero rows** — not "the same rows are already applied", but *no new work of
  any kind*. Two consequences, both release gates:
  - **no cross-run cascade:** if fixing card A in this run would make card B
    fixable, B is fixed in the **same** run — including across scope
    expansions: an explicit selection's preview scope is closed under both
    expansions (Q-C12), so re-probing from any member of the closed scope
    (the next twin due in review) finds no new target and no residual row;
  - **complete ordering inside the plan:** a step that another depends on
    (arrow/line cleanup before bold, a sentence before its ruby, a
    completion's audio and its text) happens in this run, never the next.

  A row already at its target value is reported as `already applied`, never
  rewritten. **How the fixpoint is reached:** after each pass the applier
  re-plans on the *real* post-write state and stops when a pass writes
  nothing (`collection_io.apply_plan_to_fixpoint`); the per-pass undo logs are
  merged into one (`applier.merge_run_logs`), so one Apply — and one Undo —
  cover the whole fixpoint. Verification runs once against the collection the
  Apply *ended* in, not each intermediate pass: a problem an early pass
  reported but a later pass repaired is never in the report. A cross-run
  cascade (a card completed here becoming a source for a neighbour) is
  therefore resolved **inside the same Apply**, never deferred.
  **Identity cascades (owner report 2026-12-29, card 1726252908976, run logs
  13:37/13:38):** a write can also change the predicate that put a card in
  scope — repairing `Expression` 強く→強い changes the card's `word_key`,
  joining same-word duplicates mined under the dictionary form that the
  first probe could neither fetch (its word-mate fetch is keyed on the
  mined spelling) nor band-reach, plus those duplicates' own neighbours.
  The floating button then legitimately re-offered the fix on the same
  card, and the second click wrote 40 rows on 11 other cards. Every word
  grouping now uses the identity the run leaves behind
  (`normalize.effective_word_key`), the bounded word-mate fetch terms on
  both spellings and reads per-root ±2-band intervals (never a min-to-max
  span; a far mate's band is fetched only when closure reaches it), and a
  user-facing Apply re-runs closure over its in-memory snapshot when a
  pass clears, adopting any newly joined cards and fetching only their
  bands/mates (Q-C12). The engine pair (furigana generator, morph
  tokenizer) is created once per Apply and shared across passes so each
  distinct sentence pays its engine round-trip once (owner report
  2026-12-29: the first regrowth form took 10s and froze Anki; this
  replaces the fresh-plan re-probe with an in-memory check and shares
  the memoized engines). Verified by
  `test_inflected_root_joins_dictionary_duplicates_in_one_apply`,
  `test_dictionary_root_joins_inflected_duplicate_in_one_apply`,
  `test_bounded_scope_records_fetch_furigana_base_word_mates`,
  `test_band_intervals_merge_near_roots_and_keep_far_mates_separate`,
  `test_bounded_scope_records_reads_each_root_band_not_the_whole_span`,
  `test_fixpoint_grows_scope_when_this_applys_writes_make_a_card_fillable`,
  `test_fixpoint_growth_reports_remaining_cards_at_the_round_bound` and
  `test_fixpoint_growth_terminates_when_nothing_grows`.
  Measured by
  `scripts/scene_audit.py` (class **F**),
  which mirrors that loop: apply the selection to a fixpoint, then re-plan it;
  **the residual must be 0**. The 2026-11-17 measurement on the newest 300
  cards is **0 rows** (it was 33 before the bold `old_value` fix and 21 before
  the applier fixpoint).
- **Q-A3 — Undo is exact and conservative.** It restores only fields still
  holding the applied value, removes only the tags the run added, and reports
  `changed since the run` instead of clobbering a later edit. Undo is itself
  idempotent.
- **Q-A4 — One collection update per note**, so Anki's own undo entry stays
  meaningful.
- **Q-A5 — Writes happen only when the host is quiescent.** The accepted rows
  are written *after* the preview dialog has closed (never inside its nested
  event loop) and, when a Browser is open, only after that Browser's editor
  has saved pending edits (`applier.run_after_editor_saved`). A lost editor
  callback is covered by an idempotent safety net, so an apply is never
  silently dropped and never written twice. This is what keeps a pending
  editor save from landing on top of the run — and away from Anki's own
  legacy-editor teardown race.
- **Q-A6 — A run is recoverable before it starts via surgical inverse logs.**
  Every run writes its undo log **before the first write**, applies in chunks,
  and then re-reads the written fields and tag sets to verify the values landed
  (`collection_io.apply_batch`, `applier.verify_writes`). A multi-pass Apply
  verifies once against the state it *ended* in (`apply_plan_to_fixpoint`), so
  an intermediate pass's problem that a later pass fixed is not reported.
  Because the JSON
  inverse log records the exact prior values and is written before SQLite is
  touched, an interrupted or crashed run is immediately reversible via Tools →
  Mining Fixer: undo last run without multi-second UI freezing or review history
  loss. A partial write is reported rather than silently accepted — but when
writes landed, the report is a quiet tooltip plus the problems in the debug
console (and, in the Reviewer, the warning chip), never a modal interrupting
the review; the modal is reserved for runs that wrote nothing (owner
decision 2026-12-15).
  Verification is scoped to the fields this Apply wrote: a pre-existing quirk
  elsewhere on the note (a media file that was already missing, an old double
  bold) is not reported as this run's failed check, so the result answers
  "was the card fixed?" instead of raising an unrelated alarm.
- **Q-A7 — The configured fields must exist on the note type.** Field names
  are checked against the live note type before any write
  (`collection_io.preflight_fields`); drift aborts the run instead of raising
  halfway through. Notes deleted mid-run are skipped and reported by
  verification, never allowed to abort the rest.
- **Q-A8 — Tags compare case-insensitively**, exactly like Anki's own tag
  matching, so a case difference can neither duplicate a tag nor produce a
  false verification problem.
- **Q-A9 — Host UI synchronization after collection writes.** Every write to
  the collection (single-preview Apply, batch-fix, undo) must immediately
  synchronize Anki's host UI and open editors
  (`collection_io.notify_collection_changed`). This:
  1. invalidates cached reviewer cards (`mw.reviewer.card.load()`) so opening
     the browser from review never loads stale card note references;
  2. triggers Anki's global reset (`mw.reset()`), synthesizing `OpChanges` to
     fire `gui_hooks.operation_did_execute` and `gui_hooks.state_did_reset`,
     alerting all webviews (legacy and Svelte) and Anki components;
  3. reloads any open Browser or EditCurrent note editor from SQLite
     (`card.note(reload=True)` → `editor.set_note(note)`) and redraws browser
     table cells (`table.redraw_cells()`).
  Without this post-write synchronization, any open or subsequently closed
  Browser flushes its stale editor contents on `closeEvent` (`saveNow()`),
  silently overwriting and reverting the applied fix to its pre-fix values
  (the author's ばあちゃん defect).
- **Q-A10 — A skipped guarded expansion never becomes unreachable.** A scene
  fill may supply a sibling's `Sentence Audio` while the paired `Sentence`
  expansion is guarded and left unchecked (the 飲食 card, 2026-11-21). The
  card then owns scene audio but still carries a fragment sentence, and the
  guard at `_scene_writes_for` would keep every later run from proposing the
  expansion. Such a card is detected by `_shared_audio_parent`: its audio
  file is byte-identical to the sibling's while its sentence is a strict
  fragment of the sibling's full block. It stays expandable, the expansion
  writes the full block with the bold retargeted to *this* card's word, and
  the following run is a no-op. Related: `_fragment_anchored_sentence`
  ignores the parent's bold markup when matching the cloze fragment, so a
  sibling bolding a different word cannot force the expansion into the
  guarded state in the first place. Measured independently of the planner by
  `scripts/scene_audit.py` class **G**, which reads post-run field values only
  and fails on a card holding a strict fragment under a sibling's audio;
  class F (residual rows == 0) cannot see this state.
- **Q-A11 — No silent abandonment under partial apply.** A guarded row is an
  explicit statement "this card needs this write, but a human must confirm
  it". If a run writes only the checked rows of the same plan, the skipped
  work is still owed: the next run must still propose every guarded field
  (or the field must now hold the intended value). Eligibility must never be
  destroyed by a write another op in the same bundle made — the 飲食 bug was
  exactly that: the audio fill removed the expansion's only trigger. Pinned
  by a metamorphic test that applies only checked writes, re-plans, and
  asserts each previously guarded field is still proposed (Q-A2's fixpoint
  gate alone is insufficient because it asks the planner to referee itself).
- **Q-A12 — The Reviewer control is an explicit Apply, never a second policy.**
  A configured card carries a control rendered only at display time
  (`gui_hooks.card_will_show`, `kind` `reviewAnswer` or `reviewQuestion`,
  `reviewer_status.render_control`); the card template and fields are never
  edited. Rules:
  - **The side follows the defect.** The same narrow plan runs when either
    side is shown (Q-A15/T87/T89): the answer side shows `Checking…` while
    it runs, then the clickable status only when that exact plan selects
    rows, otherwise nothing; the question side (`reviewQuestion`) stays
    untouched while the same plan runs, then shows a control only when the
    gate below says the card's **own front** is critically broken. After a
    click it shows any selected row (`reviewAnswer`). The front gate is: the
    bold on the mined
    word is missing, on the wrong word, or duplicated (a `bold_cloze_word` row
    adds, relocates or de-duplicates it — a second bold carrying visible text
    renders alongside the tested word, so de-duplication is a front repair
    even when the first bold is already correct, note 1735489962122; a stray
    bold wrapping only whitespace renders nothing, so stripping it behind an
    already-correct visible bold is answer-side cleanup, note 1732043821004;
    a single visible bold on a morphologically recognized inflected form of
    the mined word is already correct — the same morph oracle as the planner
    judges it when a tokenizer is available, so `磨いていた` (note
    1746128230158) stays answer-side while a duplicated visible bold still
    marks the front broken; when the stored `Sentence` has no
    `<b>`, a complete cloze trio already supplies the bold, so that card stays
    answer-side), a fragment sentence (`expand_sentence`) that changes sentence
    *material*, not one that merely inserts nonessential interjections or
    parenthesized spans (readings, speaker tags, stage directions) into an
    already correctly bold Sentence, and not
    an expansion that preserves an already correctly bold sentence (stored,
    or rendered by a complete cloze trio) at a sentence-boundary span under
    normalization — following scene lines, a backchannel or speaker line,
    line breaks, formatting-only rewrites around a complete sentence, a
    speaker tag inserted inside the stored block with only formatting-only
    rewrites beside it, and an insert-only expansion (under normalization)
    of a correctly bold sentence that ends finitely — terminal punctuation
    or a finite subtitle ending (…た, …んだ, …だ, noun-final lines), never
    a continuative fragment ending (て/で/を/に/は/が/と/へ) — whatever it
    inserts inside or around the block (a hesitation interjection inside
    the block, note 1740083446249) (judged on the containment-key diff,
    where the formatting folds away)
    are answer-side enrichment (notes 1739217195419, 1792677735046,
    1747138594429, 1735563869593, 1740083446249), a blank
    front (`fill` into `Sentence` while `Expression` is empty), or a headword
    the front shows instead of a sentence (`repair_expression` while `Sentence`
    is empty). A neighbour's repair, a back-only or cosmetic row, and a
    listening (audio-only) front never set it. `Status.front` is that gate;
    `reviewer_status.should_show_on_question` combines it with the visible
    state.
  - **Visibility is the same on both sides.** On the answer side
    `CHECKING` is visible (disabled `Checking…` button), `NEEDS` is visible
    iff the cached plan selects rows, `FIXING` and `FIXED` show
    during/after a click; `CLEAN`, `LEFT`, `LOCKED`, and `ERROR` draw
    **nothing visible**. The question side never shows `CHECKING` (the plan
    runs invisibly there and the front button appears only when a
    front-broken status lands). Hiding is presentation, not a second policy —
    the click applies the same `batch.select` rows.
  - **A status never leaks across sides.** The narrow plan status is cached
    for the card and injected into the question only when `Status.front` is
    set; the answer hook reuses the cached status/preview when the question
    hook already planned it. The clicked fix's own lifecycle
    (`FIXING` → `FIXED`/clean) is the sole override, so it updates the side
    where the click happened. The question hook starts the same narrow plan
    (T89), never a wider one.
  - **Floating, no layout space.** The chip is fixed to the bottom-right
    corner with relative units and no template-specific selector. It takes no
    layout space and does not depend on the template's own controls, so a
    template change cannot reflow the card around it.
  - **Post-click feedback stays — until the card changes under it.** A
    successful write leaves a green `Fixed ✓` on that card until the reviewer
    moves to another card **or the collection content changes**, on the side
    where the click happened (a front fix keeps its confirmation on the
    question, an answer fix on the answer). A live edit (EditCurrent or the
    Browser editor), an undo or another Apply drops the confirmation with the
    rest of the epoch's cache: the stale chip is removed from the card on
    screen at once; the next answer display re-runs the narrow plan
    (Q-A15/T87). An answer (scheduling only) does not end the confirmation.
    A failed or no-op click hides the chip and reports in the
    console/tooltip instead.
  - **Card status is derived from the exact narrow plan (T87/T89).** When
    either side is shown, `reviewer_did_show_question` /
    `reviewer_did_show_answer` starts one
    `collection_io.plan_reviewer_in_background` (at most one in flight,
    cached per epoch; the answer hook reuses the question hook's cached
    result). It reads one `window_days` band around the card (no ±2-band
    margin, no word-mate fetch) via
    `collection_io.reviewer_neighbourhood_records` and plans this card +
    its same-subtitle-line neighbours only (`expand_definition_duplicates=False`);
    the same band read also keeps any same-word recovery source
    (Q-D14 same-word containment fallback) in the local record set as a
    source, never as a target, so no extra read or word-mate fetch happens.
    The status is mapped from that plan with `_status_from_preview` /
    `reviewer_status.status_from_plan`; the answer side renders
    `Checking…` while it runs (`reviewer_status.checking`, visible and
    disabled), then shows the status only iff `batch.select` selects rows
    (label names the card and the neighbours with selected rows), or
    removes the chip otherwise. The question side renders no checking chip
    and injects the status only when `Status.front` is true. The preview is
    cached with the status and the click reuses it, so the button and the
    click are the same plan — a shown button can never be followed by
    "nothing to fix" (the 土竜 card-1730396660944 regression, 2026-12-30:
    the deleted heuristic `detect_issues` gate flagged `bold` on a card
    whose real plan had zero writes; no heuristic detector may gate the
    button). `operation_did_execute` never re-plans.
  - **Off the UI thread, and never stale.** The back-card plan and the
    click plan are the same cached preview per note for one collection epoch
    and dropped on
    `gui_hooks.operation_did_execute` when the data can change: `note`,
    `note_text`, `tag`, `notetype`, `config`, `deck_config`, or a
    deck-membership change (exactly one of `card`/`deck`). An answer reports
    `card`+`deck`+`mtime`+`study_queues` but changes only scheduling, so it
    must not drop the cache; a bare `mtime` save is not a content change
    either. The `Fixed ✓` confirmation is dropped on the same bump (the
    fixer's own Apply bumps before storing it), and while reviewing a
    dropped confirmation is withdrawn from the card on screen at once — Anki's
    own `operation_did_execute` handler can redraw the reviewer before this
    add-on's runs, so the in-place withdrawal, not the next render, is what
    stops a stale chip surviving a live edit; nothing is re-planned there
    (Q-A15). The render path likewise checks the `no-autofill` lock before
    the confirmation. A result cannot outlive the state it described, and a
    result for a card the reviewer has already left is discarded. The click
    plan runs through `collection_io.plan_reviewer_in_background` →
    `plan_reviewer_preview`, reading the same narrow
    `reviewer_neighbourhood_records` snapshot only (one `window_days` band,
    same-line neighbours only, `expand_definition_duplicates=False`, no
    word-mate fetch, no ±2-band read, no whole-deck snapshot). A card
    outside the configured deck is still added by id. Shown/clean means
    "this card and its same-line neighbours only", not a deck-wide claim;
    word siblings mined months later are invisible to the Reviewer control
    (the Browser preview stays deck-wide). This is the owner decision
    2026-12-30 (T86) after the old ±2-band + word-mate reviewer probe made
    fixes take seconds.
  - **Click = one Apply.** The click itself computes the plan (Q-A15), the
    decision is re-asserted against the live collection
    (`build_batch_decision`) and written through `apply_plan_to_fixpoint`
    (fixpoint, run log, `auto-filled` semantics). One fix runs at a time, and
    a second click writes nothing.
  - **The current side stays visible.** After a write the current side is
    re-rendered in place (`_mungeQA` + `card_will_show` +
    `_showAnswer`/`_showQuestion`, the fresh answer passed along for the later
    flip, no audio replay, no study-queue re-fetch), and the
    Browser/EditCurrent refresh still runs (Q-A9).
    `notify_collection_changed(reset=True)` is the fallback if the in-place
    path is unavailable.
  - **`no-autofill` is never written**, and the control never removes a tag.
  - **The switch is explicit.** `reviewer_control` (default true) turns the
    whole control off: no render and no back-card plan. With it on, the
    narrow back-card plan runs when the answer is shown (Q-A15/T87) and the
    click applies that exact cached plan.

- **Q-A13 — A bulk Apply is cancellable, and a cancelled Apply is still
  exact.** A synchronous bulk run on the UI thread shows Anki's own progress
  bar (`collection_io.MiningApplyProgress`, the only Qt touch) and honors its
  Cancel. Because this Anki's `ProgressManager.update` does not pump the event
  loop, the wrapper calls `mw.app.processEvents()` after each update so the
  dialog repaints and the Cancel click is delivered (the dialog is
  application-modal). The controller takes a tiny
  `update(label, value, max)` / `cancelled` protocol, so the fixpoint stays
  headless-testable; with no Anki (tests, headless tools) it is a no-op.
  - **Cancel stops between chunks, never mid-note.** The chunk loop checks
    `cancelled` after a whole 100-note chunk is written and verified, so a note
    is never half-written.
  - **The partial run is exactly reversible.** The run log is written before
    the first write and covers the whole decision; `decide_undo` restores only
    fields still holding the value this run wrote, so the unwritten tail is a
    no-op on Undo. The cancelled Apply merges its per-pass logs into one
    (`merge_run_logs`) exactly as a completed one does.
  - **A cancelled run judges nothing.** It skips the residual "press Apply
    again" check, the settled verification and the clean-run `auto-filled` tag,
    because the final plan is stale once the user stops mid-run. `BatchResult`
    reports `cancelled` (and the real written-row count, not the planned one),
    so the dialog can say "stopped — Undo reverses the partial run".
  - The cancellation is a user action, not a policy: writes already made are
    those the user saw checked, and no new dimension is introduced.
- **Q-A14 — A glance-list row opens its card firsthand, and writes nothing.**
  Clicking a row in the batch window's *What will change* or *left alone*
  lists opens that note in Anki's Browser (`collection_io.open_note_in_browser`,
  via `DialogManager.open` with a note-id search and the note's first card
  selected), so the card can be inspected before a bulk run is committed.
  The batch window is shown non-modally (``open_batch_dialog`` drives it
  with an explicit `QEventLoop`) and a row click never hides or closes
  it: an `exec()` dialog would block the Browser entirely, and hiding one
  exits its loop and closes it — hide/show parking was tried twice and
  the window was gone on the first click both times (owner reports
  2026-12-14). The Browser comes front and the batch window waits behind
  it, lists and plan state untouched. Opening
  a card never writes to the collection — the only writes are the user's own
  edits in the Browser — and Apply still re-asserts every row against the
  live collection, so an edit made while inspecting a card is guarded
  exactly like any other change since planning. The capped lists' overflow
  row (… and N more) carries no note and opens nothing; the full report
  remains the way to reach those notes.

- **Q-A15 — Nothing runs unasked, except the visible local back-card quick
  check (owner-authorised, T86).** Nothing in the add-on reads the collection
  to plan, detect, or check a card except (a) in direct response to an
  explicit learner action — clicking the Reviewer control, the
  Browser/Reviewer context-menu actions, the Tools entries, the configured
  shortcut, or the preview/batch dialogs' own buttons — or (b) the single
  **card status plan** when a configured card's question or answer side is
  shown (owner regression report 2026-12-30, T89). That check is
  deliberately narrow: one `window_days` band around the current note,
  same-subtitle-line neighbours plus same-word recovery sources only, the
  real narrow plan (`plan_reviewer_in_background` → `plan_reviewer_preview`;
  one plan in flight, cached per epoch and reused by the answer/click;
  `Checking…` is shown on the answer side only, the question side stays
  untouched until a front-broken status lands), no ±2-band margin, no
  word-mate fetch, no operation-triggered re-check, no timers/profile hooks,
  no full-deck read. **Exactness law (2026-12-30,
  T87):** the status is derived from the same plan the click reuses; the
  button is shown iff that plan selects rows, and its label names exactly
  the card and same-line neighbours with selected rows; no heuristic
  detector may gate the button (the 土竜 card-1730396660944 false "Fix this
  card → nothing to fix" incident). Everything
  else that runs unasked (card-show rendering, a rendered status bridge
  message, collection-change notifications, profile open, timers) may only
  read config, inspect the card already rendered, and maintain in-memory
  caches. Rationale (owner decisions 2026-12-30): the former per-card
  background probe (question+answer prefetch, live-edit re-probe, ±2 bands
  and word-mate fetches) occupied Anki's single collection worker for
  seconds and delayed Browser editor saves behind a "Processing…" dialog
  the learner never asked for — removed in T84; the owner then asked for a
  visible check when viewing the back card (T86), narrowed to this card +
  same-line neighbours. T87 replaces T86's heuristic detect gate with the
  exact narrow plan after the 土竜 false positive; T89 restores the
  question-side status plan (same narrow plan, no checking chip) after the
  owner reported the front button regression (card 浮かされる). Any wider
  or hidden background probe is a defect and needs the owner's explicit
  say-so. Pinned by `tests/test_addon_load.py` (both hooks registered;
  question hook requests the narrow plan and injects the front button when
  it lands; status uses `plan_reviewer_in_background`, never a heuristic
  detector or the whole-deck planner; button status derived from the exact
  plan; click reuses the cached preview; render/operation/status messages
  start no work) and `tests/test_reviewer_status.py` (`checking`
  visible/disabled) and `tests/test_background_plan.py` (one band, narrowed
  click plan, same-word source record).

## Performance & Latency

- **Q-P1 — Sub-second single-card fix latency (the 1-second wall).**
  Fixing a single card selection must complete in under 1 second end-to-end
  (interactive UI response):
  1. **No synchronous full-collection backups (`_take_backup`):** Anki's native
     `create_backup` must never be called on the interactive path; safety and
     exact reversibility are guaranteed by pre-write JSON inverse logs (Q-A6).
  2. **In-window candidate parent indexing:** `SceneParentIndex.from_parents`
     must never index 3-grams of the entire historical deck when planning a
     bounded selection; only candidate parents within
     `[t.note_id - window_ms, t.note_id + window_ms]` of targets with scene
     gaps may be indexed.
  3. **In-memory fixpoint re-planning:** Passes after the first pass in
     `apply_plan_to_fixpoint` must reuse in-memory records and update only the
     touched notes in-place, never issuing a redundant full-deck SQLite query.
  4. **Cached media existence lookups:** Media checks must query the media
     directory path once and cache file existence in memory, avoiding redundant
     Rust FFI and filesystem `stat` bursts.
  5. **Interactive re-plan is off the UI thread:** toggling the neighbour
     checkbox must do no planning on the UI thread and must not re-query the
     deck (`plan_preview(records=...)` with the snapshot captured at open).
     Planning runs through Anki's background task manager
     (`plan_preview_in_background` → `aqt.operations.QueryOp`); the pure
     `replan.ReplanQueue` coalesces a burst of toggles to at most one running
     plan plus the newest requested state, serves a state already planned
     from cache, and never displays a stale result. The table is a
     `QAbstractTableModel` reset in place (not rebuilt widgets), and the
     user's manual row check/uncheck state is model data keyed by
     `(note_id, field)`, so it survives every re-plan and off→on round trip.
     A short debounce coalesces rapid toggles before they reach the queue.
  6. **Bounded reviewer window:** reviewer status and click planning
     (`collection_io.plan_reviewer_preview`) read only one `window_days`
     note-id band around the current card and keep only that card + its
     same-subtitle-line neighbours plus any same-word recovery source from
     the same band as a non-target record (`reviewer_neighbourhood_records`,
     Q-D14) — no ±2-band margin, no word-mate fetch, no full-deck read. The
     same narrow plan runs once per shown card (question hook, reused by the
     answer hook and click) and the click reuses its cached preview
     (T87/T89). No whole-deck `build_plan` ever runs for the Reviewer.
  7. **The reading/morphology engines run only when a write is actually
     possible:** `_furigana_write_for` checks the user-context (Q-D11) and
     already-describes-the-sentence guards *before* calling the furigana
     generator, and `_bold_repair_for` skips morphological tokenization for
     a bold span already recognized verbatim. Consulting Japanese Support's
     MeCab+KaKasi pipes for every card in a whole-deck plan (measured: one
     generator call and one tokenizer call per card at 8k synthetic cards,
     made whole-deck planning take minutes) is refused. Planned writes are
     unchanged; a card needing no regeneration no longer collects a
     spurious engine-failure reason.
  8. **Long plans report progress through every phase; whole-deck
     selections skip or shrink the scope expansions:** `build_plan`
     accepts a `(label, done, total)` progress callback (every 200
     targets), threaded by `plan_preview` (which also reports "Reading
     deck", `PreparedSources` indexing, both scope expansions per 500
     selected cards, and scene-parent indexing) and
     `plan_preview_in_background` (worker-thread safe: the dialogs
     enqueue and poll it onto their status label, phase label included;
     the synchronous fallback repaints directly), so a 20k-card plan
     shows movement — and which phase is slow — instead of an endless
     "Planning…". When the selection already covers every record,
     `expand_scope_with_neighbours` and
     `expand_scope_with_definition_duplicates` return it unchanged without
     the window scan (identity semantics — nothing can be added — measured
     24.6s → 0.00s at 8k dense synthetic records); near-whole-deck
     selections scan only *unselected* candidates (selected ones are
     no-ops for the candidate branches, and selected parents are still
     collected via the parent index), measured 0.37s at 7,900/8,000
     selected on the same dense synthetic deck.
     Scoped plans also *read* boundedly (owner decision 2026-12-14):
     `plan_preview` with a selection loads ±2 time bands around the
     selection span (`deck_records_between`, the reviewer's shape) plus
     targeted word-mate fetches (`deck_records_matching_expressions`,
     ≤300 distinct expressions — a SQL LIKE superset the solver's exact
     checks then filter), instead of the whole deck for a handful of
     cards. Scene semantics are exact (the band covers the ±window
     search space twice over, for neighbours' parents); the residual
     edge is a word-mate whose stored Expression splits the word with
     markup, which the substring fetch can miss (reviewer-class
     limitation, accepted). A whole-deck selection's span covers
     everything anyway.
  9. **Engine results are cached per plan, keyed by their exact input:**
     the furigana generator (`japanese_support_furigana_generator`) and the
     morphological tokenizer (`japanese_support_morph_tokenizer`) memoize
     *successful* results per sentence/text within one plan — scene
     siblings repeat sentences, and both engines are deterministic per
     input. Failures (empty or raised results) are never cached and retry
     on the next card, exactly as an uncached call would. Measured on a
     synthetic deck with each sentence repeated 5×: 4,000 cards → 800
     engine calls instead of 4,000, planned writes unchanged. Relatedly,
     `_bold_repair_for` generates kana-mix/mixed-form candidates only when
     the cheap verbatim candidates do not already recognize the single
     bold span, and `PreparedSources.inline` carries each card's
     inline-reading detection from the snapshot build into `build_plan`.

## System

- **Q-S1 — The pure core never imports `anki`, `aqt` or PyQt** (AST-enforced).
  This is what makes the headless builder, the suite and CI possible.
- **Q-S2 — The add-on survives import.** Anything in `__init__.py` that
  raises is what users see as "add-on failed to load": the `aqt` import is
  optional, handlers import lazily, and failures print instead of throwing.
- **Q-S3 — Fully offline.** No network access, ever.
- **Q-S4 — Development tooling never writes to a live profile.** Copies and
  scratch bases only; the only writer of a real collection is the add-on,
  after Apply.
- **Q-S5 — Deterministic audit identities.** Audit notes use
  `uuid5(mb-audit:<note id>)`, so re-importing a rebuilt package updates in
  place instead of duplicating.
- **Q-S6 — No secrets** in code, config, fixtures or logs.

## Acceptance

- **Q-T1 — The golden fixture stays byte-exact.** `tests/test_golden_scene.py`
  reproduces the author's manual 診察 fix on all five fields, plus the tag
  union (`asbplayer yomitan`).
- **Q-T2 — Gates are clean.** `ruff check`, `ruff format --check` and the
  suite pass locally and on CI for the released commit.
- **Q-T3 — A new test must be able to fail.** Tests for bug fixes are verified
  to fail against the unfixed code (or the observation that made the bug
  visible is recorded in the test).
