# Reviewer-control performance investigation

**Status:** Fixed in the per-epoch reviewer deck snapshot (T41), later
superseded for the reviewer probe by T43's bounded scene window (issue #32).
See "Implementation" at the end; the original investigation text is kept
below as the record.
**Date:** 2026-11-30 (investigation), 2026-12-01 (fix)
**Baseline:** `ac5b130` on `main`. The working tree also contains unrelated
pending edits (the nine-write change in `AGENTS.md`, `QUALITY.md`,
`mining_fixer/plan.py`, and tests). Treat function names below as authoritative;
line numbers may shift with that work.
**Scope:** Why the add-on makes card rendering/front-back transitions feel slow,
and whether the template's own "extension button" is involved.

## Report from the user

- The template's own extension button still works.
- Anki became very slow after the add-on was installed.
- Cards could be slow to render on **both front and back**.
- The add-on was described as borderline unusable.

## Short answer

The template button is not the cause. The add-on does not edit the note type or
card template. The slow path is the add-on's separate Reviewer control
(`reviewer_control`, default `true`): for each newly seen card it plans a full
`Plan` on Anki's collection background worker, and `plan_preview` begins by
reading the configured deck in full (`deck_records`) before planning one card.

The synchronous `card_will_show` hook is cheap. The expensive work is scheduled
after the front render (`reviewer_did_show_question`) and after the back render
(`reviewer_did_show_answer`), coalesced to at most one plan per card per
collection epoch. Because Anki serializes collection-using background
operations on one worker, that per-card full-deck work can still contend with
subsequent rendering, scheduling, audio, and other collection work.

This is a **source-level diagnosis**. No live Anki timing was captured, because
`AGENTS.md` forbids starting Anki/Qt or doing heavy jobs on the author's
machine.

## Evidence path

### 1. Template is not edited

- `mining_fixer/__init__.py` documents that the control is injected at display
  time through `gui_hooks.card_will_show(kind == "reviewAnswer")`.
- `mining_fixer/reviewer_status.py` owns only pure status/HTML rendering.
- Searches across `mining_fixer/` found no note-type, template, `tmpl`,
  `update_notetype`, or field-edit call that ships with the add-on.
- The user's own template button therefore does not depend on
  `reviewer_control`, and disabling `reviewer_control` should not disable it.

### 2. The render hook itself is cheap

Anki calls `card_will_show` synchronously in
`/usr/lib/python3.14/site-packages/aqt/reviewer.py`:

- `_showQuestion`: `reviewQuestion`
- `_showAnswer`: `reviewAnswer`

The add-on's `mining_fixer/__init__.py::_on_card_will_show`:

- returns the text unchanged for every kind except `reviewAnswer`;
- for `reviewAnswer`, reads config, checks the configured note type, checks the
  `optout_tag`, and prepends either a hidden placeholder or a cached status
  control.

It does **not** call `plan_preview`, `deck_records`, or any planner function
inside the render hook. The hidden placeholder is `display:none` and takes no
layout space.

### 3. The heavy work starts after render, once per card

In `mining_fixer/__init__.py`:

- `_on_reviewer_did_show_question` warms the status while the question is on
  screen.
- `_on_reviewer_did_show_answer` requests the status once the answer is on
  screen.
- Both call `_request_status(note_id)`.
- `_request_status` coalesces through `_STATUS_IN_FLIGHT` / `_STATUS_PENDING`,
  so the front and back do **not** launch two simultaneous full scans.
- `_STATUS_CACHE` keeps a finished status for the current collection epoch.
- `_on_operation_did_execute` bumped the epoch on
  note/tag/deck/notetype/config/mtime changes. The original report assumed
  this excluded ordinary card scheduling; that assumption was **wrong for
  Anki 26.09.4**: a headless `answerCard` reports `card`, `deck`, `mtime`,
  `browser_table`, `browser_sidebar` and `study_queues`. The old handler
  therefore bumped the epoch on every rating, so the "epoch" was one card and
  every new card paid the full-deck read. The fix narrows invalidation to
  content/config writes and deck-membership changes (see Implementation).

So the cost was **one full plan per newly seen card**, not one per render side,
and the original per-note cache did not survive an answer either.

### 4. That plan reads the whole deck for one card

