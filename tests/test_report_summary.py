"""The batch preview report must be readable by a human, not a data dump."""

from __future__ import annotations

from test_plan import rec

from mining_fixer.batch import BatchSelection, LeftAlone, default_ops, select
from mining_fixer.plan import (
    OP_ADD_TAGS,
    OP_BOLD_CLOZE_WORD,
    OP_EXPAND_SENTENCE,
    OP_FILL,
    OP_REGENERATE_FURIGANA,
    OP_REPAIR_EXPRESSION,
    OP_REPAIR_SENTENCE,
    OP_REPLACE_SOURCE,
    OP_TRIM_DEFINITION_BREAKS,
    DetectionReport,
    Plan,
    PlannedWrite,
)
from mining_fixer.report import (
    GLANCE_LIMIT,
    apply_result_lines,
    apply_result_tooltip,
    badge_explanation,
    change_lines,
    change_lines_with_notes,
    change_summary,
    detection_lines_with_notes,
    detection_list_heading,
    detection_title,
    field_label,
    guard_reason,
    op_breakdown,
    plain_problem,
    print_problems,
    render_batch_summary,
    render_detection_summary,
    safety_label,
)


def note(note_id, expression="診察", reading="しんさつ"):
    return rec(
        note_id,
        {
            "Expression": expression,
            "reading": reading,
            "Sentence": "fragment",
            "Sentence Audio": "[sound:a.webm]",
            "Picture": "<img>",
            "Source": "Show 1.mp4 (1m00s)",
            "Sentence (furigana)": "ruby",
        },
        tags=(),
    )


def writes(note_id):
    return (
        PlannedWrite(
            note_id=note_id,
            field="Sentence",
            op=OP_EXPAND_SENTENCE,
            old_value="fragment",
            new_value="full scene",
            source_note_id=9,
            default_checked=True,
        ),
        PlannedWrite(
            note_id=note_id,
            field="Picture",
            op=OP_FILL,
            old_value="",
            new_value="<img>",
            source_note_id=9,
            default_checked=True,
        ),
        PlannedWrite(
            note_id=note_id,
            field="tags",
            op=OP_ADD_TAGS,
            old_value="yomitan",
            new_value="asbplayer yomitan",
            default_checked=True,
        ),
    )


def test_the_preview_reads_like_a_sentence_not_a_dump():
    plan = Plan(
        writes=writes(1),
        reasons={2: "nothing-to-fill"},
    )
    records = {1: note(1), 2: note(2, "尾ける", "つける")}
    selection = select(plan, default_ops())
    text = render_batch_summary(plan, records, selection, {"scope": 2})

    assert "# Mining Fixer — preview (nothing was changed)" in text
    assert "will be fixed: 1 note(s)" in text
    assert "unchanged: 1 note(s)" in text
    # Human labels, not field names or op ids.
    assert "full scene sentence" in text
    assert "picture" in text
    assert "expand_sentence" not in text
    assert "OP_FILL" not in text


def test_left_alone_is_listed_with_its_reason_and_no_question():
    selection = BatchSelection(
        rows=(),
        left_alone=(LeftAlone(5, "sentence left alone — the card's original text would be lost"),),
        untouched=1,
    )
    text = render_batch_summary(
        Plan(writes=()), {5: note(5, "尾ける", "つける")}, selection, {"scope": 2}
    )
    assert "| 尾ける | 5 | sentence left alone — the card's original text would be lost |" in text
    assert "Nothing here needs a decision" in text


def test_bold_repairs_are_labelled_for_a_human():
    plan = Plan(
        writes=(
            PlannedWrite(
                note_id=7,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value="母は うつ病に。",
                new_value="母は <b>うつ病</b>に。",
                default_checked=True,
            ),
        )
    )
    text = render_batch_summary(
        plan, {7: note(7, "鬱病", "うつびょう")}, select(plan, default_ops()), {"scope": 1}
    )
    assert "bold on the tested word" in text
    assert "bold_cloze_word" not in text


def test_a_duplicate_definition_fill_is_labelled_for_a_human():
    write = PlannedWrite(
        note_id=7,
        field="Definition",
        op=OP_FILL,
        old_value="",
        new_value="人と人を結ぶ、不思議な力。",
        source_note_id=9,
        default_checked=True,
        badges=("definition-from-newest-duplicate", "source-note:9"),
    )
    assert field_label(write) == "definition"
    assert change_summary(write) == "definition: 人と人を結ぶ,不思議な力."


