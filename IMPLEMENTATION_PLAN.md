# Mining Fixer — Implementation Plan

Status: **shipped as v0.4.0** — the add-on installs, previews, applies and
undoes; the audit builder works headless. New work enters through the Backlog
below, never as silent scope creep inside a coding session.

## Shipped slices

- **T1 — Pure matching core + golden fixture.** `normalize`, `fieldconfig`,
  `matching`, `plan`, `report` with no Anki import; scene containment matching
  inside a hard time window with parent ranking and agreement collapsing; word
  groups by `(Expression, reading, furigana)` with provenance and junk
  filters; fills-only invariant; the two original approved replaces; the
  byte-exact golden acceptance test reproducing the author's manual 診察 fix.
- **T2 — Headless audit package builder.** `scripts/build_audit_package.py`
  clones the note type with fresh ids into a separate deck, assigns
  deterministic `uuid5` GUIDs, exports `.apkg` + Markdown report + JSON plan
  log, and purges any previous audit import from its work copy so a rebuild
  cannot ship stale notes.
- **T3 — Bold repair + tag union (`PLAN_VERSION` 2).** `bold_cloze_word`
  (tier 1: cloze body verbatim ×1; tier 2: reading-derived mixed-kana surface
  form ×1; ambiguity → warning) and `add_tags` (union of the target's and its
  contributing sources' tags, reserved tags excluded, never removes).
  Fixed the `<br>`-matches-`<b` defect that had silently disabled every
  repair.
- **T4 — Audit hygiene.** Audit notes carry the same tags as the cards they
  take values from (診察 = `asbplayer yomitan`), no bookkeeping tags at all;
  stable GUIDs make re-imports update in place; `--note-id` pins cards the
  moving "last N" window would drop.
- **T5 — Installable add-on.** Package layout (`mining_fixer/`), entry
  point with two Tools actions, `applier.py` (per-note atomicity, idempotence,
  exact undo), `collection_io.py` (collection adapter + run logs),
  `preview_dialog.py` (per-row checkboxes, not-fixable and warning tabs),
  config defaults shipped as Anki's config, dev install documented.
- **T6 — CI and docs.** `tests` workflow (ruff + suite, no Anki needed),
  actions pinned to current majors, and this documentation set.
- **T7 — Browser integration.** Right-click a selection in the Browse window →
  *preview and apply on selection*: the selection is the target set, the whole
  configured deck stays available as sources, foreign note types and stale ids
  are reported rather than dropped, and duplicates/order are handled in the
  pure `plan.scope_from_selection`. Verified end to end on a copy of the real
  collection (10 selected targets, 16 writes, exact undo; a solo child still
  sourced its parent outside the selection).
- **T9 — Source confidence (wrong-source protection).** A scene source is
  trusted only when it is unambiguous and close: divergent parent payloads
  ship unchecked (`divergent-parents`), containment matches beyond
  `scene_auto_gap_hours` ship unchecked (`far-from-source`), and a
  byte-identical sentence stays trusted regardless of distance. Batch sends
  every such note to review. On a 1,000-note selection this demoted 18 notes
  (48 rows) that would otherwise have been written from an arbitrarily chosen
  parent.
- **T10 — Bulk runs are the default experience.** A batch run ships with
  both information-preserving replaces enabled (`batch.py` defaults), the
  window shows counts and a preview report instead of a decision queue, and
  the dialog states exactly what it will do before the run.
- **T11 — Subtitle-noise repair (bulk-fix dimension 2, B7 slice 1).**
  `normalize.repair_sentence` (`strip-arrows` at line tails only — the
  owner decision of 2026-11-15 keeps `<br>` line breaks and spacing as
  mined; the audio-aligned-breaks direction is recorded in BULK_FIX.md)
  behind the opt-in `repair_sentence` op (`PLAN_VERSION` 3): skipped when
  expansion or bold already owns the `Sentence`, dropped when it would
  change the tested word's occurrence count, idempotent, on by default
  since the owner's automatic-mode decision (2026-11-16) —
  `batch_repair_sentence` with rules `strip-arrows`. Pinned
  against real deck values; the Ring 3 old → new diff on a collection copy
  is still pending.
- **T12 — Furigana regeneration (bulk-fix dimension 3, B7 slice 2).**
  `regenerate_furigana` (`PLAN_VERSION` 4) rebuilds `Sentence (furigana)`
  from the note's own post-write Sentence through the installed Japanese
  Support add-on's MeCab/Kakasi reading (`reading.mecab.reading` — the
  same engine its `regenerateReading` uses, which itself refuses non-empty
  destinations; entry points re-verified 2026-11-15). Bridge:
  `collection_io.japanese_support_furigana_generator` (lazy, `None`
  headless). Guards (Q-D11): generated from the sentence the plan leaves
  behind (repair precedes furigana, one plan), defers to a queued scene
  fill of the field, `furigana-generation-failed` on an empty result or a
  raised engine error, `furigana-base-mismatch` when the ruby's base text
  no longer carries the sentence (pure
  `normalize.furigana_base_matches`), one unavailable-engine warning per
  run, on by default since the owner's automatic-mode decision
  (2026-11-16; `batch_regenerate_furigana`). Ring 3
  battery pending (curated per-class cards, TEST_STRATEGY.md).
- **T8 — Batch mode for hundreds/thousands of notes.** A counts-only dialog
  with a lossless-by-default policy (`batch.py`), opt-in Sentence/Source
  tiers, note- and group-atomic selection, and a review shortlist instead of
  a thousand checkboxes. The run itself: undo log written before the first write, chunked apply, post-write
  verification, and a dry-run report. Hardening shipped with it: distinct
  note rows (a note with several cards appeared twice), case-insensitive tag
  handling, unique undo-log names, field preflight, per-note write failures
  reported instead of aborting, and a log-first single-run path. Verified on
  1000 real notes: 2.2 s plan, 1.5 s apply, verification clean, 793 untouched
  notes byte-identical, re-run a no-op, undo exact. The report is now
  **viewed inside Anki** (2026-11-16; the file became an optional copy in the
  viewer), and the window gained a per-dimension breakdown line plus a capped
  glance list of the planned changes (`report.change_lines`), so a run's
  soundness is checkable without leaving the dialog or drowning in rows.
- **T38 — Dialogs read at a glance (display-only UI pass).** The preview table
  became four columns — ✓, card, **what changes**, **safety** — with action
  phrases instead of raw field values; the exact before → after values moved
  to tooltips and the detail pane. A `N cards · M changes` headline replaced
  the wall-of-text header, and empty tabs hide. The batch window shows its
  changes list immediately (no toggle) behind a `Fix N cards` button; success
  feedback is a tooltip, problems open a five-line dialog. Planning, apply and
  undo are unchanged. **Owner verdict (2026-11-29): rejected as unreadable —
  see issue #31; the next attempt renders the card before → after instead of
  describing fields.**

## Slice map

