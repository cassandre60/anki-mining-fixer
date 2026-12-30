# Mining Fixer

An Anki add-on that completes incompletely-mined Japanese cards by copying
from their enriched siblings — the already-finished card of the same scene,
or a sibling card of the same word. Built for asbplayer + Yomitan mining
workflows where enrichment is interrupted: the card stays without scene
audio, picture, timestamped source, or the full scene sentence, and fixing
each one by hand costs minutes per card.

**Status: v0.4.0 — working add-on, preview-first, with an in-Reviewer fix control.** The matching core, the in-Anki
preview/apply dialog (with undo), offline morphological bolding via MeCab, badge
explanations with tooltips and a filter bar, and the headless audit-package
builder are complete and tested. Vocabulary-specific heuristics are tuned for the
author's deck; matching is conservative by design — it reports what it
cannot fix rather than guessing. See [Roadmap](#roadmap).

## Safety guarantees

These are the rules the core is built around — each one is enforced in code
and covered by tests, not just intended:

1. **Fills only touch empty fields.** A field with any non-whitespace
   content is never written. Markup-only values like `<hr>` count as
   occupied and are never overwritten.
2. **Only nine approved non-empty writes, each information-preserving.**
   - `Source`: the asbplayer blob URL is replaced with the timestamped
     source — the blob URL is recorded in the run log, so nothing is lost.
   - `Sentence`: a card missing its scene audio — or sharing the same audio
     clip while its sentence is still a fragment of the scene block or differs
     only in line layout — gets the scene's full text, so the words and the
     clip describe the same speech. Your mined fragment is never lost: the
     scene matcher requires the sibling's sentence to *contain* it (a
     word-mined card keeps only the word in `cloze-*`, which is why the whole
     block was previously refused), and the scene's bold markup is moved to
     your card's word, never left on the sibling's. Once the sentence matches
     the scene the write is a no-op; a card whose audio differs from the
     candidate parent is never expanded onto the parent's longer block.
   - Bold markup repair (`bold_cloze_word`): when a card's `Sentence` has a
     missing, foreign or duplicated bold term, the tested word is wrapped in
     `<b>` — but only when one candidate word is identified — verbatim from
     `cloze-body`, verbatim from the `Expression` itself, as a reading-derived
     surface form (鬱病 + うつびょう → うつ病), from the note's reading, or via
     offline morphological analysis of inflected forms. Markup-only: the
     rendered text is identical, verified per write, and the result carries
     exactly one bold on the tested word. If the chosen word occurs several
     times, the first safe occurrence is bolded; several *distinct* candidate
     words are never guessed and are reported instead. Expressions that look
     like a whole clause (漢字は読めるようになりたいかな) are refused with a
     reason — never bolded — and audio-only listening cards are skipped
     (their front hides the sentence).
   - Sentence noise repair (`repair_sentence`): a rewrite of the card's own
     `Sentence` applying the configured subtitle-noise rules — flattening the
     nested `<div>` block wrappers a styled `.vtt`/`.srt` leaves behind into
     plain `<br>` line breaks, removing line-tail continuation arrows (`➡`),
     joining a short speaker tag like `(荒木)` to its line, normalizing
     speaker/stage parentheses to full-width `（…）`, stripping stray line
     bars/dashes (`strip-dash`, `strip-dash-variants`) and non-breaking
     spaces, and removing a show-specific reading annotation
     (`本町(ほんちゅう)` → `本町`) together with its ruby, never alone (see
     below). Existing line breaks (`<br>`) and spacing are otherwise kept
     exactly as mined — they are the sentence's pause structure (owner
     decision 2026-11-15, extended 2026-11-17; the recorded future direction
     is deriving breaks from the audio, see `BULK_FIX.md`). The flattening
     refuses any rewrite that would lose a visible character. Mid-line glyphs
     like the math arrow in `f:X→Y` are never touched, a card whose `Sentence`
     is already queued for expansion or bold is skipped, and the repair must
     not change how often the tested word occurs. On by default
     (`batch_repair_sentence` is the escape hatch to switch it off;
     `sentence_repair_rules` selects the rules).
   - Furigana regeneration (`regenerate_furigana`): a rebuild of
     `Sentence (furigana)` from the card's own sentence, through the
     Japanese Support add-on you already have (its MeCab/Kakasi reading —
     never a home-grown generator). The ruby is generated from the
     sentence as the plan will leave it (after a queued repair or
     expansion), is skipped when a scene fill already owns that field, and
     is dropped when the engine produces nothing, raises, or returns ruby
     whose base text no longer matches the sentence. On by default
     (`batch_regenerate_furigana` is the escape hatch to switch it off).
   - Expression spelling repair (`repair_expression`): rewrites the card's
     own `Expression` to the dictionary form its `furigana` field already
     records — the card mined ひと握り while Yomitan resolved the lookup
     to 一握り (`furigana`: `一握[ひとにぎ]り`). The furigana base is the
     oracle: the rewrite happens only when the furigana is well-formed,
     reads exactly as the note's `reading` field says, and the base adds
     kanji the Expression is missing (ことば → 言葉) — a spelling that
     merely swaps or drops kanji (気付き → 気づき) is reported and left
     alone. Anything else is a reported reason, never a guess; the rewrite
     is deferred while word-level fills are queued for the same card. It
     also removes HTML markup from `Expression` as a markup-only rewrite
     when the rendered spelling is already correct (e.g.
     `<b><span style="font-weight: 400;">思う</span></b>` → `思う`), with
     rendered text unchanged and the old raw value kept for undo. On by
     default (`batch_repair_expression` is the escape hatch to switch it
     off).
   - Empty definitions (`strip_empty_glossary`): a definition field that
     holds nothing but empty markup (the Yomitan `<ol></ol>` shell) is
     cleared — it renders as nothing either way, so no information is lost.
     Any media or visible text means the field is never touched.
   - Definition edge breaks (`trim_definition_breaks`): a `Definition` value
     that starts or ends with a line break (`<br>` or a literal newline)
     shows a stray blank line; that edge run is removed. Only the plain
     `Definition` field is targeted, a break between two visible lines stays
     exactly as mined, and the rendered text is unchanged (verified per
     write).
   - Empty plain definitions (`definition-from-newest-duplicate`): when a
     card's `Definition` is blank, it is filled from the most recently mined
     duplicate card of the same word (same note type, `Expression` and
     reading) whose own `Definition` is usable. Older duplicates lose to a
     newer one; junk or empty donors are skipped. `Extended definition` is
     never copied, and a non-empty `Definition` is never overwritten. If the
     card's own `Extended definition` already carries the gloss and a
     duplicate's gloss adds nothing beyond it, that duplicate is skipped —
     filling it would hide the fuller gloss in the card's detail section.
     The comparison is script-aware: an English gloss over a Japanese-only
     `Extended definition` (or the reverse) cannot prove it adds anything,
     so plain stays blank and the template shows the `Extended definition`.
     Selecting any duplicate of the word also adds its blank siblings to the
     same preview — they are badged `word-duplicate` and named in the scope
     line, so one Apply on any duplicate fixes the broken one. On by default;
     switch it off in **Settings → Fixing**.
   - Mis-mined sentences (`recovered-sentence`): when a card's sentence is
     the wrong subtitle block, the app finds the scene by the word itself —
     the same episode's cards that contain it, tightened to the right clip —
     and rebuilds the sentence, its furigana, audio, picture and source in
     one run. A blob link names no episode, so those cards are reported
     instead.
   - Inline show-specific readings (`inline reading`): a subtitle often prints
     a name with its *show-specific* reading, `本町(ほんちゅう)` — ほんちゅう
     here, ほんちょう in the dictionary. The annotation is a reading aid, not
     spoken text, so it leaves the `Sentence` and its kana replace the
     dictionary reading of exactly that span in `Sentence (furigana)`
     (`あそこの 本町[ほんちゅう]通り`). It is **all or nothing**: when the ruby
     cannot carry the reading (no Japanese Support, the furigana dimension
     off, or the span cannot be located without guessing) the sentence is
     left exactly as mined and the card is reported — the annotation is the
     only record of that pronunciation. `(笑)`-style asides, speaker tags and
     anything not directly after a kanji run are never touched
     (`batch_strip_inline_readings` is the escape hatch to switch it off).
   - Tags (`add_tags`): the target keeps its tags and gains every
     contributing source card's tags — a pure union that never removes;
     Anki control tags (`marked`, `leech`) and this tool's own tags
     (`no-autofill`, `auto-filled`) never propagate. `auto-filled` means
     *"the add-on is finished with this card"*: it is added only to cards
     that end a run with nothing left to do, so you can filter on it. A card
     you want left alone forever gets `no-autofill` instead.
