"""Headless test of the applier-level fixpoint controller (QUALITY Q-A2).

``collection_io`` imports ``aqt``, so it is imported behind the same minimal
stub ``tests/test_addon_load.py`` uses. The controller's real collaborators
(``plan_preview``, ``select``, ``build_batch_decision``, ``apply_batch``) are
replaced with fakes, so only the loop itself — stop on an empty pass, one
backup per Apply, and a reported residual at the pass bound — is under test.
"""

from __future__ import annotations

import importlib
import sys
import types
from typing import Any

import pytest


class _Decision:
    def __init__(self, rows: int) -> None:
        self._rows = rows

    def row_count(self) -> int:
        return self._rows


class _View:
    def __init__(self, rows: int) -> None:
        self.plan = object()
        self.error = None
        self.rows = [1] * rows


@pytest.fixture
def controller(monkeypatch):
    """Import ``collection_io`` behind a stub ``aqt`` and hand back the module."""
    for name in [n for n in list(sys.modules) if n == "aqt" or n.startswith("aqt.")]:
        del sys.modules[name]
    aqt: Any = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    sys.modules.pop("mining_fixer.collection_io", None)
    module = importlib.import_module("mining_fixer.collection_io")
    yield module
    sys.modules.pop("mining_fixer.collection_io", None)  # leave no stub-bound module


def _wire(ci, decisions, applied):
    """Point the controller at fakes; ``decisions`` is consumed per re-plan."""

    def plan_preview(col, cfg, scope_note_ids=None, **kwargs):
        return types.SimpleNamespace(plan=object(), error=None)

    def select(plan, ops):
        return types.SimpleNamespace(rows=[1])  # never used to decide the pass

    def build_batch_decision(col, plan, rows, cfg, **kwargs):
        return _Decision(decisions.pop(0) if decisions else 0)

    def apply_batch(col, decision, meta, *, take_backup=True, **kwargs):
        applied.append(take_backup)
        return ci.BatchResult(writes=decision.row_count(), modified=1)

    ci.plan_preview = plan_preview
    ci.select = select
    ci.build_batch_decision = build_batch_decision
    ci.apply_batch = apply_batch


def test_fixpoint_takes_one_backup_and_stops_on_an_empty_pass(controller):
    ci = controller
    applied: list[bool] = []
    _wire(ci, [1, 0], applied)  # second pass writes 1; third finds nothing
    result = ci.apply_plan_to_fixpoint(None, {}, [1], {}, first_decision=_Decision(2))
    assert applied == [True, False]  # a backup only before the first pass
    assert result.writes == 3
    assert result.problems == []


def test_fixpoint_stops_immediately_when_nothing_is_queued(controller):
    ci = controller
    applied: list[bool] = []
    _wire(ci, [], applied)
    result = ci.apply_plan_to_fixpoint(None, {}, [1], {}, first_decision=_Decision(0))
    assert applied == []  # no pass ran, so no backup was taken
    assert result.writes == 0


def test_fixpoint_reports_a_residual_when_the_pass_bound_is_hit(controller):
    ci = controller
    applied: list[bool] = []
    _wire(ci, [], applied)
    ci.build_batch_decision = lambda col, plan, rows, cfg, **kwargs: _Decision(1)
    result = ci.apply_plan_to_fixpoint(None, {}, [1], {})
    assert len(applied) == ci.MAX_APPLY_PASSES  # the bound is reached
    assert any("press Apply again" in problem for problem in result.problems)