| Slice | Verified by |
|---|---|
| T1 | Ring 1 golden fixture; `test_matching.py`, `test_plan.py` |
| T2 | Round-trip import of the built `.apkg` (Ring 3) |
| T3 | `test_bold_repair_*`, `test_add_tags_*`; 鬱病 verified end to end |
| T4 | `test_golden_scene.py` tag assertion; apkg tag census |
| T5 | `tests/test_applier.py`, `test_addon_load.py`, Ring 3 apply + undo |
| T6 | Green CI on every push |
| T7 | `test_scope_from_selection_*`, `test_browser_context_menu_*`; Ring 3 selection run |
| T8 | `test_batch.py`, `test_invariants.py` (Hypothesis), `test_report_summary.py` (glimpse); Ring 3 1000-note run |
| T9 | `test_divergent_scene_sources_*`, `test_a_far_scene_source_*`, `test_an_identical_sentence_*`; Ring 3 demotion count |
| T10 | `test_batch.py` (defaults), `tests/test_report_summary.py` (readable preview); Ring 3 run |
| T11 | `test_normalize.py` (repair rules), `test_plan.py` (guards, exclusivity), `test_batch.py` (tier), `test_report_summary.py`; Ring 3 diff pending |
| T12 | `test_normalize.py` (base-text guard), `test_plan.py` (guards, ordering, exclusivity, engine failures), `test_batch.py` (tier), `test_report_summary.py`; Ring 3 battery pending |
| T13 | superseded 2026-11-16 (picker built, then removed at the owner's request); `test_plan.py` keeps the `batch_scene_propagation` gate |
| T14 | `test_plan.py` (expression tier, word-like gate, listening predicate incl. the Frequency exception); Ring 3 battery pending |
| T15 | `test_normalize.py` (`furigana_base`), `test_plan.py` (rewrite + every Q-D12 guard), `test_batch.py` (on-by-default tier with its opt-out key); real card 1736973220751; Ring 3 pending |
| T16 | `test_plan.py` (word-mined fragment completed to the scene block; a card that owns its audio is left alone; a stale fragment ruby regenerated or demoted; a dictionary word recording refused); real card 正道; Ring 3 pending |
| T17 | `test_matching.py` (Hypothesis property test: `SceneParentIndex` matches linear scan under arbitrary timelines and windows), `test_normalize.py` (Hypothesis test: `kana_fold` translation table matches codepoint spec); benchmark verified |
| T18 | `tests/test_plan.py` (note 1793112599834 とんでもない: bold delimiter trimming on repeated words, HTML entities &gt;/&lt;, markup-only verification, second-run idempotence) |
| T19 | `tests/test_plan.py` (Issue #1 notes 淀む, 日差し: inflected and alternate-kanji bold recognition via `morph_tokenizer`, unambiguous inflected bold placement `読む` → `<b>読め</b>`, ambiguity refusal, clause safety, `batch_bold_inflected` config toggle) |
| T20 | `tests/test_packaging.py` (archive structure, content completeness, dev-artefact exclusion, version consistency) |
| T21 | `tests/test_report_summary.py` (static badge lookup, dynamic badge patterns, unknown-badge fallback, exhaustive badge coverage) |
| T22 | `test_normalize.py` (`test_repair_strips_stray_horizontal_bars`), `test_plan.py` (Sentence-field-only strip, shipped default) |
| T23 | reverted 2026-11-21; the deck evidence is in B8/B11 |
| T24 | `test_normalize.py` (`test_repair_strips_nbsp_entities_and_unicode_nbsp`), `test_plan.py` (`test_a_stray_nbsp_is_stripped_from_the_sentence`, `test_strip_nbsp_is_on_by_default_in_the_shipped_config`); `config.json` shipped default |
| T25 | `test_plan.py` (`test_empty_reading_filled_from_own_furigana`), `test_report_summary.py` (`reading-derived-from-furigana` badge coverage) |
| T26 | `test_plan.py` (`test_bold_repair_skips_the_shell_only_definition_listening_shape`); closes B11 |
| T27 | `test_plan.py` (`test_regeneration_protects_user_authored_ruby_context`); QUALITY Q-D11 user-context protection |
| T28 | `test_plan.py` (`test_scene_fill_empty_source`), `test_report_summary.py` (`fills-empty-source` badge coverage) |
| T31 | `test_plan.py` (`test_expansion_inherits_hand_corrected_sentence_when_cloze_body_empty`), `test_report_summary.py` (`bold-retargeted-to-expression` badge coverage); closes #10 |
| T32 | `tests/test_addon_load.py` (shortcuts, reviewer action), `tests/test_notify_collection_changed.py` (multi-card editor sync) |
| T33 | `test_plan.py` (`test_bold_repair_covers_full_inflected_verb_not_bare_stem`); closes #11 |
| T34 | `test_normalize.py` (`test_normalize_parens_*`), `test_plan.py` (Sentence-field-only scope, shipped default); issue #16 |
| T35 | `test_plan.py` (`test_expansion_anchors_on_inflected_verb_surface_issue_15`, `test_bold_repair_covers_nominalized_adjective_span`); closes #15, #17 |
| T37 | `tests/test_reviewer_status.py` (status mapping, HTML escaping, bridge parsing), `tests/test_addon_load.py` (hook registration, `reviewAnswer` rendering, locked state, bridge routing), `tests/test_notify_collection_changed.py` (reset/reload flags); live-GUI pass is Ring 3 |
| T38 | `tests/test_preview_model.py` (4-column model, `ready`/`review:` safety, tooltip provenance), `tests/test_report_summary.py` (`change_summary`, `safety_label`, `op_breakdown`), `tests/test_reviewer_status.py` (detail wording); live-GUI pass is Ring 3 |
| T39 | `tests/test_settings_model.py` (key coverage, coercion, validation, JSON round-trip, merge), `tests/test_addon_load.py` (Tools settings action); live window is Ring 3 |

- **T13 — Dimension picker in the batch window (B7) — superseded.** Built
  on 2026-11-16 with three checkboxes (scene / arrows / furigana) and pure
  overlay helpers (`batch.dimension_flags`, `batch.cfg_for_dimensions`),
  then removed the same day: the owner's decision is **automatic mode** —
  "I want the app to fix things on its own... no boxes, reduce useless
  friction". The window now has no options; every configured dimension
  runs in one pass (`batch.default_ops`, all on by default), and the
  `batch_*` config keys are the escape hatch. The scene-propagation gate
  (`build_plan` honours `batch_scene_propagation`) stays and is tested.
- **T14 — Bold from expression (B8 slice 1).** `plan._bold_repair_for`
  gained a verbatim-Expression tier (`bold-added-to-expression` badge)
  for cards whose `cloze-body` is missing or junk, the word-like gate
  (`plan._expression_is_word_like`: no whitespace/punctuation, at most 10
  characters — clause-like Expressions reported as
  `expression-not-word-like`, never bolded; over-long words skipped
  conservatively) applied to both expression-derived tiers, and the
  template's listening predicate (`plan.is_listening_front`: tag + usable
  audio, or no Definition/Extended definition/Frequency with Sentence
  Audio — Frequency-without-glosses stays repaired). Inflected matching
  stays open (BULK_FIX slice 8; 278 census cards). Ring 3 battery
  pending.
- **T15 — Expression spelling repair, self-oracled variant (BULK_FIX
  slice 4, F2; `PLAN_VERSION` 5).** The owner's ひと握り card
  (1736973220751) was reported "already complete" while its Expression
  kept the subtitle's surface form — its own `furigana` field records the
  dictionary form (`一握[ひとにぎ]り`). Op `repair_expression`
  (`plan._expression_repair_for`): rewrite the Expression to the furigana
  base when the furigana is well-formed, `reading_from_furigana` equals
  the normalized `reading` field, the base differs from the Expression,
  and passes the word-like gate. Supports kanji completions
  (ひと握り → 一握り) and inflection normalizations to dictionary headword
  (倍にして → 倍にする, 決まってる → 決まる; owner decision 2026-11-18, closing Issue #5),
  including kana-only inflected verbs when injected morphological tokenization
  proves the dictionary lemma (くたばって → くたばる; note 1744752396377).
  Substitutions and kanji-dropping kana preferences stay refused; deferred while
  word-level writes are queued (F2 risk 4: the rewrite must not land in
  the same run as fills sourced from the old spelling's word group). On
  by default under the owner's automatic-mode decision ("I want things
  to be easy", 2026-11-16); `batch_repair_expression` is the escape
  hatch, badges `expression-repaired-from-furigana` and `expression-normalized-to-lemma`,
  old spelling in the run log (Q-D7), reasons `expression-repair-reading-mismatch`,
  `expression-repair-no-kanji-form`, `expression-not-word-like` and
  `expression-repair-not-a-kanji-completion` in the left-alone report.
  The dictionary seam for furigana-less kana Expressions stays future (F2).
- **T16 — Scene completion from the missing audio (Q-D16).** The owner's
  正道 card (1770544325713) kept its two-line word fragment while a run
  filled the sibling 出来's 14.8 s nine-line scene clip: the completion
  guard required `cloze-*` to reconstruct the card's `Sentence`, which a
  word-mined card never satisfies (its `cloze-*` holds only the tested
  word), so the block was refused. `plan._scene_writes_for` now completes
  any card that is still missing its `Sentence Audio` to the parent's whole
  block — the scene matcher already proved the fragment is *contained* in
  it, so nothing is lost (`fragment-kept-in-scene`). The `already_complete`
  convergence guard is replaced by the audio condition: the run fills the
  audio, so the next run sees a card that owns its scene and leaves the
  sentence alone (one run fixes a card, a second is a no-op). A card whose
  `Sentence Audio` is a dictionary pack's word recording (`yomitan_audio…`)
  is still refused as a scene source; `jidoujisho-…` is not such a marker
  (it is Jidoujisho's video-player clip export — all 683 such files in the
  deck appear only in `Sentence Audio`, never in `Word Audio`), so
  `matching.is_word_media` no longer lists it. When the parent lacks ruby
  and the child has a fragment one, the completion ships checked with
  `ruby-will-be-regenerated` if the furigana tier has an engine, and
  unchecked (`stale-fragment-furigana-risk`) otherwise.
- **T17 — Scene parent indexing and fast kana normalization.**
  `matching.SceneParentIndex` pre-sorts the audio-bearing parent timeline once
  per plan and builds a 3-gram inverted index over normalized parent sentences,
  intersecting the rarest 3-character posting list with the `[lo, hi)` timestamp
  bounds via binary search. Mathematically identical to brute-force linear window
  scans (proven by Hypothesis property tests) while yielding a 275× speedup on
  dense 4,000-note benchmarks (0.077 s vs 21.15 s). Replaced `normalize.kana_fold`
  per-character generator with a precomputed `str.maketrans` table (~25× faster),
  vectorized consensus counting in `matching.best_word_source` with
  `collections.Counter` ($O(K)$ vs $O(K^2)$), and cached normalized sentence lookups
  in `plan.build_plan` and `matching.rank_scene_parents`.
- **T18 — Punctuation-wrapped bold trimming (Issue #2).**
  `plan._trim_bold_punctuation` moves outer non-word punctuation and escaped
  entities (`>`, `<`, `&gt;`, `&lt;`, quotes, brackets, Japanese punctuation)
  outside existing `<b>...</b>` spans when the trimmed core matches a recognized
  spelling of the card's word. Preserves the chosen occurrence on repeated-word
  sentences (note 1793112599834 とんでもない: `<b>とんでもない></b>大物か...`
  → `<b>とんでもない</b>>大物か...`), verified strictly markup-only
  (`strip_renderable(new) == strip_renderable(old)`), badge
  `bold-trimmed-punctuation`, with second-run idempotence.
- **T19 — Offline morphological bolding via MeCab (Issue #1, Backlog B10).**
  Pure `MorphToken` dataclass in `normalize.py` and optional injected seam
  `morph_tokenizer` in `plan.build_plan` (keeping the core pure Python).
  Recognizes existing inflected and alternate-kanji bold spans (note 1793400721969
  淀む: `よどん`, note 1792501126791 日差し: `日射し`) as valid bold instead of
  treating them as foreign or missing. Adds Tier 5 bold placement for unbolded
  sentences: when `batch_bold_inflected` is true (shipped on by default in
  `config.json`), tokenizes the sentence and bolds exactly-one matching inflected
  content token (`読む` → `<b>読め</b>`) with badge `bold-added-to-inflected-form`.
  Ambiguity is refused and reported; listening cards and clause-like expressions
  are skipped. Bridged to Japanese Support's bundled offline MeCab binary in
  `collection_io.japanese_support_morph_tokenizer`.
- **T20 — Packaging script and release workflow (Backlog B3 partial).**
  `scripts/build_ankiaddon.py` builds a `.ankiaddon` zip (ZIP_DEFLATED) from
  `mining_fixer/` with the add-on's flat layout at the zip root (`manifest.json`
  and `__init__.py` at top level). Excludes `meta.json`, `user_files/`,
  `__pycache__/`, `*.pyc`, and dotfiles. `.github/workflows/release.yml`
  triggers on `v*` tag push: runs the full test gate (ruff + pyright + pytest),
  builds the archive, and creates a GitHub Release with the `.ankiaddon`
  attached. `tests/test_packaging.py` verifies archive structure, content
  completeness, dev-artefact exclusion, and version consistency between
  `manifest.json` and `pyproject.toml`.
- **T21 — Badge explanations, tooltips, and filter bar (Backlog B5).**
  `report.badge_explanation` maps every static and dynamic badge to a
  human-readable sentence (44 static badges across bold, scene, source
  confidence, furigana, sentence, expression, glossary, tags, and repair
  rules; four dynamic patterns: `source-note:*`, `N-siblings-agree`,
  `added-gap:*`, `expanded-*`). `report.guard_reason` provides plain-language
  tooltips on the preview table's check column explaining why a row is
  checked by default or which safety guard / configuration held it back.
  The preview dialog features badge tooltips on the badges column,
  guard-reason tooltips on the check column with dynamic manual-override
  tracking, per-badge explanations in the detail pane, and a `QLineEdit`
  filter bar above the table (filters rows by expression, field, badge, or
  change summary, case-insensitive).
- **T22 — Stray-dash strip in Sentences (owner report 2026-11-20).** The
  Mining cards' Sentences carried the stray horizontal bar (U+2015) — the
  owner's report of the character being present. `normalize.repair_sentence`
  gained the `strip-dash` rule (added to `REPAIR_RULES`; the shipped
  `config.json` ships it — automatic mode), and the write is the existing
  `repair_sentence` op (`OP_REPAIR_SENTENCE`): checked, badge
  `strip-dash`, guarded by the tested-word occurrence guard (Q-D10). The
  strip is **Sentence-field-only**: `plan._ruby_repair_rules` (with
  `normalize.RUBY_EXCLUDED_RULES`) filters the rule out of the ruby
  ("Sentence (furigana)") repairs — the owner asked for the strip "only
  inside the sentence field, not everywhere" — so the ruby, the Definition
  and every other field keep the bar. Pinned in `test_normalize.py`
  (`test_repair_strips_stray_horizontal_bars`) and `test_plan.py`
  (`test_a_stray_dash_is_stripped_from_the_sentence_field_only`,
  `test_strip_dash_is_on_by_default_in_the_shipped_config`);
  `test_real_cards.py`'s CFG mirrors the new shipped default.
- **T23 — MeCab word-vs-clause oracle (tried, reverted).** Built on
  2026-11-21 and reverted the same day on deck evidence. The token-count
  oracle (`_tokens_are_word_like`, wired into the bold tiers that place a
  new bold) refused legitimate compound verbs and dictionary expressions —
  響き渡る, いろいろあって, 諦めてなかった — while every full-sentence
  Expression in the configured deck was a listening placeholder whose card
  should be skipped as listening (B11). The change therefore suppressed
  correct bolds and fixed no real card; the punctuation/ending/length gate
  is restored. The attempt is recorded so it is not repeated without new
  evidence.
- **T24 — Non-breaking space strip (`strip-nbsp`, owner report 2026-11-21).**
  The deck census revealed `&nbsp;` and `\u00a0` in 8,550 notes across fields
  (and in 316 Sentence fields), dumped by web/subtitle mining. Added `strip-nbsp`
  rule to `normalize.repair_sentence`: converts to a single ASCII space between
  Latin/digit tokens, strips when adjacent to CJK or Japanese punctuation. Unlike
  `strip-dash`, applies to both `Sentence` and its ruby `Sentence (furigana)`
  (not excluded by `RUBY_EXCLUDED_RULES`). On by default in `config.json`.
  Pinned in `test_normalize.py` and `test_plan.py`.
- **T25 — Self-oracled reading fill from furigana (owner report 2026-11-21).**
  The deck census identified 1,577 cards with an empty `reading` field and
  non-empty `furigana`. In solitary cards (orphan mines, books, single scenes),
  `best_word_source` has no sibling to copy from. Added `_self_reading_write`:
  when `reading` is empty and no sibling fills it, `reading_from_furigana`
  derives the kana reading directly from the note's own `furigana` field
  (`OP_FILL`, badge `reading-derived-from-furigana`, self-oracled). Resolves
  1,507 real cards in the deck with 100% precision. Pinned in `test_plan.py`.
- **T29 — Skipped sentence expansion stays reachable (Issue #6, owner report
  2026-11-21).** The 飲食 card's sibling bolds `無銭` inside the fragment and
  the tested word `飲食` occurs twice in the scene block, so
  `_fragment_anchored_sentence` could not match the cloze fragment and the
  expansion shipped guarded. The checked audio fill landed, the guarded
  expansion did not, and the `Sentence Audio` guard then made every later run
  report `nothing-to-fill`. The helper now ignores parent bold markup when
  matching, and `_shared_audio_parent` keeps a card expandable when its audio
  is byte-identical to a sibling's but its sentence is still a strict fragment
  of that sibling's block (QUALITY Q-A10). Pinned in `test_plan.py` by
  `test_expansion_is_checked_when_parent_bolds_a_different_word`,
  `test_skipped_expansion_is_recovered_on_the_next_run`, and the updated
  `test_expansion_uses_the_fragment_when_anchor_not_unique`.
- **T30 — Independent audit referee and partial-apply invariant (follow-up to
  T29).** Class F re-plans to check convergence, which let the 飲食 card pass
  with zero residual rows because the planner had gone blind. `scene_audit.py`
  now has class G: `_fragment_under_shared_audio` inspects post-run field
  values directly (no `build_plan` import) and reports a card holding a strict
  fragment of a sibling's sentence under that sibling's audio. QUALITY Q-A11
  generalizes T29 into "no silent abandonment under partial apply", pinned by
  a metamorphic test that applies only checked writes and re-plans. The
  adversarial shapes (foreign bold, post-partial-apply) are canonical fixtures
  in `test_golden_scene.py` instead of inline test data.
- **T31 — Scene expansion anchor fallback to Expression (Issue #10).** When
  a card stores no `cloze-*` (word-mined style), `_expansion_anchor` falls back
  to `candidate.get("Expression")` and placeable bold candidates when unique
  in the parent sentence. Retargets parent bold to the child's word with
  badge `bold-retargeted-to-expression`, allowing word-mined cards to inherit
  hand-corrected scene blocks (e.g. note 1737313493933 不能 inheriting from
  1737313442998 戦闘不能). Closes Issue #10. Bumped `PLAN_VERSION` to 7.
- **T32 — Daily UX ergonomics (tooltips, shortcuts, multi-card sync).**
  Replaces the blocking modal success message with a transient Anki `tooltip`
  in both preview and batch flows (`preview_dialog.py`, `batch_dialog.py`). Adds
  keyboard shortcut support (default `Ctrl+Alt+F`, configurable or disableable via
  `"shortcut_fix"` in `config.json`) to batch-fix selection in the Browser and
  fix the active card in the Reviewer (`Mining Fixer: fix current card`)
  without switching windows. Hardens multi-selection Browser
  editor synchronization in `notify_collection_changed` so that applying fixes to
  multiple cards reloads the active editor note and prevents stale `saveNow()`
  overwrites on Browser close (Q-A9). Pinned in `test_addon_load.py` and
  `test_notify_collection_changed.py`.
- **T34 — Sentence speaker-paren style (issue #16, owner report 2026-11-25).**
  The Sentence field carried generic (half-width) speaker parens (`(葉子)`) where
  the Japanese style (`（葉子）`) is wanted. `normalize.repair_sentence` gained
  the `normalize-parens` rule (added to `REPAIR_RULES`; the shipped
  `config.json` ships it — automatic mode), rewriting speaker/stage tags (short
  parenthesised names, the repo's speaker-paren notion) to full-width `（name）`;
  pairs that are not speaker tags (longer than 16 chars, nested or unbalanced)
  stay as mined. The write is the existing `repair_sentence` op
  (`OP_REPAIR_SENTENCE`): checked, badge `normalize-parens`, guarded by the
  tested-word occurrence guard (Q-D10). Pinned in `test_normalize.py`
  (`test_normalize_parens_*`) and `test_plan.py` (Sentence-field-only scope
  and the shipped default).

- **T35 — Inflected expansion anchors and nominalized adjective bolding (issues #15, #17).**
  `_expansion_anchor` now uses in-context morphological token matching (`_matches_morph_token`)
  and suffix consumption (`_consume_inflected_span`) instead of isolating tokens and stripping
  context. This allows word-mined cards to anchor expansions on inflected verbs (e.g. `夢見る`
  anchoring on `夢見た`, issue #15) and nominalized adjectives (`愚かしい` anchoring on `愚かしさ`,
  issue #17), shipping both the expansion and `Sentence Audio` checked as a unit (Q-D16).
  In addition, `_bold_repair_for` and `_is_morph_match` now consume nominalizing adjective
  suffixes (`さ`, `み`, `げ`), bolding the full word (`<b>愚かしさ</b>`) and rejecting bare stems
  (`<b>愚かし</b>`). Closes issues #15 and #17.
- **T36 — Inline subtitle readings and same-line scope propagation (issues #9,
  #20; `PLAN_VERSION` 9).** The reported defect was that fixing one card left
  its scene neighbours untouched; the investigation found the scope cap
  (Q-C6) *and* four pipeline defects, all fixed here.
  - **Scope (B12).** `plan.expand_scope_with_neighbours` widens the target set
    to the selection's same-subtitle-line neighbours — shared non-word
    `Sentence Audio`, a contained unenriched fragment, and a fragment's scene
    parent (and that parent's own line siblings) — inside `±window_days`,
    excluding `optout_tag` notes. `collection_io.plan_preview` applies it when
    `fix_neighbours` is on (default), names the added cards in the scope label
    and badges every propagated row `scene-neighbour`; both dialogs carry the
    "Also fix the other cards mined from the same subtitle line" checkbox and
    re-plan on toggle (the preview is the truth, Q-C4). Later passes of one
    Apply re-plan the *same* scope with the expansion off, so the target set
    never drifts. `applied_tag` now means "the add-on is finished with this
    card": `apply_plan_to_fixpoint` writes it last, only for notes that ended
    with no residual row, no guarded row, no reason and nothing declined
    (Q-C11).
  - **Root cause 2 — containment broke on the annotation.** The scene key is
    now computed on the annotation-free sentence (`build_plan` pre-seeds the
    normalization cache), so a card whose parent still reads
    `本町(ほんちゅう)` is contained in that parent's block and the scene is
    found at all.
  - **Root cause 4 — the ruby-preservation guard.** `_furigana_write_for` grew
    `allow_override`: an inline-reading fix *must* rebuild the ruby even when
    the current value already describes the sentence (otherwise the strip was
    rolled back and nothing happened), and a regenerated value identical to
    the field is never written.
  - **The override ran against the wrong text.** The span merge received the
    raw sentence instead of the written one; it now receives the post-write
    Sentence and rolls back only its own strip when it cannot align.
  - **MeCab's spacing split the annotated name.** `override_furigana_reading`
    matches the base across the engine's spaces
    (`炭[たん] 治郎[じろう]` → `炭治郎[たんじろう]`), refuses to cut inside one
    engine reading, and keeps every other span byte-identical. Measured on the
    configured deck: **309 of 315** inline-reading cards now fix in one pass
    (the other six are reported: four compound tokens the engine keeps whole,
    two truncated-`cloze-body` cards whose anchor guard holds).
  - **The detector missed the bolded shape.** The subtitle bolds the word it
    annotates (`<b>槍</b>(やり)`); the detector now tolerates exactly the
    deck's `<b>` markup between the run and its annotation (kept), accepts
    full-width parens, and refuses a one-kanji run (a truncated name fragment
    in this deck: `浦(みうら)` from 三浦).
  - **Ordering.** Bold, scene expansion and the inline strip now share one
    `Sentence` write instead of deferring each other across passes, and the
    bold path's own repair rules keep the tested-word occurrence guard.
  - Pinned by `tests/test_normalize.py`, `tests/test_plan.py`,
    `tests/test_apply_fixpoint.py` and the badge-coverage list in
    `tests/test_report_summary.py`; every new test was run against the
    pre-fix tree and fails there.
  - **Toggle performance follow-up.** Ticking the checkbox re-planned through
    a full deck read and rebuilt the dialog body, discarding manual row
    choices. Both dialogs now re-plan with the records captured at open
    (`plan_preview(records=...)`), update the preview table in place, keep
    user check/uncheck overrides keyed by `(note_id, field)`, debounce rapid
    toggles (120 ms) and show a wait cursor. `expand_scope_with_neighbours`
    caches each note's parsed scene audio instead of re-parsing it per
    (selected, candidate) pair. Measured on a synthetic 17 k-note deck
    (pure planner, no Anki): 100-target re-plan 900 ms → 322 ms cold,
    771 ms → 252 ms with cached records; 30 targets 475 ms → 251 ms cold,
    355 ms → 171 ms cached; the remaining single-target ~140 ms is
    `build_plan`'s word index. Pinned by the existing neighbour-expansion
    tests and `tests/test_apply_fixpoint.py`'s in-memory re-plan test.
  - **Off-thread toggle follow-up (2026-11-27).** The synchronous planner
    still spent ~170–250 ms on the UI thread per toggle, so the checkbox could
    visibly freeze. Planning now runs through Anki's background task manager
    (`collection_io.plan_preview_in_background` → `aqt.operations.QueryOp`);
    the click only updates the config, disables Apply and starts the 120 ms
    debounce timer. The pure `replan.ReplanQueue` coalesces a burst to one
    running plan plus the newest state, caches every finished state so toggling
    back is immediate, and never displays a stale result. The preview table is
    a `QAbstractTableModel` behind a `QSortFilterProxyModel`, so adopting a
    plan is a model reset rather than widget construction, and manual ticks
    live in the model keyed by `(note_id, field)`. A synchronous fallback keeps
    older hosts working when the task manager is unavailable. Pinned by
    `tests/test_replan.py`, `tests/test_background_plan.py` and
    `tests/test_preview_model.py`.
- **T37 — Reviewer answer-side control (issue #24).** The back of a configured
  card now carries a small control, injected at render time via
  `gui_hooks.card_will_show` (`kind == "reviewAnswer"`) — never a template or
  field edit. It floats in the reviewer's bottom-right corner (fixed position,
  relative units, no template-specific selector), so it takes no layout space
  and does not depend on the template's structure. Its status is the real plan
  (`collection_io.plan_preview` + `batch.select`), planned off-thread while the
  question is on screen and cached per note for one collection epoch, so a
  result cannot outlive the state it described. The control is **hidden unless
  actionable**: it appears for `NEEDS` (the plan selects rows for the card or
  its same-line neighbours), `FIXING`, and `FIXED`; clean, no-source, guarded,
  locked, checking and error states draw nothing visible (a hidden placeholder
  exists only while the plan is checked, then is replaced or removed). A
  successful click leaves
  **Fixed ✓** on that card until the reviewer moves on; the next card starts
  hidden unless it needs work. A click reuses the status plan (Q-P1),
  re-asserts it against the live collection (`build_batch_decision`) and
  applies it through `apply_plan_to_fixpoint` (fixpoint, run log, `auto-filled`);
  one fix runs at a time, and a second click writes nothing. After the write
  the answer is re-rendered in place (`_mungeQA` + `card_will_show` +
  `_showAnswer`, no audio replay, no study-queue re-fetch), with
  `notify_collection_changed(reset=True)` as the fallback; the Browser /
  EditCurrent refresh still runs (Q-A9, `notify_collection_changed(reset=...,
  reload_reviewer=...)`). The MeCab tokenizer is cached per support directory
  behind one lock so a per-card probe cannot leak a process. Pure state and
  HTML live in `reviewer_status.py`; the Anki wiring stays in `__init__.py`, so
  the layer boundary is unchanged. `reviewer_control` (default true) remains
  the on/off key; the settings window (T39, issue #27) exposes it. Pinned by
  `tests/test_reviewer_status.py`,
  `tests/test_addon_load.py` (hook registration, hidden clean/locked
  states, fixed feedback, bridge routing) and
  `tests/test_notify_collection_changed.py` (the reset/reload flags); the
  live-GUI pass is a Ring 3 manual step (`TEST_STRATEGY.md`).
- **T38 — Dialogs read at a glance (display-only UI pass).** The preview's
  raw field-value table became four columns — ✓, card, **what changes**,
  **safety** — where the change column is an action phrase (`full scene
  sentence: …`, `tags: + asbplayer yomitan`, `scene audio: a.webm`,
  `bold the tested word`, `clean: arrows, speaker lines`,
  `expression: ひと握り → 一握り`) and safety is `ready`,
  `review: <short reason>` or `off in settings`. The exact before → after
  values, the source note and the badge explanations moved to the row
  tooltips and the detail pane, so no information was dropped. A headline
  (`N cards · M changes`) plus a muted subline (guarded, already complete,
  left alone, warnings) replaced the wall-of-text header; the **Not fixable**
  and **Warnings** tabs hide when empty. The batch window shows its headline
  and the full **What will change** list immediately (no toggle), collapses
  only the left-alone list, and its primary button is `Fix N cards`. Success
  feedback is a one-line tooltip; problems (or cards that changed since
  planning) open a dialog capped at five lines. The reviewer chip's detail
  says `1 change · 1 neighbour`, not `write(s)`. The shared vocabulary lives
  in `report.py` (`change_summary`, `safety_label`, `op_breakdown`,
  `OP_NOUNS`) so the dialogs and their tests use one source. Planning, apply
  and undo semantics are untouched; menu labels are unchanged.
  **Owner verdict (2026-11-29): rejected.** The result still reads as
  gibberish and never shows what the card will look like after the fix;
  strings generated from a `PlannedWrite` describe the plan, not the card.
  The next attempt must render the card's before → after (sentence with
  furigana/bold, playable audio, thumbnail, highlighted changed span) and
  group changes per card — tracked in issue #31.
- **T39 — Settings window (issue #27).** Tools → "Mining Fixer: settings..."
  opens one scrollable form over the existing config keys. Pure
  `settings_model.py` owns the groups, labels, packaged defaults, friendly
  coercion, validation and the merge; `settings_dialog.py` builds the Qt
  widgets and writes the full config through `mw.addonManager.writeConfig`.
  The form covers the reviewer control, the nine fixing dimensions, the seven
  sentence-repair rules, preview policy, matching scope, tags and the
  shortcut. The six structural field-name lists stay in an Advanced JSON box,
  so every packaged key remains reachable without Anki's raw editor.
  `build_config` preserves unknown keys; "Restore defaults" loads the
  packaged values into the form but only Save writes them. `settings_dialog.py`
  joins the Anki-facing module list (AGENTS.md rule 4,
  `tests/test_layer_boundary.py`). The registry is data-driven: `Setting.kind`
  is one of `bool`, `int`, `str`, `choice`, `multi`; the dialog renders every
  kind generically, and the sentence-repair rules are a normal `multi` setting
  rather than a special dialog box. A future feature registers its key by
  adding a `Setting` — or an `ADVANCED_KEYS` entry for a structural field-name
  list — to `settings_model.py`; the coverage test fails until it does, and
  `SUPPORTED_KINDS` plus the kind test gate a genuinely new widget kind.
  Pinned by `tests/test_settings_model.py`
  (key coverage, kind support, coercion, validation, JSON round-trip, merge)
  and `tests/test_addon_load.py` (the Tools entry fires the opener); the live
  window is a Ring 3 manual pass.

- **T44 — Repeated tested word bolds first occurrence (Q-D3 owner change
  2026-12-06, `PLAN_VERSION` 13).** Bold repair no longer treats multiple
  occurrences of the **same chosen candidate** as `cloze-word-ambiguous`.
  General rule, not a per-card patch: choose a **unique candidate word** by
  existing tier precedence (cloze-body → Expression verbatim → mixed-kana
  surface → reading → kana-mix → inflected/alternate-kanji, still never
  bolding clause-like/word-unlike Expressions or listening fronts); then,
  after subtitle-noise repair (and preserving tested-word count), **bold the
  first safe occurrence in reading order**, markup-only
  (`strip_renderable(new) == strip_renderable(cleaned_old)`), preserving
  occurrences safely outside HTML markup, ending with **exactly one bold**.
  **Several distinct candidates** remain `cloze-word-ambiguous`; unsafe
  occurrences and complex/non-simple bold markup stay refused; no note data
  is invented; a deterministic tie-break, not proof the first occurrence is
  the studied one. QUALITY Q-D3/Q-C1 updated. `_wrap_first_occurrence`
  returns first safe occurrence. `_bold_repair_for` no longer returns
  `cloze-word-ambiguous` on `count > 1` for the chosen candidate in any
  no-bold tier; `cloze-word-ambiguous` remains for distinct candidates.
  Pinned by `test_bold_repair_repeated_word_bolds_first_occurrence_not_guessed_candidate`,
  `test_repeated_reading_form_bolds_first_occurrence`,
  `test_bold_repair_refuses_ambiguous_multiple_inflections`, and real-card
  note 1785869567289 `test_repeated_word_real_card_bolds_first_occurrence_note_1785869567289`
  (minimal read-only capture; no secrets); both new repeated-word tests fail
  on the pre-change planner. ARCHITECTURE `PLAN_VERSION`/Q-D3 updated;
  TEST_STRATEGY updated. `PLAN_VERSION` bumped 12→13. No collection edit.
  **Ring-3 verified live in Anki on the author's machine 2026-12-06**:
  user-confirmed “works”; marked verified.

- **T45 — Kana-only inflected expression normalization.** Expression repair no
  longer rejects a dictionary-form kana base solely because it contains no
  kanji. A kana-only expression is rewritten only when injected offline
  morphological tokenization proves its first verb token's lemma equals the
  note's own `furigana` base; matching `reading`, word-like shape, and the
  no-word-fill ordering guard still apply. Regression: note 1744752396377
  くたばって → くたばる, plus unverified-inflection refusal; shipped on this
  branch with `PLAN_VERSION` 13→14. Agent made no live collection edit.
  **Owner tested 2026-12-07:** retested note 1744752396377; fixed, `Expression`
  is くたばる; marked verified.
- **T46 — Word-anchored scene recovery guards (issue #45).** Hardened
  `_word_recovered_scene_writes` and `_demote_completion_with_stale_ruby`:
  requires a non-empty `Sentence` (protects kanji-only cards), restricts
  cross-episode search strictly to `is_blob_source` within `±window_days`
  (blocks book/web URLs and empty sources), counts `Expression`/lemma matches
  as `word_present`, refuses short (< 4 char) pure-kana substring hits without
  token proof, and demotes sibling `recovered-sentence` media/source fills when
  the recovered sentence is demoted for `stale-fragment-furigana-risk`. Pinned
  in `tests/test_plan.py` and by the captured real cards
  (`tests/fixtures/real_cards.json.gz`, class `word_recovery_guards`:
  石/力/着なさい + the siblings they were wrongly matched to;
  `test_word_recovery_never_invents_a_scene_from_another_source`, which fails
  on the pre-fix planner).
  **Owner tested 2026-12-08:** the 石 / 力 / 着なさい cards are no longer
  overwritten; marked verified.
- **T49 — Line-tail dash variants (issue #51).** New `strip-dash-variants`
  repair rule removes em dash (U+2014), en dash (U+2013) and box-drawing
  (U+2500) runs at line tails — the same continuation marker as U+2015 — while
  a mid-line dash stays. Sentence-field scoped like `strip-dash`, on by default
  in `config.json`, registered in `settings_model.RULE_LABELS`. Pinned in
  `tests/test_normalize.py` and `tests/test_plan.py`.
  **Owner tested 2026-12-09:** works in Anki (trailing dash removed, mid-line
  dashes kept); marked verified.

- **T52 — Every dimension ships on (owner decision 2026-12-08).** The owner is
  the only user and wants one click, not per-run or per-setting toggles:
  "everything should be on by default". The last off-by-default dimension,
  `notes_autocheck` (Notes/context/Kanji Notes fills), now ships `true`, and
  `plan`'s absent-key default matches. A guard test
  (`test_every_fix_dimension_ships_enabled`) fails if any fix dimension ships
  off, and (`test_every_repair_rule_ships_enabled`) fails if a repair rule is
  missing from the shipped list. Config keys remain the escape hatch; genuine
  ambiguity guards (divergent sources, ambiguous bold) still arrive unchecked
  because they protect data, not preference.

- **T53 — Progress bar + Cancel for bulk applies (owner ask 2026-12-09).**
  A whole-deck Apply is ~23k writes across ~14k notes on the UI thread, so Anki
  looked frozen with no feedback and no way to stop. `apply_batch` /
  `apply_plan_to_fixpoint` now take an optional progress object
  (`update(label, value, max)` + `cancelled`); `collection_io.MiningApplyProgress`
  wraps Anki's `ProgressManager` (the only Qt touch) and the preview and batch
  dialogs use it, pumping the event loop each chunk so the dialog repaints and
  Cancel registers. Cancel stops between the 100-note chunks, and the partial
  run is still exactly undoable (the log is written first and covers the whole
  decision). QUALITY Q-A13. Pinned in `tests/test_apply_fixpoint.py`
  (`test_apply_batch_cancel_stops_between_chunks_and_keeps_written_rows`,
  `test_fixpoint_stops_on_cancel_and_merges_the_partial_run`,
  `test_progress_is_a_noop_without_anki`,
  `test_progress_starts_a_bar_and_pumps_the_event_loop`). Owner approved
  2026-12-10.

- **T54 — Empty plain `Definition` from the newest duplicate (owner ask
  2026-12-09, `PLAN_VERSION` 14→15).** The 縁 card (note 1796829009791) had an
  empty `Definition` while its enriched duplicate 1758826213607 held the gloss
  and the older 1728590093237 held a different one. The owner asked for the
  most recent duplicate's definition. `plan._duplicate_definition_write` now
  fills a raw-empty plain `Definition` from the newest same-note-type
  `word_key` duplicate whose value passes `eligible_source`; scene, sentence,
  date and scope are irrelevant to donor choice, the copied value is
  edge-trimmed for one-Apply idempotence, and `Extended definition` is never
  copied. A non-empty `Definition` (including a Yomitan shell) is never
  overwritten; the shell-clear fixpoint fills it in the same Apply. Badges
  `definition-from-newest-duplicate` + `source-note:<id>`; the only switch is
  the GUI setting `batch_copy_definition` (Settings → Fixing, default true).
  A stale `Definition` entry in an old `never_copy_fields` config is ignored,
  so no end user ever has to edit a text file to get the shipped default.
  Follow-up (owner report 2026-12-10): selecting a *duplicate* card must fix
  the broken sibling too, not only selecting the broken card itself.
  `plan.expand_scope_with_definition_duplicates` now adds the selection's
  same-note-type duplicates whose `Definition` is raw-empty and whose rule
  row can name a donor; the Browser/deck preview names them in the scope line
  and badges their rows `word-duplicate`, while the Reviewer path keeps the
  expansion off so a review click never writes another card of the word.
  Owner-verified in Anki 2026-12-10: selecting a complete duplicate fixed its
  blank sibling in the same Apply.
  QUALITY Q-D18 (Q-D1/Q-D8/Q-D13/Q-D16
  amended); pinned in `tests/test_plan.py` (the captured 縁 example, donor
  ordering, shell/junk skip, note-type/reading isolation, trimming,
  idempotence, opt-outs, scope expansion, badge),
  `tests/test_preview_scope.py` (donor selection adds the target, the scene
  checkbox is independent, the Reviewer path excludes it),
  `tests/test_report_summary.py` (labels/badge) and
  `tests/test_settings_model.py` (registry). No collection edit.

- **T55 — Translation only for the sentence the card ends up with (owner
  report 2026-12-12, `PLAN_VERSION` 15→16).** The 続き card
  (note 1730490184572) kept its own three-line sentence and 5.3 s clip while
  its scene parent carried a fourth line and a 7.9 s clip; the plan filled
  the parent's whole `Translation`, translating a line the card does not
  show. `plan._scene_writes_for` now drops the `Translation` fill unless
  the effective scene keys correspond (matching normalization after the
  configured repairs: paren/width style, punctuation, bold, breaks fold;
  spoken words must match) or a checked expansion to that parent ships in
  the same plan — no row at all, so preview, batch and Reviewer alike
  leave the field blank, and the fixpoint fills it in the same Apply once
  an expansion has landed. QUALITY Q-D19 (Q-D4/Q-C9 amended); pinned in
  `tests/test_plan.py` (longer-parent and guarded-expansion no-row cases
  fail pre-fix; checked-expansion and paren-style-perturbation cases still
  fill). No collection edit made by the fix itself — the wrong value on
  the reported card is cleared by undo, not by script.

- **T56 — Whole-deck planning is fast and visibly moving (owner report
  2026-12-14: select-all batch planning "forever").** Three costs, each
  measured on synthetic records before the fix: (1) `_furigana_write_for`
  called the Japanese Support engine *before* the already-correct-ruby
  guard — one MeCab+KaKasi round-trip per token for nearly every card
  (8,000 calls / 8,000 synthetic cards); the engine-free guards now run
  first and the engine is consulted only when regeneration can be needed
  (planned writes unchanged; engine-failure reasons for cards needing no
  regeneration disappear). (2) `_bold_repair_for` tokenized every existing
  bold span even when already recognized verbatim (8,000 calls); verbatim
  spans now skip morphological analysis. (3)
  `expand_scope_with_neighbours` scanned every selected card's ±window
  slice even when the selection was the whole deck (24.6s at 8k dense
  synthetic records, ~quadratic); both scope expansions now return the
  selection unchanged when it covers every record, and already-target
  candidates are skipped before per-pair work. Post-fix synthetic:
  expansions 0.00s, engine/tokenizer calls 0 on already-correct cards,
  `build_plan` linear (~0.6 ms/card). Plus planning progress end-to-end:
  `build_plan(progress=...)` reports `(label, done, total)` every 200
  targets; `plan_preview`/`plan_preview_in_background` thread it through
  (worker-thread callback enqueues only); the batch and preview dialogs
  poll it onto their status label ("Planning… N of M cards") and the
  synchronous fallbacks repaint via `processEvents`, mirroring the
  apply-phase progress bar (Q-A13). QUALITY Q-P1 items 7–8; pinned in
  `tests/test_plan.py` (engine-not-called, tokenize-not-called,
  progress-reporting, full-cover short-circuit — the first three fail
  pre-fix) and `tests/test_background_plan.py` (progress forwarding). No
  collection edit; live whole-deck timing is the owner's next dry run.
  **Follow-up same day (owner: still no progress shown after restart):**
  the dialog poll logic was sound (headless simulation), but progress
  only started at the per-card loop — the phases before it (deck read,
  source indexing, both scope expansions, parent indexing) reported
  nothing, and a selection that was not literally 100% of the deck fell
  off the short-circuit into the quadratic window scan, frozen label and
  all. `plan_preview` now reports every phase (expansions per 500
  selected cards, source indexing per 5,000 records), the dialogs render
  the phase label, and the neighbour expansion scans only unselected
  candidates plus an audio-bearing parent index (added set unchanged —
  selected parents still contribute siblings; pinned by
  `test_neighbour_expansion_adds_siblings_of_an_already_selected_parent`),
  0.37s at 7,900/8,000 selected on the dense synthetic deck.

- **T57 — Per-plan engine caches and deferred candidate generation (owner
  ask 2026-12-14: safest low-hanging planning wins only).** Whole-deck
  planning measured ~20s for 17,747 notes (fast for 30,692 planned writes
  incl. 6,501 real furigana rebuilds; the synthetic no-engine floor is
  ~0.63ms/card vs ~1.1ms/card real, so per-card Python work dominates and
  the engines cost only where actually called). The safe wins, each
  semantics-preserving: (1) the furigana generator and morph tokenizer
  bridges memoize successful per-input results within one plan (scene
  siblings repeat sentences: 4,000 calls → 800 distinct on the synthetic
  repeated-sentence deck through the production bridges, writes
  unchanged; failures never cached, so a dead pipe still retries per
  card); (2) `_bold_repair_for` defers kana-mix/mixed-form candidate
  generation until the cheap verbatim candidates fail to recognize the
  single bold span; (3) `PreparedSources.inline` carries inline-reading
  detection from the snapshot build into `build_plan` (target and
  expansion-parent lookups), the parents build parses each record's
  audio files once, and each target's `word_key` is computed once instead
  of twice. QUALITY Q-P1 item 9; pinned in
  `tests/test_background_plan.py` (caches + failure retry) and
  `tests/test_plan.py` (deferral, inline reuse — all fail pre-fix). No
  collection edit.

- **T58 — Detection-first batch preview; bounded scoped reads (owner
  decisions 2026-12-14).** Two coupled changes. (1) The batch dialog no
  longer solves on open: it runs the new pure, engine-free
  `plan.detect_issues` over the selected notes only (loaded by id via
  `collection_io.records_by_ids`, chunked) and shows detected-issue
  counts by category; pressing Fix builds the full plan under the
  progress bar (`_finish_batch` now plans then applies, bounded sources,
  planning progress forwarded to `MiningApplyProgress`). Detection is a
  superset over self-evident solver-writable conditions (own-fields
  checks only; cross-card-only conditions — shared-audio fragments,
  tag-only unions — surface at solve time and detection never gates the
  solve scope). Measured: ~1.1s pure detection at 17.7k synthetic cards
  vs ~8.1s engine-free full plan (~20s real with engines). QUALITY
  Q-C4 amended (batch exception), new Q-C13 superset contract. The
  per-row preview dialog is unchanged (exact plan, Q-C4) but inherits
  bounded reads. (2) `plan_preview` with a selection now reads boundedly
  (`_bounded_scope_records`): ±2 time bands around the selection span
  (`deck_records_between`, the reviewer's shape — scene semantics exact
  by Q-C2) plus targeted word-mate fetches by Expression substring
  (`deck_records_matching_expressions`, LIKE-escaped, ≤300 distinct
  expressions) so a few selected cards no longer load/index the whole
  deck; residual edge: a mate whose stored Expression splits the word
  with markup can be missed by the substring fetch (accepted,
  reviewer-class). Whole-deck selections span everything anyway.
  Pinned in `tests/test_plan.py` (every category, superset fixture,
  progress) and `tests/test_background_plan.py` (chunked loaders, LIKE
  escaping, excluded/missing accounting, bounded integration: in-band
  parent + far mate fetched, unrelated ancient note never loaded). The
  batch window's clickable detection rows reuse the Q-A14 wiring
  unchanged. No collection edit; live pass is the owner's next dry run
  (detection counts will differ from the old solved counts by design).

- **T59 — Detection calibration v2 (owner report 2026-12-14: detection
  said ~100% of cards need fixing).** Read-only 2,000-note deck samples
  (older + newest) showed the v1 categories measuring conditions, not
  solver actions: `Translation`-empty alone is 89–99% of the deck,
  morph-only-correct inflected bolds flagged as wrong, refused
  expression shapes flagged, protected user ruby flagged. Recalibrated
  `detect_issues`: Translation excluded from missing-scene-field;
  flags split ACTIONABLE (headline + Fix enablement) vs INFORMATIONAL
  (empty word fields, blank definition, blob source, word-audio scene —
  shown as "also detected (needs a sibling)", never counted); ruby
  mismatch mirrors the Q-D11 protected-context guard and only flags
  bracket-less rubies on kanji-bearing sentences; bold recognition adds
  stem-sharing (≥2-char prefix, or one shared leading kanji) for
  inflected forms; expression flags cover only solver shapes without
  morphology (markup-only, kanji completion, kanji-sequence
  inflection). After: actionable headline 89%/92% on older/recent
  samples (solver pass-1 preview was 83% whole-deck; detection counts
  conditions ≈ fixpoint-final writes). QUALITY Q-C13 amended; pinned
  in `tests/test_plan.py` (translation-only gap, protected ruby,
  inflected stem, refused expression shape, actionable split). No
  collection edit.

- **T60 — Trailing-kana word anchors a shared-audio port (owner report
  2026-12-14: reviewer said Fixed ✓ but note 1743779171814 kept its
  speaker-less, split-line Sentence, `PLAN_VERSION` 16→17).** The
  折り入って sibling (1743779085441) was fixed by the reviewer click —
  the run log shows its paren repair and ruby rebuild — while its
  same-audio neighbour 後程 received only a Definition trim. The
  neighbour's expansion shipped guarded (`expansion-guard` /
  `fragment-not-recoverable`), so batch/reviewer selection dropped the
  Sentence+ruby text unit: `_mixed_form_candidates` generated only
  leading-kana forms (鬱病 → うつ病), never 後程 → 後ほど, and both
  morphological anchors compared the MeCab token's *lemma surface*,
  never its reading, so 後ほど (lemma 後ほど, reading ノチホド) matched
  neither the Expression 後程 nor the reading のちほど — unlike
  `_is_morph_match`, which already accepted reading+shared-kanji.
  Fixes: `_mixed_form_candidates` generates both splits;
  `_existing_bold_anchor` and `_expansion_anchor`'s morphological
  fallback gain `_is_morph_match`'s reading clause (token reading ==
  card reading and a kanji shared with the Expression; homophones
  without a shared kanji still refuse). QUALITY Q-D3/Q-D16 amended;
  pinned in `tests/test_plan.py`
  (`test_mixed_form_candidates_cover_trailing_kana_spelling`,
  `test_bold_repair_finds_trailing_kana_surface_form`,
  `test_existing_bold_anchor_accepts_morph_reading_match_with_shared_kanji`,
  `test_selected_card_ports_speakers_to_neighbour_with_trailing_kana_word`
  — all fail pre-fix; the last replays the real scene and its fixpoint).
  Read-only replay on the live records now plans checked
  Sentence+ruby porting rows for the neighbour. No collection edit;
  the owner's next Fixed click (or Browser Apply) writes them.

- **T61 — Batch Fix is not gated on the detected count (owner report
  2026-12-15: card 1743779085442 "says nothing to fix").** Selecting the
  already-fixed 折り入って card alone in the batch dialog detected zero
  own-field issues, and the dialog disabled Fix (`cards_with_issues > 0`
  in both the button enablement and `_on_apply`), so solving — the only
  stage that discovers same-line neighbour work (Q-C13) — could never
  run for that selection and the T60 neighbour port stayed unreachable
  from the batch window. Detection now never gates solving: once it has
  run without error, Fix is enabled and always plans the whole
  selection (batch selection policy still drops every guarded row).
  Pinned in `tests/test_addon_load.py`
  (`test_batch_fix_button_is_not_gated_on_detected_issue_count`, fails
  pre-fix). No collection edit; restart Anki and press Fix on the
  selected card in the batch window, or use the reviewer answer side /
  per-row preview, which plan the neighbour directly.

- **T62 — Zero-detection batch title points at solving (owner report
  2026-12-15, screenshot of card 1743779085442's batch window).** With
  T61 applied the Fix button was enabled, but the window still titled a
  zero-detection selection "No issues detected", which reads as
  "nothing to fix" even though pressing Fix is what discovers same-line
  neighbour work. The zero-detection title now reads "No issues
  detected on selected cards — Fix also completes same-line
  neighbours". Pinned in `tests/test_addon_load.py`
  (`test_batch_dialog_zero_detection_title_points_at_solving`, fails
  pre-fix). Headless replay of the exact `plan_preview` solve path
  (prebuilt sources, media checker, live-config values, MeCab morph
  tokens) on the bounded window around the reported card plans both
  checked neighbour rows. No collection edit.

- **T63 — Batch window names the neighbour cards Fix will check (owner
  report 2026-12-15: "clicking fix without knowing what cards will get
  fixed is stupid").** `detect_preview` now also loads the bounded
  window around the selection and runs the same
  `expand_scope_with_neighbours` solving uses (pure record logic, no
  engines, no scene matching beyond that expansion), returning the
  neighbours on `DetectionPreview.neighbours` /
  `neighbour_records_by_id`. The dialog lists them by expression + note
  id (clickable into the Browser, capped like the other glance lists)
  whenever the neighbour checkbox is on, and the summary counts them.
  Detection flags themselves are unchanged (own fields only, Q-C13).
  Pinned in `tests/test_background_plan.py`
  (`test_detect_preview_lists_same_line_neighbours`) and
  `tests/test_addon_load.py`
  (`test_batch_dialog_lists_neighbour_cards_before_fix`) — both fail
  pre-fix. No collection edit.

- **T64 — Speaker-tag inner padding stripped (owner report 2026-12-15:
  `（ 光彦）蘭さん` should be `（光彦）蘭さん`).** The `normalize-parens`
  repair converted paren width but kept whitespace just inside the
  parens, in both `Sentence` and its ruby. `_speaker_tag_to_fullwidth`
  now strips spaces/tabs at both inner edges (a padding-only name keeps
  its shape), for full-width, western and mixed pairs alike; the
  transform stays idempotent and speaker-tag-scoped (line-opening,
  ≤16 chars, Q-D10). Pinned in `tests/test_normalize.py`
  (`test_normalize_parens_strips_padding_inside_speaker_tag`, fails
  pre-fix; replays note 1743779085441's sentence). No collection edit.

- **T65 — One Apply fixes the same-word shell duplicate too, reviewer
  included (owner report 2026-12-16: fixing 1744829889727 left
  1750435145095's shell definitions and empty ruby for a second Apply;
  `PLAN_VERSION` 17→18).** Two gaps against Q-A2/Q-D18: the duplicate
  expansion only added raw-empty-`Definition` duplicates, so a shell
  duplicate — which the solver clears and fills in one Apply when
  targeted — was never added; and the Reviewer probe kept the expansion
  off and never read word-mates outside its scene window. The expansion
  predicate now accepts raw-empty *or* empty-glossary-shell definitions
  with a named donor (`plan._duplicate_definition_donor`), the reviewer
  probe reads the bounded band + word-mate fetch
  (`collection_io._bounded_scope_records`) with the expansion on, and
  the reviewer chip names same-word duplicates before the click and
  counts cards written after it (`reviewer_status.status_from_plan`).
  QUALITY Q-D18/Q-C12 amended. Pinned in `tests/test_plan.py`
  (shell-duplicate expansion + pass-1 clear/pass-2 fill),
  `tests/test_background_plan.py` (reviewer bounded read + expansion
  on), `tests/test_reviewer_status.py` and `tests/test_addon_load.py`
  (chip naming/wiring) — all fail pre-fix. No collection edit; restart
  Anki and click Fix on the donor duplicate to see the broken sibling
  named and written in the same Apply.

- **T66 — A duplicate definition that adds nothing over the card's own
  Extended gloss is not copied (owner report: note 1732041617880, 赤い;
  `PLAN_VERSION` 18→19).** The card's plain `Definition` was blank, so Q-D18
  proposed filling it from its only duplicate (1724415847619):
  `I-adjective, is-red`. But the card's `Extended definition` already carries
  the full Jitendex gloss, and the template renders Extended as the primary
  meaning while plain is empty — the fill would have demoted that gloss to
  the hidden detail section while adding no content beyond it.
  `plan._duplicate_definition_donor` now skips, in favour of the next newest
  donor, any donor whose gloss tokens are all already present in the
  target's eligible `Extended definition` gloss
  (`normalize.gloss_content_tokens`: Latin words of 3+ letters, CJK bigrams,
  bracket readings dropped, tags as separators so `<li>` glosses do not
  fuse). A shell/junk Extended renders nothing and never blocks; a donor
  carrying any new content still fills checked, so the 縁 behaviour is
  unchanged. The gate lives in the donor helper, so scope expansion never
  adds a card the rule would leave unfixed. QUALITY Q-D18 amended. Pinned
  in `tests/test_plan.py` (the 赤い replica — no row and no scope addition —
  fails pre-fix; redundant-newest/informative-older and shell-Extended
  cases) and `tests/test_normalize.py` (tokenizer). Verified against the
  live pair read-only: the target now plans no Definition write. No
  collection edit; restart Anki to pick up the change.

- **T67 — Ruby speaker tags keep the engine's token space (owner report
  2026-12-17: card 1785866845929's `（常磐[ときわ]）` renders badly;
  should be `（ 常磐[ときわ]）`).** T64 stripped inner padding in both
  fields; the Sentence half was the owner ask, the ruby half was wrong:
  Japanese Support prefixes every annotated token with a space, so its
  own ruby carries `（ 常磐[ときわ]）`, and stripping it (in the ruby
  repair, the copied parent ruby and the fixpoint re-plan) left cards
  the 2026-12-15..16 builds touched with the space gone.
  `normalize-parens` is now field-scoped via
  `repair_sentence(..., for_ruby=True)` at every ruby call site:
  `Sentence` still strips (`（ 光彦）` → `（光彦）`), the ruby ensures
  exactly one space after `（` before a kanji-initial annotated name
  and drops other inner padding, so an already-stripped ruby is
  restored in one Apply (Q-A2) and the engine form is the fixpoint.
  QUALITY Q-D10 amended. Pinned in `tests/test_normalize.py`
  (`test_normalize_parens_ruby_keeps_the_engine_space`, card-shaped;
  the T64 test's ruby case moved there) and `tests/test_plan.py`
  (`test_ruby_repair_restores_the_engine_space_inside_a_speaker_tag`)
  — both fail pre-fix. No collection edit; restart Anki and click Fix
  on 1785866845929 to see the space restored.

- **T68 — Batch headline never says "No issues detected" when informational
  gaps are listed (owner report 2026-12-17, 殺気 screenshot).** Selecting
  card 1732041580756 (殺気, whose only gap is informational `Frequency: ""`)
  showed `No issues detected on selected cards — Fix also completes same-line
  neighbours` above a `Detected issues` list showing `殺気 — detected: empty
  word fields`. `cards_with_issues` counts actionable flags only while the
  list displays `any_flagged`. Pure helpers `report.detection_title` and
  `report.detection_list_heading` now align the headline, list heading, and
  `fix_neighbours` checkbox state (`No detected fixes — N card(s) needs a
  sibling...` / `Also detected (needs a sibling)` when `any_flagged > 0`
  and `cards_with_issues == 0`). QUALITY Q-C13 updated. Pinned in
  `tests/test_report_summary.py` and `tests/test_addon_load.py` (fail
  pre-fix). No collection edit.
- **T69 — Whole-base ruby reading counts okurigana once; furigana owns word
  identity (owner report 2026-12-17, card 1725239575555).** Yomitan mined the
  imperative surface こらえろ while the note's own furigana recorded the
  dictionary form `堪える[こらえる]`. `reading_from_furigana` kept the base's
  trailing kana *and* the payload, deriving `えるこらえる`; the self-oracled
  `reading` write persisted it, so the card's `word_key` was a singleton and
  the enriched dictionary-form sibling's `Word Audio` was never copied
  (`repair_expression` normalized the Expression to 堪える but kept the bad
  reading). Fixed: an okurigana-inclusive annotation reads as its payload
  alone (`こらえる`), and the note's furigana is authoritative for
  `word_key` when it contradicts a non-empty `reading` (the stale value is
  never overwritten — Q-D1). QUALITY Q-D20; pinned in `tests/test_normalize.py`
  (`test_reading_from_furigana_okurigana_inclusive_annotation`, `word_key`)
  and `tests/test_plan.py`
  (`test_surface_mined_card_joins_its_dictionary_form_sibling_for_word_audio`,
  `test_a_stale_derived_reading_does_not_block_the_word_audio_fill`) — all
  fail on the pre-fix code. No collection edit.

- **T69 — Scene completion never copies word-scoped lookup fields (owner
  report 2026-12-17: "copying Kanji Notes from a card with kanji to a sister
  card with different kanji is stupid").** `Notes`, `context` and
  `Kanji Notes` were in the default `scene_optin_fields`; with
  `notes_autocheck` on they were auto-applied from the scene parent. But a
  scene sibling studies a *different* word, and `Kanji Notes` is the
  dictionary entry for that word's kanji (read-only sample: note
  1797345260040, 【境】１４画 土部 …), so the write put another word's data
  on the card. The shipped default is now empty (`scene_optin_fields: []`,
  `matching.DEFAULT_SCENE_OPTIN_FIELDS = ()`); the key remains the escape
  hatch and `notes_autocheck` still governs any fields re-added there. Scene
  completion carries sentence/scene properties only. QUALITY's scene
  invariant amended. Pinned in `tests/test_plan.py`
  (`test_scene_completion_never_copies_word_scoped_lookup_fields`, fails
  pre-fix). No collection edit; restart Anki to pick up the default.

- **T70 — An over-extended `cloze-body` is never bolded (owner report
  2026-12-18, card 1778943771979 / note 1778943771977).** The stored body
  `しかと引` runs one kanji into `引き受ける`, so Tier 1 proposed
  `<b>しかと引</b>き受けた`. `plan._trusted_cloze_body` now gates every
  bold-placement and recognition path (Tier 1, bold-present
  normalization, placeable/audit candidates, expansion anchor, scene
  recovery, `_single_bold`, detection): a body that strictly contains or
  is contained by a tested spelling, or that MeCab proves continues past
  the tested token with a content token, is distrusted and the planner
  falls through to the Expression/reading tiers, reporting
  `cloze-body-overextended` when nothing can prove the span.
  Inconclusive tokenizations stay trusted (not the rejected token-count
  oracle). QUALITY Q-D3 amended; pinned in `tests/test_plan.py` (10 new
  tests, fail pre-fix). No collection edit; restart Anki and re-preview
  the card to see `<b>しかと</b>`.

- **T71 — A cross-script duplicate gloss never fills over the card's own
  Extended gloss (owner report 2026-12-20, card 1741723764412, 去年;
  `PLAN_VERSION` 19→20).** The card's plain `Definition` was blank and its
  `Extended definition` carried the Daijirin gloss
  今の年の前の年。昨年。「━の正月」, which the template renders as the
  primary meaning. Q-D18's redundancy gate worked as designed for the
  newest duplicate (1725795697594, the same Japanese gloss — correctly
  skipped), but then fell through to the older duplicate (1708637440131):
  its English `last year (colloquial)` tokens are all absent from the
  Japanese bigrams, so plain token-set inclusion read a vocabulary
  mismatch as added content and planned a checked fill that demoted the
  Daijirin gloss to the hidden detail section. The gate is now
  script-aware: `normalize.gloss_adds_content_beyond` counts a novel
  token only in a script the Extended gloss itself uses (Latin vs CJK),
  so cross-script novelty proves nothing in either direction and plain
  stays blank for the template to render the Extended gloss — the
  owner's first acceptable outcome; copying the Japanese gloss into
  plain would also have demoted the same Extended text, as in T66.
  Pinned in `tests/test_plan.py` (the 去年 replica — no row and no scope
  addition — and the single-donor case in both script directions; both
  fail pre-fix) and `tests/test_normalize.py`
  (`test_gloss_adds_content_beyond_is_script_aware`). QUALITY Q-D18,
  TEST_STRATEGY and ARCHITECTURE amended. Verified against the live
  trio read-only: the target now plans no `Definition` write (only its
  self-derived `reading`). No collection edit; restart Anki to pick up
  the change.

- **T72 — Slice formatting porting across overlapping scene clips (owner
  report 2026-12-21 / 2026-12-23, cards 1742216763802 / 1742216792268;
  `PLAN_VERSION` 26→27).** A card mined from a shorter `Sentence Audio` clip
  keeps its own audio (Q-D16 forbids expanding it onto a longer block), so a
  longer neighbour cleaned by hand (merged lines, no padding spaces, speaker
  tags added) never reached it. `normalize.extract_formatted_slice` now
  extracts the donor's raw span for the card's exact matching words (after
  configured repairs; unique, boundary-checked; optional short speaker tags
  from the donor lines allowed, extra spoken words refused) and
  `normalize.layout_cleanliness` / `layout_strictly_cleaner` require a
  strictly cleaner layout (fewer mid-clause single breaks, fewer breaks, fewer
  padding spaces — an acyclic partial order). `plan._slice_formatting_writes_for`
  ports that slice with the card's own bold placed on its tested word, keeps
  its audio/picture/source, copies a matching donor ruby slice or lets the
  ruby tier regenerate (`ruby-will-be-regenerated`) / guards stale ruby; user
  ruby context blocks it; disagreeing donors are reported, never guessed.
  A speaker-tag-agnostic projected `SceneParentIndex` finds the donor even
  after speaker tags were added, and `expand_scope_with_neighbours` adds
  shorter-audio neighbours whose overlap would be ported, so one Apply from
  the cleaned card fixes them too. QUALITY Q-D16 and TEST_STRATEGY amended;
  pinned by the slice tests in `tests/test_normalize.py`,
  `tests/test_matching.py` and `tests/test_plan.py`. Verified read-only on the
  live 桃太郎 scene: fixing 人々 directly plans the speaker/layout Sentence
  write + regenerated ruby checked; second plan is empty. No collection edit;
  restart Anki and fix the card to apply.

- **T73 — Batch window previews the slice-layout candidate (owner report
  2026-12-23, card 1742216763802).** Solving found the T72 slice port, but
  batch detection is own-fields only, so the window still said no issues
  were detected and gave the user no reason to press Fix.
  `plan.detect_issues` now accepts bounded-window context records and flags
  `slice-layout` (actionable) when the Q-D16 slice guards reachable without
  an engine all pass; `collection_io.detect_preview` loads that bounded
  window for the selected cards even when neighbour expansion is off, and
  the batch window/report label the row as a scene layout candidate rather
  than an own-field issue. Fix still runs the full plan, which remains the
  exact outcome. QUALITY Q-C13 amended; pinned by the slice detection tests
  in `tests/test_plan.py`, `tests/test_background_plan.py` and
  `tests/test_report_summary.py`. No collection edit; restart Anki after
  merge/pull.

- **T74 — Slice formatting tolerates target speaker tags and a glued
  trailing self-overlap (owner report 2026-12-24, card 1743106029208;
  `PLAN_VERSION` 27→28).** The live target `（真人）順平は死体に<b>慣れてる</b>の？…`
  owns its leading speaker tag `（真人）` and its mined sentence ends with
  `…知っています順平は死`, a glued copy of the next line's opening words;
  the cleaner donor carries an extra donor-only tag `（順平）` and a longer
  block. T72's extraction compared the whole normalized key, so the overlap
  artifact hid the shared text, while target tags were only accepted as
  stripped matches rather than preserved. `normalize.extract_formatted_slice`
  now compares slices with `_slice_matches_target`: donor-only short speaker
  tags are ignored, while tags owned by the target must appear at the same
  text offset in the slice. `normalize.strip_trailing_self_overlap` strips a
  conservative trailing self-overlap only when the suffix is an exact copy of
  the key's own opening prefix, at least two characters, strictly shorter
  than the remaining prefix, free of boundary/whitespace characters and
  unique among candidate lengths; `_slice_candidate_keys` tries the full key
  first and then the prefix key, applying the strict donor-length check to
  the matched candidate key. Ambiguity, ordinary repeated endings and
  boundary-bearing copies stay refused. `plan._projected_slice_key` applies
  speaker-tag stripping plus the same conservative overlap strip to
  target/candidate projections used by slice formatting, scope expansion and
  `slice-layout` detection, so one Apply from the donor fixes the target and
  its glued sibling and a second plan is empty (Q-A2). Ruby extraction also
  falls back to a line-end slice only when the expanded raw slice's base
  matches the target key exactly (`normalize._slice_span_at_line_end`), so a
  cleaner longer donor ruby matches a target sentence ending at a line break
  before extra donor lines. QUALITY Q-D16 and TEST_STRATEGY amended; pinned
  by the new slice tests in `tests/test_normalize.py` and
  `tests/test_plan.py`. Verified read-only against the live card: the plan
  writes the repaired `Sentence` (merged cleaner lines, `（順平）` speaker,
  `<b>慣れてる</b>`), copies the matching donor ruby slice, repairs the
  sibling `醜悪` scene neighbour, and the second plan writes nothing. No
  collection edit; restart Anki after merge/pull to pick up the change.

- **T75 — One morphological auxiliary tail, judged by the front it renders
  (owner report 2026-12-25, card 1746128230158; Q-D3 + Q-A12).** The Reviewer
  button appeared on the question side for 磨く because `磨いていた` — the
  correct, already-bold inflected tested word — was judged foreign: MeCab
  tokenizes it 磨い+て+い+た, and the auxiliary-tail lists had fragmented
  across five consumers (only the contracted てる patch from #33 had
  landed, in two of them). `_morph_tail_is_auxiliary` is now the single
  definition (inflection, conjunctive て/で, voice/aspect auxiliaries in
  contracted and uncontracted spellings, nominalizers) shared by
  `_is_morph_match`, Tier-5 placement, `_existing_bold_anchor`,
  `_expansion_anchor` and the over-extension guard; a content-verb tail
  still fails. `reviewer_status` accepts the same morph verdict when the
  entry point supplies the planner's tokenizer, so the front gate and the
  planner cannot disagree about "already on the tested word" (without a
  tokenizer the gate stays conservative). Verified read-only on the live
  card: the false `bold_cloze_word` row is gone (Definition trim remains),
  status is answer-side `NEEDS` with `front=False`. Restart Anki after
  merge/pull to pick up the change.

- **T76 — Slice formatting ports mutual partial overlaps (owner report
  2026-12-25, cards 1746200123760 有益 / 1746199976852 社畜;
  `PLAN_VERSION` 28→29).** The fixed `社畜` card shares only its suffix
  `まさか … 社畜だよ。` with `有益`'s prefix; each card has unrelated extra
  lines on the other side, so containment slice donor lookup never found it
  (and the target carried an extra `🔊（ボルサリーノ）` marker + dirty line
  break). `normalize.port_overlapping_slice` now finds the longest
  boundary-safe target-prefix/donor-suffix (or target-suffix/donor-prefix)
  overlap after stripping bold, applying repairs, and ignoring short
  speaker tags and speaker icons (`strip_slice_speaker_markers`,
  `slice_alignment_key`); the donor's raw overlap replaces the target's
  overlap verbatim while the target keeps its own extra lines, audio and
  other fields, and its tested word is re-bolded. `plan` discovers donors by
  probing the projected `SceneParentIndex` with both ends of the target's
  alignment key, and `_slice_formatting_improves`, scope expansion and
  `slice-layout` detection cover the same shape. `_shared_audio_matches`
  holds back a same-audio parent that only adds speaker markers with a
  strictly dirtier layout, dropping it when it is the sole candidate (so a
  cleaned card is not pulled back onto it) while keeping it when a competing
  parent keeps the divergence visible; one Apply on `有益` alone is a
  fixpoint even while dirty `私等` is out of scope. Verified read-only on the live pair: `detect_issues` flags
  `有益` `slice-layout`; `build_plan` writes the clean overlap Sentence
  (dropping the duplicate `🔊（ボルサリーノ）`, keeping `わっしらにも … 損をする。`,
  bolding `有益`) and regenerates ruby; second plan writes nothing. QUALITY
  Q-D16 and TEST_STRATEGY amended; pinned by the new normalize/plan slice
  tests. No collection edit; restart Anki after merge/pull to pick it up.
- **T77 — Expansion closure: one Apply covers the whole connected group
  (owner report 2026-12-26, card 1729105678019).** Fixing twin A (same word
  and scene as B, mined 44 days earlier) wrote B as a same-word duplicate,
  but B's own same-line neighbour still held a fillable `Notes` gap — so
  meeting B minutes later showed the Fix button again. Root cause: both
  scope expansions were computed from the selection only and never chained,
  while the duplicate expansion jumps the scene window. For an explicit
  selection (Reviewer, Browser, batch) `plan_preview` now alternates the
  neighbour and duplicate expansions over the growing target set until it
  is closed under both (`collection_io._expand_scope_closure`, QUALITY
  Q-C12/Q-A2): a duplicate brings its neighbours, a neighbour brings its
  fillable duplicates, and re-probing from any member expands to a subset
  of the previewed scope. The newest-notes preview keeps the one-step
  expansions. No `PLAN_VERSION` change (scope only, no new writes).
  Pinned in `tests/test_preview_scope.py` (neighbour-of-duplicate
  confluence, duplicate-of-neighbour, reference never promoted through the
  closure, expansion switches respected; the first three fail pre-fix).
  QUALITY Q-A2/Q-C12/Q-D18, ARCHITECTURE, TEST_STRATEGY and README amended.
  Verified read-only on the live card: the re-probe that showed
  "Fix 1 neighbour" is the residual the closure now plans in the same run.
  No collection edit; restart Anki after merge/pull to pick it up.

## Backlog

- **B7 — Bulk fix by dimensions** (the product direction; design in
  [`BULK_FIX.md`](BULK_FIX.md)): one window, select any number of cards, pick
  the dimensions to fix (source–child propagation, sentence repair, furigana
  generation after the sentence is repaired, later expression repair and
  formatting), press apply. Includes multi-deck selection and, later, other
  note types and languages behind a language/note-type profile. Slice 1 (the
  sentence-repair dimension) shipped as T11, slice 2 (furigana regeneration)
  as T12 — both **on by default** since the owner's automatic-mode decision
  (2026-11-16) — and the dimension picker (T13) was built then removed at
  the owner's request; the repair→propagate DAG sequencing is still open.
- **B6 — Source-first pipeline** (author's idea, text in
  [`FUTURE_FEATURES.md`](FUTURE_FEATURES.md)): normalise a source card before
  its children — strip continuation arrows (line breaks stay as mined; see
  BULK_FIX.md), regenerate its furigana through the installed Japanese
  Support add-on, and only then plan the children. Requires
  a new opt-in policy tier (it rewrites a non-empty source field) and a
  "source changed since this card was filled" check for already-filled
  children.
- **B8 — Bold from expression** (owner ask 2026-11-16; design in
  [`BULK_FIX.md`](BULK_FIX.md) dimension 6 / slice 8). **Shipped portions:**
  the bold repair gained a verbatim-Expression tier (前人未到 shaped cards; T14),
  the word-like gate that refuses clause-like Expressions
  (漢字は読めるようになりたいかな), the template's own listening predicate (tag +
  usable audio, or no glosses/no Frequency with `Sentence Audio`), and offline
  morphological bolding via MeCab (T19). **Tried and rejected 2026-11-21:**
  the MeCab token-count word-vs-clause oracle (reverted in T23). On the real
  deck it refused legitimate compound verbs and dictionary expressions
  (響き渡る, いろいろあって, 諦めてなかった) while every full-sentence
  Expression was a listening placeholder — the real defect is listening
  detection (B11), not clause detection. The punctuation/ending/length gate
  stays.
- **B11 — Listening cards with shell-only definitions are misclassified.**
  Shipped as T26: `plan.is_listening_front` now treats shell-only definitions as empty
  (`is_empty(v) or is_empty_glossary_shell(v)`) on both definition fields.
  Resolves the 216 misclassified cards in the configured deck; pinned in
  `test_plan.py`.
- **T27 — Protection for user-authored ruby context (owner report 2026-11-21).**
  The deck census revealed 2,847 cards where the author deliberately added speaker
  tags (e.g. `（炭治郎）`) or hints on the back (`Sentence (furigana)`) that are
  omitted from `Sentence` on the front so as not to reveal the answer.
  Line 1097 previously treated any base mismatch on unedited sentences as "stale"
  and generated a replacement, which would have destroyed all 2,847 hand-crafted
  cards on an 18,000-card batch run. Added user-context guard to `plan._furigana_write`:
  on unedited sentences, if `Sentence (furigana)` contains
  speaker tags omitted from the front (`ruby_speaker and not sent_speaker`) or
  encloses the front sentence, the field is protected and never overwritten.
  Pinned in `test_plan.py` (`test_regeneration_protects_user_authored_ruby_context`).
  The `pending` relaxation (a queued own `bold_cloze_word`/`repair_sentence`
  no longer switches the guard off; scene `expand_sentence` + Q-C10
  `allow_override` excepted; QUALITY Q-D11) is pinned in `test_plan.py`
  (`test_regeneration_protects_user_authored_ruby_when_a_local_sentence_write_is_queued`)
  and **Ring-3 verified live in Anki on the author's machine 2026-12-06**
  (見学 card: trimmed `Sentence` + kept hints in `Sentence (furigana)`,
  applied add-on, hints preserved).
- **T28 — Fill empty Source from verified scene parent (owner report 2026-11-21).**
  Cards mined without an asbplayer blob (or whose Source was empty) previously fell
  through the cracks: `replace_source` only fired when `is_blob_source` was true,
  and `scene_fill_fields` omitted Source. A card with an empty Source sharing a scene
  with a timestamped episode parent received audio and picture but was denied the Source.
  Updated `_fillable_and_payload` in `matching.py` and `_scene_writes_for` in `plan.py`
  to fill empty Source (`is_empty(candidate.get("Source"))`) with `OP_FILL` and badge
  `fills-empty-source`. Pinned in `test_plan.py` (`test_scene_fill_empty_source`).
- **T40 — Definition edge line-break trim (owner ask 2026-11-29).**
  A `Definition` value that starts or ends with a line break (`<br>` variants
  or a literal newline) shows a stray blank line on the card;
  `trim_definition_breaks` (`PLAN_VERSION` 11) removes the leading/trailing
  run, markup-only (`strip_renderable` equality), while a break between two
  visible lines stays as mined. Plain `Definition` only (`Extended
  definition` is out of scope, owner choice); a field already owned by the
  empty-glossary clear is skipped; idempotent and on by default
  (`batch.SAFE_OPS`). Pure helper `normalize.trim_definition_line_breaks`;
  QUALITY Q-D17; pinned in `tests/test_normalize.py` and `tests/test_plan.py`.
- **T41 — Per-epoch reviewer deck snapshot (PERFORMANCE_INVESTIGATION.md).**
  Reviewer status planning (`__init__._request_status`) read
  `deck_records` — a full-deck scan on Anki's single serialized collection
  worker — once per newly seen card. Now the raw `NoteRecord` list is loaded
  at most once per collection epoch (`plan_preview` exposes it as
  `Preview.source_records`; `plan_preview_in_background(records=...)` reuses
  it for later cards), keyed by deck + note type, dropped in
  `_bump_status_epoch` on content/config writes and deck-membership changes;
  an answer (card+deck+mtime+study_queues) deliberately keeps it;
  neighbour expansion and source semantics
  unchanged (Q-C12, Q-D16); Q-P1/Q-A12. Pinned in
  `tests/test_addon_load.py::test_reviewer_status_reuses_one_deck_snapshot_per_epoch`
  and `::test_reviewer_snapshot_is_dropped_on_every_watched_epoch_change`.
  Per-card `build_plan` CPU / MeCab work is not removed.
- **T42 — Reviewer control on a broken front (owner ask 2026-12-06).** The
  Reviewer control was answer-only, so a card whose own question side was
  unreadable (the reported 何じゃ card: a sentence with no visible bold target)
  forced the learner to reveal the answer before it could be fixed. Now
  `card_will_show` also renders it for `reviewQuestion`, gated by
  `reviewer_status.Status.front`: the card's own selected rows must repair what
  the front shows — `bold_cloze_word` with no stored bold and no complete cloze
  trio, `expand_sentence`, a blank front (`fill` into `Sentence` while
  `Expression` is empty), or `repair_expression` while `Sentence` is empty. A
  neighbour-only, back-only or cosmetic row, and an audio-only listening
  front, never qualify. A prefetched status is cached for the answer and
  injected on the question only when `front` is set; the clicked fix's own
  lifecycle is the sole override. The question is redrawn in place with
  `_showQuestion(question, answer, bodyclass)` carrying both fresh sides, and
  the green `Fixed ✓` stays on the side that was clicked. The listening
  predicate became public (`plan.is_listening_front`) for the pure status
  module. QUALITY Q-A12; pinned in `tests/test_reviewer_status.py` and
  `tests/test_addon_load.py`. Ring 3 live pass on the author's machine
  (2026-12-06): the control appears on the question for the reported
  front-broken card and fixes it in place before the answer is revealed.
- **T43 — Bounded reviewer scene window (issue #32).** Supersedes T41 for the
  Reviewer probe: the per-epoch whole-deck snapshot still left a
  whole-deck `build_plan` inside `QueryOp` per card (~1 s on the owner's
  17k-note deck), queueing behind the next front's render. The probe and the
  click fast path now plan from a bounded note-id window
  (`collection_io.plan_reviewer_preview`: `deck_records_between` over ±2
  `window_days` bands, each capped at `MAX_WINDOW_MS`, so the neighbours'
  own parent search stays inside the read slice); the snapshot machinery is
  deleted. The Browser preview is unchanged and deck-wide; the Reviewer
  control's green therefore means "nothing left in this scene" (Q-A12).
  QUALITY Q-A12/Q-P1; pinned in `tests/test_background_plan.py` and
  `tests/test_addon_load.py`; the stall fix itself needs the owner's live
  Reviewer pass (Ring 3).
- **T50 — Live edits refresh the Reviewer control (owner ask 2026-12-14).**
  After a fix, the green `Fixed ✓` never updated again: `_FIXED_SLOT` bypassed
  the epoch invalidation every other status obeys, and
  `_on_reviewer_did_show_answer` early-returned while it was set, so editing
  the live card (EditCurrent/Browser save → `operation_did_execute` with
  `note_text`) left the stale confirmation on screen and on every re-render.
  Now `_bump_status_epoch` drops the slot with the cache (`_fix_applied`
  stores it after its own bump, so post-click feedback is unchanged), the
  operation handler re-probes the card on screen and withdraws a dropped
  `Fixed ✓` in place (Anki's own handler can redraw first), and
  `card_will_show` checks the `no-autofill` lock before the confirmation.
  An answer still ends nothing. QUALITY Q-A12; pinned in
  `tests/test_addon_load.py`; needs the owner's live pass (Ring 3): fix a
  card, edit it in EditCurrent, and watch `Fixed ✓` give way to `Fix this
  card` or vanish.
- **T51 — Final-sentence bold invariant (`PLAN_VERSION` 21; owner report
  2026-12-21, card 1777325498865 / note 1777325498863).** A scene expansion
  placed `<b>ナイト</b>`, then `strip-inline-readings` deleted the whole
  `騎士(ナイト)` parenthetical — the tested word itself, misread as a
  reading annotation of 騎士 — shipping a checked sentence with no bold
  and no tested word. Three layers: expansion/recovery/fill repair now
  runs through `_guarded_sentence_repair` (a repair that removes a
  tested-word occurrence is refused for that rule, `strip-inline-readings`
  first); an inline annotation whose payload is a tested-word spelling is
  never stripped or moved into the ruby; and `_ensure_bold_survives_final_sentence`
  re-checks every target's final sentence as a backstop — placing a
  missing bold markup-only or holding the offending checked write (with
  its paired audio/ruby) back unchecked as `bold-anchor-lost`. The
  Q-D10/Q-D3 anchor guards in `_bold_repair_for`/`_sentence_repair_write`
  are candidate-aware now, not cloze-body-only, so cloze-less cards are
  covered too. QUALITY Q-D3; pinned in `tests/test_plan.py` (five
  behaviour tests, all failing pre-fix, plus direct unit tests closing
  the first CI mutation pass's survivors in the new lines — no
  exemptions, ratchet unchanged at 0).
- **T84 — Ask-first Reviewer control: no unsolicited work (owner decision
  2026-12-30; QUALITY Q-A15, AGENTS rule 13).** The per-card background probe
  (T37/T42/T43/T50) occupied Anki's single collection worker on every
  reviewed card and, after a Browser editor save re-triggered it, delayed the
  next save behind a "Processing…" dialog — work the learner never asked
  for. The probe is deleted: no `reviewer_did_show_*` hooks are registered,
  `_request_status` with its coalescing and cached-preview slot is gone, a
  status bridge message plans nothing, and `operation_did_execute` only
  invalidates in memory and withdraws a stale `Fixed ✓`. The answer side
  renders `reviewer_status.ask` (same floating bottom-right control, same
  label) with no plan computed; the click plans
  (`plan_reviewer_in_background`, bounded window unchanged) and applies, and
  the resulting real status is cached for the epoch. Post-click statuses are
  unchanged; the question side shows a control only from a clicked fix's
  cached front-defect status. `reviewer_control` remains the off switch.
  Pinned in `tests/test_addon_load.py` (hook absence; render, operation
  notifications and status messages never call the planners; live-edit
  withdrawal without re-probing) and `tests/test_reviewer_status.py`
  (`ask` answer-side only). Needs the owner's live pass (Ring 3): review
  cards and confirm no planning runs until a click, Browser editing shows no
  Processing dialog, and a click still fixes in place.
- **T86 — Visible fast back-card quick check + narrowed reviewer fix
  (owner decision 2026-12-30; QUALITY Q-A15, AGENTS rule 13).** T84 removed
  the hidden probe, but an always-on ask chip answered "nothing to fix" on
  most cards; the owner asked instead for a check the moment the back is
  revealed, covering this card and its same-line neighbours, showing
  `Checking…` inside the button, then a fix button only when something is
  flagged, and clicking fixing all checked cards — and flagged that both the
  old ±2-band/word-mate reviewer read and clicks took seconds. Added
  `collection_io.reviewer_neighbourhood_records` / `reviewer_check` /
  `reviewer_check_in_background`: one `window_days` band around the current
  note (no ±2 margin, no word-mate fetch), pure same-line neighbour
  expansion, engine-free `plan.detect_issues` over that small scope, no
  MeCab/furigana/`PreparedSources`. `reviewer_did_show_answer` runs the one
  visible quick check (at most one in flight, cached per epoch, no question
  prefetch, no operation re-probe); `reviewer_status.checking` is now visible
  and disabled, and `reviewer_status.flagged` names the same-line
  neighbours in the click scope (even clean ones the quick check did not
  flag, so the label matches what a click plans).
  `plan_reviewer_preview` now plans that same narrow neighbourhood snapshot
  with `expand_definition_duplicates=False` (faster click, fixes exactly the
  checked cards). Docs: Q-A15 exception, Q-A12, Q-P1 item 6, Q-D18 reviewer
  wording, ARCHITECTURE/PRODUCT/MVP/README/TEST_STRATEGY. Pinned in
  `tests/test_addon_load.py`, `tests/test_reviewer_status.py`,
  `tests/test_background_plan.py`. Needs the owner's live pass (Ring 3):
  review cards and confirm the back shows `Checking…` briefly, no chip on
  clean cards, fix button on broken cards, no Browser Processing dialog, and
  the click is fast (only this card + same-line neighbours).
- **T87 — Reviewer button status derived from the exact narrow plan; no
  heuristic gate (owner report 2026-12-30; QUALITY Q-A15).** The T86
  back-card quick check used `plan.detect_issues` as a fast gate; its
  documented superset false positive (`bold` on correctly bolded kana
  reading, 土竜 card 1730396660944) showed "Fix this card" when the click
  plan had zero writes (`no-parent-that-fills`) and answered "nothing to
  fix". The gate is deleted from the status path: `_request_status` runs
  `plan_reviewer_in_background` → the same narrow `plan_reviewer_preview`
  the click uses (one `window_days` band, same-line neighbours only,
  `expand_definition_duplicates=False`), maps the status with
  `_status_from_preview` / `status_from_plan`, caches the `Preview`, and
  the click reuses it (`_cached_preview`). Law: the button is shown iff
  that plan selects rows; its label names exactly the card and same-line
  neighbours with selected rows; no heuristic detector may gate the button.
  Kept: visible `Checking…`, no question-side plan, no operation re-plan,
  one plan in flight, epoch cache invalidation. Docs: Q-A12/Q-A15/Q-P1,
  AGENTS rule 13, ARCHITECTURE/PRODUCT/MVP/README/TEST_STRATEGY.
  Pinned in `tests/test_addon_load.py` (exact-plan status mapping, cached
  preview reuse, narrow planner wiring, no heuristic/whole-deck planner).
  Needs the owner's live pass (Ring 3): the 土竜 card shows no button and a
  real fix still shows/applies in one click.
- **T89 — Front-side status plan restored (owner regression report
  2026-12-30, card 浮かされる 1776525474801 / note 1776525474800; Q-A15/Q-A12/Q-P1).**
  The front button never appeared on a freshly shown question because #122
  deleted the question-side prefetch and left the question side dependent on
  a cached status from a prior answer/click; the owner reported the front
  button regression. Restored a question hook (`_on_reviewer_did_show_question`
  → `_request_status_on_show`) running the **same** exact narrow plan
  (`plan_reviewer_preview`: one band, same-line neighbours + same-word
  recovery sources, no ±2 margin/word-mate fetch), cached per epoch and
  reused by the answer hook and click; the question side shows no checking
  chip and injects the control only when `Status.front` is true, so
  back-only/clean cards stay untouched. Pinned in `tests/test_addon_load.py`
  (`test_reviewer_hooks_register_the_narrow_status_check_on_both_sides`,
  `test_reviewer_question_show_requests_the_narrow_check`,
  `test_question_hook_injects_a_front_button_when_the_plan_lands`, with
  ledger entries for the removed no-question-plan tests). Docs: AGENTS rule
  13, QUALITY Q-A12/Q-A15/Q-P1, PRODUCT/MVP/README/ARCHITECTURE/TEST_STRATEGY.
  Verified read-only on the live card's bounded band: plan selects
  `bold_cloze_word` for `浮かされて` + Definition trim, `front=True`.
- **T88 — Same-word scene recovery for a mis-mined sentence (owner report
  2026-12-30, card 1773854432334 / note 1773854432330, いとも; Q-D14/Q-A15).**
  The Reviewer showed no front button although the front had no bold: the
  mined `Sentence` was an earlier fragment of the scene containing none of
  the word, so `_bold_repair_for` planned no bold row and `status.front`
  stayed false (the plan had only Definition-trim and reading rows). A
  same-word sibling with the fuller scene sentence and the same Source
  carries the word, but is unenriched (no audio) and the Source is a book
  name, so both scene-parent and word-anchored recovery ignored it. Added
  `plan._same_word_scene_matches` / `same_word_scene_sources` and the
  fallback in `build_plan`: a mis-mined card whose own sentence is contained
  in a same-word sibling's fuller sentence (same effective word identity,
  same non-empty Source, within `±window_days`) carrying the tested word
  recovers that sentence with the tested bold, checked. The Reviewer's
  same-band read (`reviewer_neighbourhood_records`) keeps such source
  records in the local record set as non-target sources (no extra read, no
  word-mate fetch), so the narrow plan selects the Sentence row and
  `Status.front` turns true. Pinned by the same-word recovery tests in
  `tests/test_plan.py` and
  `test_reviewer_neighbourhood_records_includes_same_word_recovery_sources`
  in `tests/test_background_plan.py`; QUALITY Q-D14/Q-A12/Q-A15/Q-P1,
  TEST_STRATEGY, ARCHITECTURE/PRODUCT/MVP/README checked. Verified read-only
  on the live note's bounded band: plan writes `Sentence` (full scene with
  `<b>いとも</b>`), reading, Definition trim; status `NEEDS`, `front=True`;
  source sibling untouched.
- **B9 — Dictionary spelling for kana expressions** (owner ask 2026-11-16;
  text in [`FUTURE_FEATURES.md`](FUTURE_FEATURES.md) §F2, design in
  [`BULK_FIX.md`](BULK_FIX.md) dimension 4 / slice 4). Rewrite a kana-only
  `Expression` to its kanji spelling (いきなり → 行き成り, ときに → 時に)
  using an offline dictionary — never a hand-written table. This is a new
  non-empty write on `Expression` (QUALITY Q-D2 needs a seventh approved
  write first), so it ships opt-in with a preview diff, its own badge and
  the run log. Exactly one dictionary form, or the card is reported and left
  alone; the T14 word-like gate applies (ときに is 時 + に). The same lookup
  also supplies bold-match candidates in the other spelling direction.
  Blocked on: dictionary source decision, QUALITY amendment, Ring 3 sample
  review. Not started.
- **B10 — Bold when the sentence spells the word differently.** Shipped as T19
  via offline MeCab morphological analysis (`normalize.MorphToken`,
  `plan._is_morph_match`, `plan._bold_repair_for` Tier 5 with
  `batch_bold_inflected: true`). Closed Issue #1.
- **B2 — Rendered card preview.** Render each row's real front/back HTML
  (Anki's card rendering API) in a side pane, so a reviewer sees the card as
  the template shows it rather than as field values. **Owner verdict
  2026-11-29:** the display-only UI pass (T38) was rejected for exactly this
  gap — the dialogs describe the plan, not the card. Issue #31 carries the
  acceptance criteria (rendered before → after, highlighted changed span,
  playable media, one row per card); start there, not from
  `report.change_summary`.
- **B3 — AnkiWeb release.** ~~Package script~~ (shipped as T20),
  numeric package id so AnkiWeb can deliver updates, and a changelog.
- **B4 — Multi-note-type configuration.** Today one deck + note type and one
  field-name set; a per-note-type field mapping would let the same install
  serve a second mining setup.
- **B5 — Review ergonomics for guards.** Shipped as T21 (badge tooltips,
  detail-pane explanations, filter bar, check-column guard-reason tooltips with
  manual override tracking).
- **B12 — Fix a card's neighbours; do not re-fix a fixed card** (owner ask
  2026-11-25; decisions 2026-11-26). **Shipped as T36** (2026-11-27): scope
  propagation to the same subtitle line (`fix_neighbours`, checkbox on by
  default), clean-run `applied_tag` semantics, and the issue-#9/#20 inline
  reading pipeline. The original design notes are kept below for the record.
  The three owner requests, and the choices made, are recorded here so
  implementation follows them instead of re-litigating.

  **The requests.**
  1. A checkbox: *fixing a card fixes its neighbours* (when on).
  2. *No need to re-fix a fixed card* — the tag question: is `applied_tag`
     enough, or must the deck be re-planned?
  3. The add-on must **explain all of this to the user in plain language** —
     the feature is invisible unless the UI says what it does.

  **Where it stands today (read from the code, 2026-11-26).**
  - **Scope is a hard cap (Q-C6).** The Tools entry targets the newest
    `preview_last_n` notes; the Browser entry targets exactly the selection;
    every other note of the configured deck stays a *source* only
    (`plan.build_plan(scope_note_ids=...)`, `collection_io.plan_preview`). A
    neighbour is never pulled into the target set — the gap request 1 names.
  - **The Apply is already a fixpoint (Q-A2).**
    `collection_io.apply_plan_to_fixpoint` re-plans the *same scope* on the real
    post-write state, so a cascade *inside* the selection (a source fixed here →
    a selected child fills) is resolved in one Apply; a neighbour outside the
    selection is not touched.
  - **"Neighbour" already has a precise meaning.** Scene siblings — an enriched
    card (has `Sentence Audio`) whose normalized `Sentence` *contains* the
    card's, found by `matching.find_scene_parents` within ±`window_days`; and
    word siblings — same `normalize.word_key(Expression, reading, furigana)`
    (`matching.word_groups`).
  - **Already-applied work is detected by value, not by tag.**
    `applier._already_applied` skips a row whose field already holds the planned
    value; `_is_stale` reports a conflict. `applied_tag` (`auto-filled`) is
    added to every note a run writes (`applier.decide`) and never propagates
    (`plan._reserved_tags`), but `plan.build_plan` today only ever *skips* notes
    carrying `optout_tag` (`no-autofill`); `auto-filled` is not consulted by the
    planner at all.

  **Decisions (owner, 2026-11-26).**
  1. **Neighbour = same scene line only.** A subtitle mined into several cards;
     selecting one also targets the others from that same line (the scene
     siblings above). **Same-word** and **same-episode/time** neighbours are
     explicitly out of scope for now — they can become extra options later.
  2. **Checkbox default ON.** Safe because the set is the bounded same-line one
     and the preview still shows every row before the user presses Apply.
  3. **Tag semantics are split.**
     - `auto-filled` = *"the add-on is finished with this card"*. Added **only
       when the card ends the run with nothing left to do** (no skipped,
       guarded or residual rows). A half-fixed card is **not** tagged, so the
       tag is trustworthy.
     - `no-autofill` (the existing `optout_tag`) = the permanent lock ("hands
       off, I manage this card"); the planner already never targets it.
     - `auto-filled` stays a **hint/filter** ("hide cards already fixed"), never
       a reason to skip planning. Correctness remains the value-based plan +
       fixpoint (Q-A2); the whole deck is never re-scanned — only in-scope cards
       are planned (Q-P1).

  **Explain it to the user (request 3).** The add-on must:
  - label the checkbox plainly ("Also fix the other cards mined from the same
    subtitle line");
  - say so in the header when the scope grows ("fixing N card(s); M neighbour(s)
    added by propagation"), because the preview is the truth (Q-C4);
  - explain the two tags in the preview and `README.md` — what `auto-filled`
    means, what `no-autofill` does, how to use each;
  - use badges/tooltips (the T21 pattern) for any new prop-sourced row, so
    nothing arrives unexplained.

  **Implementation sketch.** A pure
  `plan.expand_scope_with_neighbours(records, cfg, selected_ids) -> list[int]`,
  called from `plan_preview` when the option is on (pure core, Q-S1); a
  `fix_neighbours` config key for the default; a dialog checkbox that re-plans
  on toggle (the plan is built at dialog open). Tagging moves to the end of
  `apply_plan_to_fixpoint`: add `applied_tag` only to notes that finish clean.
  Guardrails: bounded to `window_days`/`MAX_WINDOW_MS` (Q-C2); `optout_tag`
  neighbours stay excluded (Q-C5); the run log already covers the added notes
  (same Undo). This is **not** `batch_scene_propagation` — that gate only turns
  the scene *fills* on/off inside the existing scope.

  **Open decisions.**
  1. How "nothing left to do" is judged per note: after the whole Apply, on
     notes that have no residual rows and no owed guarded rows (a note can be
     clean at pass 2 once a neighbour supplied it).
  2. The `auto-filled` filter's exact home (preview-only filter vs. a Tools
     scope option); default off.
  3. Whether propagated notes appear as a distinct "added by propagation" group
     in the preview.
  When built: update `README.md` (usage), `QUALITY.md` (the tag semantics as an
  invariant) and `TEST_STRATEGY.md` (scope-expansion + clean-tagging tests) in
  the same commit.
- **B13 — Staged whole-deck rollout playbook (recorded 2026-12-14; not
  yet executed).** The bulk-readiness investigation's conclusion: the
  add-on is capable of a whole-deck apply, but a single-shot 18k apply is
  not worth it against the reviewer-button workflow (which fixes cards
  just-in-time, with the rendered card as visual QA). If a whole-deck
  cleanup is ever wanted, run it staged, in this order: (1) batch-dialog
  detection dry run (zero writes) — read the category counts and the
  left-alone/opted-out lists; (2) `scripts/scene_audit.py` on a *copy* —
  classes A/C/D/E/F/G must be 0 (class F = fixpoint residual, class G =
  independent fragment-under-shared-audio referee); (3) a manual Anki
  backup/export by the owner — the add-on deliberately takes none
  (`_take_backup` is a no-op, Q-P1; the pre-write JSON inverse log is the
  safety net, and Undo reaches only the *latest* run); (4) apply in
  ~1,000-note slices (the proven scale, T8) by subdeck/episode/date,
  spot-checking rendered cards and left-alone reasons between slices —
  post-write verification proves writes *landed*, not that values are
  semantically right, so per-slice human eyes are the control; (5) keep
  the reviewer button as the default workflow between outfit runs.
  Evidence behind the caution: scale proof is 1,000 notes (not 18k);
  undo at 14k notes is one unchunked UI-thread pass; several defect
  classes were historically found by the owner on individual cards
  (T27's 2,847 ruby-context cards, T46 word recovery, T55 translations)
  and bulk amplifies any undiscovered class before it is noticed.
  Full findings and measurements: `PERFORMANCE_INVESTIGATION.md`,
  "Whole-deck planning & detection investigation (2026-12-14)".
- **Docs — Consolidate `PROJECT_NOTES.md` lessons** (owner ask 2026-11-29).
  `## Lessons Learned` has grown to dozens of dated entries; fold them into
  thematic sections (matching & planning, writing & the fixpoint, Anki/Qt
  integration, performance, process), keeping each entry's *Verified by*
  line, and leave a short recent list at the end. (Derive any count at read
  time — e.g. `rg -c '^- \[' PROJECT_NOTES.md` — never hard-code it here.)
  Documentation only — no code, no behaviour change, no test-count churn.
  Update `AGENTS.md` §7 if the archive's structure changes.

- **T58 — Batch glance rows open their card (owner ask 2026-12-14, Q-A14).**
  Clicking any row in the batch window's *What will change* list or the
  expanded *left alone* list opens that note in Anki's Browser, so a bulk
  run can be spot-checked firsthand before committing. Each row carries its
  note id (`report.change_lines_with_notes`; the capped overflow row carries
  none and opens nothing) and `collection_io.open_note_in_browser` goes
  through `DialogManager.open` with a note-id search and the note's first
  card selected. The window is shown non-modally (`open_batch_dialog`
  drives it with an explicit `QEventLoop`) and a row click never hides
  it: an `exec()` dialog would block the Browser, and hiding one exits
  its loop and closes it — hide/show parking closed the window on the
  first click in both shipped attempts (owner reports 2026-12-14), so
  the Browser now simply comes front and the batch window waits behind
  it, lists and plan state untouched.
  Opening writes nothing, and Apply still re-asserts rows against the live
  collection, so an edit made while inspecting is guarded normally.
  `tests/test_report_summary.py` pins the line/note-id pairing and
  `tests/test_open_note_in_browser.py` the adapter against stubbed
  `aqt`/`anki`; the live click-through is a Ring 3 manual pass.
- **T75 — Fix selection using a named reference card (owner ask 2026-12-25,
  QUALITY Q-C2/Q-C6/Q-C7).** A card re-mined today from a scene whose enriched
  sibling was mined 619 days earlier could not be completed: scene parents
  are window-capped, so the sibling was invisible however clearly it was the
  right source. The Browser context menu gains "Mining Fixer: fix selection
  using reference card…": enter a Card ID, Note ID, or the reference's
  Expression / first field (e.g. `気軽`; accepted only when exactly one note
  of the configured note type matches — zero or several matches are reported,
  never guessed), and the usual preview plans the selection with that note
  loaded as a window-bypassing preferred source
  (`matching.find_scene_parents` `include_ids`,
  `plan.build_plan(reference_note_ids=…)`). Containment, fill-only,
  eligibility and never-copy guards are unchanged; rows from the reference
  ship checked and badged `explicit-reference`, and the reference is never a
  target unless also selected. The reference threads through the preview
  dialog and every fixpoint re-plan. Pinned in `tests/test_matching.py`
  (`test_include_ids_bypass_window_but_not_containment`),
  `tests/test_plan.py` (`test_explicit_reference_bypasses_window_only`), and
  `tests/test_addon_load.py` for Card/Note-ID and Expression resolution,
  ambiguity refusal and the exact first-field check. Owner report
  2026-12-28 (card 1798458745560 関東, reference 宿り): a word mined alone
  has a 2-char fragment below `MIN_FRAGMENT_CHARS`, so the named reference
  matched nothing — the floor is now waived for named parents only when
  the whole fragment is the tested word (sub-floor tested-word fragments
  scan named parents, never the window; anything else sub-floor, empty
  included, still matches nothing), pinned in
  `test_sub_floor_tested_word_fragment_matches_only_a_named_reference`
  and `test_explicit_reference_fills_a_two_char_word_fragment`, and
  replay-verified on the two real records (4 checked writes).

- **T76 — Bold Tier 1 locates a render-folded cloze-body (2026-12-26).** Card
  1787246517320 (note 1787246517317, 押し殺す) showed no front button although
  its Sentence had no bold: the stored cloze-body carries the trailing `…`,
  which render-folding maps to `...`, so the folded Tier-1 candidate never
  occurred verbatim in the raw Sentence and no `bold_cloze_word` row was
  planned (`cloze-word-not-in-sentence`). Tier 1 now falls back to
  `plan._wrap_first_folded_occurrence`: delimiter-trim the candidate's edges,
  locate the core under width folding, and wrap the sentence's own characters
  at the first occurrence outside markup (Q-D3 first-safe rule unchanged).
  Pinned in `tests/test_plan.py`
  (`test_bold_repair_folded_cloze_body_with_trailing_ellipsis`,
  `test_bold_repair_folded_cloze_body_with_trailing_period`,
  `test_bold_repair_folded_cloze_body_at_sentence_start`,
  `test_bold_repair_folded_cloze_body_skips_markup_occurrence_for_safe_one`,
  `test_bold_repair_folded_cloze_body_inside_markup_only_is_refused`).

- **T78 — Ordered-subsequence scene extension refuses stray junk symbols
  (owner report 2026-12-26, card 1731778667959, `PLAN_VERSION` 29→30).** A
  same-audio sibling carrying a stray `²` mid-sentence looked like the fuller
  clip: `norm_sentence_match` NFKC-folds `²` to `2`, so the clean card's key
  was an ordered subsequence of the corrupted sibling's key, and expansion
  copied the `²` into `Sentence` and `Sentence (furigana)`. Every inserted span
  in `normalize.is_ordered_subsequence` must now be a speaker/source tag or
  carry kana/kanji content; lone symbols/digits and punctuation-only insertions
  are rejected. Pinned by
  `test_corrupted_same_audio_sibling_with_junk_symbol_never_overwrites_clean_card`
  and the insertion-guard assertions in
  `test_is_ordered_subsequence_detects_middle_insertions_and_rejects_conflicts`.

- **T79 — Conditional `ば` recognized in the morphological auxiliary tail
  (owner report 2026-12-27, `PLAN_VERSION` 30→31).** Hand-bolding
  `<b>思えば</b>` on a card for `思う` (`今 <b>思えば</b>しかたなかったことかな とも思う`)
  was judged foreign and moved onto the later verbatim `思う`: MeCab splits
  the conditional `ば` off the verb/adjective/auxiliary stem as `助詞`
  (`思え` + `ば`), which `_morph_tail_is_auxiliary` excluded while already
  allowing conjunctive `て`/`で`. Adding `ば` to that closed particle list
  covers recognition, Tier-5 placement (`<b>読めば</b>` whole instead of
  `<b>読め</b>ば`), anchoring, the over-extension guard and the Reviewer
  front gate in one edit. Pinned by
  `test_bold_repair_already_correct_on_conditional_ba_is_noop`,
  `test_bold_repair_places_full_conditional_ba_surface`, and the `ば` cases in
  `test_morph_auxiliary_tail_accepts_uncontracted_and_aspectual_forms` in
  `tests/test_plan.py`.

- **T80 — Identity cascades: one click fixes everything it joins
  (owner report 2026-12-29, card 1726252908976).** The floating Reviewer
  button fixed the reviewed card (13:37 run log: `Expression` 強く→強い,
  bold, `Frequency`) and offered the fix again on the same card 55 seconds
  later (13:38 log: 40 rows on 11 other cards, the reviewed card itself
  untouched). Root cause: the repair changed the card's `word_key`, joining
  same-word duplicates mined under the dictionary form that the first
  probe could not fetch (word-mate fetch keyed on the mined spelling) or
  band-reach — a write changing its own scope predicate, invisible to both
  the pre-write closure (Q-C12) and the frozen-scope fixpoint passes.
  Scope expansion now groups duplicates by post-repair identity
  (`plan._effective_word_key`: furigana base when it differs, is word-like
  and describes the word), the bounded word-mate fetch also terms on the
  furigana base, and a Reviewer click regrows its scope at fixpoint end —
  re-probing expansions-on with a fresh bounded fetch and applying what it
  finds in the same run until that probe is clean (Q-A2). Pinned by
  `test_inflected_root_joins_dictionary_duplicates_in_one_apply`,
  `test_dictionary_root_joins_inflected_duplicate_in_one_apply`,
  `test_bounded_scope_records_fetch_furigana_base_word_mates`
  (all fail pre-fix). Scope/fetch only — no `PLAN_VERSION` bump, as with
  the Dec-26 closure. **Superseded by T82** (the fresh-plan regrowth form
  was too slow and is replaced by effective-identity grouping and the
  in-memory closure check).

- **T81 — Regrowth backstop on every Apply path (owner decision
  2026-12-29).** T80 gave the Reviewer click the expansions-on regrowth
  probe; the Browser preview Apply and the batch Fix get it too, so no
  Apply path can certify a smaller world than the next run sees and
  offer the same card twice. Regrown rows remain default-selected only;
  rows the user unchecked in the preview stay excluded. **Superseded by
  T82** (kind-based regrowth deleted; the closure check now runs on every
  Apply with no meta switch).

- **T82 — Clean fixpoint fetch: interval bands, one word identity,
  shared engines, in-memory closure growth (owner report 2026-12-29:
  first regrowth fix took 10s and froze Anki).** The regrowth re-probe
  fed the expanded scope back into the min-to-max span reader, loading
  172 days / 9,197 notes and cold-starting the engines per plan. Rebuilt
  from the ground up: `_bounded_scope_records` reads merged ±2-band
  intervals per root (never the span across far-apart roots), terms
  word-mates on both the mined Expression and its furigana base, and
  iterates closure with targeted fetches (mates, plus the band of any
  newly reached scope member) until stable; `normalize.effective_word_key`
  is the single post-repair identity used by duplicate expansion, planner
  word groups, donor resolution and the bridge guard; the furigana/morph
  engine pair is created once per Apply and shared across every pass;
  and the fixpoint's termination check re-runs closure over the in-memory
  snapshot when a pass clears, adopting any root growth with targeted
  fetches only — the `kind`-gated fresh-plan regrowth path is deleted.
  Regrown rows remain default-selected only (unchecked preview rows stay
  excluded). Pinned by `test_band_intervals_*`, `test_bounded_scope_records_reads_each_root_band_not_the_whole_span`,
  the `effective_word_key` tests in `tests/test_normalize.py`, and the
  growth tests in `tests/test_apply_fixpoint.py`; QUALITY Q-A2/Q-C4/Q-C12
  and TEST_STRATEGY amended.

- **T83 — Context-anchored bolding and space-merged cleanliness for scene formatting porting (owner report 2026-12-29: 倒産 1743250030349 → オーナー 1743250066935; `PLAN_VERSION` 33→34).**
  Word-mined cards with empty `cloze-*` whose tested word repeats in the
  sentence (two occurrences of `オーナー`) previously failed `_expansion_anchor`
  and `_fragment_anchored_sentence`, demoting the formatting/speaker port as
  `fragment-not-recoverable` unchecked (`<b>倒産</b>` left in place) and
  blocking `_slice_formatting_writes_for`. In addition, merging `<br>` breaks
  into a space (`この美術館 なくなっちゃう…`) raised `padding_spaces` by one,
  causing component-wise `layout_strictly_cleaner` to reject the cleaner layout.
  Added `plan._bold_context_anchored_sentence` (anchors the card's single valid
  bold span via surrounding speaker-marker-free text, refusing ambiguity or
  missing context, wired into `_scene_writes_for` and
  `_slice_formatting_writes_for`), switched `normalize.layout_strictly_cleaner`
  to lexicographic strict order `(mid_clause_breaks, breaks, padding_spaces)`,
  and added a strictly-cleaner equal-`mod` fallback (while preventing a
  strictly cleaner card from being pulled back onto a dirtier earliest sibling)
  in `_shared_audio_matches`. Pinned by
  `test_layout_cleanliness_lexicographic_allows_space_merged_lines` in
  `tests/test_normalize.py` and
  `test_slice_formatting_word_mined_repeated_word_inherits_speaker_and_breaks`,
  `test_slice_formatting_longer_donor_ports_repeated_word_by_context`, and
  `test_slice_formatting_shared_audio_cleaner_sibling_and_context_anchor_guards`
  in `tests/test_plan.py`. QUALITY Q-D16, ARCHITECTURE, and TEST_STRATEGY
  updated.

- **T84 — Finite-ending insert-only expansions stay answer-side (owner
  report 2026-12-30, card 1740083446249; Q-A12).** The Reviewer button
  appeared on the question side for 行く行く because its expansion only
  rewraps one line and inserts the hesitation `んっ` inside an already
  correctly bold, noun-final block (…院長夫人, no terminal punctuation,
  every scene sibling alike): `んっ` was missing from the interjection
  list and no exemption applied. The front gate now judges the stored
  sentence's own completeness — an insert-only expansion under the
  containment key into a sentence ending finitely (terminal punctuation
  or a finite subtitle ending, never a continuative て/で/を/に/は/が/と/へ
  fragment ending) is answer-side enrichment whatever it inserts, while
  rewrites of stored text and fragment completions still mark the front;
  `んっ` also joins the interjection vocabulary. Pinned by
  `test_a_hesitation_inserted_inside_a_finite_sentence_is_answer_side`
  and the metamorphic `test_insert_only_expansions_into_a_finite_sentence_stay_answer_side`
  (hesitation tokens and a whole inserted line; red pre-fix) in
  `tests/test_reviewer_status.py`; QUALITY Q-A12, MVP and TEST_STRATEGY
  amended. Verified read-only on the live card's bounded window: status
  stays answer-side `NEEDS` (both expansion rows retained), `front=False`.
  Restart Anki after merge/pull to pick up the change.

## Working agreements (from experience)

- One user request = one workstream: finish, verify on a copy, commit, push,
  watch CI.
- Docs change with behaviour in the same commit (see `AGENTS.md` §6).
- Real-collection verification happens on a copy, never on the live profile.
- Root-level scratch files (`*.backup`, `debug_*.py`, probe collections) must
  never be committed — `dist/`, `meta.json`, `__pycache__/` are gitignored for
  the same reason.
- Numbers in docs (default config values, field names) are facts: re-verify
  or delete them. Test counts are never hard-coded — derive them at read time
  (`python3 -m pytest --collect-only -q`) or omit them.