In `mining_fixer/collection_io.py`:

- `_request_status` calls `plan_preview_in_background(..., records=None)`.
- `plan_preview_in_background` starts an Anki `QueryOp` with
  `uses_collection=True` (the default).
- `plan_preview` sees `records is None` and calls
  `deck_records(col, deck_name, note_type_name)`.
- `deck_records` runs:

  ```sql
  select distinct n.id, n.mid, n.flds, n.tags
  from cards c
  join notes n on n.id = c.nid
  where c.did = ? and n.mid = ?
  ```

  then splits every note's fields and builds a `NoteRecord` for each note.

The project notes record roughly 17k notes in the configured deck. That is the
per-new-card read.

### 5. Planning still does global work after the read

`mining_fixer/plan.py::build_plan` receives all records and builds, for a
one-card scope:

- `by_id` over all records;
- `parents_by_id` for every audio-bearing source candidate;
- episode and `audio_parents` maps;
- word groups for the target's word key;
- a `SceneParentIndex` for windowed candidates.

`SceneParentIndex` is already time-window bounded, so this is not the old
whole-deck 3-gram indexing defect. The remaining issue is repeated full-deck
loading and global preprocessing per reviewer card.

`mining_fixer/plan.py::expand_scope_with_neighbours` also sorts all records and
scans window slices per selected note, and `mining_fixer/matching.py` rebuilds
word/index structures per plan.

### 6. Why front and back can both appear slow

- Front: `_showQuestion` renders and queues its web update, then
  `reviewer_did_show_question` starts the background plan. The next UI work
  that needs the collection can queue behind the full read.
- Back: `_showAnswer` renders and queues its web update, then
  `reviewer_did_show_answer` joins or observes the same plan. A slow plan can
  delay the transition and any follow-up work.
- Anki's `TaskManager` owns one `_collection_executor` thread and serializes
  `uses_collection=True` tasks (`aqt/taskman.py`). A planner that takes seconds
  therefore holds the collection queue for that time.

The synchronous render filter is not the bottleneck, but the background planner
can make rendering *feel* blocked.

## Ruled out / not supported by the code

- The template button or a template edit: no such edit ships in this add-on.
- The hidden reviewer placeholder changing layout: it is `display:none`.
- Front and back each doing a duplicate full scan: `_STATUS_IN_FLIGHT` and
  `_STATUS_CACHE` coalesce them.
- The old whole-deck trigram-index defect: `SceneParentIndex` parent indexing is
  bounded to `[target.note_id - window_ms, target.note_id + window_ms]`.
- Synchronous collection backup on the interactive path: `_take_backup` is a
  no-op and returns `(False, None)`.

## Immediate A/B test for the owner

1. Open **Tools → Mining Fixer: settings...**
2. Under **Reviewer**, uncheck
   **"Show the fix control on the back of a card."**
3. Save, then restart Anki.
4. Compare front/back rendering with the setting off and on.

Equivalent raw config key:

```json
"reviewer_control": false
```

`reviewer_control: false` stops reviewer status rendering and status planning.
It does not disable the add-on's Tools menu, Browser actions, batch fixes, or
the template's own button.

If rendering remains slow with `reviewer_control: false`, the next suspect set
is the remaining hooks in `mining_fixer/__init__.py` (menu/context handlers and
`_on_js_message`) and a different add-on; capture an Anki debug-console trace
and a live profile on a **copy**.

## Verification performed

No files were changed except this report.

- Baseline HEAD: `ac5b130` (`main`).
- `ruff check .`: clean.
- `ruff format --check .`: clean.
- `pyright`: 0 errors, 0 warnings.
- Narrow renderer/planning tests, explicit paths:
  `python3 -m pytest tests/test_addon_load.py tests/test_background_plan.py tests/test_reviewer_status.py -vv`
  → **59 passed in 1.18s**.
- Latest `gh run list -L 1` on `main`: successful `tests` run, 26 s.
- Directory-form `python3 -m pytest` / `python3 -m pytest tests` returned
  `No tests collected` in this shell; it was **not** counted as a full-suite
  result. Another agent should re-run the project's normal full gate.
- No Anki/Qt was started. No live collection was read.

## Recommended next change (implemented as T41)