def test_fixpoint_populates_merged_log_path_and_respects_excluded_keys(controller, tmp_path):
    ci = controller
    p1 = tmp_path / "run-1.json"
    p2 = tmp_path / "run-2.json"
    p1.write_text('{"records": []}', encoding="utf-8")
    p2.write_text('{"records": []}', encoding="utf-8")
    logs = [p1, p2]
    seen_rows: list[list] = []

    row_a = types.SimpleNamespace(note_id=1, field="Sentence")
    row_b = types.SimpleNamespace(note_id=1, field="Translation")
    ci.plan_preview = lambda col, cfg, scope_note_ids=None, **kw: types.SimpleNamespace(
        plan=object(), error=None
    )
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=[row_a, row_b])

    def build_batch_decision(col, plan, rows, cfg, **kwargs):
        seen_rows.append(list(rows))
        return _Decision(len(rows) if len(seen_rows) == 1 else 0)

    def apply_batch(col, decision, meta, *, take_backup=True, **kwargs):
        return ci.BatchResult(
            writes=decision.row_count(),
            modified=1,
            log_path=logs.pop(0) if logs else None,
        )

    ci.build_batch_decision = build_batch_decision
    ci.apply_batch = apply_batch
    result = ci.apply_plan_to_fixpoint(
        None,
        {},
        [1],
        {},
        first_decision=_Decision(1),
        take_backup=False,
        excluded_keys=frozenset({(1, "Translation")}),
    )
    assert seen_rows[0] == [row_a]
    assert result.log_path == p2
    assert not p1.exists()


def test_take_backup_is_noop_and_never_calls_create_backup(controller):
    ci = controller
    called = []
    fake_col = types.SimpleNamespace(
        create_backup=lambda **kwargs: called.append(kwargs),
    )
    res, err = ci._take_backup(fake_col)
    assert res is False
    assert err is None
    assert called == []  # Synchronous collection backup must never be called


def test_fixpoint_reuses_in_memory_records_on_subsequent_passes(controller):
    ci = controller
    calls = []

    def plan_preview(col, cfg, scope_note_ids=None, records=None, **kwargs):
        calls.append(records)
        return types.SimpleNamespace(plan=object(), error=None, records_by_id={1: object()})

    ci.plan_preview = plan_preview
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=[1])
    decisions = [_Decision(0)]
    ci.build_batch_decision = lambda col, plan, rows, cfg, **kwargs: decisions.pop(0)
    ci.apply_batch = lambda col, decision, meta, *, take_backup=False, **kwargs: ci.BatchResult(
        writes=decision.row_count(), modified=1
    )

    initial = {1: types.SimpleNamespace(note_id=1)}
    decision = types.SimpleNamespace(
        row_count=lambda: 1,
        touched_notes=[1],
        skipped=[],
    )
    res = ci.apply_plan_to_fixpoint(
        None,
        {},
        [1],
        {},
        first_decision=decision,
        take_backup=False,
        initial_records=initial,
    )
    assert res.writes == 1
    # Pass 1 must receive the updated in-memory records, avoiding full-deck reloads
    assert len(calls) == 1
    assert calls[0] is not None


# --- clean-run tagging (B12, issue #20) -------------------------------------


def _plan_with(rows, reasons=None):
    from mining_fixer.plan import Plan

    return Plan(writes=tuple(rows), reasons=reasons or {})


def _row(note_id, field, op, checked=True, badges=()):
    from mining_fixer.plan import PlannedWrite

    return PlannedWrite(
        note_id=note_id,
        field=field,
        op=op,
        old_value="",
        new_value="value",
        default_checked=checked,
        badges=badges,
    )


def test_only_notes_that_finish_clean_are_tagged(controller):
    from mining_fixer.plan import OP_FILL

    ci = controller
    plan = _plan_with(
        [
            # Note 1 has no row at all: the fixpoint finished it.
            _row(2, "Sentence", OP_FILL, badges=("expansion-guard",), checked=False),
            _row(3, "Sentence", OP_FILL),  # declined by the user
            _row(4, "Translation", OP_FILL),  # has a reported reason
        ],
        reasons={4: "nothing-to-fill"},
    )
    ops = ci.default_ops({})
    assert ci._notes_finished_clean(
        plan, [1, 2, 3, 4], ops=ops, excluded_keys=frozenset({(3, "Sentence")})
    ) == [1]
    # A note the final plan reports for (a reason) is never tagged.
    assert ci._notes_finished_clean(plan, [1, 4], ops=ops) == [1]
    # A row whose tier the user switched off is excluded by policy, not owed.
    from mining_fixer.plan import OP_EXPAND_SENTENCE

    guarded_plan = _plan_with(
        [
            _row(
                5,
                "Sentence",
                OP_EXPAND_SENTENCE,
                checked=False,
                badges=("expansion-guard",),
            )
        ]
    )
    assert ci._notes_finished_clean(guarded_plan, [5], ops=ops) == []
    assert ci._notes_finished_clean(guarded_plan, [5], ops=ops - {OP_EXPAND_SENTENCE}) == [5]


