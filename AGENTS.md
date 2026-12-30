# Mining Fixer — Agent Operating Rules

> **Authority hierarchy (conflicts resolve top-down):**
> `PRODUCT.md` (what to build) → `MVP.md` (what is in scope now) →
> `ARCHITECTURE.md` (technical structure) → `QUALITY.md` (invariants that
> must hold) → `TEST_STRATEGY.md` (how they are verified) →
> `IMPLEMENTATION_PLAN.md` (current work) → this file (how to operate here).
> **Code implements the specs; tests enforce them.** Never widen scope or
> relax an invariant inside a coding session — change the document first.

Read the documents above that your task touches before you write code, and
keep the change consistent with them.

## 1. What this repo is

An Anki add-on that completes incompletely-mined Japanese cards from their
enriched siblings. Two halves:

- `mining_fixer/` — **the add-on**. Anki discovers any `addons21/<folder>/`
  that contains `__init__.py` and imports that folder as a Python package.
- `scripts/`, `tests/` — development tooling. Nothing here ships.

`mining_fixer/` is packaged for AnkiWeb as a zip whose root contains
`manifest.json` and `__init__.py`; `meta.json` in that folder is a
**dev-install artefact and is gitignored** — never commit it.

## 2. Hard rules

1. **Work through the extension; NEVER change the collection directly.**
   The live profile is not a workspace: no SQL writes, no raw database edits,
   no writes to the live `collection.anki2`, and nothing outside the add-on
   modifies a real collection. The normal path is the extension itself
   (preview → Apply, with its undo log); only the add-on may modify a real
   collection, after Apply, and it must leave an undo log. A direct edit
   requires explicit permission for that specific write; without it, stop and
   ask.
   **Read-only and copy access for testing IS allowed (owner decision):**
   - **Read-only inspection of the live collection via script**, without
     opening the Anki app: open `collection.anki2` read-only
     (`sqlite3 … mode=ro&immutable=1`, never `mode=rwc`); issue a scoped
     read-only query; never `INSERT`/`UPDATE`/`DELETE`/`PRAGMA`; never write;
     `anki`-core `Collection` (not `aqt`, rule 2) may read, never write.
   - **Copy a few cards / a small snapshot to test code**: copy the
     collection or extract a minimal fixture into a scratch `--work-dir` /
     `ANKI_BASE`; work on the COPY (it may be mutated; the live profile
     never is); prefer the shipped headless tools (`scripts/unfixed_report.py`,
     `scripts/scene_audit.py`, `scripts/acceptance_battery.py`,
     `scripts/build_audit_package.py`, `--profile-dir` → `--work-dir`);
     delete scratch. For code work the builder's `--profile-dir` →
     `--work-dir` copy or a scratch `ANKI_BASE` already covers this.
   - Neither relaxes **no full-collection copy** / **no whole-deck scan**
     (rule 3), **never start Anki, Qt or a web engine** (rule 2), nor the
     never-change-directly line above.
2. **Never start Anki, Qt or a web engine on the author's machine.** Booting
   Anki — including `QT_QPA_PLATFORM=offscreen` or importing `aqt`/Qt in a
   long-running probe — has crashed the author's session (2026-11-14, after
   several headless Anki/WebEngine attempts). Verify GUI code by import checks
   in the suite and by asking the author to restart Anki; never by launching
   it. `python3 -m pip install` and `ruff`/`pytest` are fine; a GUI process is
   not.
3. **No heavy jobs on the author's machine — CI only.** No full-collection
   copies, no whole-deck scans, no background or forked workers, no `--watch`,
   no growing `/tmp` artifacts. Work from one existing snapshot when there is
   one, otherwise a single scoped read-only query (a few thousand notes at
   most), and delete what you create. **Never run `pytest`, the mutation gate
   (`scripts/check_mutation_gate.py`), the scene audit, or any test suite on
   the author's laptop** — running pytest locally killed the author's laptop
   (2026-12-23). Local gates are ONLY static checks: `ruff check .`,
   `ruff format --check .`, `pyright`. Every test, mutation gate, and audit
   runs in GitHub Actions via CI.
4. **The pure core stays pure.** `normalize.py`, `fieldconfig.py`,
   `matching.py`, `plan.py`, `report.py`, `batch.py`, `applier.py` must not
   import `anki`, `aqt` or PyQt — `tests/test_layer_boundary.py` fails if they
   do, and the headless builder plus most of the suite depend on it. Only
   `__init__.py`, `collection_io.py`, `preview_dialog.py`,
   `batch_dialog.py` and `settings_dialog.py` may touch Anki.
