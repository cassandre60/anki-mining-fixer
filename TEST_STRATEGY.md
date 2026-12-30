# Mining Fixer — Test Strategy

Answers: *how do we mechanically prove `QUALITY.md` stays true?*

```text
QUALITY.md (WHAT must hold)
    ↓
TEST_STRATEGY.md (HOW it is verified)
    ↓
tests/ · linters · ad-hoc real-collection runs · CI
```

## The rings (cheap → expensive)

Every behaviour is verified in exactly one ring — the cheapest ring that can
observe it. A new check goes in the innermost ring that can see the behaviour
and moves outward only when it needs more of the real world.

| Ring | What | Where it runs | Cost |
|---|---|---|---|
| **Ring 0 — pure units** (`tests/test_normalize.py`, `test_fieldconfig.py`, `test_matching.py`, `test_plan.py`, `test_plan_invariants.py`, `test_applier.py`, `test_batch.py`, `test_report_summary.py`, `test_replan.py`, `test_reviewer_status.py`, `test_settings_model.py`, `test_invariants.py`, `test_layer_boundary.py`) | Every pure function against plain values: normalization keys, field semantics, parent ranking, plan guards and badges, the apply/undo decision matrix, the batch policy (tiers, group and note atomicity, review shortlist), the report and glance rendering (human labels, capped lists, each glance line paired with its note id), the interactive re-plan queue (coalescing, caching, stale results), the Reviewer control's status mapping (hidden unless actionable, fixed feedback, neighbour counts, locked/left/error internal states, and the Q-A12 front gate's completeness rule — insert-only expansions of finitely ending correctly bold sentences stay answer-side whatever is inserted, while rewrites and fragment completions stay front), the settings registry (packaged-key coverage, kind support, coercion, validation, JSON merge), HTML escaping and bridge-message parsing, **property-based invariants** over generated plans (every write's precondition holds, apply→undo restores exactly, re-running is a no-op, an edited field aborts its note) and over `build_plan` itself (determinism, untouched inputs, row old-value/badge/scope/tag-superset laws, and a bounded Q-A2 fixpoint over generated single records and scene pairs in `tests/test_plan_invariants.py`), and the AST-enforced layer boundary. No Anki, no Qt, no collection, no network. The pinned issue-#10 `test_expansion_inherits_hand_corrected_sentence_when_cloze_body_empty` (hand-corrected sibling; empty `cloze-*`; checked `Sentence` + ruby; `bold-retargeted-to-expression`; Q-A2 fixpoint) and shared-audio speaker/layout porting (`test_selected_card_ports_formatting_and_speakers_to_same_audio_neighbours`, `test_selected_card_receives_formatting_from_newer_same_audio_sibling`, `test_both_selected_cards_port_formatting_from_the_newer_one`, `test_selected_card_receiving_is_refused_when_newer_siblings_disagree`, `test_selected_card_receiving_requires_a_strictly_newer_source`, `test_receiving_source_beats_older_layout_majority_carrying_a_payload`, `test_receiving_picks_the_newest_of_two_newer_siblings_sharing_a_layout`, `test_receiving_from_a_far_sibling_is_trusted_as_exact_text`, `test_shared_audio_receiving_requires_a_selected_candidate_with_known_mod`, `test_selected_card_receiving_from_an_older_sibling_ships_checked`, `test_selected_card_receiving_refuses_two_older_layouts`, `test_receiving_is_a_no_op_when_newer_sibling_shares_the_candidate_layout`, `test_equal_mod_receiving_stays_divergent_against_a_payload_majority`, `test_receiving_port_is_stable_across_fixpoint_passes`, `test_earliest_created_sibling_anchors_layout_against_an_outlier`, `test_earliest_created_card_never_receives_layout_in_reverse`, conflicting-edit refusal, `mod` guard, arrow-noise guard, divergent unselected layout guard) live in `tests/test_plan.py`. | CI | ms–2 s |
| **Ring 1 — golden acceptance** (`tests/test_golden_scene.py`) | The pipeline must reproduce the author's real manual fix (診察, from scene 至急) **byte-for-byte on all five fields** plus the tag union, from a frozen fixture (`tests/fixtures/golden_scene.json`). This is the anchor: if it moves, behaviour moved. | CI | ms |
| **Ring 2 — add-on contracts** (`tests/test_addon_load.py`, `test_background_plan.py`, `test_preview_model.py`, `test_open_note_in_browser.py`) | Imports the package *the way Anki does* (folder name → package, stubbed `aqt`), asserting the Tools entries are added once, the banner reports the packaged version, a missing main window does not raise, the settings action fires its opener, and the Browser context-menu action appears **only** when notes are selected (ids captured when the menu opened). Also pins the background planning adapter (`QueryOp` wiring, record-snapshot copy, synchronous fallback) and the Browser-opening adapter behind a batch glance-row click (`open_note_in_browser`: `DialogManager.open` with a note-id search and first-card selection, nothing written, failures return `None`), and, where real PyQt6 is installed, the preview table model's check state, manual overrides and filtering, and the Reviewer control wiring: the card filter/bridge hooks are registered, both the question and answer hooks are registered (Q-A15/T87/T89), `reviewAnswer` renders the visible disabled `Checking…` chip with no cached status, `reviewQuestion` renders no checking chip and injects the front button when the question hook's narrow plan lands with a front-broken status (a back-only or neighbour-only cached status stays off the question), hidden for clean-cached/locked cards (nothing inserted), visible for a cached needs status derived from the exact plan (floating bottom-right, no layout space), the label names a neighbour exactly when the cached plan selects rows for it, both hooks request the narrow plan (never a heuristic detector or the whole-deck planner), the answer hook reuses the question's cached result, the click reuses the cached narrow preview, sticky statuses survive only for one epoch, kept visible after a fix on the side that was clicked, the question redraw passes both sides to `_showQuestion`, and only a bridge message naming the current card is routed (a status message starts no work; a fix message routes to the click). `test_background_plan.py` pins that the reviewer plan reads one local neighbourhood band/scoped snapshot with `expand_definition_duplicates=False` (no ±2/word-mate fetch) and its background wiring. Catches "add-on failed to load", menu-wiring and re-plan regressions. | CI (the PyQt6 model test skips without Anki) | ms |
| **Ring 3 — real-collection verification** (ad-hoc scripts, not committed as tests) | Apply + undo against a **copy** of the real collection (every checked write lands verbatim, guarded-only notes untouched, undo restores exactly); the audit builder's `--last`/`--note-id` scope and package round-trip; the entry point against the real `aqt` package. A live-GUI pass is manual: apply from the Browser selection, then close the Browser and quit Anki, watching the debug console — Anki's legacy-editor teardown has its own known crash (see `AGENTS.md`), and no headless harness here reproduces the Browser's save/close path reliably. The Reviewer control is the same kind of manual pass (Q-A15/T87 exact narrow plan): on a collection **copy**, review cards and confirm the question side runs the same narrow plan invisibly (no checking chip), a front-broken card (missing bold target, fragment sentence) gets its front button before the answer, the back shows `Checking…` briefly, no chip appears on a clean card (no false "Fix this card → nothing to fix", including the 土竜 card), editing in the Browser shows no "Processing…" dialog; if the plan selects rows for the card or a same-line neighbour, the button appears naming exactly the cards with rows and one click applies the cached fix quickly (this card + same-line neighbours only), leaving **Fixed ✓** on that side, a second click writes nothing, `Tools → Mining Fixer: undo last run` restores exactly, and no MeCab process accumulates across cards. (The historical question-side pass was confirmed on the author's machine, 2026-12-06, under the earlier probe design.) The settings window is another manual pass: open it, toggle the reviewer control and a fixing dimension, save, confirm the next card/run obeys the new values, then restore defaults and cancel to confirm nothing is written until Save. | Author's machine, on demand | seconds–minutes |
| **Ring 4 — CI gate** (`.github/workflows/tests.yml`) | `ruff check` + `ruff format --check` + `pyright` + the whole suite on every push and PR, with **no Anki installed**. The test-integrity check compares the PR diff against its base and refuses removed test declarations or assertions, new skip/xfail markers, and new suppressions. The diff-scoped mutation gate mutates changed core lines and fails on surviving mutants unless explicitly exempted. The frozen scene audit runs class F (residual must be 0 rows) and class G (no fragment under borrowed audio) over a committed card capture, with no collection or media. Green exit code is the gate. | GitHub Actions | ~15 s–minutes |