3. **`Sentence` and `Sentence (furigana)` are atomic.** Both always come
   from the same parent — never mixed ruby from a second note, never stale
   fragment ruby left under a full scene. If the parent has no furigana and
   the child does, the furigana tier rebuilds the ruby in the same run
   (`ruby-will-be-regenerated`); without a working engine the expansion ships
   unchecked (`stale-fragment-furigana-risk`).
4. **Risky rows ship unchecked, not hidden.** Guards like
   `cloze-anchor-not-unique`, `stale-fragment-furigana-risk`, or a furigana
   fill paired with a guarded expansion set `default_checked=False` and carry
   a visible badge. Silence never hides a risky write.
5. **Media is checked on disk first.** A fill referencing a media file that
   no longer exists is dropped with a warning instead of producing a dead
   reference.
6. **`no-autofill` opts a note out as a target.** Hand-edited notes remain
   eligible as sources (they are good sources) and are badged when used —
   and a neighbour carrying it is never pulled into a run by scope
   propagation.
7. **Every run is reversible.** Every write carries its old value in a JSON
   run log; Undo restores field-by-field only where the card is
   untouched since the run.
8. **Junk is never a source.** Doubled-reading pitch-accent artifacts,
   attribution-only definitions, `<hr>`-only fields, and placeholder values
   are excluded from fills.