def test_the_finish_tag_is_written_only_for_the_clean_note(controller):
    from mining_fixer.plan import OP_FILL

    ci = controller
    plan = _plan_with(
        [
            # Note 1 finished clean (no row left); note 2 still owes a guarded
            # expansion, so it is not tagged.
            _row(2, "Sentence", OP_FILL, checked=False, badges=("expansion-guard",)),
        ]
    )
    states = {
        1: types.SimpleNamespace(items=lambda: {"Sentence": "fixed"}, tags=["yomitan"]),
        2: types.SimpleNamespace(items=lambda: {"Sentence": "fragment"}, tags=[]),
    }
    fake_col = types.SimpleNamespace(get_note=lambda nid: states[nid])
    written: list = []

    def apply_batch(col, decision, meta, *, take_backup=True):
        written.append(decision)
        return ci.BatchResult(writes=decision.row_count(), modified=1, log_path=None)

    ci.apply_batch = apply_batch
    ci.write_run_log = lambda decision, meta: None
    log_path = ci._tag_finished_clean_notes(fake_col, {"applied_tag": "auto-filled"}, plan, [1, 2])
    assert log_path is None  # the fake log writer returns None
    assert len(written) == 1
    decision = written[0]
    assert [w.note_id for w in decision.tags_writes] == [1]
    assert "auto-filled" in decision.tags_writes[0].new_tags


def test_replan_keeps_the_scope_fixed_and_prefers_the_in_memory_records(controller):
    """Later passes re-plan the same scope: the target set never drifts (Q-C4)."""
    ci = controller
    calls: list[dict] = []

    def plan_preview(
        col,
        cfg,
        scope_note_ids=None,
        records=None,
        *,
        expand_neighbours=True,
        expand_definition_duplicates=True,
        media_checker=None,
    ):
        calls.append(
            {
                "scope": list(scope_note_ids or []),
                "records": records,
                "expand_neighbours": expand_neighbours,
                "expand_definition_duplicates": expand_definition_duplicates,
            }
        )
        return types.SimpleNamespace(plan=object(), error=None)

    ci.plan_preview = plan_preview
    records = {1: types.SimpleNamespace(note_id=1)}
    ci._replan(None, {}, [1], records)
    assert calls == [
        {
            "scope": [1],
            "records": [records[1]],
            "expand_neighbours": False,
            "expand_definition_duplicates": False,
        },
    ]


def test_fixpoint_replans_after_a_problem_to_reach_a_clean_pass(controller):
    """One Apply reaches fixpoint even when a pass reports a problem (Q-A2).

    A verify problem on any card in a bulk run must not stop the controller
    from re-planning on the real post-write state; a card whose work only
    becomes possible after the rest of the pass lands (furigana, scene fills)
    is finished in the same Apply, not left for a second one.
    """
    ci = controller
    applied: list[bool] = []
    seen_rows: list[int] = []
    ci.plan_preview = lambda col, cfg, scope_note_ids=None, **kw: types.SimpleNamespace(
        plan=object(), error=None, records_by_id={}
    )
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=[1])
    decisions = [_Decision(0)]  # a clean re-plan after the problematic pass

    def build_batch_decision(col, plan, rows, cfg, **kwargs):
        seen_rows.append(len(rows))
        return decisions.pop(0) if decisions else _Decision(0)

    def apply_batch(col, decision, meta, *, take_backup=True, **kwargs):
        applied.append(take_backup)
        # the pass writes, but something did not verify
        return ci.BatchResult(writes=decision.row_count(), modified=1, problems=["did not verify"])

    ci.build_batch_decision = build_batch_decision
    ci.apply_batch = apply_batch
    result = ci.apply_plan_to_fixpoint(None, {}, [1], {}, first_decision=_Decision(1))
    # the controller re-planned after the problematic pass instead of stopping
    assert len(applied) == 1  # only the writing pass applied
    assert seen_rows == [1]  # a fresh re-plan happened after the problem
    assert result.writes == 1


