"""Background planning adapter: start, snapshot, and safe fallback.

``collection_io`` imports ``aqt``, so it is imported behind a stub (the same
pattern as ``tests/test_apply_fixpoint.py``). The fake ``QueryOp`` records how
it was wired; no Anki or Qt is started.
"""

from __future__ import annotations

import importlib
import sys
import types
from typing import Any

import pytest


@pytest.fixture
def controller(monkeypatch):
    for name in [n for n in list(sys.modules) if n == "aqt" or n.startswith("aqt.")]:
        del sys.modules[name]
    aqt: Any = types.ModuleType("aqt")
    aqt.mw = types.SimpleNamespace(col=object())
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    sys.modules.pop("mining_fixer.collection_io", None)
    module = importlib.import_module("mining_fixer.collection_io")
    yield module
    sys.modules.pop("mining_fixer.collection_io", None)


class _FakeQueryOp:
    instances: list[_FakeQueryOp] = []

    def __init__(self, *, parent, op, success):
        self.parent = parent
        self.op = op
        self.success = success
        self.failure_callback = None
        self.ran = False
        type(self).instances.append(self)

    def failure(self, callback):
        self.failure_callback = callback
        return self

    def run_in_background(self):
        self.ran = True


def _install_operations(monkeypatch):
    operations = types.ModuleType("aqt.operations")
    monkeypatch.setattr(operations, "QueryOp", _FakeQueryOp, raising=False)
    monkeypatch.setitem(sys.modules, "aqt.operations", operations)
    _FakeQueryOp.instances = []


def test_background_plan_wires_the_operation_and_copies_the_snapshot(controller, monkeypatch):
    ci = controller
    _install_operations(monkeypatch)
    seen: dict = {}

    def plan_preview(col, cfg, scope_note_ids=None, records=None, *, sources=None, progress=None):
        seen.update(
            col=col,
            cfg=cfg,
            scope=scope_note_ids,
            records=records,
            sources=sources,
            progress=progress,
        )
        return "planned"

    ci.plan_preview = plan_preview
    records = [object(), object()]
    success = lambda preview: None  # noqa: E731
    failure = lambda exc: None  # noqa: E731

    started = ci.plan_preview_in_background(
        parent=object(),
        cfg={"fix_neighbours": True},
        scope_note_ids=[1],
        records=records,
        on_success=success,
        on_failure=failure,
    )

    assert started is True
    (op,) = _FakeQueryOp.instances
    assert op.ran is True
    assert op.success is success
    assert op.failure_callback is failure
    assert op.op("collection") == "planned"
    assert seen["col"] == "collection"
    assert seen["scope"] == [1]
    assert seen["records"] == records
    assert seen["records"] is not records  # the worker owns a copy


def test_background_plan_forwards_planning_progress(controller, monkeypatch):
    # Q-P1: the batch dialog's progress callback must reach the worker's
    # plan_preview, or a whole-deck plan reports nothing while it runs.
    ci = controller
    _install_operations(monkeypatch)
    seen: dict = {}

    def plan_preview(col, cfg, scope_note_ids=None, records=None, *, sources=None, progress=None):
        seen["progress"] = progress
        return "planned"

    ci.plan_preview = plan_preview
    progress = lambda label, done, total: None  # noqa: E731

    started = ci.plan_preview_in_background(
        parent=object(),
        cfg={},
        scope_note_ids=[1],
        records=None,
        on_success=lambda preview: None,
        on_failure=lambda exc: None,
        progress=progress,
    )
    assert started is True
    (op,) = _FakeQueryOp.instances
    assert op.op("collection") == "planned"
    assert seen["progress"] is progress


def test_background_plan_falls_back_when_the_task_manager_is_missing(controller):
    ci = controller
    started = ci.plan_preview_in_background(
        parent=object(),
        cfg={},
        scope_note_ids=None,
        records=None,
        on_success=lambda preview: None,
        on_failure=lambda exc: None,
    )
    assert started is False  # caller runs plan_preview synchronously


def test_background_plan_falls_back_without_a_collection(controller, monkeypatch):
    ci = controller
    _install_operations(monkeypatch)
    ci.mw.col = None
    started = ci.plan_preview_in_background(
        parent=object(),
        cfg={},
        scope_note_ids=None,
        records=None,
        on_success=lambda preview: None,
        on_failure=lambda exc: None,
    )
    assert started is False
    assert _FakeQueryOp.instances == []


DAY_MS = 24 * 60 * 60 * 1000


class _BoundedCollection:
    """Minimal collection for the bounded note query."""

    def __init__(self) -> None:
        self.decks = types.SimpleNamespace(id_for_name=lambda name: 7)
        self.models = types.SimpleNamespace(
            id_for_name=lambda name: 42,
            get=lambda mid: {"flds": [{"name": "Expression"}, {"name": "Sentence"}]},
        )
        self.calls: list[tuple[str, tuple]] = []
        self.db = types.SimpleNamespace(execute=self._execute)

    def _execute(self, sql, *args):
        self.calls.append((sql, args))
        return [(1000, 42, "word\x1fsentence", "mining extra", 99)]


def test_deck_records_between_queries_the_note_id_range(controller):
    ci = controller
    col = _BoundedCollection()

    records = ci.deck_records_between(col, "Deck", "Mining", 900, 1100)

    assert records is not None
    ((sql, args),) = col.calls
    assert "n.id between ? and ?" in sql
    assert args == (7, 42, 900, 1100)
    assert records[0].note_id == 1000
    assert records[0].fields == {"Expression": "word", "Sentence": "sentence"}
    assert records[0].tags == frozenset({"mining", "extra"})
    assert records[0].mod == 99