def test_repair_rows_are_labelled_for_a_human():
    plan = Plan(
        writes=(
            PlannedWrite(
                note_id=7,
                field="Sentence",
                op=OP_REPAIR_SENTENCE,
                old_value="あしたの朝刊の見出しは<br>こうニャ！➡",
                new_value="あしたの朝刊の見出しは<br>こうニャ！",
                default_checked=True,
                badges=("strip-arrows",),
            ),
        )
    )
    text = render_batch_summary(
        plan,
        {7: note(7, "見出し", "みだし")},
        select(plan, default_ops({"batch_repair_sentence": True})),
        {"scope": 1},
    )
    assert "sentence noise repair" in text
    assert "repair_sentence" not in text


def test_furigana_rows_are_labelled_for_a_human():
    plan = Plan(
        writes=(
            PlannedWrite(
                note_id=7,
                field="Sentence (furigana)",
                op=OP_REGENERATE_FURIGANA,
                old_value="見出しはこうニャ!",
                new_value="見出[みだ]しはこうニャ!",
                default_checked=True,
                badges=("furigana-regenerated",),
            ),
        )
    )
    text = render_batch_summary(
        plan,
        {7: note(7, "見出し", "みだし")},
        select(plan, default_ops({"batch_regenerate_furigana": True})),
        {"scope": 1},
    )
    assert "furigana regenerated" in text
    assert "regenerate_furigana" not in text


# --- the batch window's glance list (report.change_lines) -----------------


def test_the_change_glimpse_labels_each_note_and_samples_the_rewrites():
    # The glimpse must answer "is this change sound?" without opening the
    # report: human labels per note, and a short before → after only where
    # the text is actually rewritten.
    plan = Plan(writes=writes(1), reasons={2: "nothing-to-fill"})
    records = {1: note(1), 2: note(2, "尾ける", "つける")}
    lines = change_lines(select(plan, default_ops()), records)

    assert len(lines) == 1
    line = lines[0]
    assert line.startswith("診察 — ")
    assert "picture" in line
    assert "tags: asbplayer" in line
    assert "full scene sentence (fragment → full scene)" in line


def test_the_change_glimpse_stays_label_only_where_the_values_are_noise():
    # Ruby markup and markup-only bold are not readable in one line; their
    # labels carry the meaning, the values would only bury it.
    plan = Plan(
        writes=(
            PlannedWrite(
                note_id=7,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value="母は うつ病に。",
                new_value="母は <b>うつ病</b>に。",
                default_checked=True,
            ),
            PlannedWrite(
                note_id=7,
                field="Sentence (furigana)",
                op=OP_REGENERATE_FURIGANA,
                old_value="見出しはこうニャ!",
                new_value="見出[みだ]しはこうニャ!",
                default_checked=True,
                badges=("furigana-regenerated",),
            ),
        )
    )
    lines = change_lines(select(plan, default_ops()), {7: note(7, "見出し", "みだし")})

    assert lines == ["見出し — bold on the tested word · furigana regenerated"]


def test_the_change_glimpse_caps_itself_and_points_at_the_report():
    plan = Plan(
        writes=tuple(
            PlannedWrite(
                note_id=note_id,
                field="Picture",
                op=OP_FILL,
                old_value="",
                new_value="<img>",
                source_note_id=9,
                default_checked=True,
            )
            for note_id in range(1, 46)
        )
    )
    records = {note_id: note(note_id) for note_id in range(1, 46)}
    lines = change_lines(select(plan, default_ops()), records)

    assert len(lines) == GLANCE_LIMIT + 1
    assert lines[-1] == f"… and {45 - GLANCE_LIMIT} more note(s) — the report has the full list"


def test_the_change_glimpse_pairs_each_line_with_its_note_id():
    # Clicking a glance row must open that row's card, so every line carries
    # the note it describes; the plain lines are the same strings, in order.
    plan = Plan(
        writes=(
            PlannedWrite(
                note_id=3,
                field="Picture",
                op=OP_FILL,
                old_value="",
                new_value="<img>",
                default_checked=True,
            ),
            PlannedWrite(
                note_id=1,
                field="Picture",
                op=OP_FILL,
                old_value="",
                new_value="<img>",
                default_checked=True,
            ),
            PlannedWrite(
                note_id=3,
                field="Sentence (furigana)",
                op=OP_REGENERATE_FURIGANA,
                old_value="ruby",
                new_value="new ruby",
                default_checked=True,
            ),
        )
    )
    records = {1: note(1), 3: note(3)}
    selection = select(plan, default_ops())

    entries = change_lines_with_notes(selection, records)
    assert [note_id for note_id, _line in entries] == [3, 1]
    assert [line for _note_id, line in entries] == change_lines(selection, records)


