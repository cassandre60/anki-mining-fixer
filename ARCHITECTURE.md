# Mining Fixer — Architecture

Technical structure. `PRODUCT.md` says what it must do, `QUALITY.md` what
must stay true, `TEST_STRATEGY.md` how that is proven.

## Shape

```text
mining_fixer/                 the add-on (Anki imports this folder as a package)
├── normalize.py     pure   text → matching keys (sentences, words, readings)
├── fieldconfig.py   pure   field semantics: emptiness, blob detection, media refs
├── matching.py      pure   NoteRecord → scene parents / word groups
├── plan.py          pure   records + config → Plan (PlannedWrite rows + reasons)
├── report.py        pure   Plan → Markdown run report
├── applier.py       pure   Plan + live values → ApplyDecision (writes / skips)
│                           + write timing, chunking, verification, undo
├── batch.py         pure   batch policy: tiers, group/note atomicity, review
├── replan.py        pure   scope-change re-plan queue: coalesce, cache, stale results
├── reviewer_status.py pure Reviewer card control: status mapping + HTML/JS
├── settings_model.py pure  settings window: groups, defaults, validation, merge
├── collection_io.py  Anki  read the collection, execute a decision, run logs
├── preview_dialog.py  Qt   per-row dialog: rows, checkboxes, tabs, Apply
├── batch_dialog.py    Qt   counts-only dialog: tiers, review shortlist, dry run
├── settings_dialog.py Qt   settings form over the existing config keys
├── __init__.py        Qt   entry point: Tools actions, Browser/Reviewer wiring,
│                           reviewer side-aware control (status + one-click fix)
├── config.json            defaults (Anki merges user edits from meta.json)
└── manifest.json          packaging metadata (package id, version)

scripts/build_audit_package.py   headless: fix-by-copy into an .apkg for review
tests/                           the suite (conftest puts the repo root on sys.path)
```

**The dependency rule:** arrows point one way — Qt/Anki adapters depend on the
pure core, never the reverse. `tests/test_layer_boundary.py` enforces it with
an AST check, which is what lets the headless builder, the suite and CI run
with no Anki installed.

## The pipeline

```text
Anki collection
   │  collection_io.deck_records()      notes of the configured deck + note type
   ▼
NoteRecord list ───────────────────────────────────────────────┐
   │  matching: scene containment (time-windowed) + word groups│  all records stay
   ▼                                                          │  eligible as sources
plan.build_plan(records, cfg, scope_note_ids)                  │
   │                                                            │
   ├── scene writes    (fill / replace Source / expand Sentence)│
   ├── word writes     (fills only)                             │
   ├── bold repair     (markup-only)                            │
   ├── tag union       (add_tags)                               │
   └── reasons + warnings  ← everything it refused to do ───────┘
   ▼
Plan ──► preview_dialog (checkboxes, default from plan guards)
   │        │  user accepts rows
   │        ▼
   │   applier.decide(plan, checked, read_state, applied_tag)
   │        │  re-asserts every row against the live collection; per-note atomic
   │        ▼
   │   ApplyDecision { field_writes, tags_writes, skipped }
   │        ▼
   └──► collection_io.apply_decision()   writes, one update per note
            │
            ▼
        run-<ts>.json   (old → applied per field, tags added/removed)
            │
            ▼  Tools → undo last run
        applier.decide_undo() ──► same execute path
```

The same `Plan` feeds the audit builder (`scripts/build_audit_package.py`),
so the `.apkg` preview and the in-Anki preview cannot disagree.