def test_reviewer_preview_reads_only_the_scene_window(controller, monkeypatch):
    ci = controller
    seen: dict = {}

    def bounded(col, deck_name, note_type_name, low, high):
        seen.update(col=col, deck=deck_name, note_type=note_type_name, low=low, high=high)
        return ["near"]

    def plan_preview(col, cfg, scope_note_ids=None, records=None, **kwargs):
        seen.update(
            planned_col=col,
            planned_scope=scope_note_ids,
            planned_records=records,
            planned_kwargs=kwargs,
        )
        return "preview"

    monkeypatch.setattr(ci, "deck_records_between", bounded)
    monkeypatch.setattr(ci, "plan_preview", plan_preview)
    note_id = 1_700_000_000_000
    cfg = {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 3}

    assert ci.plan_reviewer_preview("collection", cfg, note_id) == "preview"
    # ±2 scene windows: the card's own band plus its neighbours' parent search.
    assert seen["low"] == note_id - 6 * DAY_MS
    assert seen["high"] == note_id + 6 * DAY_MS
    assert seen["planned_records"] == ["near"]
    assert seen["planned_scope"] == [note_id]
    assert seen["planned_col"] == "collection"
    # A reviewer click must not fix another card of the word (Q-D18 cascade
    # belongs to the Browser/deck Apply).
    assert seen["planned_kwargs"]["expand_definition_duplicates"] is False

    # The window stays capped at MAX_WINDOW_MS (14 days) however it is configured.
    cfg = {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 99}
    assert ci.plan_reviewer_preview("collection", cfg, note_id) == "preview"
    assert seen["low"] == note_id - 28 * DAY_MS
    assert seen["high"] == note_id + 28 * DAY_MS


def test_reviewer_preview_reports_a_missing_deck(controller, monkeypatch):
    ci = controller
    monkeypatch.setattr(ci, "deck_records_between", lambda *args: None)

    preview = ci.plan_reviewer_preview(
        "collection", {"deck_name": "Deck", "note_type_name": "Mining"}, 42
    )

    assert preview.plan is None
    assert preview.error is not None
    assert "not found" in preview.error


def test_reviewer_background_plan_wires_the_bounded_operation(controller, monkeypatch):
    ci = controller
    _install_operations(monkeypatch)
    seen: dict = {}

    def plan_reviewer_preview(col, cfg, note_id):
        seen.update(col=col, cfg=cfg, note_id=note_id)
        return "preview"

    monkeypatch.setattr(ci, "plan_reviewer_preview", plan_reviewer_preview)

    started = ci.plan_reviewer_in_background(
        parent=object(),
        cfg={"deck_name": "Deck"},
        note_id=42,
        on_success=lambda preview: None,
        on_failure=lambda exc: None,
    )

    assert started is True
    (op,) = _FakeQueryOp.instances
    assert op.ran is True
    assert op.op("collection") == "preview"
    assert seen == {"col": "collection", "cfg": {"deck_name": "Deck"}, "note_id": 42}


def _fake_col():
    return types.SimpleNamespace(media=types.SimpleNamespace(strip=lambda s: s))


def test_furigana_generator_is_cached_per_sentence(controller, monkeypatch):
    # Q-P1: scene siblings repeat sentences; the deterministic engine must
    # not be consulted twice for the same input within one plan.
    ci = controller
    calls: list[str] = []

    class FakeMecab:
        def reading(self, text):
            calls.append(text)
            return "ruby:" + text

    monkeypatch.setattr(ci, "_japanese_support_mecab", lambda: FakeMecab())
    generate = ci.japanese_support_furigana_generator(_fake_col())
    assert generate("あ") == "ruby:あ"
    assert generate("あ") == "ruby:あ"
    assert generate("い") == "ruby:い"
    assert calls == ["あ", "い"]


def test_furigana_generator_does_not_cache_failures(controller, monkeypatch):
    # A raised engine error returns None and is NOT cached: the next card
    # with the same sentence retries the engine, as an uncached call would.
    ci = controller
    attempts: list[str] = []

    class FlakyMecab:
        def reading(self, text):
            attempts.append(text)
            if len(attempts) == 1:
                raise RuntimeError("pipe died")
            return "ruby"

    monkeypatch.setattr(ci, "_japanese_support_mecab", lambda: FlakyMecab())
    generate = ci.japanese_support_furigana_generator(_fake_col())
    assert generate("あ") is None
    assert generate("あ") == "ruby"
    assert attempts == ["あ", "あ"]


def test_morph_tokenizer_is_cached_per_text(controller, monkeypatch):
    # Q-P1: repeated spans/sentences are tokenized once per plan; empty
    # (failure-shaped) results are not cached and retry next call.
    ci = controller
    monkeypatch.setattr(ci, "_japanese_support_support_dir", lambda: "/fake/support")
    monkeypatch.setattr(ci, "_MORPH_TOKENIZERS", {})
    seen: list[str] = []

    class FakeTokenizer:
        def __init__(self, support_dir):
            pass

        def tokenize(self, text):
            seen.append(text)
            if text == "empty":
                return []
            return [ci.MorphToken(text, "名詞", text, text)]

    monkeypatch.setattr(ci, "JapaneseSupportMorphTokenizer", FakeTokenizer)
    tokenize = ci.japanese_support_morph_tokenizer(_fake_col())

    first = tokenize("走る")
    second = tokenize("走る")
    tokenize("見る")
    assert list(first) == list(second)
    assert seen == ["走る", "見る"]

    tokenize("empty")
    tokenize("empty")
    assert seen == ["走る", "見る", "empty", "empty"]