5. **Never guess.** Ambiguity is reported (`plan.reasons`, `plan.warnings`),
   never resolved by picking one of several plausible values.
6. **Fills only; nine approved non-empty writes** (`Source`, `Sentence`,
   `bold_cloze_word`, `repair_sentence`, `regenerate_furigana`,
   `repair_expression`, `strip_empty_glossary`, `trim_definition_breaks`,
   `add_tags`)
   — each must preserve
   its information, and each carries badges. See `QUALITY.md`.
7. **Tags are never removed** and bookkeeping tags are never added: the audit
   deck is the container, the note carries only the target's and its sources'
   tags.
8. **Fully offline.** No network calls, no telemetry, no auto-update behaviour
   beyond Anki's own.
9. **No secrets, ever** — not in code, config, fixtures or logs. Fixtures are
   real captures from the author's collection; keep them minimal.
10. **Import-time safety.** Anything in `__init__.py` that raises is what users
    see as "add-on failed to load". Guard it, print instead of throwing.
11. **One Apply is the whole fix; a second Apply writes nothing** (owner
    requirement, QUALITY Q-A2). The **Apply** is a fixpoint, not a first
    pass: after each pass `collection_io.apply_plan_to_fixpoint` re-plans on
    the *real* post-write state and stops when a pass writes nothing, merging
    the per-pass undo logs into one (`applier.merge_run_logs`). Two
    consequences:
    - no cross-run cascade — if fixing card A makes card B fixable, B is
      fixed in the **same** Apply;
    - no step ordered after one it depends on (arrow/line cleanup before
      bold, a sentence before its ruby, a completion's audio and its text).
    The gate is `scripts/scene_audit.py` class **F**: apply the selection to a
    fixpoint, re-plan it, and the residual must be **0 rows**. Never ship a
    change that leaves a second run with work — that is a defect, not a
    limitation.
12. **Host UI synchronization after writes (QUALITY Q-A9).** Any code
    modifying the collection (`apply_decision`, `apply_plan_to_fixpoint`,
    undo) must call `notify_collection_changed(browser=...)`. An open Browser
    or `EditCurrent` holds note fields in webview DOM memory; Anki's
    `closeEvent` flushes that editor on close (`call_after_note_saved` →
    `saveNow()`). Without explicit post-write synchronization (`mw.reset()`,
    `card.load()`, `editor.set_note(card.note(reload=True))`), closing or
    switching away from the browser flushes stale pre-fix fields back to SQLite,
    silently reverting the fix (the ばあちゃん defect).
13. **Nothing runs unasked — one owner-authorised exception (QUALITY
    Q-A15).** The add-on must never plan, detect, scan, or otherwise do
    collection work except in direct response to an explicit learner action
    (control click, context menu, Tools entry, shortcut, dialog button) or
    the single fast **card status plan**: when a configured card's question
    or answer side is shown, one narrow real plan covers that card and its
    same-subtitle-line neighbours plus same-word recovery sources only (one
    `window_days` band, no ±2 margin, no word-mate fetch, no operation
    re-check), caching the plan; the answer side shows `Checking…` in the
    button, the question side stays untouched until a front-broken status
    lands and then shows the front button (owner regression report
    2026-12-30, T89); the button is shown iff that same cached plan selects
    rows (no heuristic detector may gate the button — the 土竜 false-positive
    bug, T87).
    Everything else — card-show, status bridge,
    collection-change notifications, profile-open hooks, timers — may only
    read config/render state and maintain in-memory caches. Any wider or
    hidden background probe is a defect (the Browser "Processing…" incident,
    2026-12-30). If a feature seems to need unsolicited work, stop and ask
    the owner first.

## 3. Environment (verified on the author's machine)

- Arch Linux; Anki 26.09.4 (`/usr/bin/anki`, PyQt6 6.12); system `python3` is
  what has the `anki` package, so headless tooling runs with plain `python3`.
- `ruff` is in `/usr/bin`; pytest is **never run locally** (see rule 3) —
  GitHub CI installs and runs it.
- Repo layout: pure core + add-on shell in `mining_fixer/`, tests in
  `tests/` (a `conftest.py` puts the repo root on `sys.path`).
- **Fast path for reading one card read-only (Anki schema trap).** The current
  Anki schema stores note types in `notetypes` / `fields` / `templates`
  tables whose name columns use `COLLATE unicase`, and `col.models` /
  `col.decks` are no longer JSON blobs. Plain stdlib `sqlite3` fails on those
  tables (`no query solution` in Python, `no such collation sequence: unicase`
  in the CLI), and `json.loads(col.models)` raises. For a one-card lookup, open
  `collection.anki2` with `sqlite3 file:...?mode=ro&immutable=1`, read
  `notes.flds`/`notes.tags` by note id, split `flds` on `\x1f`, and map to
  field names using the note type's configured `field_order` (the repo's
  `tests/fixtures/real_cards.json.gz` has it, or use anki-core `Collection`).
  Check `notes.mid` matches the note type first; do not query `fields` with
  stdlib sqlite3. Prefer shipped headless tools (`scripts/unfixed_report.py`,
  `--profile-dir` → `--work-dir`) when they already answer the question.