def _wired_for_settled_verification(ci, log, apply_problems):
    """A fixpoint run in which pass 1 writes and pass 2 finds nothing left."""
    ci.plan_preview = lambda col, cfg, scope_note_ids=None, **kw: types.SimpleNamespace(
        plan=object(), error=None, records_by_id={}
    )
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=[])
    remaining = [_Decision(0)]  # pass 2: nothing left to write

    def build_batch_decision(col, plan, rows, cfg, **kwargs):
        return remaining.pop(0) if remaining else _Decision(0)

    def apply_batch(col, decision, meta, *, take_backup=True, **kwargs):
        return ci.BatchResult(
            writes=decision.row_count(),
            modified=1,
            log_path=log,
            problems=list(apply_problems),
        )

    ci.build_batch_decision = build_batch_decision
    ci.apply_batch = apply_batch


def test_fixpoint_reports_the_settled_state_not_intermediate_problems(controller, tmp_path):
    """A problem an early pass reports and a later pass fixes is not in the result.

    The report describes the collection the Apply *ended* in (Q-A2/Q-A6): the
    run re-verifies once over the settled state, so a transient verify problem
    (a furigana the next pass regenerated) must not survive into the message.
    """
    from mining_fixer.applier import ApplyDecision, FieldWrite

    ci = controller
    log = tmp_path / "run-1.json"
    log.write_text('{"records": []}', encoding="utf-8")
    ruby = FieldWrite(1, "Sentence (furigana)", "regenerate_furigana", "", "見出し[みだし]")
    _wired_for_settled_verification(
        ci, log, ["note 1 Sentence (furigana): ruby does not match the sentence"]
    )
    seen: list = []

    def verify(decision, read_state, media_exists=None):
        seen.append(decision)
        return []  # the settled state is clean

    ci.verify_writes = verify
    first = ApplyDecision(field_writes=[ruby])
    col = types.SimpleNamespace(get_note=lambda nid: None)
    result = ci.apply_plan_to_fixpoint(col, {}, [1], {}, first_decision=first, take_backup=False)
    assert result.problems == []  # the intermediate pass problem was resolved
    assert len(seen) == 1  # verified once, against the settled writes
    assert [write.field for write in seen[0].field_writes] == ["Sentence (furigana)"]


def test_fixpoint_reports_a_problem_the_settled_state_still_has(controller, tmp_path):
    """A problem that survives to the final state is still reported verbatim."""
    from mining_fixer.applier import ApplyDecision, FieldWrite

    ci = controller
    log = tmp_path / "run-1.json"
    log.write_text('{"records": []}', encoding="utf-8")
    ruby = FieldWrite(1, "Sentence (furigana)", "regenerate_furigana", "", "見出し[みだし]")
    _wired_for_settled_verification(ci, log, [])
    problem = "note 1 Sentence (furigana): ruby does not match the sentence"
    ci.verify_writes = lambda decision, read_state, media_exists=None: [problem]
    first = ApplyDecision(field_writes=[ruby])
    col = types.SimpleNamespace(get_note=lambda nid: None)
    result = ci.apply_plan_to_fixpoint(col, {}, [1], {}, first_decision=first, take_backup=False)
    assert result.problems == [problem]