Ring 3 exists because Rings 0–2 cannot see Anki's own API behaviour. It is
deliberately not a committed test: it needs a real collection, which CI does
not have and must never be given.

## Test-integrity gate (no silent weakening)

A green suite is only meaningful if the suite itself is intact. The PR gate
(`scripts/check_test_integrity.py`, pinned by
`tests/test_test_integrity_check.py`) scans `git diff BASE...HEAD` and refuses:

- removed test declarations (`def test_…`);
- removed assertion-like lines in test files;
- added `pytest.mark.skip`/`skipif`/`xfail` markers; and
- added suppressions (`# noqa`, `type: ignore`, `pyright: ignore`, …) in any
  file.

It is a tripwire, not proof: intentional removals need an explanation in the
PR, and the owner decides whether the coverage moved. `main` requires pull
requests and the `suites` status check; `.github/CODEOWNERS` marks `tests/`,
`QUALITY.md`, `TEST_STRATEGY.md`, `.github/`, `.gates/` and the gate scripts
as reviewer-owned (require code-owner review in branch protection if you want
GitHub to enforce those paths).

## Diff-scoped mutation gate

`scripts/check_mutation_gate.py` (pinned by
`tests/test_check_mutation_gate.py`) complements the integrity tripwire: a
test can remain present yet stop asserting anything. On every PR it takes
the added/changed Python lines in `mining_fixer/`, generates small token
mutants (comparisons, booleans, arithmetic, containment/identity), runs the
fast suite for each, and fails on any surviving mutant. Only changed lines
are mutated, so the gate stays proportional to the diff.

Equivalent mutants need a written reason in `.gates/mutation-exemptions.json`
(`file`, `line`, `original`, `replacement`, `reason`); the file is protected
by CODEOWNERS. The exemption count is ratcheted by the protected
`.gates/mutation-ratchet.json` (`max_exemptions`, currently the audited
equivalent set): the gate fails when the list grows, so adding one requires an
explicit owner-reviewed baseline update with its justification. The gate reports killed/exempt/invalid
counts and is not a substitute for the full-suite/hypothesis gates. CI runs
it as:

```bash
python3 scripts/check_mutation_gate.py --base origin/main
```

Do not run the mutation gate locally on the author's machine (AGENTS.md
rule 3).

### Nightly full-file baseline

`.github/workflows/mutation-nightly.yml` runs the same gate with `--all-lines`
over the pure-core modules (`replan`, `applier`, `batch`, `fieldconfig`,
`matching`, `normalize`, `settings_model`), each with its targeted test
modules. `report.py` is deliberately excluded: it is presentation/R2, where
full mutation on human-readable prose is low-value; its exact-string tests
remain in the normal suite. It is a scheduled/dispatchable T3 job, not a PR
check. Survivors fail the nightly and are triaged with a test or a protected
exemption. `plan.py` is excluded until its large full-file mutant set gets a
split/parallel plan. Each CI job runs one module with `--all-lines --paths
<module> --test-cmd ... --timeout 180`; dispatch it with:

```bash
gh workflow run mutation-nightly.yml --ref main
```

## Frozen scene audit (class F/G in CI)

Ring 3's whole-selection audit previously ran only on a copy of the live
profile. `scripts/scene_audit.py --fixture tests/fixtures/real_cards.json.gz`
runs the same class F/G gates over a committed card capture, with no Anki,
collection or media: apply the default selection to a fixpoint in memory,
re-plan the same scope (the residual must be **0 rows**), and check that no
card keeps a fragment sentence under borrowed audio. CI runs it on every push
and PR; the loader/dedupe and both classes are pinned by
`tests/test_scene_audit_frozen.py`, which also runs the same F/G check over
the canonical golden parent/child fixture (`tests/fixtures/golden_scene.json`).

## Coverage contract (no duplication)

- Every pure function is pinned in exactly ONE ring.
- The **apply and undo decision matrix** lives in `tests/test_applier.py`
  against a dict-backed fake `NoteState` reader — including the cases that
  matter: one stale row skipping a whole note, re-run detection, tags-only-add
  with a tag gained since preview, `applied_tag` on written notes, undo of
  edited notes, idempotent undo, and the undo-log lookup (newest log across
  the current and the pre-rename `mining_backfill` folder, none when the
  newest log is unreadable).
- **The interactive re-plan queue** lives in `tests/test_replan.py`: one
  worker at a time, the newest state wins, finished states are cached, stale
  results are never shown, and a failure does not retry the same state.
  `tests/test_background_plan.py` pins the `QueryOp` wiring, the record
  snapshot copy and the synchronous fallback; `tests/test_preview_model.py`
  pins check state, manual overrides and filtering against real PyQt6 where
  installed.