Do not disable the feature as a fix. First remove the repeated full-deck read.
The design that shipped:

1. In `mining_fixer/__init__.py`, cache one full `NoteRecord` snapshot per
   collection epoch (keyed by deck + note type).
2. On the first reviewer plan of an epoch, load via `deck_records`; on later
   cards, call `plan_preview_in_background(..., records=snapshot)`.
3. Clear the snapshot in `_bump_status_epoch`, alongside `_STATUS_CACHE` and
   `_PREVIEW_SLOT`.
4. Keep neighbour expansion and source semantics unchanged (Q-C12, Q-D16).
5. Add a failing-before-fix test: two reviewer status requests in one epoch
   must result in only the first request calling `deck_records`/using
   `records=None`; the second must receive the snapshot.
6. Invalidate on content writes (note/note_text/tag/notetype/config/
   deck_config) and deck-membership changes, **not** on the scheduling flags
   an answer carries (`card`+`deck`+`mtime`+`study_queues`). Step 6 in the
   original proposal — "every flag the epoch watches" — would have kept the
   snapshot dead on every rating, which is exactly the bug.

Expected effect: removes repeated full-deck SQL for cards after the first one.
It does **not** remove per-card `build_plan` CPU or MeCab/furigana work, so
measure front/back latency before claiming the slowdown is fixed.

If more is needed, the next layer is a reusable prepared-source index per epoch
(parents, word groups, normalized sentences), with the same invalidation rules.
That is a larger change and should not be attempted without a live profile.

## Constraints for the reviewing agent

- Do not start Anki, Qt, or a web engine on the author's machine.
- Do not copy or scan the live collection; use a copy or fixtures only.
- Do not edit the live profile directly.
- The pure core (`plan.py`, `matching.py`, `normalize.py`, `applier.py`,
  `batch.py`, `report.py`, `fieldconfig.py`) must remain free of `anki`/`aqt`/
  PyQt imports (`tests/test_layer_boundary.py`).
- If a performance change ships, update the owning document in the same commit
  (`QUALITY.md` Q-P1/Q-A12, `ARCHITECTURE.md` Reviewer control section,
  `TEST_STRATEGY.md` pinned test, and `IMPLEMENTATION_PLAN.md` if it becomes a
  shipped slice).

## Implementation (2026-12-01)

Shipped slice: `IMPLEMENTATION_PLAN.md` T41.

- `collection_io.Preview.source_records` exposes the raw deck snapshot before
  scope expansion, so `_request_status` can reuse it without a second read.
- `__init__._RECORDS_SNAPSHOT` / `_RECORDS_SNAPSHOT_KEY` hold the snapshot,
  keyed by deck + note type and cleared in `_bump_status_epoch`.
- Invalidation is content-based: `note`, `note_text`, `tag`, `notetype`,
  `config`, `deck_config`, and deck-membership changes where exactly one of
  `card`/`deck` is set. The flag shapes were read from the installed Anki
  26.09.4 core on a scratch collection:
  - `answerCard` → `card`, `deck`, `mtime`, `browser_table`,
    `browser_sidebar`, `study_queues`;
  - `update_note` → `note`, `mtime`, `browser_table`, `note_text`;
  - add/remove tag → `note`, `tag` (add), `mtime`, `browser_table`,
    `note_text`;
  - `set_deck`/suspend/bury → `card`, `mtime`, `browser_table`,
    `study_queues`;
  - add deck → `deck`, `mtime`, `browser_table`, `browser_sidebar`,
    `study_queues`;
  - remove deck/notes → includes `note`/`note_text`.
- Pinned in
  `tests/test_addon_load.py::test_reviewer_status_reuses_one_deck_snapshot_per_epoch`
  and `::test_reviewer_snapshot_is_dropped_on_every_watched_epoch_change`.

Synthetic cost check (17,000 records, 20 fields, scratch SQLite, no live
collection, 20 targets): `plan_preview` median **239 ms** with
`records=None` → **160 ms** from the snapshot; the full read alone is about
80 ms per card on this machine. This is CPU/SQLite work, not live Anki
wall-clock. Per-card `build_plan` (~58 ms median on the same fixture) remains;
the reusable prepared-source index below is still the next layer, and still
needs a live profile before it is attempted.