def test_fixpoint_shares_one_media_checker_across_plan_and_verify(controller):
    """One Apply stats each media file through one checker, not per pass.

    The re-plan and the settled verification used to rebuild a checker (and
    call ``col.media.dir()``) per file, and each pass stat-ed the whole media
    folder again. The fixpoint now hands the same instance to both.
    """
    ci = controller
    planned: list = []
    verified: list = []

    def plan_preview(col, cfg, scope_note_ids=None, media_checker=None, **kwargs):
        planned.append(media_checker)
        return types.SimpleNamespace(plan=object(), error=None, records_by_id={})

    ci.plan_preview = plan_preview
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=[])
    decisions = [_Decision(0)]
    ci.build_batch_decision = lambda col, plan, rows, cfg, **kwargs: decisions.pop(0)

    def apply_batch(
        col, decision, meta, *, take_backup=True, media_exists=None, notes=None, **kwargs
    ):
        verified.append(media_exists)
        return ci.BatchResult(writes=decision.row_count(), modified=1, log_path=None)

    ci.apply_batch = apply_batch
    result = ci.apply_plan_to_fixpoint(
        None, {}, [1], {}, first_decision=_Decision(1), take_backup=False
    )
    assert result.writes == 1
    assert len(planned) == 1  # only the second pass re-planned
    checker = planned[0]
    assert checker is not None
    assert verified[0].__self__ is checker  # the same cache, not a fresh one


def test_plan_preview_does_not_rebuild_an_injected_media_checker(controller, monkeypatch):
    ci = controller
    built: list = []
    monkeypatch.setattr(
        ci, "MediaExistenceChecker", lambda media_dir: built.append(media_dir) or object()
    )
    checker = types.SimpleNamespace(exists=lambda name: True)
    col = types.SimpleNamespace(models=types.SimpleNamespace(id_for_name=lambda name: 1))
    preview = ci.plan_preview(col, {}, scope_note_ids=None, records=[], media_checker=checker)
    assert built == []  # the caller's cache was reused
    assert preview.plan is not None or preview.error


class _DictNote(dict):
    """Minimal live-note stand-in: item access plus tag mutation."""

    def __init__(self, fields, tags=()):
        super().__init__(fields)
        self.tags = list(tags)

    def add_tag(self, tag):
        if tag not in self.tags:
            self.tags.append(tag)

    def remove_tag(self, tag):
        if tag in self.tags:
            self.tags.remove(tag)


def test_preflight_reads_one_schema_for_the_whole_selection(controller):
    """Every target shares the configured note type, so one read proves the fields."""
    ci = controller
    from mining_fixer.applier import ApplyDecision, FieldWrite

    calls: list[int] = []
    note = _DictNote({"Sentence": ""})

    class Col:
        def get_note(self, note_id):
            calls.append(note_id)
            return note

    decision = ApplyDecision(
        field_writes=[FieldWrite(nid, "Sentence", "fill", "", "x") for nid in range(1, 101)]
    )
    assert ci.preflight_fields(Col(), decision) == []
    assert len(calls) == 1


def test_apply_decision_reuses_the_notes_the_decision_read(controller):
    """The write pass consumes the notes decide already read: one read per pass."""
    ci = controller
    from mining_fixer.applier import ApplyDecision, FieldWrite

    calls: list[int] = []
    updated: list = []
    note = _DictNote({"Sentence": ""})

    class Col:
        def get_note(self, note_id):
            calls.append(note_id)
            return note

        def update_note(self, written):
            updated.append(written)

    decision = ApplyDecision(field_writes=[FieldWrite(1, "Sentence", "fill", "", "x")])
    assert ci.apply_decision(Col(), decision, notes={1: note}) == 1
    assert calls == []  # no second collection read
    assert note["Sentence"] == "x"
    assert updated == [note]


def test_build_decision_caches_the_notes_it_read(controller):
    ci = controller
    from mining_fixer.plan import OP_FILL

    plan = _plan_with([_row(1, "Sentence", OP_FILL)])
    note = _DictNote({"Sentence": ""})

    class Col:
        def get_note(self, note_id):
            return note

    cache: dict[int, object] = {}
    decision = ci.build_decision(Col(), plan, [(1, "Sentence")], {}, note_cache=cache)
    assert decision.row_count() == 1
    assert cache == {1: note}


# --- progress + cancel (bulk-run UX) -----------------------------------------


class _Progress:
    """Tiny stand-in for ``MiningApplyProgress``: records updates, cancels on cue."""

    def __init__(self, cancel_after_updates: int | None = None) -> None:
        self.updates: list[tuple[str, int, int]] = []
        self._cancel_after = cancel_after_updates

    def update(self, label: str, value: int, maximum: int) -> None:
        self.updates.append((label, value, maximum))

    @property
    def cancelled(self) -> bool:
        return self._cancel_after is not None and len(self.updates) >= self._cancel_after