- CI installs only `ruff`/`pytest`/`pyright` — **no Anki, no PyQt6** — so
  `pyright` there sees Qt names as `Unknown`. Code must type-check without
  stubs: a Qt attribute declared `QLabel | None` is not narrowed by
  `self.x = QLabel(...); self.x.method()` (it stays optional); build the
  widget in a local, use it, then store it. Reproduce locally with a bare
  venv (`pyright --pythonpath <venv>/bin/python`).

## 4. Gates before you present work

```bash
ruff check . && ruff format --check . && pyright   # local static gates only — must be clean
```

**Do NOT run pytest, the mutation gate, or the scene audit locally.** Push and
let GitHub CI run the whole suite (tests, test-integrity check, mutation gate,
frozen scene audit — it runs without Anki and Anki-only checks self-skip):

```bash
git push
gh run watch --exit-status
```

Test counts are derived in CI/read time (`--collect-only` there), never
hard-coded. Anything that needs a **real collection** is not a suite test: run
it as an ad-hoc script against a *copy* (see `TEST_STRATEGY.md`, Ring 3) — not
on the author's laptop.

**Resuming quality work:** read `TEST_STRATEGY.md` → “Quality-hardening handoff
(2026-12-21)” for the current gate state, remaining `plan.py` mutation split,
property fixes and optional follow-ups.

## 5. Commits and attribution

- Conventional Commits (`feat:`, `fix:`, `refactor:`, `chore:`, `docs:`),
  imperative, one coherent change per commit.
- Never `--amend`, `rebase -i` or `--force`; never claim human authorship.
- Trailers on every commit: `Harness: OpenCode` and `Model: <actual model>`.
- Stage touched files by name; check `git status` for unrelated dirty files
  first (dev-install artefacts must never be staged).

### Shipping: must land on GitHub `main` **and** in local Anki

The owner runs the add-on from the primary checkout's `main` (via the
`addons21/mining_fixer` symlink), so a pushed branch is **not** a finished
change — it is invisible to their Anki. Every add-on update must:

1. reach GitHub `main` through a **pull request** (branch → PR → merge with
   CI green; never a direct push to `main`); and