**Two entry points, one seam.** `build_plan` takes `scope_note_ids` — the
notes to *fix*, while every record stays eligible as a source. The Tools menu
passes the newest `preview_last_n` notes; the Browser context menu passes the
selection (`plan.scope_from_selection` dedupes it and reports ids that do not
resolve), after `collection_io.plan_preview` has loaded any selected note that
lives outside the configured deck. Both then widen the target set to the
selection's **same-subtitle-line neighbours** with
`plan.expand_scope_with_neighbours` (shared `Sentence Audio`, a contained
fragment, or a fragment's scene parent, inside `±window_days`) unless
`fix_neighbours` is off or the dialog's checkbox is unticked; the added ids go
to `build_plan(..., neighbour_note_ids=...)` for the `scene-neighbour` badge.
The target set also grows to the selection's **same-word duplicates with an
empty plain `Definition`** that the duplicate rule can fill
(`plan.expand_scope_with_definition_duplicates`, Q-D18); those ids go to
`build_plan(..., word_duplicate_note_ids=...)` for the `word-duplicate` badge
and are named in the scope label. That is what makes selecting any duplicate
of a word fix its broken sibling in the same Apply. For an explicit
selection the two expansions alternate over the growing target set until
it is closed under both (`collection_io._expand_scope_closure`, Q-C12):
a duplicate pulled in from outside the scene window brings its own
same-line neighbours, and a neighbour brings its fillable duplicates, so
the Reviewer — which plans and fixes on click through the same `plan_preview` —
cannot show the button again for a member of a scope it just fixed. The
newest-notes preview (no explicit selection) keeps the one-step
expansions. Later passes of one Apply re-plan the same (closed) scope
with both expansions off, so the target set never drifts after the
preview (Q-C4).

**Reviewer control.** The answer side of a configured card gets a small
ask-first control injected at render time (`gui_hooks.card_will_show`, kind
`reviewAnswer`), floating in the reviewer's bottom-right corner so it takes
no layout space and depends on no template-specific element. Rendering reads
config and cached statuses only — nothing plans until the learner clicks
(Q-A15), and no card-show hook is registered. A card whose **own front** is
critically broken — the bold on the mined word is missing, wrong or
duplicated, the sentence is a fragment or blank, or the front shows a headword
instead of a sentence — gets the control on the question side
(`reviewQuestion`) only from a cached status a click produced this session,
so it can be fixed before the answer is revealed without any probe; a
back-only, cosmetic, neighbour-only or listening front stays answer-side.
`reviewer_status.Status.front` is that gate, and `status_from_plan` sets it
from the card's own selected rows and record. A click runs
`collection_io.plan_reviewer_in_background` for the current note on Anki's
background task manager and maps `batch.select` through
`reviewer_status.status_from_plan` — the same real plan, not a tag read. The
click plan uses the bounded read
(`collection_io.plan_reviewer_preview` → `_bounded_scope_records`):
`deck_records_between` over ±2 `window_days` bands capped at
`MAX_WINDOW_MS`, plus targeted word-mate fetches (≤300 expressions), never a
full-deck read or whole-deck plan; a card outside the configured deck is
still added by `plan_preview` and neighbour/source semantics are unchanged
(Q-P1). The status cache lives for the current collection epoch and is
dropped in `_bump_status_epoch` on content writes and deck-membership
changes, not on a rating; the operation handler only invalidates in memory
and withdraws a stale `Fixed ✓`, never re-plans. Before any click the answer
side shows the ask control; after a click the control is shown only when the
plan selects rows for the card or its same-line neighbours, while fixing,
and as the post-click `Fixed ✓` on the side where the click happened;
clean, no-source, guarded, locked, checking and error states draw nothing
visible (a click-produced status is injected on the question side only when
it is a front defect). A click re-asserts its fresh plan with
`build_batch_decision`, writes through `apply_plan_to_fixpoint`, and
re-renders the current side in place (`_showAnswer` or `_showQuestion`). The
status/HTML rules live in the pure `reviewer_status.py`; the Anki hooks,
click-triggered background work and host refresh stay in `__init__.py`.

**Settings path.** `settings_dialog.py` is a thin Qt form over the same config
keys the add-on already reads; `settings_model.py` owns the groups, packaged
defaults, validation and merge. Save writes the full config through
`mw.addonManager.writeConfig` and `collection_io.load_config()` reads it on the
next card or run. There is no second settings store.

**Adding a setting.** The registry is `settings_model.py`; the dialog is
generic over `Setting.kind` (`bool`, `int`, `str`, `choice`, `multi`). A new
user-facing config key is added by:

1. adding the key and its default to `config.json`;
2. adding a `Setting(...)` to a `FRIENDLY_GROUPS` group — or the key to
   `ADVANCED_KEYS` for a structural field-name list — with `required`,
   `minimum`/`maximum` or `choices` as needed;
3. running the suite: `test_every_packaged_key_is_reachable_from_the_window`
   fails until the key is registered, and `test_every_setting_kind_is_supported`
   fails if a new kind lacks a dialog branch.

A genuinely new widget kind is the only case that also touches
`settings_dialog.py`, and `SUPPORTED_KINDS` is the single list both sides must
agree on. Register only settings that are meaningful user choices; internal
constants stay out, and structural lists stay in Advanced JSON.

**Batch path.** For a large selection the plan is reduced by `batch.select`
before anything is decided: a policy of allowed ops (lossless by default;
Sentence expansion and Source replacement are opt-in), *note* atomicity (any
guarded row sends the whole note to the review shortlist) and *text-unit*
atomicity (the sentence and its ruby are written together or not at all;
scene audio, picture and source are independent fills, while a
non-corresponding `Translation` row is dropped at plan time and never
reaches the batch at all — Q-D19). The batch dialog does **not** solve on
open (Q-C13): it runs the pure, engine-free `plan.detect_issues` over the
selected notes only (loaded by id) and shows detected-issue counts; the
full plan is built only when the user presses Fix, then reduced by
`batch.select` and applied: preflight, undo log **before** the first
write, chunked apply, post-write verification. Solving is background work
with progress: `build_plan(progress=...)` reports `(label, done, total)`
every 200 targets, `plan_preview_in_background` forwards it from the
worker thread (enqueue-only), and the batch/preview dialogs poll it onto
their status label (phase labels included); the furigana/morphology
engines are consulted only for cards that can actually receive a write
(Q-P1 items 7–8), a selection covering the whole deck skips both scope
expansions, near-whole selections scan only unselected candidates, and
scoped plans read bounded sources (time bands around the selection plus
targeted word-mate fetches — Q-P1 item 8) instead of the whole deck.

## Data model

- `NoteRecord` (`matching.py`) — `note_id`, `notetype_id`, `fields`, `tags`,
  `mod`. The only currency between layers; built from a collection, the
  headless `anki` library, or a test fixture.
- `PlannedWrite` (`plan.py`) — `note_id`, `field`, `op`, `old_value`,
  `new_value`, `source_note_id`, `default_checked`, `badges`, `window_ms`,
  `group_id`. A plan is a deterministic, sorted list of these plus `reasons`
  (`note_id → why not`) and `warnings` (free-text diagnostics).
- `NoteState`, `ApplyDecision` (`applier.py`) — the live values read back at
  apply time and the resulting writes/skips.

`PLAN_VERSION` (currently **34**) is bumped whenever the plan's meaning changes;
it is recorded in every audit log so old and new plans are distinguishable.

## The ten ops

| op | may write non-empty? | guard |
|---|---|---|
| `fill` | no | target field is empty (`old_value == ""`) and not in `FIELD_NEVER_COPY` / `never_copy_fields`; the one exception is plain `Definition`, filled only by the duplicate rule (Q-D18), whose only switch is the GUI setting `batch_copy_definition`; a `Translation` fill additionally requires sentence correspondence (Q-D19) |
| `replace_source` | yes | old value is an asbplayer blob URL; the URL is kept in the run log |
| `expand_sentence` | yes | the card is missing its `Sentence Audio`, or shares the parent's clip while its sentence is still a fragment (contained or ordered subsequence) or differs only in layout (Q-D16); the scene matcher proved the fragment is preserved in the new sentence (Q-D16); the cloze anchor occurs exactly once — or inside the card's own fragment; furigana ships in the same row, is regenerated in the same plan, or the row is unchecked; expansion repair must not remove the tested-word anchor (Q-D3) |
| `bold_cloze_word` | yes (markup / noise only) | `strip_renderable(new) == strip_renderable(cleaned_old)`; unique candidate word; a repeated occurrence bolds the first safe occurrence in reading order (Q-D3); exactly one bold in result; `_ensure_bold_survives_final_sentence` re-checks every target's final sentence and holds back (`bold-anchor-lost`) any checked Sentence write that would break it |
| `repair_sentence` | yes (configured noise only) | only the configured rules change the value; no other `Sentence` write queued; tested-word occurrence count unchanged; an inline reading (`strip-inline-readings`) requires a ruby write that can carry its reading (Q-C10) |
| `regenerate_furigana` | yes | generated from the post-write sentence; no other `Sentence (furigana)` write queued; ruby base text must equal the sentence (`furigana_base_matches`); an inline-reading override may replace the reading of the annotated span only (Q-C10) |
| `repair_expression` | yes | self-oracled from the note's own `furigana` base; reading matches `reading_from_furigana`; word-like kanji completion or inflection normalization, with kana-only verb lemma checks via `morph_tokenizer`; deferred while word fills are queued |
| `strip_empty_glossary` | yes | clears a definition field holding only empty container markup (`normalize.is_empty_glossary_shell`) |
| `trim_definition_breaks` | yes (markup only) | removes only the leading/trailing line-break run of `Definition` (`normalize.trim_definition_line_breaks`); `strip_renderable` equality must hold; internal breaks stay; `Extended definition` out of scope |
| `add_tags` | yes | `new_value` tags ⊇ `old_value` tags; reserved tags excluded |

`OPS_TOUCHING_NONEMPTY` in `plan.py` is the single list of ops allowed to
overwrite content; a test asserts nothing else ever does.

## Matching

- **Scene.** Candidate = unenriched card (blob `Source` or a missing scene
  field). Parent = enriched card (has `Sentence Audio`) whose normalized
  `Sentence` *contains* the candidate's. Searched only within ±`window_days`
  around the note id, hard-capped by `MAX_WINDOW_MS` — never widened
  silently. `matching.SceneParentIndex` pre-sorts the parent timeline once per
  plan and builds a 3-gram inverted index over normalized parent sentences so
  large-deck plans intersect the rarest 3-gram posting list with `[lo, hi)`
  instead of re-scanning every parent per target. Ranked by preferred selected
  source, then exact match, then tightest containing parent, then smallest id
  gap, then most fillable fields; identical outcomes collapse
  into agreement groups (`N-siblings-agree`), divergence is left for the user.
  Completion fills only sentence/scene properties (`scene_fill_fields`,
  `scene_replace_fields`); `scene_optin_fields` ships empty because `Notes`,
  `context` and `Kanji Notes` are per-lookup fields tied to the card's own
  word (see QUALITY's scene invariant).
- **Word.** Grouped by a key derived from `(Expression, reading, furigana)`
  (`normalize.word_key`). The note's own furigana is the reading oracle: when
  it is well-formed its derived reading wins over a contradictory stored
  `reading` (a stale derived value must not fracture the group; Q-D20), and
  the stored `reading` is the fallback when the furigana is absent or
  unusable. No reading-only matching: 氏/詩/師/死 all read し.
  Empty word-level fields are filled from the best sibling. `Definition` and
  `Extended definition` are not part of that generic fill; `Extended
  definition` is never copied. An empty plain `Definition` has one dedicated
  path, `plan._duplicate_definition_write` (Q-D18): same note type and word
  key, most recent duplicate by note id with an `eligible_source` value,
  edge-trimmed, fill only — but a donor whose gloss adds no content beyond
  the target's own eligible `Extended definition` is skipped for the next
  donor, since filling plain would demote that gloss from the primary
  meaning to the hidden detail section (`normalize.gloss_content_tokens`,
  compared script-aware via `normalize.gloss_adds_content_beyond`: a novel
  token counts only in a script the Extended gloss uses, so an English
  gloss over a Japanese-only Extended gloss — note 1741723764412, 去年 —
  proves nothing and leaves plain blank for the template to render the
  Extended gloss). Selecting any card of the word adds its
  raw-empty and shell-`Definition` duplicates as targets
  (`expand_scope_with_definition_duplicates`, Browser and Reviewer alike),
  so the broken duplicate is completed in the same Apply. Empty Yomitan `<ol></ol>` shells in definition
  fields are cleared by `strip_empty_glossary`, and a leading/trailing line
  break in `Definition` is trimmed by `trim_definition_breaks` (markup-only).
- **Scene key with inline readings.** A show-specific reading annotation
  (`本町(ほんちゅう)`) is not spoken text, so a card carrying one is matched on
  the annotation-free text (`build_plan` pre-seeds the normalization cache with
  `detect_inline_readings`'s cleaned sentence). Without it the annotated card
  is not contained in its own siblings' blocks and the whole scene is missed.
- **Bold repair** (`plan._bold_repair_for`, QUALITY Q-D3). Tier 1: the
  `cloze-body` in `Sentence` → wrap it. Tier 2 (body absent, i.e. `cloze-*`
  hold dictionary-entry text): try `Expression` verbatim. Tier 3: mixed-kana
  spellings derived from `(Expression, reading)` (`_mixed_form_candidates`,
  both splits — reading prefix + headword suffix and headword prefix +
  reading suffix, e.g. 後程 → 後ほど — requires at least one kanji).
  Tier 4: whole reading (if $\ge 3$ kana).
  Tier 5: offline morphological tokenization via injected `morph_tokenizer`
  (recognizes inflected verbs `よどん` $\leftarrow$ `淀む`, alternate kanji `日射し`
  $\leftarrow$ `日差し`, and bolds inflected content tokens `読む` $\to$
  `読め` behind config toggle `batch_bold_inflected: true`). **Unique candidate,
  repeated occurrence:** several distinct candidates stay `cloze-word-ambiguous`
  (never guessed *which word*); within the chosen candidate, a repeated word
  no longer blocks — **bold the first safe occurrence in reading order** after
  subtitle-noise repair, markup-only (`strip_renderable` equality), preserving
  occurrences safely outside HTML markup, ending with exactly one bold; a
  deterministic tie-break, not proof it is the studied occurrence. Trims outer
  punctuation from existing bold tags without altering renderable text.
  Anything else ambiguous (unsafe occurrence, complex/non-simple bold markup)
  → warning, no write. Never issued when a `Sentence` expansion is queued for
  the same note (they would fight over the field).

## Apply contract

`applier.py` is pure; it decides, and `collection_io.py` writes.

- **Per-note atomicity.** A row is *stale* if the field no longer holds
  `old_value` (for tags: the note lost a tag the preview relied on). One
  stale row skips the note's *whole* row set — the case that motivated this
  is a card edited between preview and apply, where writing the tags row but
  not the sentence row would be worse than doing nothing.
- **Idempotence.** A row whose target value is already present counts as
  *already applied*; re-running a plan writes nothing and reports
  `already applied`.
- **Tags only grow.** The tag write is a union with the live tag set.
- **One Apply, many passes.** `collection_io.apply_plan_to_fixpoint` re-plans
  on the real post-write state until a pass writes nothing, then writes the
  `applied_tag` ("the add-on is finished with this card") for the notes that
  ended clean — no residual row, no guarded row, no reason, nothing the user
  declined (`_tag_finished_clean_notes`, Q-C11). That tag write is a normal
  `add_tags` decision, logged and merged with the rest, so one Undo reverses
  it with the fields.
- **Undo.** `build_run_log` records, per note, each `(field, prior, applied)`
  and the tags before/after. `decide_undo` restores only fields still holding
  the applied value, removes only the tags the run added, and reports
  `changed since the run` for anything touched since. Undone logs are
  renamed `undone-*.json` so the same run cannot be undone twice.
- **Timing.** The dialog never writes: Apply records the decision and closes,
  then `run_after_editor_saved` flushes an open Browser editor and writes
  afterwards (with an idempotent safety net if the editor's async save
  callback is lost). Writes therefore never run inside a nested event loop,
  and a pending editor save cannot land on top of them.

## Configuration

`mining_fixer/config.json` is both the shippable default and Anki's config
default; user edits live in `meta.json` and are merged over it by
`mw.addonManager.getConfig`. Keys: `config_version`, `deck_name`,
`note_type_name`, `shortcut_fix`, `reviewer_control`, `window_days`,
`preview_last_n`, `scene_auto_gap_hours`,
`batch_expand_sentence`, `batch_replace_source`, `batch_scene_propagation`,
`batch_repair_sentence`, `sentence_repair_rules`, `batch_regenerate_furigana`,
`batch_repair_expression`, `batch_copy_definition`, `batch_bold_inflected`,
`batch_strip_inline_readings`,
`fix_neighbours`, `min_sentence_len`, `scene_fill_fields`,
`scene_replace_fields`, `scene_optin_fields`, `word_fill_fields`,
`never_copy_fields`, `definition_fields`, `translation_autocheck`,
`notes_autocheck`, `replaces_autocheck`, `optout_tag`, `applied_tag`.

## Why the package layout

Anki puts the shared `addons21/` root on `sys.path` and imports each add-on
folder as a package. Flat top-level modules named `plan`, `normalize` or
`report` would collide with any other add-on using the same names, and a
repo folder name that is not a Python identifier (this repo's own name
contains hyphens) cannot be imported at all. Hence: one valid-identifier
package, relative imports inside it, and a symlinked dev install
(`addons21/mining_fixer → <repo>/mining_fixer`).