def test_apply_batch_cancel_stops_between_chunks_and_keeps_written_rows(controller, monkeypatch):
    ci = controller
    from mining_fixer.applier import ApplyDecision, FieldWrite

    decision = ApplyDecision(
        field_writes=[FieldWrite(nid, "Sentence", "fill", "", "x") for nid in range(1, 251)]
    )
    monkeypatch.setattr(ci, "preflight_fields", lambda col, decision: [])
    monkeypatch.setattr(ci, "write_run_log", lambda decision, meta: None)
    written: list[int] = []

    def apply_decision(col, subset, notes=None):
        written.append(subset.row_count())
        return subset.row_count()

    monkeypatch.setattr(ci, "apply_decision", apply_decision)
    progress = _Progress(cancel_after_updates=2)  # the initial update + the first chunk
    result = ci.apply_batch(None, decision, {}, take_backup=False, progress=progress)
    assert result.cancelled is True
    assert written == [100]  # only the first 100-note chunk was written
    assert result.writes == 100  # not the whole 250-row plan
    assert len(progress.updates) == 2
    assert progress.updates[1] == ("Fixing cards…", 100, 250)


def test_fixpoint_stops_on_cancel_and_merges_the_partial_run(controller, tmp_path):
    ci = controller
    log = tmp_path / "run-1.json"
    log.write_text('{"records": []}', encoding="utf-8")
    applied: list[bool] = []

    def apply_batch(col, decision, meta, *, take_backup=True, **kwargs):
        applied.append(take_backup)
        return ci.BatchResult(writes=1, modified=1, log_path=log, cancelled=True)

    ci.apply_batch = apply_batch
    tagged: list[bool] = []
    ci._tag_finished_clean_notes = lambda *a, **k: tagged.append(True)
    result = ci.apply_plan_to_fixpoint(
        None, {}, [1], {}, first_decision=_Decision(5), take_backup=False
    )
    assert result.cancelled is True
    assert len(applied) == 1  # stopped after the cancelling pass
    assert result.log_path == log  # the partial run is still undoable
    assert tagged == []  # a stale plan is never used to tag "finished"
    assert result.problems == []  # no "press Apply again" residual on a cancel


def _growth_record(note_id, *, expression, reading, furigana, definition):
    from mining_fixer.matching import NoteRecord

    return NoteRecord(
        note_id=note_id,
        notetype_id=1,
        fields={
            "Expression": expression,
            "reading": reading,
            "furigana": furigana,
            "Definition": definition,
            "Extended definition": "",
            "Sentence": "",
            "Source": "",
        },
    )


_GROWTH_CFG = {
    "batch_copy_definition": True,
    "batch_repair_expression": True,
    "fix_neighbours": True,
    "batch_regenerate_furigana": False,
    "scene_fill_fields": [],
    "scene_replace_fields": [],
    "word_fill_fields": [],
    "batch_strip_inline_readings": False,
    "applied_tag": "",
}


def _wire_growth(ci, records):
    """Real planning over in-memory records; stub writes mutate the records."""

    from mining_fixer.plan import build_plan

    state: dict = {"plans": 0, "rows": [], "scopes": []}

    def plan_preview(col, cfg, scope_note_ids=None, records=None, **kwargs):
        state["plans"] += 1
        state["scopes"].append(list(scope_note_ids or ()))
        values = list(records.values()) if isinstance(records, dict) else list(records or [])
        plan = build_plan(values, cfg, scope_note_ids=list(scope_note_ids or ()))
        return types.SimpleNamespace(
            plan=plan,
            error=None,
            records_by_id={r.note_id: r for r in values},
            scope=tuple(scope_note_ids or ()),
        )

    def build_batch_decision(col, plan, rows, cfg, **kwargs):
        state["rows"].append([(w.note_id, w.field) for w in rows])
        decision = types.SimpleNamespace(
            row_count=lambda: len(rows),
            rows=rows,
            skipped=[],
            field_writes=[],
            tags_writes=[],
            touched_notes=sorted({w.note_id for w in rows}),
        )
        return decision

    def apply_batch(col, decision, meta, *, take_backup=True, **kwargs):
        written = 0
        for write in decision.rows:
            note = records.get(write.note_id)
            if note is None:
                continue
            # Mutate the shared NoteRecord's field map in place: the
            # controller's in-memory snapshot holds the same instances.
            note.fields[write.field] = write.new_value
            written += 1
        return ci.BatchResult(writes=written, modified=len(decision.touched_notes))

    ci.plan_preview = plan_preview
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=list(plan.writes))
    ci.build_batch_decision = build_batch_decision
    ci.apply_batch = apply_batch
    return state