2. update the local primary checkout's `main` (`git -C <primary> pull
   --ff-only`) so the symlink serves the merged code, then tell the owner to
   restart Anki when the change affects runtime.

A change that is only committed/pushed on a feature branch or only exists in
a worktree is useless. Do not stop at "pushed".

## 6. Docs change with behaviour

A behaviour change updates the document that owns it in the same commit:
a new invariant → `QUALITY.md`; a new check → `TEST_STRATEGY.md` and the
invariant row it verifies; a shipped slice → `IMPLEMENTATION_PLAN.md`;
user-facing usage → `README.md`. Numbers quoted in docs (config
defaults, field names) are facts — re-verify or drop them. Test counts are
never hard-coded (they drift with every commit): derive them at read time
(`python3 -m pytest --collect-only -q`) or omit them.

**Settings registry.** A new user-facing config key is registered in
`settings_model.py` — a `Setting` in a `FRIENDLY_GROUPS` group, or an
`ADVANCED_KEYS` entry for a structural field-name list.
`test_every_packaged_key_is_reachable_from_the_window` fails until it is;
never add a key to `config.json` alone. A new widget kind also needs
`SUPPORTED_KINDS` and a `settings_dialog.py` branch.

## 7. Project Notes & History

Detailed historical census findings, add-on compatibility notes, and lessons learned are archived in [`PROJECT_NOTES.md`](PROJECT_NOTES.md). Read it when researching specific Anki APIs or note-type template behaviors.

Core durable facts:
- **Time axis:** Note IDs are millisecond epoch timestamps used for scene matching.
- **Note type:** Mining note type has 20 fields; the configured deck holds ~17k notes.
- **Anki Browser selection:** `browser.selected_notes()` (snake_case).
- **Add-on package:** `mining_fixer` (Python package name must be an identifier).
- **Templates & Listening:** Mining note type has one template (`Card 1`); audio-only front is template behavior when tags or fields match listening predicates.
- **Ruby generation:** Japanese Support add-on engine accessed via `collection_io._japanese_support_mecab`.

## 8. Parallel agents and git worktrees

Multiple agents or sessions may work on this repository concurrently. Keep
each task isolated in its own **git worktree** so agents never clobber each
other's files, git index, or branches:

1. **Always check before touching the primary checkout.** Run
   `git worktree list` and `git status` first. If the primary checkout has
   uncommitted edits or another agent/session may be active, **never** edit,
   `git stash`, `git reset`, `git checkout`, or commit there — leave the
   primary checkout untouched and work in a dedicated worktree.
2. **One worktree and branch per task.** Create a sibling worktree **outside**
   the repository root (for example,
   `git worktree add ../anki-mining-fixer-<topic> -b <type>/<topic>`) or via
   your harness worktree tool (`tools.oc.worktree_create` +
   `tools.oc.session.move`). Placing worktrees outside the repo root prevents
   `ruff`, `pyright`, `pytest`, and `git status` in one checkout from scanning
   another worktree.
3. **Never touch another worktree's state.** Only stage, commit, and run
   gates inside your own worktree. Never `--force` remove a worktree owned by
   another task.
4. **Keep shared host paths single-owner.**
   - `~/.local/share/Anki2/addons21/mining_fixer` is symlinked to the primary
     checkout's `mining_fixer/` for the author's manual testing. **Never**
     repoint that symlink to a worktree or copy edits into the primary
     checkout as a shortcut.
   - Use a unique per-run directory under `/tmp/opencode/` (e.g.,
     `mktemp -d /tmp/opencode/mf-XXXXXX`) for `--work-dir` or scratch
     `ANKI_BASE` fixtures so concurrent runs never collide, and delete it
     when finished (rule 3).
   - Multiple read-only probes (`mode=ro&immutable=1`) against `collection.anki2`
     are safe, but avoid running heavy scans or full copies concurrently
     (rule 3).
5. **Clean-checkout expectations.** A new worktree does not contain
   gitignored artefacts (`.venv/`, `dist/`, `mining_fixer/meta.json`,
   `mining_fixer/user_files/`). Do not copy `meta.json` or `user_files/` into
   a worktree; run the fast static gates (`ruff check . && ruff format
   --check . && pyright`) inside your worktree using a shared read-only dev
   venv or a temporary `.venv` that you clean up if needed. Tests, the
   mutation gate and the scene audit run in GitHub Actions CI only (rule 3);
   never run pytest locally.
6. **Clean up after merge.** Once a worktree's branch is merged, remove the
   worktree (`git worktree remove <path>` or `tools.oc.worktree_remove`) and
   delete the merged branch.

## 9. End-of-session improvements

Before closing a finished workstream, actively look for improvements that
would make the next run faster and better — ideas, missing tests, doc or
`AGENTS.md` corrections, tooling, cleanup, traps that cost time this session,
anything else that would help. Do not just paraphrase them in the final
response; triage every suggestion and act on it:

- **Verified low-risk improvements** (a fact learned this session, a command
  that wasted time, a doc/`AGENTS.md` clarification) must be implemented
  directly — in the same or a small follow-up docs commit — unless the owner
  explicitly declines. Docs change with behaviour and experience.
- **Ideas needing owner judgement** (spec/test/gate changes, larger design or
  workflow changes, anything with real cost or trade-offs) must be asked to
  the user before closing, using OpenCode's `question` tool: present the
  decision, concrete options and a recommendation with the evidence from this
  session. Do not defer owner-judgement items to final prose only; once the
  user answers, implement the chosen option or record the declined decision.
  If no interactive question tool is available, fall back to a short
  `Session suggestions` block in the final response.
- Do not use suggestions to weaken gates, hide test failures, rewrite specs, or
  bypass the Hard rules (1–10) above.