9. **Fully offline.** Nothing syncs, nothing contacts the network.

## How matching works

**Scene completion** — an unenriched card's normalized `Sentence` is
matched by containment into enriched cards' `Sentence`, searched only
within a temporal window around the note id (note ids are millisecond
creation timestamps; default ±3 days, hard cap, never widened silently).
Candidates are ranked: exact-equal sentence first, then tightest containing
parent, then smallest id gap. When several parents would write identical
values they collapse into one agreement group (`N-siblings-agree`); genuine
divergence needs manual review. Only sentence/scene properties are completed
— `Sentence`, `Sentence (furigana)`, `Sentence Audio`, `Picture`,
`Translation` and the timestamped `Source`. Word- and lookup-scoped fields
(`Notes`, `context`, `Kanji Notes`) are never copied between siblings: a
sibling studies a different word, so its `Kanji Notes` are that word's
kanji, not this card's.

**Word backfill** — notes are grouped by `(Expression, reading)` through
`normalize.word_key`: a well-formed `furigana` field is the reading oracle and
wins over a contradictory stored `reading`, while the stored `reading` is the
fallback when furigana is absent or unusable. There is deliberately no
reading-only matching: 氏/詩/師/死 all read し. Empty
word-level fields (`Pitch Accent`, `Frequency`, `Word Audio`, `furigana`,
`reading`) are filled from the highest-provenance / highest-consensus sibling;
`Extended definition` is unique per card and never copied. A blank plain
`Definition` is filled from the newest duplicate of the same word whose
`Definition` is usable — older duplicates lose, a non-empty value is
never overwritten, a duplicate whose gloss adds nothing beyond the card's
own `Extended definition` (judged in the scripts that gloss uses) is
skipped, and selecting any duplicate of the word fixes its blank siblings
in the same preview.