def test_the_change_glimpse_overflow_line_has_no_note_to_open():
    plan = Plan(
        writes=tuple(
            PlannedWrite(
                note_id=note_id,
                field="Picture",
                op=OP_FILL,
                old_value="",
                new_value="<img>",
                default_checked=True,
            )
            for note_id in range(1, GLANCE_LIMIT + 3)
        )
    )
    records = {note_id: note(note_id) for note_id in range(1, GLANCE_LIMIT + 3)}
    entries = change_lines_with_notes(select(plan, default_ops()), records)

    assert [note_id for note_id, _line in entries[:-1]] == list(range(1, GLANCE_LIMIT + 1))
    assert entries[-1][0] is None
    assert entries[-1][1].startswith("… and 2 more")


def test_the_change_glimpse_names_the_note_without_an_expression():
    plan = Plan(
        writes=(
            PlannedWrite(
                note_id=7,
                field="Picture",
                op=OP_FILL,
                old_value="",
                new_value="<img>",
                default_checked=True,
            ),
        )
    )
    lines = change_lines(select(plan, default_ops()), {})

    assert lines == ["note 7 — picture"]


# --- badge_explanation ---------------------------------------------------


def test_badge_explanation_returns_text_for_known_static_badges():
    assert badge_explanation("divergent-parents") == (
        "Other cards from this scene disagree about the audio or sentence — check by hand"
    )
    assert badge_explanation("bold-added-to-cloze-word") == (
        "Bold wrapped around the mined cloze body"
    )
    assert badge_explanation("furigana-regenerated") == (
        "Furigana regenerated by the reading engine"
    )


def test_badge_explanation_handles_dynamic_source_note():
    assert badge_explanation("source-note:1234567") == "Value sourced from note 1234567"


def test_badge_explanation_handles_dynamic_siblings_agree():
    assert badge_explanation("3-siblings-agree") == "3 sibling cards agree on this value"


def test_badge_explanation_handles_dynamic_added_gap():
    assert badge_explanation("added-gap:2.3h") == "Source is 2.3h away in time"


def test_badge_explanation_handles_dynamic_expanded_rule():
    result = badge_explanation("expanded-strip-arrows")
    assert "strip" in result.lower() and "arrow" in result.lower()


def test_badge_explanation_returns_badge_itself_for_unknown():
    assert badge_explanation("some-unknown-badge") == "some-unknown-badge"


def test_all_known_badges_have_explanations():
    """Every badge that the planner produces must have a non-trivial explanation."""
    known_static_badges = [
        # Bold repair
        "bold-added-to-cloze-word",
        "bold-added-to-expression",
        "bold-added-to-surface-form",
        "bold-added-to-reading-form",
        "bold-added-to-kana-mix",
        "bold-added-to-inflected-form",
        "bold-normalized-to-one",
        "bold-trimmed-punctuation",
        "bold-retargeted-to-cloze-word",
        "bold-retargeted-to-expression",
        "stale-parent-bold",
        "parent-bold-removed",
        # Scene expansion
        "expands-sentence",
        "expansion-guard",
        "fragment-kept-in-cloze",
        "fragment-kept-in-scene",
        "fragment-not-recoverable",
        "cloze-anchor-not-unique",
        "paired-with-expansion",
        # Scene source confidence
        "divergent-parents",
        "far-from-source",
        "corroborated-against-divergence",
        "same-scene-tighter-clip",
        "interior-span",
        "scene-block-parent",
        # Furigana
        "replaces-fragment-furigana",
        "ruby-will-be-regenerated",
        "stale-fragment-furigana-risk",
        "scene-furigana",
        "furigana-regenerated",
        "after-sentence-write",
        "ruby",
        # Sentence recovery
        "recovered-sentence",
        "word-in-sentence",
        # Expression repair
        "expression-repaired-from-furigana",
        "expression-normalized-to-lemma",
        # Glossary
        "cleared-empty-glossary",
        "definition-from-newest-duplicate",
        "trimmed-definition-line-breaks",
        # Tags
        "tags-union-never-removes",
        # Source
        "replaces-blob-url",
        "fills-empty-source",
        # Word-level provenance
        "dictionary-version-may-differ",
        "yomitan-gloss",
        "single-source-user-authored",
        "reading-derived-from-furigana",
        # Repair rules
        "strip-arrows",
        "flatten-div-blocks",
        "join-speaker-lines",
        "strip-dash",
        "strip-dash-variants",
        "strip-nbsp",
        "strip-inline-readings",
        "ruby-reading-overridden",
        # Scope propagation and clean-run tagging (B12, issue #20)
        "scene-neighbour",
        "card-finished-clean",
    ]
    for badge in known_static_badges:
        explanation = badge_explanation(badge)
        assert explanation != badge, f"Badge {badge!r} has no explanation"


