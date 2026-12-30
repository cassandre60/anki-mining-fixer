# Mining Fixer — Product Definition

Authoritative source for *what this add-on is supposed to do*. Code
implements this document, tests enforce it, architecture serves it.
(See `AGENTS.md` for the authority hierarchy.)

## Problem

Mining a Japanese sentence with asbplayer + Yomitan creates a card per word.
The *first* card of a scene usually gets everything — the full scene sentence,
furigana, sentence audio, the picture, the timestamped source. Every later
card from the same scene is created from a fragment, and depending on where
the mining run was interrupted it ends up missing some of:

- the full scene `Sentence` (it holds only the subtitle fragment the word
  appeared in, or — worse — dictionary-entry text when the lookup was
  mis-mined),
- `Sentence (furigana)`, `Sentence Audio`, `Picture`, the timestamped
  `Source` (still the asbplayer blob URL),
- word-level fields (`Pitch Accent`, `Frequency`, `Word Audio`, `furigana`,
  `reading` — `Extended definition` is unique per card and never copied; an
  empty plain `Definition` is filled from the newest duplicate card of the
  same word — selecting any duplicate of the word fixes the broken one in the
  same run — and empty `<ol></ol>` glossary shells are cleared),
- the **bold** term inside `Sentence` that marks the word being studied.

Fixing these by hand costs minutes per card, and the information already
exists — it is sitting in an enriched sibling card.

## Target users

Anki users mining Japanese with asbplayer + Yomitan into a "Japanese Note
type (Sentence card by Default)"-style note type, who want their incomplete
cards completed from the siblings they already have — without retyping
anything and without risking a field they have hand-edited.

## Core user journeys

1. **Preview and apply in Anki.** Tools → *Mining Fixer: preview and
   apply…*; the dialog lists every proposed write (note, field, exact
   old → new, source card, badges) with the guarded rows unchecked. The user
   applies, then studies the cards.
2. **Undo.** Tools → *Mining Fixer: undo last run* reverses exactly what
   the last apply replaced.
3. **Dry run as a package.** `scripts/build_audit_package.py` exports an
   `.apkg` into a separate deck, so a whole run can be reviewed without the
   add-on touching the live collection at all.
4. **Read the run.** Every run also produces a Markdown report (per-card
   table) and a JSON plan log (every old value) for auditing outside Anki.
5. **Fix while reviewing — visible local plan on the back (Q-A15/T87).** A
   configured card carries a small control rendered by the add-on (never by
   editing the card template), floating in the reviewer's bottom-right corner
   so it takes no layout space. When either side of the card is shown, the
   add-on plans **this card and its same-line neighbours only** (one
   `window_days` band, plus same-word recovery sources from that band; no
   ±2-band scan, no word-mate fetch). On the answer it shows `Checking…`
   inside the button while it runs; the question stays untouched until a
   front-broken status lands. The button appears only when that exact plan
   selects rows — naming the card and the neighbours the plan will write —
   otherwise it disappears. One click applies that exact cached plan (the
   same fix the dialogs apply for that checked neighbourhood). The button
   can therefore never promise a fix the click does not perform. The
   question side shows a control only when the plan says the card's **own
   front** is broken (the bold on the mined word is missing, wrong or
   duplicated, a material fragment/blank sentence, or a headword instead of
   a sentence; an expansion adding only nonessential interjections or
   parenthesized readings to an already correctly bold sentence stays
   answer-side, as does a correctly bold/cloze-rendered sentence preserved
   at a boundary or ending finitely). A neighbour's repair or a back-only
   fix never interrupts the question.
   After a click, nothing-to-fix, no source sibling, a guard, or a locked
   card leaves no control drawn. The control then stays as a green
   **Fixed ✓** on that side until the next card.
6. **Change settings.** Tools → *Mining Fixer: settings...* opens one window
   for the reviewer control, the fix dimensions, the sentence-repair rules,
   scope, tags, the shortcut and the advanced field lists. It writes the same
   config keys the add-on already reads; Anki's raw config editor remains a
   fallback.

## Principles

- **The user's data is never destroyed.** Fills only touch empty fields; the
  nine approved non-empty writes each keep their information (`Source` blob
  URL is logged, the mined fragment survives inside the completed scene and in
  `cloze-*`, bold repair is markup-only, noise repair touches only configured
  subtitle noise, furigana regeneration preserves sentence base text,
  `Expression` repair completes missing kanji from the card's own furigana
  with the prior spelling logged, empty glossary shells render as nothing,
  a definition's edge line breaks are trimmed markup-only,
  an empty plain `Definition` is filled from the newest duplicate of the same
  word and never overwrites a value (a run started from any duplicate of the
  word fixes the broken one too), and tags only grow).
- **Preview before apply.** Nothing is written until the user accepts rows.
  The one exception is the Reviewer control: clicking it *is* the acceptance.
  Its back-card plan is visible and local (current card + same-line
  neighbours, Q-A15/T87) and the click applies that exact cached plan;
  every write stays logged and undoable — the same plan the preview would
  show, not a second policy.
- **Report, don't guess.** Ambiguity (two plausible bold targets, divergent
  parents, unreadable provenance) becomes a visible reason or warning.
- **Offline.** No network access of any kind.
- **Reversible.** Every write carries its old value in a run log.
- **Say whether the card is fixed, in plain words.** User-facing text leads
  with the outcome — **Fixed ✓**, *Nothing was changed* — and states any caveat
  afterwards without internal jargon (`note <id>`, "check failed", raw field
  names). Technical provenance stays in tooltips and the run report.

## Non-goals

- **Not** a mining tool, dictionary, or definition generator: it copies what
  already exists in the collection.
- **Not** a general-purpose card fixer for arbitrary note types: field names
  and the scene/word heuristics are configured for one mining workflow
  (`mining_fixer/config.json`).
- **Not** a sync or backup system.
- **Not** automatic: there is no background watcher and no silent repair on
  card creation. The user runs it.

## Success criteria

- A user can complete a freshly mined card's missing fields in one accepted
  preview, with the bold term on the right word.
- No card is ever left half-applied, and no accepted write can be traced to a
  value the plan did not show.
- Anything the tool cannot safely do is reported, with a reason, in the same
  dialog.
