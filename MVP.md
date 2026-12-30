# Mining Fixer — MVP / Current Scope

`PRODUCT.md` answers *what this add-on is*.
This file answers *what is actually built right now*. Do not widen this
scope inside a coding session — new work enters through
`IMPLEMENTATION_PLAN.md`.

## MVP goal (achieved, v0.2.0)

A user installs the add-on, opens one dialog, reviews the proposed fixes for
their newest mined cards, applies them, and can undo the whole thing — with
the collection never touched by anything the dialog did not show.

## Included capabilities (shipped and tested)

| Capability | Where | Evidence |
|---|---|---|
| Scene completion (full sentence, furigana, audio, picture, timestamped source) | `matching.find_scene_parents`, `plan._scene_writes_for` | golden fixture, byte-exact |
| Scene completion is sentence-scoped: word/lookup fields (`Notes`, `context`, `Kanji Notes`) are never propagated between siblings under the shipped defaults — a sibling studies a different word, so its `Kanji Notes` are another word's kanji, and that field is refused by the payload builder even if a stale config opts it in | `matching.SCENE_NEVER_COPY_FIELDS`, `matching.DEFAULT_SCENE_OPTIN_FIELDS` (empty), `config.json` | `test_scene_completion_never_copies_word_scoped_lookup_fields`, `test_kanji_notes_are_never_scene_copied_even_when_opted_in` |
| Word backfill (`Pitch Accent`, `Frequency`, `Word Audio`, `furigana`, `reading`; `Extended definition` is never copied) | `matching.word_groups`, `plan._word_writes_for` | unit tests + real-collection run |
| Empty plain `Definition` filled from the newest duplicate of the same word (never overwrites, never `Extended definition`; a donor adding nothing beyond the card's own `Extended definition` gloss (in a script that gloss uses) is skipped; selecting any duplicate adds the broken sibling to the same run) | `plan._duplicate_definition_write`, `plan.expand_scope_with_definition_duplicates` | `tests/test_plan.py` (縁 example, donor order, junk shells, opt-out, scope expansion), `tests/test_preview_scope.py`; on by default; owner-verified in Anki 2026-12-10 |
| Bold repair and normalization when `Sentence`'s bold is missing, foreign or duplicated (cloze-body → Expression verbatim → reading-derived surface/reading → offline morphological inflection; clause-like Expressions refused, listening cards skipped; result has exactly one bold on the tested word); final-sentence check holds back any Sentence write that would leave a provable tested word bold-less | `plan._bold_repair_for`, `plan._ensure_bold_survives_final_sentence`, `plan._expression_is_word_like`, `plan.is_listening_front` | 鬱病 verified end to end; 2026-11-16 census classified 2,136 no-bold cards |
| Subtitle-noise repair (`normalize.REPAIR_RULES`: `flatten-div-blocks`, `strip-arrows`, `join-speaker-lines`, `strip-dash`, `strip-dash-variants`, `strip-nbsp`, `normalize-parens`, `strip-inline-readings`; `<br>`/padding kept as mined) — on by default | `normalize.repair_sentence`, `plan._sentence_repair_write`, `batch.py` tier | `tests/test_normalize.py`, `test_plan.py`, `test_batch.py` |
| Inline show-specific readings (`本町(ほんちゅう)`) stripped from `Sentence` and moved into the ruby as `本町[ほんちゅう]` — one atomic operation, on by default | `normalize.detect_inline_readings`, `normalize.override_furigana_reading`, `plan.build_plan` | `tests/test_normalize.py`, `test_plan.py`; 309/315 real inline-reading cards in the configured deck |
| Scope propagation to the same subtitle line (shared `Sentence Audio`, contained fragments and a fragment's scene parent), checkbox on by default | `plan.expand_scope_with_neighbours`, `collection_io.plan_preview`, `preview_dialog.py`, `batch_dialog.py` | `tests/test_plan.py` (`test_neighbour_expansion_*`), `test_batch.py`; Ring 3 pending |
| Clean-run tagging: `auto-filled` only on cards that finish an Apply with nothing left to do | `collection_io._tag_finished_clean_notes` | `tests/test_apply_fixpoint.py` |
| Furigana regeneration through Japanese Support — on by default | `normalize.furigana_base_matches`, `plan._furigana_write_for`, `collection_io.japanese_support_furigana_generator`, `batch.py` tier | `tests/test_normalize.py`, `test_plan.py`, `test_batch.py`; Ring 3 battery pending |
| Expression spelling repair from the note's own furigana (ひと握り → 一握り) — on by default | `normalize.furigana_base`, `plan._expression_repair_for`, `batch.py` tier | `tests/test_normalize.py`, `test_plan.py`, `test_batch.py`; real card 1736973220751; Ring 3 pending |
| Empty-definition cleanup (clears only a definition that renders as nothing) | `normalize.is_empty_glossary_shell`, `plan._empty_glossary_writes` | `tests/test_normalize.py`, `test_plan.py`; on by default |
| Definition line-break trim (removes a leading/trailing line break from `Definition`, markup-only) | `normalize.trim_definition_line_breaks`, `plan._definition_break_writes` | `tests/test_normalize.py`, `test_plan.py`; on by default |
| One-click bulk fix: every configured dimension in one pass, no options to tick, config keys as the escape hatch | `batch.default_ops`, `batch_dialog.BatchDialog` | `tests/test_batch.py`; owner decision 2026-11-16 |
| Reviewer local card status plan control (Q-A15/T87/T89: the same exact narrow plan runs when either side is shown, cached and reused by the answer/click; visible `Checking…` on the answer, question side untouched until a front-broken status lands; fix button iff the plan selects rows; click applies that cached plan); question side shows the control only when the card's own front is broken (the bold on the mined word is missing/wrong/duplicated, a material fragment/blank sentence, headword-only front; an expansion that only adds nonessential interjections/parenthesized readings to an already correctly bold sentence stays answer-side, as does an expansion preserving a correctly bold/cloze-rendered sentence at a sentence boundary, and an insert-only expansion of a correctly bold/cloze-rendered sentence ending finitely (terminal punctuation or a finite subtitle ending, never a continuative fragment ending — a hesitation interjection inserted inside the block stays answer-side, note 1740083446249); never a neighbour or back-only row); leaves **Fixed ✓** on the clicked side, no template edit, floating bottom-right with no layout space | `reviewer_status.py`, `plan.is_listening_front`, `collection_io.plan_reviewer_preview`, `__init__._on_card_will_show`, `__init__._on_reviewer_did_show_question`, `__init__._on_reviewer_did_show_answer` | `tests/test_reviewer_status.py`, `tests/test_addon_load.py`, `tests/test_background_plan.py`; Ring 3 live pass on the author's machine, 2026-12-06 |
| Settings window: reviewer control, fix dimensions, sentence rules, scope, tags, shortcut, advanced field lists; writes the existing config keys | `settings_model.py`, `settings_dialog.py` | `tests/test_settings_model.py`, `tests/test_addon_load.py` (menu action); Ring 3 manual pass pending |
| Scene-propagation gate (`batch_scene_propagation`: off removes scene fills at plan time) | `plan.build_plan` | `tests/test_plan.py` (scene-off gate) |
| Tag union from contributing sources (never removes) | `plan._tags_write_for` | golden test pins 診察 = `asbplayer yomitan` |
| Preview dialog with per-row checkboxes, not-fixable and warning tabs | `preview_dialog.py` | import check + real-apply run |
| Apply with per-note re-assertion and no-op re-runs | `applier.decide` | `tests/test_applier.py` |
| Undo of the last run | `applier.decide_undo`, `__init__._on_undo` | real-collection run |
| Browser selection as the target scope | `plan.scope_from_selection`, `collection_io.plan_preview`, `__init__._on_browser_context_menu` | `test_scope_from_selection_*`, `test_browser_context_menu_*`, selection run on a real copy |
| Same-line scope propagation (`fix_neighbours`): selecting one card fixes the rest of its subtitle line | `plan.expand_scope_with_neighbours` | `test_neighbour_expansion_*`, `test_propagated_rows_carry_the_scene_neighbour_badge` |
| Source confidence: divergent or far scene sources never auto-checked | `plan._scene_writes_for` (`divergent-parents`, `far-from-source`) | `test_divergent_scene_sources_*`, `test_a_far_scene_source_*`, `test_an_identical_sentence_*` |
| Batch mode: detection-first preview (issues detected on open, solving only on Fix — Q-C13), bounded source reads for scoped plans, lossless-by-default policy, text-unit atomicity, source-confidence blocking, no decision queue, log-before-write, chunked apply, post-write verification, dry run | `plan.detect_issues`, `batch.py`, `collection_io.apply_batch`, `batch_dialog.py` | `tests/test_batch.py`, `tests/test_invariants.py`, detection/superset + bounded-read tests in `tests/test_plan.py`/`tests/test_background_plan.py`, 1000-note run on a real copy |
| Audit `.apkg` builder (dry runs) | `scripts/build_audit_package.py` | rebuilt package verified to the note |
| CI gate (ruff + format + pyright + suite + test-integrity/mutation gates + frozen scene audit) | `.github/workflows/tests.yml` | green on every push and PR |

## Excluded from the MVP

- **Rendered front/back HTML per row.** Rows show field values, not the card
  as the template renders it (B2).
- **AnkiWeb release.** Today it is a dev install: symlink into `addons21/`
  plus a hand-written `meta.json`. Publishing gives a numeric package id,
  self-updates and one-click install (B3).

- **Any auto-update of the AnkiWeb listing**, any network feature: permanently
  out (PRODUCT.md, non-goals).

## Known limitations

- The Tools menu scope is a moving "last N": a card can leave it as new cards
  are mined. Select the card in the Browser (or pin it with the audit
  builder's `--note-id`) when it matters.
- The word-group key is `(Expression, reading)`-derived through
  `normalize.word_key`: a well-formed `furigana` field is the reading oracle
  and wins over a contradictory stored `reading`; the stored reading is the
  fallback when furigana is absent or unusable. There is deliberately no
  reading-only matching.
- Confidence is expressed as default-check state plus badges, not as a score:
  guarded rows arrive unchecked and the user decides.
- The plan is computed when the dialog opens; a card edited in another window
  mid-review is re-asserted at apply time and reported as `changed since
  preview` rather than retried.

## Acceptance criteria (every release)

- `ruff check .` and `ruff format --check .` clean; the test suite is green in
  GitHub Actions CI (`python3 -m pytest`; Anki-only checks self-skip without
  Anki; the collected count is environment-dependent — derive it at read time
  in CI with `python3 -m pytest --collect-only -q`, never hard-code it here).
- CI (`tests` workflow) green on the released commit.
- The golden fixture test still reproduces the author's manual fix
  byte-for-byte on all five fields.
- A real-collection apply + undo run on a **copy** lands every checked write
  verbatim and restores it.