# --- guard_reason --------------------------------------------------------


def test_guard_reason_checked_by_default():
    w = PlannedWrite(
        note_id=1,
        field="Picture",
        op=OP_FILL,
        old_value="",
        new_value="<img>",
        default_checked=True,
    )
    assert guard_reason(w) == "Checked by default"


def test_guard_reason_for_guard_badges():
    cases = [
        (
            "divergent-parents",
            "Other cards from this scene disagree about the audio or sentence — check by hand",
        ),
        ("far-from-source", "The source card is far away in time — it may be a different scene"),
        (
            "fragment-not-recoverable",
            "Applying this would lose the card's current text",
        ),
        (
            "cloze-anchor-not-unique",
            "The tested word appears more than once in the completed sentence",
        ),
        ("stale-fragment-furigana-risk", "The furigana would no longer match the sentence"),
        (
            "paired-with-expansion",
            "This change depends on a sentence change that needs a check — both wait together",
        ),
        ("expansion-guard", "This sentence change needs a check before applying"),
    ]
    for badge, expected_text in cases:
        w = PlannedWrite(
            note_id=1,
            field="Sentence",
            op=OP_EXPAND_SENTENCE,
            old_value="frag",
            new_value="scene",
            default_checked=False,
            badges=(badge,),
        )
        reason = guard_reason(w)
        assert reason == f"Unchecked by default: {expected_text}"


def test_guard_reason_for_config_disabled_fields():
    w_notes = PlannedWrite(
        note_id=1,
        field="Notes",
        op=OP_FILL,
        old_value="",
        new_value="text",
        default_checked=False,
    )
    assert (
        guard_reason(w_notes)
        == "Unchecked by default: Notes auto-check is disabled in configuration"
    )

    w_trans = PlannedWrite(
        note_id=1,
        field="Translation",
        op=OP_FILL,
        old_value="",
        new_value="text",
        default_checked=False,
    )
    assert (
        guard_reason(w_trans)
        == "Unchecked by default: Translation auto-check is disabled in configuration"
    )

    w_source = PlannedWrite(
        note_id=1,
        field="Source",
        op=OP_REPLACE_SOURCE,
        old_value="blob",
        new_value="real",
        default_checked=False,
    )
    assert (
        guard_reason(w_source)
        == "Unchecked by default: Source replacement is disabled in configuration"
    )

    w_expand = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value="frag",
        new_value="scene",
        default_checked=False,
    )
    assert (
        guard_reason(w_expand)
        == "Unchecked by default: Sentence expansion is disabled in configuration"
    )


def test_guard_reason_prefers_specific_guard_over_expansion_guard():
    w = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value="frag",
        new_value="scene",
        default_checked=False,
        badges=("expansion-guard", "fragment-not-recoverable"),
    )
    assert guard_reason(w) == (
        "Unchecked by default: Applying this would lose the card's current text"
    )


def test_guard_reason_fallback():
    w = PlannedWrite(
        note_id=1,
        field="CustomField",
        op=OP_FILL,
        old_value="",
        new_value="val",
        default_checked=False,
    )
    assert guard_reason(w) == "Unchecked by default: needs a check before applying"


# --- the shared UI vocabulary (preview table + batch dialog) --------------