## Installing it in Anki

The add-on is the `mining_fixer/` package. Anki discovers any folder in
`addons21/` that contains `__init__.py`, so a symlink gives a live dev
install (edits take effect on the next Anki restart):

```
ln -s "$PWD/mining_fixer" "$HOME/.local/share/Anki2/addons21/mining_fixer"
```

That folder also needs a `meta.json` (Anki writes one when a package is
installed; for a manual install, copy any installed add-on's and set
`name`, `human_version`, `package`). Then, after restarting Anki:

- **Tools → "Mining Fixer: preview and apply…"** — plans the newest
  `preview_last_n` notes of the configured deck (default 30).
- **In the Browser: select notes → right-click → "Mining Fixer: preview
  and apply on selection"** — plans exactly the selected notes. Every note of
  the configured deck still serves as a *source*, so a selection of ten cards
  finds its scene parents and word siblings even when those are not selected.
  Selected notes of another note type are reported and skipped; selections are
  deduplicated and keep their order.
  Unless you untick it, the run also fixes the **other cards mined from the
  same subtitle line** as the selection — they share the scene's `Sentence
  Audio`, so one card from a scene fixes the line (the header says how many
  were added, and every one of their rows is badged `scene-neighbour`).
  `fix_neighbours` in the config is the default for that checkbox. Toggling
  the checkbox plans in the background (the window stays responsive), reuses
  the snapshot taken when the dialog opened, and keeps any rows you ticked or
  unticked by hand; toggling back to a state already planned is immediate.
  The selection also pulls in its **same-word duplicates whose plain
  `Definition` is blank** when a duplicate can fill them — selecting any card
  of a word fixes its broken duplicate in the same run. Those notes are named
  in the header and their rows are badged `word-duplicate`. Cards pulled in
  either way bring their own neighbours and duplicates with them, so one run
  covers the whole connected group — meeting any of those cards later in
  review shows no second button for the same work.
- **In the Browser: select notes → right-click → "Mining Fixer: fix selection
  using reference card…"** — asks you to enter a **Card ID**, **Note ID**, or
  the reference's **Expression** (its first field, e.g. `気軽`), then opens
  the usual preview with that card as an explicit reference: it is loaded
  and used as a scene source even when it was mined long before or after the
  selected cards (outside the usual ±3-day scene window), for when you
  re-mine a scene whose enriched sibling is old. An Expression is accepted
  only when exactly one note of the configured note type has that first
  field; zero matches or several matches are reported and nothing runs —
  enter the Card ID to choose among duplicates. The reference card itself is
  never modified (unless you also selected it). Rows sourced from it are
  badged `explicit-reference`; sentence containment and every other guard
  still apply, so a reference from a different scene fills nothing. This is
  for one-off repairs — the normal whole-deck and batch runs are unchanged.

These entries open the same dialog: one row per proposed change, in four
columns — ✓, card, **what changes**, **safety**. The change column is an
action phrase, never raw markup (`full scene sentence: …`,
`tags: + asbplayer yomitan`, `scene audio: a.webm`, `bold the tested word`,
`clean: arrows, speaker lines`, `expression: ひと握り → 一握り`); the safety
column reads `ready`, `review: <short reason>` or `off in settings`. Hover a
row for its source note and badge explanations, and select it to see the exact
before → after values in the pane below. A headline says `N cards · M changes`,
with tabs for cards that could not be fixed and any warnings — both hidden
when empty. Rows the plan guarded arrive **unchecked**; the rest are checked.
Nothing is written until you press **Apply**. Cards that end the run with
nothing left to do get the `auto-filled` tag; a half-fixed card does not.

- **Tools → "Mining Fixer: undo last run"** — restores exactly what the
  last apply replaced and removes exactly the tags it added.

- **Tools → "Mining Fixer: settings..."** — one window for the reviewer
  control, the fix dimensions, the sentence-repair rules, scope, tags, the
  shortcut and the advanced field lists. It writes the same config keys
  described below; Anki's raw config editor remains a fallback.

- **In the Reviewer: right-click → "Mining Fixer: fix current card" (or press the shortcut, default `Ctrl+Alt+F`)** —
  fixes the card currently under review without switching to the Browser.

- **On a mining card: a small control on the back — fast check, then fix.**
  When you reveal the back of a configured card, a small chip in the
  bottom-right corner says **Checking…** while the add-on plans this card
  and its same-line neighbours only (one narrow time band, plus same-word
  recovery sources from that band; no deck-wide scan, no fixing). If the plan
  has nothing to write the chip disappears; otherwise it names the card
  and/or same-line neighbours the plan will write. One click applies that
  exact cached plan — the same fix the dialogs apply for that checked
  neighbourhood; the chip stays as a green **Fixed ✓** until you move to the
  next card, then it clears. A second click writes nothing. Undo is the
  usual `Tools → Mining Fixer: undo last run`. The chip takes no layout
  space and does not depend on the template's structure.
  The same narrow plan runs when the question is shown (invisibly); if the
  card's own front is broken (for example no bold on the mined word), the
  fix button appears on the front before you reveal the answer. A
  back-only fix or a neighbour's fix never interrupts the front.
  To turn the control off, set `"reviewer_control": false` in the add-on
  config — **Tools → Mining Fixer: settings...** exposes the same key.

- **In the Browser: select notes → right-click → "Mining Fixer: batch-fix
  selection…" (or press the shortcut, default `Ctrl+Alt+F`)** — the bulk mode: select any number of cards. Opening the
  window only *detects* issues on the selected cards (fast — it reads just
  those cards and checks each one's own fields); press **Fix selected
  cards** and the full fixing runs then, under the progress bar. The shortcut key can be changed or disabled via `"shortcut_fix"` in the add-on config (Tools → Add-ons → Config). On clean success, a non-blocking tooltip confirms completion
  without interrupting your flow with a blocking modal; only problems (or
  cards that changed since planning) open a dialog, capped at five lines.
  The window stays quiet: a big headline (`12 cards with detected issues`), one muted line with
  the scope and **the issues detected, kind by kind** (`detected: 8 missing
  scene fields · 5 blobs/sources · 3 sentence cleanup needed …`), how many
  have no detected issues, and how many are opted out. **Detected issues**
  are always visible, one line per note (the word and what was detected);
  **Show opted-out cards (N)** expands word — opted out. Neither list grows
  with the selection: at 40 rows it stops and points at the report. Detection
  counts are a superset of what solving will change (some detected issues
  turn out unfixable then — no scene parent, disagreeing sources — and the
  apply report gives the exact outcome). Gaps that depend on a sibling
  existing (a missing pitch accent, a blank definition, a blob source) are
  shown separately as “also detected” and don't count toward the headline; when
  those are the only gaps found, the headline and list heading say so directly
  instead of claiming no issues.
  **Click
  any line in either list to see that card firsthand**: the card opens in
  the Browser in front of this window (its editor shows the fields; the
  editor's preview shows the rendered card) — close or minimise the
  Browser, or click this window, to come back to the list. Opening a card
  changes nothing — and if you edit it while inspecting, the eventual Fix
  run still checks every row against the live card before writing.
  Out of the box it does **everything it can, on its own, in one pass**:
  fills into empty fields, completes sentences from scene sources (the
  mined fragment stays in `cloze-*`), replaces blob `Source` with the
  timestamped source (the URL stays in the run log), strips the
  line-end arrows and the stray line break after a speaker tag such as
  ``(荒木)`` (other line breaks and spacing stay exactly as mined), trims a
  definition's stray leading/trailing line breaks, clears an empty
  definition shell, fills a blank `Definition` from the newest duplicate of
  the same word, removes a
  subtitle's inline show-specific reading together with its ruby (see
  above), rebuilds `Sentence (furigana)` through the
  installed Japanese Support add-on — always from the sentence the run
  leaves behind, so cleaning happens before the ruby — and unions tags.
  **There are no options to tick.** One button, one pass.
  The config keys remain the escape hatch if you ever want a dimension
  off: `batch_expand_sentence`, `batch_replace_source`,
  `batch_scene_propagation`, `batch_repair_sentence` (with
  `sentence_repair_rules`), `batch_regenerate_furigana`,
  `batch_repair_expression`, `batch_copy_definition`,
  `batch_strip_inline_readings`,
  `translation_autocheck`, `notes_autocheck`, `replaces_autocheck`,
  `fix_neighbours` — **all default true** (automatic mode: every dimension on).
  Without the Japanese Support add-on the furigana step reports itself
  unavailable and writes nothing. Detection shows its progress in the
  window ("Detecting issues… N of M") rather than sitting silent, and the
  solving run that follows **Fix selected cards** shows Anki's own **progress bar**
  (with phase labels while it plans, then write progress) with a **Cancel**: cancelling stops between chunks, and Undo still reverses
  exactly whatever was written.
  **Report…** opens the full one-page human-readable detection summary inside Anki
  (word, note, detected issues) without touching your
  collection — **Save to file…** inside the viewer keeps a copy under
  `<profile>/mining_fixer/dry-runs/` when you want one. A real run
  writes its **undo log before the first write** (the add-on takes no
  full Anki backup — `_take_backup` is a deliberate no-op, QUALITY Q-P1;
  the pre-write inverse log is the safety net, so make your own backup
  before a whole-deck run), applies in chunks, and **re-reads every
  written value to verify it landed**. Rows it cannot trust (a source
  another card disagrees with, or one far outside the mining session)
  are left alone, never guessed.

Apply is safe by construction:

- **Per-note atomicity.** Every checked row of a note is re-asserted against
  the collection first; if the card changed since the preview, *no* row of
  that note is written. A half-applied card is worse than an untouched one.
- **One Apply fixes everything; a second Apply writes nothing.** The run is a
  complete pass: it never leaves a card for a later press to finish — no
  cascade (a card completed here must not make a neighbour fillable only next
  time), no step deferred. A row already holding its target value is
  recognised as done, never rewritten. The `auto-filled` tag is written last,
  only for the cards that ended the run clean.
- **Undo log.** Each apply writes `run-<timestamp>.json` under
  `<profile>/mining_fixer/undo/` — old values, applied values, and the
  tags involved. Undo restores only notes whose values are still exactly
  what the run wrote; anything edited since is reported and left alone.
  Logs written before the add-on was renamed (under
  `<profile>/mining_backfill/undo/`) are still found and undoable; that
  folder is only ever read.
- **The tag op only adds**, so tags gained since the preview survive.
- **A scene source is only trusted when it is unambiguous and close.** If two
  cards would give the same child different values, neither is chosen: the
  rows arrive unchecked with `divergent-parents`. A match further than
  `scene_auto_gap_hours` (default 6 h) from the child arrives unchecked with
  `far-from-source`, unless the sentences are byte-identical (self-verifying).
  In a 1,000-note selection this moved 18 notes from "will fix" to "review" —
  exactly the wrong-source cases the batch dialog exists to keep out of an
  automatic run.
- **Nothing is written inside the dialog's event loop.** Apply closes the
  dialog, then writes once the Browser's editor has saved any pending edits —
  so an in-flight editor save cannot overwrite the run, and the write does not
  interleave with Anki's window teardown.

## The audit package

For reviewing a whole run before it touches your collection, the headless
builder still exports a standalone `.apkg`:

```
python3 scripts/build_audit_package.py --profile-dir ~/.local/share/Anki2/User\ 1 --last 20
```

- Imports into deck `zzz-Mining-Fixer-Audit`. Notes carry their target
  card's tags plus the tags of the cards they take values from — a union,
  nothing removed, no audit-bookkeeping tags; the deck is the container.
- Uses a cloned note type (`... (MB Audit)`) with fresh ids, so the import
  can never merge into your live note type or modify an existing note.
- Deterministic GUIDs (`uuid5` of the original note id) keep re-imports of
  rebuilt packages idempotent — the same notes update in place.
- `--note-id <id>` (repeatable) pins extra cards into the scope, for fixes
  explicitly requested by name — the moving "last N" window would
  otherwise drop them as new cards get mined.
- `dist/mining-fixer-report-<run>.md` — per-card preview: every write,
  its source note, badges, and default check state.
- `dist/mining-fixer-plan-<run>.json` — the audit log: every old and new
  value, per field.

After auditing: delete the audit deck and the cloned note type.

## Documentation

| Document | Answers |
|---|---|
| [`PRODUCT.md`](PRODUCT.md) | what this add-on is for, users, principles, non-goals |
| [`MVP.md`](MVP.md) | what is actually built today, limitations, acceptance criteria |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | module map, pipeline, ops table, apply contract |
| [`CODEBASE_GUIDE.md`](CODEBASE_GUIDE.md) | guided tour: reading order, safety ideas, where to add things |
| [`QUALITY.md`](QUALITY.md) | the invariants that must stay true (Q-*) |
| [`TEST_STRATEGY.md`](TEST_STRATEGY.md) | the test rings and what each one proves |
| [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md) | shipped slices and the backlog |
| [`FUTURE_FEATURES.md`](FUTURE_FEATURES.md) | the author's ideas, incl. the source-first pipeline (not committed scope) |
| [`BULK_FIX.md`](BULK_FIX.md) | the product vision: dimensions, ordering, profiles, build plan |
| [`AGENTS.md`](AGENTS.md) | operating rules for agents working in this repo |

## Development

```
ruff check . && ruff format --check . && pyright   # local static gates
git push && gh run watch --exit-status             # full suite + gates in CI
```

The full suite runs in GitHub Actions CI; do not run pytest, the mutation gate
or the scene audit locally on the author's machine (AGENTS.md rule 3). Test
counts are environment-dependent — derive them at read time in CI or omit
them (see TEST_STRATEGY.md).

The golden test (`tests/test_golden_scene.py`) reproduces a real manual fix
from the author's collection **byte-for-byte on all five fields** — media,
source, furigana, and the sentence with the bold retargeted to the card's
own word. The core (`mining_fixer/` minus the five Qt/Anki-facing modules)
imports no `anki`/`aqt` — enforced by an AST test — so the same code runs
headless, in tests, and inside Anki. `tests/test_addon_load.py` imports the
package the way Anki does, with a stubbed `aqt`, which is what catches a
broken entry point before users see "add-on failed to load".

## Roadmap

- [x] aqt add-on shell: preview dialog, apply with re-assertion, undo log.
- [x] browser integration: run the plan on the selected notes (right-click in
      the Browse window).
- [x] offline morphological bolding: inflected and alternate-kanji bold
      recognition via MeCab (Japanese Support add-on's bundled engine).
- [x] badge explanations, tooltips (badge and check-column guard reasons), and filter bar in the preview dialog.
- [x] `.ankiaddon` packaging script and tag-triggered release workflow.
- [x] CI workflow: `ruff` + format + `pyright` + the full test suite +
  test-integrity/mutation gates + frozen scene audit on every push and pull
  request (`.github/workflows/tests.yml`).
- [ ] rendered front/back HTML per row in the preview, instead of field values.
- [ ] source-first pipeline: strip a source card's line-tail arrows (line
      breaks stay as mined), regenerate its furigana, then fix the
      children — see [`FUTURE_FEATURES.md`](FUTURE_FEATURES.md).
- [ ] AnkiWeb release (yields a numeric package id and self-updates).

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE).