- **The repair pipeline** (bulk-fix dimension 2) is pinned in
  `tests/test_normalize.py` (real deck values, tail arrows stripped while
  line breaks, spacing and bold markup stay untouched, idempotence,
  mid-line arrows kept; the stray horizontal bars (U+2015) the Mining
  cards' Sentences carry are stripped by the owner's 2026-11-20
  `strip-dash` rule — `test_repair_strips_stray_horizontal_bars`; the
  line-tail dash variants (em/en dashes, box-drawing bars, two-/three-em
  dashes) are stripped only at tails while a mid-line dash stays —
  `test_repair_strips_line_tail_dash_variants_only`,
  `test_repair_strips_two_and_three_em_dashes_at_line_tails` (owner report
  2026-12-20, card 1739565353435);
  `flatten-div-blocks` turns the real 淀む value's 39
  `<div>` wrappers into the four `<br>` lines with the bold intact, keeps
  inline parts and spacing, drops whitespace between block tags),
  `normalize-parens` converts speaker/stage tags (short parenthesised names,
  the repo's speaker-paren notion) to the Japanese-style full-width
  `（name）` — every tag in a line-opening run, verified against a generated
  reference (`test_normalize_parens_run_matches_a_generated_reference`), with
  the ruby limit on visible length (`test_normalize_parens_ruby_run_counts_visible_not_raw_length`,
  owner report 2026-12-20, card 1787959009852); longer or nested pairs stay
  (issue #16); inner padding is
  stripped in the plain Sentence but the engine token space inside a ruby
  speaker tag is kept and restored (`test_normalize_parens_ruby_keeps_the_engine_space`,
  owner report 2026-12-17), and `tests/test_normalize_properties.py` pins
  repair-pipeline idempotence over generated subtitle strings and rule
  subsets (plus visible-text preservation for `flatten-div-blocks`), and
  normalizer idempotence/override consistency for `norm_sentence`,
  `norm_reading`, `furigana_base`, `reading_from_furigana`,
  `trim_definition_line_breaks` and `override_furigana_reading`; the
  rule loop repeats until stable, so a cleanup that exposes another rule
  (`➡―` → `strip-dash` exposes a tail arrow) finishes in one call,
  `tests/test_plan.py` (checked write
  with rule badges, off without rules, exclusivity with expansion/bold,
  tested-word occurrence guard, unknown-rule warning; the strip is
  Sentence-field-only — the ruby ("Sentence (furigana)") and the
  Definition are untouched — and shipped on by default in
  `config.json` —
  `test_a_stray_dash_is_stripped_from_the_sentence_field_only`,
  `test_strip_dash_is_on_by_default_in_the_shipped_config`) and
  `tests/test_batch.py` (the on-by-default `batch_repair_sentence` tier
  with its opt-out key). The audit's class **E** (no block markup in a
  sentence field) is the whole-selection gate.
- **Bold repair** (template contract) is pinned in `tests/test_plan.py`:
  the five tiers (cloze-body, Expression verbatim, reading-derived
  surface form, whole reading, inflected / alternate-kanji form),
  markup-only verification, several-distinct-candidate ambiguity reported,
  **Q-D3 owner rule: a repeated occurrence of the chosen candidate no
  longer blocks bold repair — bold the first safe occurrence in reading
  order, markup-only, still exactly one bold**
  (`test_bold_repair_repeated_word_bolds_first_occurrence_not_guessed_candidate`,
  `test_repeated_reading_form_bolds_first_occurrence`,
  `test_bold_repair_refuses_ambiguous_multiple_inflections`, and real-card
  `test_repeated_word_real_card_bolds_first_occurrence_note_1785869567289`
  in `tests/test_real_cards.py`; both new repeated-word tests fail on the
  pre-change planner), the word-like gate (a clause-like Expression such
  as 漢字は読めるようになりたいかな is refused with
  `expression-not-word-like`; an over-long word is skipped too), and the
  listening predicate (tag + audio; no-gloss/no-frequency/audio shape;
  Frequency-without-glosses still repaired). The shipped-class/left-alone
  split comes from the 2026-11-16 census (BULK_FIX slice 8). The word is
  located under width folding, so a subtitle dump's half-width katakana
  (`ｽﾍﾟｸﾄﾗﾑ`) still matches the full-width word (`スペクトラム`) —
  `test_bold_moves_onto_a_half_width_katakana_spelling`. Punctuation-wrapped
  bold tags (such as `<b>とんでもない></b>` on repeated words or `<b>芸者&gt;</b>`)
  are trimmed so the outer delimiters move outside `<b>...</b>` without altering
  renderable characters (`strip_renderable` equality) —
  `test_bold_repair_trims_punctuation_on_repeated_word`. Inflected forms
  (淀む → `<b>よどん</b>だ`, 読む → `<b>読め</b>`) and alternate kanji
  (日差し → `<b>日射し</b>`) are recognized and placed via `morph_tokenizer`
  without guessing — `test_bold_repair_recognizes_inflected_span_with_morph_tokenizer`
  and `test_bold_repair_places_inflected_bold_with_morph_tokenizer`. An
  already-correct single bold on a contracted progressive inflected form
  (`演じてる`, MeCab `演じ`+`てる`, alongside an unbolded `演じる`;
  issue #33, note 1737389630752) is left alone and the second plan is a
  no-op — `test_bold_repair_already_correct_on_te_ru_progressive_is_noop`.
  The auxiliary tail is one predicate shared by recognition, Tier-5
  placement, anchoring and the Reviewer front gate, so the uncontracted
  progressive/resultative and aspectual forms are recognized identically
  (note 1746128230158: `磨いていた` = 磨い+て+い+た must not move its bold
  or draw the front button) as well as conditional `ば` (`思えば` = 思え+ば
  alongside an unbolded `とも思う` — owner report 2026-12-27) while a
  content-verb tail still fails —
  `test_bold_repair_already_correct_on_uncontracted_progressive_is_noop`,
  `test_bold_repair_already_correct_on_conditional_ba_is_noop`,
  `test_morph_auxiliary_tail_accepts_uncontracted_and_aspectual_forms`,
  `test_existing_bold_anchor_accepts_uncontracted_progressive_span`,
  `test_bold_repair_places_full_uncontracted_progressive_surface`,
  `test_bold_repair_places_full_conditional_ba_surface`,
  `test_an_inflected_bold_recognized_by_morph_is_answer_side` — with the
  duplicated-visible-bold retention
  `test_a_duplicated_inflected_bold_is_still_a_front_defect` (all fail on
  the pre-fix planner/gate).
  An over-extended stored `cloze-body` (note 1778943771977: `しかと引` for
  確と/しかと) is never bolded or recognized: the reading tier places the
  bold instead, an existing bold on the over-extended span is retargeted,
  detection flags it, scene anchors and `_single_bold` skip it, and when no
  tier can prove the span the card is reported `cloze-body-overextended` —
  `test_bold_repair_does_not_extend_cloze_body_past_the_tested_word`,
  `test_bold_repair_overextended_cloze_body_with_morph_tokenizer`,
  `test_bold_repair_retargets_bold_off_overextended_cloze_body`,
  `test_bold_repair_reports_cloze_body_overextended_when_unprovable`,
  `test_trusted_cloze_body_keeps_legitimate_surface_forms`,
  `test_placeable_bold_candidates_exclude_overextended_body`,
  `test_single_bold_does_not_wrap_overextended_body`,
  `test_expansion_anchor_skips_overextended_cloze_body`,
  `test_bold_issue_detection_flags_overextended_span_but_not_inflected`
  (all fail on the pre-fix planner). Legitimate inflected bodies
  (読め, 増えて, 演じてる) and internally-split compounds (響き渡る) stay
  trusted — `test_bold_repair_keeps_legitimate_inflected_cloze_body`.
  The final-sentence invariant (Q-D3, owner report 2026-12-21, card
  1777325498865: `騎士(ナイト)` — the tested word inside an inline
  annotation, deleted by expansion repair after the bold was placed) is
  pinned in `tests/test_plan.py`:
  `test_an_expansion_keeps_the_bold_when_the_tested_word_is_the_inline_annotation`
  (checked expansion carries exactly one `<b>ナイト</b>`, no strip badge,
  ruby base-matches, second plan empty),
  `test_bold_repair_keeps_the_tested_word_without_a_cloze_body` (the
  candidate-aware guard on a cloze-less card),
  `test_the_final_sentence_check_demotes_a_write_that_deletes_the_tested_word`
  (a synthetic word-deleting checked write is held back `bold-anchor-lost`
  with its paired audio, and the card's own sentence is bolded instead),
  `test_the_final_sentence_check_restores_bold_on_a_checked_expansion`,
  and `test_the_final_sentence_check_never_invents_bold` (listening front
  and word-absent cards untouched). All five fail on the pre-fix planner.
  Direct unit tests pin the rest of the new surface (mutation-gate
  survivors from the first CI pass, closed with tests rather than
  exemptions):
  `test_guarded_sentence_repair_retries_without_strip_inline_readings`,
  `test_guarded_sentence_repair_refuses_when_the_retry_still_destroys_the_anchor`,
  `test_sentence_repair_write_names_the_expression_when_no_cloze_body`,
  `test_sentence_has_tested_bold_recognition` (verbatim / foreign /
  reading-clause morph match),
  `test_the_final_sentence_check_demotes_a_duplicated_bold_expansion`,
  `test_the_final_sentence_check_respects_a_listening_tags_write`,
  `test_mixed_inline_annotations_move_only_the_non_tested_reading`, and
  `test_scene_ruby_fill_restores_the_ruby_speaker_space`.
- **Slice formatting porting** (QUALITY Q-D16, owner reports 2026-12-21/24/25,
  cards 1742216763802 / 1742216792268 / 1743106029208 / 1746200123760 /
  1746199976852) is pinned in `tests/test_normalize.py`
  (`test_extract_formatted_slice_matches_contiguous_span_and_preserves_layout`,
  `test_extract_formatted_slice_refuses_ambiguous_and_boundary_misses`,
  `test_extract_formatted_slice_ports_speaker_tags_and_refuses_extra_spoken_words`,
  `test_extract_formatted_slice_preserves_target_tag_and_trailing_self_overlap`,
  `test_slice_formatting_self_overlap_key_helpers_guard_edges`,
  `test_slice_formatting_port_overlapping_slice_replaces_only_shared_section`,
  `test_slice_formatting_port_overlapping_slice_refuses_ambiguity_and_containment`,
  `test_layout_cleanliness_partial_order_dominates_without_cycles`,
  `test_layout_cleanliness_lexicographic_allows_space_merged_lines`,
  `test_extract_formatted_ruby_slice_keeps_annotations_and_rejects_bad_shape`,
  `test_extract_formatted_ruby_slice_line_boundary_fallback`),
  and `tests/test_plan.py` (`test_slice_formatting_ports_cleaner_layout_and_speakers_without_overwriting_audio`,
  `test_slice_formatting_uses_matching_donor_ruby_without_a_generator`,
  `test_slice_formatting_guards_stale_ruby_without_an_engine`,
  `test_slice_formatting_protects_user_authored_ruby_context`,
  `test_slice_formatting_refuses_divergent_layouts_and_prefers_selected_source`,
  `test_slice_formatting_refuses_extra_spoken_words_and_dirty_donor`,
  `test_slice_formatting_places_bold_when_target_has_none`,
  `test_slice_formatting_partial_overlap_imports_fixed_section_and_stays_fixpoint`,
  `test_slice_layout_detection_flags_partial_overlap_and_expands_from_donor`,
  `test_slice_formatting_partial_overlap_guards_stale_ruby`,
  `test_selecting_cleaner_donor_expands_scope_to_shorter_audio_neighbours`,
  `test_slice_formatting_repairs_target_tag_and_glued_trailing_self_overlap`,
  `test_slice_layout_detection_flags_glued_trailing_self_overlap_target`,
  `test_slice_formatting_expansion_carries_glued_tail_target_and_sibling`,
  `test_slice_layout_detection_flags_cleaner_donor_in_bounded_context`,
  `test_detect_preview_flags_slice_candidate_in_batch_window`,
  `test_slice_formatting_word_mined_repeated_word_inherits_speaker_and_breaks`,
  `test_slice_formatting_longer_donor_ports_repeated_word_by_context`,
  `test_slice_formatting_shared_audio_cleaner_sibling_and_context_anchor_guards`) —
  all fail on the pre-change planner.
- **The expanded rule set and convergence** are pinned in
  `tests/test_normalize.py` (a line-opening speaker tag's break joins; a
  long parenthetical keeps its break; `test_repair_join_keeps_the_break_after_a_mid_line_parenthetical`
  pins that a short pair at the end of a text line — `…(test)<br>` — keeps
  its real break, and `test_normalize_parens_converts_speaker_tag_prefixing_a_line`
  pins the line-prefix conversion) and `tests/test_plan.py` (bold via the
  furigana's per-kanji spellings — 類い希 → 類いまれ; an already-completed
  sentence is never expanded again, so a second run stays a no-op).
- **Scene completion from missing audio** (QUALITY Q-D16) is pinned in
  `tests/test_plan.py`: a word-mined fragment (cloze-* holds only the word)
  is completed to the parent's whole block with the word bolded
  (`test_a_jidoujisho_clip_is_scene_audio_and_completes_the_card`), a scene
  parent whose `Sentence Audio` is a dictionary pack's word recording
  (`yomitan_audio…`) is still refused
  (`test_a_dictionary_word_recording_is_not_scene_audio`), a stale fragment
  ruby is regenerated in the same plan when the engine is present
  (`test_a_stale_fragment_ruby_is_regenerated_when_the_engine_is_available`)
  and demoted otherwise (`test_stale_furigana_blocks_default_checked`), and
  the completion stops once the card owns its audio
  (`test_a_completed_sentence_is_never_expanded_again`), and a same-audio
  sibling with a stray `²` inserted mid-sentence does not overwrite the clean
  card (`test_corrupted_same_audio_sibling_with_junk_symbol_never_overwrites_clean_card`;
  `normalize.is_ordered_subsequence` also rejects lone symbol/digit insertions
  in `test_is_ordered_subsequence_detects_middle_insertions_and_rejects_conflicts`).
  The 正道 replay
  (the real two-line fragment against 出来's nine-line scene) is kept in
  the suite's `_ZHENGDAO_CHILD` values.
- **The empty-definition cleanup** is pinned in `tests/test_normalize.py`
  (the Yomitan shell, variants, and every refusal: real text, media, blank)
  and `tests/test_plan.py` (a checked write per shell field, never on real
  content).
- **The definition line-break trim** is pinned in `tests/test_normalize.py`
  (leading/trailing `<br>` and newline runs removed; internal breaks,
  whitespace-only values and no-break values untouched; markup and media
  preserved; idempotent) and `tests/test_plan.py` (one checked write on
  `Definition` only, `Extended definition` out of scope, shell cleared once,
  second run a no-op).
- **The empty-`Definition` duplicate fill (QUALITY Q-D18)** is pinned in
  `tests/test_plan.py`: the captured 縁 example selects 1758826213607 over the
  older 1728590093237, a non-empty definition is never overwritten,
  `Extended definition` never copies, a newer shell/junk donor is skipped, a
  different note type or reading is not a duplicate, the copied value is
  trimmed so the next plan is a no-op, the GUI setting
  (`batch_copy_definition: false`) stops the row, and a stale `Definition`
  entry in `never_copy_fields` is ignored so an old config cannot disable it.
  A donor whose gloss adds no content beyond the target's own eligible
  `Extended definition` is skipped for the next donor (the 赤い replica:
  `test_a_duplicate_definition_that_adds_nothing_over_the_extended_gloss_is_not_copied`,
  plus the informative-older-donor and shell-Extended cases; the token-set
  comparison itself is pinned in `tests/test_normalize.py`). The comparison
  is script-aware (the 去年 replica, note 1741723764412:
  `test_a_cross_script_duplicate_does_not_fill_over_a_japanese_extended_gloss`
  and `test_a_single_cross_script_duplicate_does_not_fill_over_the_extended_gloss`
  in both directions, plus `test_gloss_adds_content_beyond_is_script_aware`):
  cross-script novelty proves no added content, so plain stays blank and
  the template renders the Extended gloss.
  The shell-clear → fill sequence converges in the same Apply.
  Selecting any card of the word grows the scope to its raw-empty **and
  shell-`Definition`** duplicates with a donor (badge `word-duplicate`,
  named in the scope line), so one Apply on any duplicate fixes the broken
  one — the shell clears in pass 1 and fills in the fixpoint pass 2;
  `tests/test_plan.py` pins the expansion (including the shell shape of
  notes 1744829889727/1750435145095) and `tests/test_preview_scope.py` the
  Browser wiring (donor selection adds the target, `fix_neighbours` does
  not gate it). The Reviewer path runs the same expansion over its bounded
  band + word-mate read (`tests/test_background_plan.py`), and the chip
  names the duplicate before the click (`tests/test_reviewer_status.py`).
  Owner-verified in a live Anki session, 2026-12-10: a Browser
  selection on a complete duplicate fixed its blank sibling in the same
  Apply.
  The settings registry gate (`test_every_fix_dimension_ships_enabled`) keeps
  the rule on by default, and `tests/test_applier.py` proves the row's empty
  old value reaches the run log and undo restores the blank field.
- **Real-card regression suite** (`tests/test_real_cards.py`, owner
  requirement 2026-11-16: "we need a robust regression testing suite").
  Frozen field values captured read-only from the author's collection
  (`tests/fixtures/real_cards.json.gz`; 31 distinct cards across ten
  labelled classes: arrows-in-ruby, divergent fragments, empty definition
  shells, enriched parents, clause expressions, stray angle brackets,
  mis-mined sentence recovery, two-bolds/stale ruby, a Latin-bearing
  scene parent, and word-recovery guards). It asserts the properties the author
  actually cares about — a second run is a no-op, no subtitle arrow
  survives in either sentence field, a definition never keeps a junk shell,
  a clause is never bolded, junk data is reported not guessed. It exists
  because synthetic fixtures passed while real cards stayed broken; it
  caught the ruby-arrow and copied-ruby bugs the day it was written. The
  newest pair is the author's 引き受ける card (S03E10): its parent scene
  carries `ＯＫ`, and the test asserts one run fills the scene audio and
  picture, expands the sentence with the bold on the card's word, and
  regenerates the ruby.
- **One-run convergence** (QUALITY Q-A2; owner requirement 2026-11-17: "it
  should fix everything in 1 run"). The mechanism is
  `collection_io.apply_plan_to_fixpoint`: each pass plans on the *real*
  post-write state, selects, decides and writes, and the loop stops when a
  pass writes nothing; the per-pass undo logs are merged into one by
  `applier.merge_run_logs` (pinned in `tests/test_applier.py`). The gate is
  `scripts/scene_audit.py` class **F**, which mirrors that loop: apply the
  selection to a fixpoint, re-plan it, and **fail if any row remains**. The
  same property is pinned per card in `tests/test_real_cards.py` (second run =
  no-op), across scope roots from the closed preview scope in
  `tests/test_preview_scope.py` (re-probe from any scope member after the
  fixpoint: no new targets, no selected rows — the class-F fixed-scope
  residual cannot see a neighbour-of-a-duplicate cascade, because its
  scope is every fixture record and the expansions never run), including
  identity cascades, where this run's own `repair_expression` changes a
  card's `word_key` and joins duplicates the first probe could not fetch
  (`test_inflected_root_joins_dictionary_duplicates_in_one_apply`,
  `test_dictionary_root_joins_inflected_duplicate_in_one_apply` in
  `tests/test_preview_scope.py`, the furigana-base fetch terms and
  interval-band reads in `tests/test_background_plan.py`, the
  effective-identity helpers in `tests/test_normalize.py`, and the
  in-memory closure growth + round bound in `tests/test_apply_fixpoint.py`
  — owner report 2026-12-29, card 1726252908976), and in the
  property tests (re-running a plan is a no-op); the audit
  extends it from a fixed fixture to a whole selection, because a cross-run
  cascade only appears *across* cards. Measured 0 rows on the newest 300
  (2026-11-17). Never weaken it — but do not trust it alone: Q-A10 showed a
  card can be half-fixed while class F honestly reports zero rows, because
  re-planning asks the planner to referee itself. Class **G** below is the
  independent state check.
- **A skipped expansion stays reachable** (QUALITY Q-A10, owner report
  2026-11-21, 飲食 note 1795027901231): `tests/test_plan.py` asserts that a
  parent bolding a different word (「`<b>無銭</b>飲食で…`」) still produces a
  checked expansion with the bold retargeted to the card's word, and that a
  card whose audio was filled from a sibling but whose sentence stayed a
  fragment is re-expanded on the next run — followed by a fixpoint check (the
  run after that writes nothing). All three cases fail on the pre-fix planner.
- **No silent abandonment under partial apply** (QUALITY Q-A11):
  `tests/test_plan.py::test_checked_only_apply_keeps_guarded_work_reachable`
  is a metamorphic check — apply only the plan's checked writes to a card,
  re-plan, and require every previously guarded field to still be proposed.
  It fails on the pre-fix planner with `guarded Sentence vanished`. The
  independent referee `scripts/scene_audit.py::_fragment_under_shared_audio`
  (class **G**) reads post-run field values without importing `build_plan`
  and flags any card whose audio is byte-identical to a sibling's while its
  sentence is a strict fragment of that sibling's block; `tests/test_scene_audit_referee.py`
  pins it (stuck card flagged, fixed card and unrelated audio quiet). The
  adversarial shapes live once in `tests/test_golden_scene.py`
  (`foreign_bold_sibling`, `foreign_bold_child(post_partial_apply=True)`).
- **Word-anchored scene recovery** (QUALITY Q-D14) is pinned in
  `tests/test_plan.py`: a mis-mined sentence is recovered from the word's
  own spellings, the tighter of two nested same-episode blocks wins, the
  paired ruby comes along, and a blob source or two different scenes are
  refused. The same-word containment fallback is pinned by
  `test_mis_mined_sentence_recovers_from_same_word_sibling_without_audio`
  (checked expansion with the tested bold, `front=True`), the refusal cases
  `test_same_word_recovery_refuses_a_different_source`,
  `test_same_word_recovery_refuses_an_empty_source`,
  `test_same_word_recovery_skips_a_sentence_that_already_has_the_word`,
  `test_same_word_recovery_refuses_an_unrelated_sibling_sentence`,
  `test_same_word_recovery_requires_the_word_in_the_sibling`,
  `test_same_word_recovery_refuses_an_empty_target_sentence`, and
  `test_same_word_scene_sources_selects_only_same_word_same_source_extensions`;
  `test_reviewer_neighbourhood_records_includes_same_word_recovery_sources`
  pins that the Reviewer's same-band read keeps the source record. The
  captured 類い希 card (with its two sibling blocks) lives in the real-card
  fixture, so the replay covers it too.
- **Furigana regeneration** (bulk-fix dimension 3) is pinned in
  `tests/test_normalize.py` (`furigana_base_matches`: whitespace and the
  engine's spacing quirks, speaker brackets, mangled/unbalanced output
  rejected), `tests/test_plan.py` (checked write with badges, on by
  default, noop when the ruby already matches, generator unreachable →
  one warning per run, generated from the **checked** (actually-applied)
  post-repair sentence — never a guarded expansion,
  `test_furigana_generation_uses_the_sentence_that_will_be_written` — defers to
  a queued scene fill of the field, dropped on a mangled or raising
  engine; user-authored ruby context kept in `Sentence (furigana)` is
  never clobbered — `test_regeneration_protects_user_authored_ruby_context`
  and `test_regeneration_protects_user_authored_ruby_when_a_local_sentence_write_is_queued`,
  and `test_regeneration_protects_user_authored_context_inserted_mid_ruby`
  (mid-string inserted hint/aside; bug 無口) with the junk-safe companion
  `test_regeneration_still_removes_punctuation_only_mining_junk_mid_ruby`,
  the latter proving a queued markup-only `bold_cloze_word` / noise
  `repair_sentence` on `Sentence` does not switch the guard off),
  literal bracket spans around the engine pinned by
  `tests/test_normalize.py::test_furigana_literal_bracket_spans_are_masked_and_restored`
  and `::test_furigana_base_matches_with_literal_bracket_spans_preserved`,
  `tests/test_background_plan.py::test_furigana_generator_masks_literal_brackets_around_engine`,
  and
  `tests/test_plan.py::test_regeneration_accepts_literal_bracket_spans_in_the_sentence`
  (card 1767467621713: nested brackets used to reject the regenerated ruby
  and leave the foreign one in place) and
  `tests/test_batch.py` (the on-by-default
  `batch_regenerate_furigana` tier with its opt-out key). The engine
  itself is never faked into the suite's core paths: it
  is an injected callable, so a broken MeCab degrades to a skip, not a
  wrong write — **never run it inside Anki from the suite**.
- **Ruby/sentence coherence** (Q-D15) is pinned in `tests/test_plan.py`
  (`test_a_foreign_ruby_is_never_copied_onto_a_different_sentence`: a parent
  ruby that does not describe the child's sentence is never written checked;
  `test_scene_furigana_filled_when_parent_has_it`: a *matching* scene ruby is
  still filled byte-identically) and measured over a whole selection by
  `scripts/scene_audit.py` (class C — the ruby does not match its sentence;
  0 with the reading engine; without it only the pre-existing stale rubies
  that need the in-Anki engine remain).
- **Translation/sentence correspondence** (Q-D19) is pinned in
  `tests/test_plan.py`: a longer parent whose sentence the card keeps (its
  own audio, the owner's 続き shape) produces **no** `Translation` row, a
  guarded expansion produces none either, while a checked expansion to the
  parent (`test_translation_fill_and_notes_optin`) and a true neighbour
  differing only by parenthesis style (`(ベル)` vs `（ベル）`) still fill.
  The two no-row tests fail on the pre-fix plan, where the row was written
  checked.
- **Expression repair** (bulk-fix dimension 4, self-oracled variant, Q-D12)
  is pinned in `tests/test_normalize.py` (`furigana_base` extracts the
  dictionary form from inline ruby, unusable markup yields nothing,
  including HTML `<ruby>`/`<rt>` whose `<rt>` text would corrupt the base),
  `tests/test_plan.py` (the ひと握り → 一握り and とっておき → 取って置き
  kanji completions; inflection normalization for 倍にして → 倍にする,
  決まってる → 決まる, and kana-only くたばって → くたばる verified by
  injected morphological tokenization; switchable off via the escape hatch;
  inert when the furigana base already matches the Expression; silent without
  furigana; reading mismatch reported; kanji-less bases without a verified
  kana lemma, clause-like bases, kana-preference (気付き → 気づき),
  different-kanji (美味い → 上手い), unverified kana inflection, and other
  non-completion shapes refused and reported;
  HTML-ruby furigana ignored; deferred while word-level writes are queued;
  a sentence-shaped Expression gets the speaker-paren rewrite badged
  `normalize-parens` and nothing else, with the converted value the
  fixpoint — `test_expression_paren_repair_rewrites_a_sentence_shaped_expression`,
  which fails on the pre-change planner, alongside the word-like, rule-off /
  tier-off refusals, the anchor-count preservation, and the detection mirror
  `test_detection_flags_a_sentence_shaped_expression_paren_issue`),
  and `tests/test_batch.py` (the on-by-default `batch_repair_expression` tier
  with its opt-out key).
- **The furigana-derived `reading` and word identity** (QUALITY Q-D20) are
  pinned in `tests/test_normalize.py`
  (`test_reading_from_furigana_okurigana_inclusive_annotation`: a whole-base
  annotation whose bracket follows the okurigana — `堪える[こらえる]` — reads
  `こらえる`, while per-kanji `堪[こら]える` and the interleaved cases are
  unchanged; `word_key` keeps the dictionary-form reading) and
  `tests/test_plan.py`
  (`test_surface_mined_card_joins_its_dictionary_form_sibling_for_word_audio`:
  the real こらえろ card's pure fixpoint derives `reading` `こらえる`,
  normalizes `Expression` to `堪える`, and copies the sibling's `Word Audio`;
  `test_a_stale_derived_reading_does_not_block_the_word_audio_fill`: a card
  already carrying the malformed `えるこらえる` joins the group through its
  furigana and receives the word audio, and the non-empty reading is never
  overwritten). The end-to-end tests fail on the pre-fix derivation, which
  wrote `えるこらえる` and left the card in a singleton word group, so no
  word-level field could ever be copied.
- **Write timing** is pinned in the same file with fake editors: writes wait
  for `call_after_note_saved`, a doubled editor callback writes once, a lost
  callback is covered by the scheduler safety net, and a raising or missing
  editor still lets the run through.
- **Inline show-specific readings** (issue #9, issue #20) are pinned in
  `tests/test_normalize.py` (`detect_inline_readings` strips the annotation
  and keeps the deck's `<b>` markup, accepts ASCII and full-width parens,
  refuses a one-kanji run and `(笑)`-style asides, is idempotent — with
  `tests/test_normalize_properties.py` fuzzing repeated/adjacent annotations
  and pinning `本町(ほんちゅう)(ほんちゅう)` in one call;
  `override_furigana_reading` merges an engine span the MeCab spacing split
  (`炭[たん] 治郎[じろう]` → `炭治郎[たんじろう]`) with every other span
  byte-identical, refuses to cut inside one engine reading
  (`本町通り[ほんちょうどおり]`), and validates the base text) and
  `tests/test_plan.py`
  (`test_an_inline_reading_is_stripped_and_its_reading_moved_to_the_ruby` —
  the issue #9 acceptance card, `本町[ほんちゅう]` not `[ほんちょう]`, and a
  second plan writes nothing; `test_bold_and_inline_strip_share_one_sentence_write`
  — the strip rides in the bold's single `Sentence` write;
  `test_a_scene_expansion_strips_and_overrides_the_parents_inline_reading` —
  the parent's annotation is cleaned and its reading kept on the child;
  `test_an_inline_reading_without_a_reading_engine_is_left_alone` — no
  half-write, reason `inline-reading-no-ruby`). All of them fail on the
  pre-fix planner except the two guards that pin unchanged behaviour
  (full-width parens, the single-kanji refusal).
- **Same-line scope propagation** (`fix_neighbours`, QUALITY Q-C12) is pinned
  in `tests/test_plan.py`: `expand_scope_with_neighbours` adds the cards
  sharing the scene's `Sentence Audio`, a contained fragment and a fragment's
  scene parent (in both directions), and excludes an `optout_tag` neighbour
  and a sibling outside `window_days`;
  `test_propagated_rows_carry_the_scene_neighbour_badge` pins the badge on
  every propagated row and its absence on the selected card. The scene key
  ignores the annotation (`本町(ほんちゅう)` matches `本町`), which is what
  lets an annotated parent be found at all. The expansion **closure** over
  an explicit selection is pinned in `tests/test_preview_scope.py`:
  `test_neighbour_of_a_word_duplicate_joins_the_same_apply_and_converges`
  (the card-1729105678019 shape — apply from twin A to a fixpoint, then
  re-probe from the duplicate and from its neighbour: no new targets, no
  selected rows), `test_duplicate_of_a_neighbour_joins_the_same_apply`,
  `test_scope_closure_never_promotes_a_named_reference` and
  `test_scope_closure_respects_the_expansion_switches`; the first three
  fail on the pre-closure planner. Class F alone cannot see this shape
  (its scope is every fixture record, expansions never run), which is why
  the confluence check lives at the `plan_preview` layer.
- **Explicit reference card** (QUALITY Q-C2/Q-C6/Q-C7) is pinned in
  `tests/test_matching.py` (`include_ids` finds a 619-day-out parent on both
  the linear and indexed paths, and refuses a non-containing one) and
  `tests/test_plan.py` (`test_explicit_reference_bypasses_window_only`: no
  scene writes unnamed, checked `explicit-reference` fills named, the
  reference never a target, a non-containing reference fills nothing). The
  sub-floor waiver (owner report 2026-12-28, card 1798458745560) is pinned in
  `tests/test_matching.py`
  (`test_sub_floor_tested_word_fragment_matches_only_a_named_reference`: a
  sub-3-char fragment that is exactly the tested word matches no unnamed
  parent — window or far — and matches a containing named parent on both
  paths, via cloze-body or Expression; a sub-floor fragment that is not
  the tested word, and an empty fragment, match nothing — the pre-existing
  `test_short_candidate_guard_rejects_forced_reference_even_in_index`
  still pins the unnamed/not-the-word refusal) and `tests/test_plan.py`
  (`test_explicit_reference_fills_a_two_char_word_fragment`: a 2-char
  word-only fragment stays untouched unnamed, even inside the window, and
  is completed checked from the named far reference).
  Reference resolution by Expression (first field) is pinned in
  `tests/test_addon_load.py`: a unique exact match resolves, zero matches
  and several matches are reported without guessing, an ASCII case-only
  LIKE hit is rejected by the exact check, and Card/Note IDs still resolve.
- **Clean-run tagging** (QUALITY Q-C11) is pinned in
  `tests/test_apply_fixpoint.py`: `_notes_finished_clean` tags only notes
  that ended with no residual row, no guarded row, no reason and nothing the
  user declined; `_tag_finished_clean_notes` writes `add_tags` for exactly
  those notes (one merged undo log).
- **Fixpoint reporting describes the settled state** (QUALITY Q-A2, Q-A6) is
  pinned in `tests/test_apply_fixpoint.py`: a problem an early pass reports
  and a later pass fixes is dropped from the result, while a problem the final
  state still has is reported verbatim; verification runs once, against the
  last write each field and tag set received.
- **Verification is scoped to written fields** (QUALITY Q-A6) is pinned in
  `tests/test_applier.py`: a missing media reference in a field the run did not
  write is not a problem, while one in a field it did write is reported.
- **Media references are parsed by their real filename** (QUALITY Q-D9) is
  pinned in `tests/test_fieldconfig.py` and `tests/test_applier.py`: a quoted
  `<img src>` containing an apostrophe is read whole, so it is neither refused
  as missing at plan time nor reported as missing after a write.
- **Batch policy** lives in `tests/test_batch.py`: the default tier is
  lossless, the text unit (sentence + ruby) is atomic, a text-safety guard
  drops only the sentence while the scene's audio/picture are still filled, a
  source-confidence guard leaves the whole note alone, complete notes count as
  untouched, and tag-only notes are reported separately.
- **The batch window's glimpse** lives in `tests/test_report_summary.py`
  (`report.change_lines`, `report.detection_title`,
  `report.detection_list_heading`): one line per changed note with human labels, a
  short old → new sample only for the sentence rewrites (ruby and
  markup-only bold stay label-only — their values are noise in one line), the
  40-row cap pointing at the full report, the note-id fallback when the
  expression is unknown, and headline/list-heading alignment when only
  informational gaps are detected (`any_flagged > 0`, `cards_with_issues == 0`).
  The in-app report viewer, the breakdown line and the
  list widgets are presentation; they are covered by the dialog import check
  (Ring 2), and anything decision-shaped stays in `applier.py`/`plan.py`.
- **Source confidence** is pinned in `tests/test_plan.py`: disagreeing parents
  are never auto-checked, a far containment match ships unchecked, and a
  byte-identical sentence stays trusted at any distance.
- **Matching-key whitespace** is pinned in `tests/test_normalize.py` and
  `tests/test_matching.py`: a space beside CJK is typographic and dropped
  even on a line that contains Latin (`ＯＫ 少年` → `OK少年`), while a space
  between two Latin/digit tokens is lexical and kept (`a b` ≠ `ab`). The
  author's 引き受ける card (S03E10) is the containment oracle; the captured
  pair lives in the real-card fixture and is replayed by
  `test_a_cjk_fragment_completes_from_a_latin_bearing_scene_parent`.
- **Engine invariants** live in `tests/test_invariants.py` and are generated
  with Hypothesis: every write's precondition holds at decision time,
  applying then undoing restores the exact prior state, re-running a plan
  after apply writes nothing, and editing one field aborts that note.
  `tests/test_matching.py` and `tests/test_normalize.py` likewise use
  Hypothesis to prove `SceneParentIndex` matches brute-force
  `find_scene_parents` identically and `kana_fold`'s translation table matches
  the Katakana codepoint specification.
- **Scale proof** (Ring 3): 1000 selected notes on a copy of the real
  collection — plan 2.2 s, apply 1.5 s (then with a backup; backups were later
  removed from the interactive path, Q-P1), verification clean, the
  793 untouched notes byte-identical, re-run a no-op, undo restoring all 1000
  exactly.
- **Acceptance runs use a curated battery, not bulk 1000-note runs** (owner
  guidance, 2026-11-16). Future Ring 3 runs pick a small set where each card
  pins one defect class — a failure then names the class it broke instead of
  hiding in aggregate counts. The 1000-note run above stands as the one-off
  scale proof; it does not need repeating per dimension.

  | # | Class | Card property | Must prove |
  |---|---|---|---|
  | 1 | tail arrow only | `Sentence` ends `➡` | arrow stripped, every other character byte-identical |
  | 2 | mid-line arrow | `f:X→Y` inside a line | no write at all (pure noop) |
  | 3 | arrow around bold | `…<b>殺し</b>➡` | arrow gone, `<b>` intact |
  | 4 | anchor risk | the tested word's occurrence count would change | skipped with a warning, no write |
  | 5 | expansion queued | scene gap + tail arrow | exactly one `Sentence` row (the expansion), no repair row |
  | 6 | bold repair queued | no `<b>` in `Sentence` + tail arrow | the bold row owns the field, no repair row |
  | 7 | stale furigana | sentence fine, ruby wrong | regenerated row with an old → new diff |
  | 8 | correct furigana | already annotated as the engine would | no furigana row |
  | 9 | child of a source | child with empty ruby under a scene fill | scene fill only, no regen row |
  | 10 | blob Source | asbplayer URL | timestamped replace, URL recorded in the run log |
  | 11 | divergent parents | two parents, different payloads | the suspect scene rows dropped and reported; the card's own repairs (bold, arrows, furigana) still apply |
  | 12 | nothing to fix | fully enriched note | untouched; byte-identical after apply + undo |

  Twelve cards, one per class; a new guard adds one card, not a bigger run.

  The runner is `scripts/acceptance_battery.py`: give it a copy of the
  profile (`--profile-dir` → `--work-dir`, the builder's pattern) and a
  battery JSON mapping each class to note ids; it prints PASS/FAIL per
  class from the plan alone and writes nothing. Every dimension runs by
  default (owner decision 2026-11-16), so `--arrows` / `--furigana` only
  force a dimension back on after a config switched it off. The two
  furigana classes need Japanese Support's engine, which exists only
  inside a running Anki — headless they cannot pass.
- The **UI** (`preview_dialog.py`) is not unit-tested; its import is checked
  in Ring 2 and its behaviour is exercised by Ring 3's apply run. Anything
  decision-shaped in it is delegated to `applier.py`/`plan.py` precisely so it
  can be tested there.
- `collection_io.py` is a thin adapter and is covered by Ring 3; the parts
  worth pinning (`_media_exists` behaviour, `deck_records` returning `None`
  for a missing deck) are deliberately fail-visible in its docstrings rather
  than mocked.

## Self-skipping, not faking

`test_preview_dialog_imports_with_real_anki` needs the real Anki/PyQt6 stack.
Where that is absent (CI) it **skips** via `pytest.importorskip`; it never
falls back to a stub, because a stub would not catch a broken Qt name. Both
environments must be green; the collected count differs because the author's
machine also collects the Anki-only checks (the dialog modules need a real
`aqt`). **Test counts are never hard-coded in docs** — they drift with every
commit. Derive the current count in CI (or omit it):

```bash
python3 -m pytest --collect-only -q   # in CI
```

Do not run pytest locally on the author's machine (AGENTS.md rule 3).

## Performance Ratchet (Latency Budget)

- **The 1-Second Wall (Q-P1):** Single-card fixes must execute under 1 second
  interactive latency. Regressions that re-introduce synchronous `.colpkg`
  compression (`_take_backup`), full-deck 3-gram indexing on bounded selections,
  or whole-collection SQLite re-queries during fixpoint passes are refused.
  Reviewer status planning must not re-read the full deck per newly seen card.
- **Pinned invariants:**
  - `tests/test_apply_fixpoint.py::test_take_backup_is_noop_and_never_calls_create_backup`
    asserts `col.create_backup` is never invoked on the fix path.
  - `tests/test_apply_fixpoint.py::test_fixpoint_reuses_in_memory_records_on_subsequent_passes`
    asserts fixpoint passes reuse in-memory records and update only touched notes.
  - `tests/test_plan.py::test_scoped_plan_parent_windowing_matches_scene_without_indexing_entire_deck`
    asserts candidate parent indexing is bounded by `window_ms`.
  - `tests/test_addon_load.py::test_request_status_uses_the_bounded_reviewer_planner`
    and `::test_reviewer_fix_uses_the_bounded_reviewer_planner` assert the
    probe and the click fast path use `plan_reviewer_in_background`, never
    the whole-deck `plan_preview_in_background` (issue #32).
  - `tests/test_background_plan.py::test_deck_records_between_queries_the_note_id_range`,
    `::test_reviewer_preview_reads_bounded_bands_and_word_mates` and
    `::test_reviewer_background_plan_wires_the_bounded_operation` assert the
    bounded SQL range, the ±2-band window (capped at `MAX_WINDOW_MS`), and
    the background wiring.
  - `tests/test_addon_load.py::test_reviewer_cache_is_dropped_on_every_watched_epoch_change`
    asserts the status cache and the cached plan are dropped on
    content/config writes and deck-membership changes, but survive an answer
    (`card`+`deck`+`mtime`+`study_queues`) and a bare `mtime` bump.
  - `tests/test_plan.py::test_regeneration_does_not_call_the_engine_when_the_ruby_already_matches`
    and `::test_bold_repair_does_not_tokenize_an_already_recognized_bold`
    assert the reading/morphology engines are not consulted for cards that
    need no write (Q-P1 item 7; both fail pre-fix), and
    `::test_build_plan_reports_progress` asserts the `(done, total)`
    progress callback fires monotonically to completion. The full-cover
    expansion short-circuit (item 8) is pinned by
    `::test_neighbour_expansion_short_circuits_when_the_selection_covers_every_record`.
  - `tests/test_background_plan.py::test_background_plan_forwards_planning_progress`
    asserts the dialog's progress callback reaches the worker's
    `plan_preview`.
  - `tests/test_plan.py::test_detection_flags_each_issue_category` pins
    every detection category, the opted-out exclusion, and the
    actionable/informational headline split;
    `::test_detection_never_misses_a_card_the_solver_writes` and
    `tests/test_plan_invariants.py::test_generated_solver_writes_are_visible_to_detection`
    / `::test_generated_scene_solver_writes_are_visible_to_detection` pin the
    Q-C13 superset on solver-writable fixtures;
    `::test_detection_reports_progress` pins its progress ticks;
    `::test_detection_ignores_translation_only_gap`,
    `::test_detection_does_not_flag_protected_ruby_context`,
    `::test_detection_recognizes_inflected_bold_by_stem` and
    `::test_detection_skips_refused_expression_shapes` pin the v2
    calibration guards.
  - `tests/test_background_plan.py::test_records_by_ids_chunks_and_groups_by_note_type`,
    `::test_deck_records_matching_expressions_escapes_like`,
    `::test_detect_preview_counts_excluded_and_missing` and
    `::test_plan_preview_uses_bounded_reads_and_word_mate_fetch` pin the
    targeted loaders and the bounded scoped read (in-band scene parent
    plus far word-mate fetched, unrelated ancient note never loaded).
  - `tests/test_plan.py::test_neighbour_expansion_reports_progress` and
    `::test_prepared_sources_reports_progress` pin the phase-progress
    callbacks, and
    `::test_neighbour_expansion_adds_siblings_of_an_already_selected_parent`
    pins that the unselected-only candidate scans still add a selected
    parent's siblings (the equivalence the optimisation relies on).
  - `tests/test_background_plan.py::test_furigana_generator_is_cached_per_sentence`,
    `::test_furigana_generator_does_not_cache_failures` and
    `::test_morph_tokenizer_is_cached_per_text` pin the per-plan engine
    caches and their failure-retry semantics (Q-P1 item 9);
    `tests/test_plan.py::test_bold_repair_skips_kana_mix_generation_when_verbatim_already_matches`
    pins the deferred candidate generation, and
    `::test_prepared_sources_caches_inline_readings_for_build_plan` pins
    the inline-detection reuse.

## Fail-to-pass for bug fixes

A test added for a bug must be able to fail on the unfixed code. Three real
examples from this repo's history:

- `<b` matched `<br`, silently disabling every bold repair →
  `test_bold_repair_with_br_markup` pins the `<br>` case.
- An already-applied row was misreported as stale (re-running a plan looked
  like a conflict) → `test_rerunning_the_same_plan_is_a_noop`.
- Closing Anki's Browser reverted newly applied writes because the browser
  editor flushed stale pre-fix fields on close (`saveNow()`) →
  `tests/test_notify_collection_changed.py` pins Q-A9 (`mw.reset()`,
  `card.load()`, `editor.set_note(card.note(reload=True))` and one
  `update_note` call per note).

When the bug is only observable with real Anki/anime data, the observation
that made it visible is recorded in the test or in this file rather than
faked with a stub that cannot see it.

## Running things

```bash
ruff check . && ruff format --check . && pyright   # local static gates only
git push && gh run watch --exit-status             # full suite + gates in CI
```

Local checks are static only; **do not run pytest, the mutation gate or the
scene audit locally on the author's machine** (AGENTS.md rule 3). All tests,
mutation gates and audits run in GitHub Actions. Real-collection work (Ring 3)
uses only a small copy/scratch profile (prefer the shipped headless tools with
`--profile-dir` → `--work-dir`), never the live profile and never a
full-collection copy (AGENTS.md rules 1–3).

## Static guards

- `test_layer_boundary.py` — no `anki`/`aqt`/PyQt import outside the five
  Qt/Anki-facing modules (`__init__.py`, `collection_io.py`,
  `preview_dialog.py`, `batch_dialog.py`, `settings_dialog.py`), relative
  intra-package imports only (flat module names would collide across add-ons
  in Anki's shared `sys.path`).
- `ruff` — lint (`E,F,I,UP,B,SIM`) plus formatting, line length 100.
- `pyright` — static type check across `mining_fixer/`, `scripts/` and `tests/`
  (catches Qt/Anki signature mismatches without booting a GUI process).
- `test_addon_load.py` also asserts the menu labels contain no Qt mnemonic
  `&`, a rendering hazard that no runtime test would catch.

## Quality-hardening handoff (2026-12-21)

Resume here after a context reset. The audit's P0/P1/P2 code work is complete;
the gates are live and `main` requires a PR plus the `suites` status check.

**What is in place**
- `tests/test_normalize_properties.py`: property invariants for the repair
  pipeline (idempotence, visible-text preservation) and pure normalizers
  (norm/reading/furigana/override consistency/idempotence).
- `tests/test_plan_invariants.py`: generated single-record and scene-pair
  planner contracts, Q-A2 fixpoint, and Q-C13 detection superset properties.
- `scripts/check_test_integrity.py`: PR diff tripwire for removed tests,
  assertions, skip markers and code suppressions (E402 on import lines is
  allowed as the sys.path bootstrap).
- `scripts/check_mutation_gate.py`: diff-scoped mutation gate plus
  `--all-lines` nightly mode; `.gates/mutation-exemptions.json` records the
  protected equivalent-mutant set (matching index tie/offset, normalize
  boundary guards, and planner layout/boost invariants) within the
  `.gates/mutation-ratchet.json` limit. Do not grow exemptions without an
  explicit owner-reviewed ratchet update and a written reason.
- `.github/workflows/mutation-nightly.yml`: enforcing nightly full-file
  mutation over `replan`, `applier`, `batch`, `fieldconfig`, `matching`,
  `normalize` and `settings_model`; all seven are baseline clean. `report.py`
  is excluded as presentation/R2; `plan.py` is excluded pending a split plan.
- `scripts/scene_audit.py --fixture`: frozen class F/G audit in CI over the
  real-card capture and the golden parent/child fixture.
- Property fixes landed along the way: `repair_sentence` repeats its rule pass
  to a fixpoint, `detect_inline_readings` repeats adjacent-reading detection,
  and the mutation runner isolates Python bytecode per test process to avoid
  stale `.pyc` reuse.

**Remaining / optional**
1. Split `plan.py` into logical mutation chunks (scene, bold, expression,
   definition, planner helpers), add targeted test commands, run
   `--all-lines --report-only` to triage, then turn on enforcement. This is
   optional; PR diff-scoped mutation already covers changed planner lines.
2. Branch protection does not require CODEOWNERS approval yet (the owner is
   the only reviewer); enable that only with a second reviewer/account.
3. Product backlog is separate: issues #28 (Japanese Support notice), #31
   (dialog before/after preview), #32 (reviewer per-card stall).
4. Never start Anki/Qt; verify runtime updates by restarting Anki on the
   author's machine and use collection copies for Ring 3.