def _identity_cascade_records():
    root_id, duplicate_id = 1_700_000_000_000, 1_700_000_001_000
    records = {
        root_id: _growth_record(
            root_id,
            expression="強く",
            reading="",
            furigana="強[つよ]い",
            definition="<div>人と人を結ぶ力。</div>",
        ),
        duplicate_id: _growth_record(
            duplicate_id,
            expression="強い",
            reading="つよい",
            furigana="強[つよ]い",
            definition="",
        ),
    }
    return root_id, duplicate_id, records


def test_fixpoint_grows_scope_when_this_applys_writes_make_a_card_fillable(controller):
    """One Apply is the whole fix: a duplicate that closure only reaches after
    this run's own write (reading fill → effective identity joins the word
    group) is fixed in the same run from the in-memory snapshot (Q-A2)."""
    ci = controller
    root_id, duplicate_id, records = _identity_cascade_records()
    state = _wire_growth(ci, records)

    # Probe-time scope: only the root (the duplicate's group key needs the
    # root's reading, which is empty until this run writes it).
    first = types.SimpleNamespace(
        row_count=lambda: 1,
        rows=[
            types.SimpleNamespace(
                note_id=root_id, field="reading", old_value="", new_value="つよい"
            )
        ],
        skipped=[],
        field_writes=[],
        tags_writes=[],
        touched_notes=[root_id],
    )
    result = ci.apply_plan_to_fixpoint(
        None,
        _GROWTH_CFG,
        [root_id],
        {},
        first_decision=first,
        take_backup=False,
        initial_records=records,
    )

    assert result.problems == []
    assert records[root_id].get("reading") == "つよい"
    # The duplicate joined through the growth check and its empty Definition
    # was filled in the same Apply — no second run.
    assert records[duplicate_id].get("Definition") != ""
    assert any((duplicate_id, "Definition") in row for row in state["rows"])
    # Growth re-planned only over the in-memory snapshot (no fresh fetch).
    assert state["plans"] >= 1


def test_fixpoint_growth_terminates_when_nothing_grows(controller):
    ci = controller
    root_id, duplicate_id, records = _identity_cascade_records()
    plans: list[bool] = []

    def plan_preview(col, cfg, scope_note_ids=None, **kwargs):
        plans.append(True)
        return types.SimpleNamespace(plan=types.SimpleNamespace(rows=[]), error=None)

    ci.plan_preview = plan_preview
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=[])
    ci.build_batch_decision = lambda col, plan, rows, cfg, **kw: types.SimpleNamespace(
        row_count=lambda: 0
    )
    ci.apply_batch = lambda *a, **k: ci.BatchResult()

    result = ci.apply_plan_to_fixpoint(
        None,
        _GROWTH_CFG,
        [root_id],
        {},
        first_decision=types.SimpleNamespace(row_count=lambda: 0),
        take_backup=False,
        initial_records=records,
    )
    assert result.writes == 0
    assert result.problems == []
    assert plans == []  # cleared path never triggers a residual re-plan