def test_change_summary_names_the_action_not_the_raw_value():
    expand, picture, tags = writes(1)
    assert change_summary(expand) == "full scene sentence: full scene"
    assert change_summary(picture) == "picture"
    assert change_summary(tags) == "tags: + asbplayer"

    assert (
        change_summary(
            PlannedWrite(
                note_id=1,
                field="Sentence",
                op=OP_BOLD_CLOZE_WORD,
                old_value="母は うつ病に。",
                new_value="母は <b>うつ病</b>に。",
                default_checked=True,
            )
        )
        == "bold the tested word"
    )
    assert (
        change_summary(
            PlannedWrite(
                note_id=1,
                field="Sentence",
                op=OP_REPAIR_SENTENCE,
                old_value="a",
                new_value="b",
                default_checked=True,
                badges=("strip-arrows", "join-speaker-lines"),
            )
        )
        == "clean: arrows, speaker lines"
    )
    assert (
        change_summary(
            PlannedWrite(
                note_id=1,
                field="Sentence (furigana)",
                op=OP_REGENERATE_FURIGANA,
                old_value="old",
                new_value="new",
                default_checked=True,
            )
        )
        == "rebuild furigana"
    )
    assert (
        change_summary(
            PlannedWrite(
                note_id=1,
                field="Expression",
                op=OP_REPAIR_EXPRESSION,
                old_value="ひと握り",
                new_value="一握り",
                default_checked=True,
            )
        )
        == "expression: ひと握り → 一握り"
    )
    assert (
        change_summary(
            PlannedWrite(
                note_id=1,
                field="Definition",
                op=OP_TRIM_DEFINITION_BREAKS,
                old_value="<br>しんさつ【診察】<br>",
                new_value="しんさつ【診察】",
                default_checked=True,
            )
        )
        == "trim definition line breaks"
    )


def test_change_summary_shows_media_names_not_markup():
    audio = PlannedWrite(
        note_id=1,
        field="Sentence Audio",
        op=OP_FILL,
        old_value="",
        new_value="[sound:a.webm][sound:b.webm]",
        default_checked=True,
    )
    image = PlannedWrite(
        note_id=1,
        field="Picture",
        op=OP_FILL,
        old_value="",
        new_value='<img src="pic.png">',
        default_checked=True,
    )
    assert change_summary(audio) == "scene audio: a.webm, b.webm"
    assert change_summary(image) == "picture: pic.png"


def test_change_summary_clips_long_values():
    long = "あ" * 200
    summary = change_summary(
        PlannedWrite(
            note_id=1,
            field="Translation",
            op=OP_FILL,
            old_value="",
            new_value=long,
            default_checked=True,
        )
    )
    assert summary.startswith("translation: ")
    assert summary.endswith("…")
    assert len(summary) < len(long)


def test_safety_label_is_one_glance():
    ready = writes(1)[0]
    assert safety_label(ready) == "ready"

    guarded = PlannedWrite(
        note_id=1,
        field="Sentence",
        op=OP_EXPAND_SENTENCE,
        old_value="frag",
        new_value="scene",
        default_checked=False,
        badges=("cloze-anchor-not-unique",),
    )
    assert safety_label(guarded) == "review: the word appears more than once"

    off = PlannedWrite(
        note_id=1,
        field="Notes",
        op=OP_FILL,
        old_value="",
        new_value="text",
        default_checked=False,
    )
    assert safety_label(off) == "off in settings"


def test_op_breakdown_counts_in_human_words():
    assert op_breakdown(BatchSelection(rows=writes(1))) == (
        "1 sentence completed · 1 fill · 1 tag update"
    )
    assert op_breakdown(BatchSelection()) == ""


def test_plain_problem_speaks_to_the_learner():
    # The exact string the author was shown for card 1729121583244.
    assert plain_problem("note 1729121583244: media file(s) missing ['The_Ancient_Magus']") == (
        "A media file this card uses is missing from your collection: "
        "'The_Ancient_Magus' (card 1729121583244)."
    )
    assert (
        plain_problem("note 1 Sentence (furigana): ruby does not match the sentence")
        == "The furigana no longer matches the sentence (card 1)."
    )
    assert (
        plain_problem("note 1 Sentence: 2 bold items ['<b>a</b>', '<b>b</b>']")
        == "The sentence now has 2 bold parts; it should have one (card 1)."
    )
    # An unrecognised problem is never swallowed.
    assert plain_problem("something new") == "something new"


def test_apply_result_answers_whether_the_card_was_fixed_first():
    lines = apply_result_lines(
        modified=1,
        writes=3,
        problems=["note 1 Sentence (furigana): ruby does not match the sentence"],
    )
    assert lines[0] == "Fixed 1 card · 3 changes."
    assert lines[1] == "But 1 thing still needs a look:"
    assert lines[2].startswith("• The furigana no longer matches the sentence")
    assert lines[-1] == "Undo: Tools → “Mining Fixer: undo last run”."


def test_apply_result_says_nothing_changed_without_an_undo_hint():
    lines = apply_result_lines(
        modified=0,
        writes=0,
        problems=["backup failed, nothing was written: disk"],
    )
    assert lines[0] == "Nothing was changed."
    assert "safety backup failed" in lines[1]
    assert not any(line.startswith("Undo:") for line in lines)