def test_fixpoint_growth_adds_a_scene_neighbour(controller):
    """Closure growth uses neighbour expansion too: a same-audio sibling in
    the fetched snapshot joins the scope and is planned in the same Apply."""
    ci = controller
    root_id = 1_700_000_000_000
    neighbour_id = root_id + 1_000
    audio = "[sound:scene.mp3]"
    records = {
        root_id: _growth_record(
            root_id,
            expression="縁",
            reading="えん",
            furigana="縁[えん]",
            definition="<div>人と人を結ぶ力。</div>",
        ),
        neighbour_id: _growth_record(
            neighbour_id,
            expression="別",
            reading="べつ",
            furigana="別[べつ]",
            definition="<div>別のもの。</div>",
        ),
    }
    for nid in (root_id, neighbour_id):
        records[nid].fields["Sentence"] = "こんにちは、元気ですか"
        records[nid].fields["Sentence Audio"] = audio
    state = _wire_growth(ci, records)

    result = ci.apply_plan_to_fixpoint(
        None,
        _GROWTH_CFG,
        [root_id],
        {},
        first_decision=types.SimpleNamespace(row_count=lambda: 0),
        take_backup=False,
        initial_records=records,
    )
    assert any(neighbour_id in scope for scope in state["scopes"])
    assert result.problems == []


def test_fixpoint_growth_reports_remaining_cards_at_the_round_bound(controller):
    """A scope that keeps growing past the round bound is reported, never
    silently left for a second run (Q-A2)."""

    ci = controller
    root_id = 1_700_000_000_000
    records = {
        root_id: _growth_record(
            root_id,
            expression="縁",
            reading="えん",
            furigana="縁[えん]",
            definition="<div>人と人を結ぶ力。</div>",
        )
    }
    # Each closure check discovers one more empty-Definition duplicate of the
    # same word, as if writes kept joining new cards to the scope.
    next_id = [root_id + 1000]
    calls: list[int] = []

    def fake_growth(records_arg, cfg, scope, **kwargs):
        calls.append(len(scope))
        new_id = next_id[0]
        next_id[0] += 1000
        records[new_id] = _growth_record(
            new_id,
            expression="縁",
            reading="えん",
            furigana="縁[えん]",
            definition="",
        )
        return [*scope, new_id], [], [new_id]

    ci._expand_scope_closure = fake_growth
    ci.plan_preview = lambda col, cfg, scope_note_ids=None, **kwargs: types.SimpleNamespace(
        plan=types.SimpleNamespace(rows=[]), error=None
    )
    ci.select = lambda plan, ops: types.SimpleNamespace(rows=[])
    ci.build_batch_decision = lambda col, plan, rows, cfg, **kw: types.SimpleNamespace(
        row_count=lambda: 0
    )

    result = ci.apply_plan_to_fixpoint(
        None,
        _GROWTH_CFG,
        [root_id],
        {},
        first_decision=types.SimpleNamespace(row_count=lambda: 0),
        take_backup=False,
        initial_records=records,
    )

    assert any("joined the scope" in problem for problem in result.problems)
    assert len(calls) == 1 + ci.MAX_APPLY_PASSES


def test_progress_is_a_noop_without_anki(controller):
    # The test stub's mw has no ``progress``; every call must be a guarded no-op.
    progress = controller.MiningApplyProgress(None)
    progress.update("x", 1, 2)
    assert progress.cancelled is False
    progress.finish()


def test_progress_starts_a_bar_and_pumps_the_event_loop(controller):
    # Anki's ProgressManager.update does not pump events in this version, so a
    # synchronous bulk run must do it or the dialog never repaints / the Cancel
    # click is never delivered.
    ci = controller
    events: list[bool] = []
    started: list[dict] = []

    class _Manager:
        def start(self, **kwargs):
            started.append(kwargs)

        def update(self, **kwargs):
            pass

        def want_cancel(self):
            return False

        def finish(self):
            pass

    mw = sys.modules["aqt"].mw
    mw.progress = _Manager()
    mw.app = types.SimpleNamespace(processEvents=lambda: events.append(True))
    progress = ci.MiningApplyProgress(None)
    progress.update("Fixing cards…", 1, 2)
    assert started and started[0].get("label", "").startswith("Mining Fixer")
    assert events == [True]  # the event loop was pumped after the update
    progress.finish()