def test_apply_result_reports_skipped_cards_in_plain_words():
    lines = apply_result_lines(modified=2, writes=4, skipped=1)
    assert lines[0] == "Fixed 2 cards · 4 changes."
    assert "1 card was edited since the preview, so it was left alone." in lines


def test_apply_result_tooltip_is_the_quiet_success():
    assert apply_result_tooltip(1, 3) == ("Mining Fixer: fixed 1 card · 3 changes · undo in Tools.")


def test_print_problems_writes_plain_lines_to_the_console(capsys):
    print_problems(["note 1 Sentence (furigana): ruby does not match the sentence"])
    assert capsys.readouterr().out == (
        "Mining Fixer: The furigana no longer matches the sentence (card 1).\n"
    )


def _detection_report(flags_by_note, cards_with_issues):
    counts = {}
    for flags in flags_by_note.values():
        for flag in flags:
            counts[flag] = counts.get(flag, 0) + 1
    return DetectionReport(
        flags_by_note=flags_by_note,
        category_counts=counts,
        cards_with_issues=cards_with_issues,
        total=len(flags_by_note) + 1,
        opted_out=0,
        any_flagged=len(flags_by_note),
    )


def test_detection_title_does_not_claim_no_issues_when_only_informational_cards_flagged():
    # Owner report 2026-12-17 (screenshot, 殺気 1732041580756 selected, its
    # only flag the informational empty-word-field): the window titled
    # "No issues detected on selected cards" over a list headed "Detected
    # issues" showing the 殺気 row — the title counted actionable issues
    # only while the list showed every flagged card.
    report = _detection_report({1732041580756: ("empty-word-field",)}, cards_with_issues=0)
    title = detection_title(report)
    assert not title.startswith("No issues detected")
    assert "needs a sibling" in title
    assert "neighbour" in title  # solving still completes same-line neighbours
    assert "neighbour" not in detection_title(report, fix_neighbours=False)
    assert detection_list_heading(report).startswith("Also detected")


def test_detection_title_and_heading_for_actionable_and_clean_reports():
    actionable = _detection_report({1: ("bold",)}, cards_with_issues=1)
    assert detection_title(actionable) == "1 card with detected issues"
    assert detection_list_heading(actionable).startswith("Detected issues")

    clean = _detection_report({}, cards_with_issues=0)
    clean_title = detection_title(clean)
    assert clean_title.startswith("No issues detected")
    assert "neighbour" in clean_title
    assert "neighbour" not in detection_title(clean, fix_neighbours=False)


def test_detection_wording_scopes_claims_to_own_fields():
    # Owner report 2026-12-23: a clean own-fields detection still said
    # "No issues detected" before Fix discovered a same-line layout port.
    # Claims must be scoped to what detection actually checked.
    clean = _detection_report({}, cards_with_issues=0)
    title = detection_title(clean)
    assert "own fields" in title
    assert "scene" in title
    info = _detection_report({1: ("empty-word-field",)}, cards_with_issues=0)
    info_title = detection_title(info)
    assert "own-field" in info_title
    assert "needs a sibling" in info_title


def test_detection_report_states_own_fields_scope_and_fix_time_checks():
    report = _detection_report({}, cards_with_issues=0)
    text = render_detection_summary(report, {}, {"scope": 1})
    assert "own fields only" in text
    assert "does not" in text and "compare cards" in text
    assert "Fix" in text and "full plan" in text
    assert "nothing detected in own fields" in text


def test_detection_summary_names_slice_layout_candidate():
    report = _detection_report({1: ("slice-layout",)}, cards_with_issues=1)
    assert detection_title(report) == "1 card with detected issues"
    lines = detection_lines_with_notes(report, {1: note(1)})
    assert lines == [(1, "診察 — detected in scene: cleaner layout in a longer scene card")]
    text = render_detection_summary(report, {1: note(1)}, {"scope": 1})
    assert "with detected issues: 1" in text
    assert "cleaner layout in a longer scene card" in text
    assert "does not compare cards except" in text


def test_detection_lines_mixed_slice_layout_uses_generic_detected_wording():
    report = _detection_report({1: ("bold", "slice-layout")}, cards_with_issues=1)
    lines = detection_lines_with_notes(report, {1: note(1)})
    assert lines[0][1].startswith("診察 — detected: ")
    assert "bold missing or wrong" in lines[0][1]
    assert "cleaner layout in a longer scene card" in lines[0][1]
    assert "own fields" not in lines[0][1]
