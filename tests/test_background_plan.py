"""Background planning adapter: start, snapshot, and safe fallback.

``collection_io`` imports ``aqt``, so it is imported behind a stub (the same
pattern as ``tests/test_apply_fixpoint.py``). The fake ``QueryOp`` records how
it was wired; no Anki or Qt is started.
"""

from __future__ import annotations

import importlib
import sys
import types
from dataclasses import FrozenInstanceError, replace
from typing import Any

import pytest
from test_golden_scene import CFG as SCENE_CFG
from test_golden_scene import CHILD, PARENT

from mining_fixer.matching import NoteRecord
from mining_fixer.plan import PreparedSources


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


def test_reviewer_preview_reads_only_the_local_neighbourhood(controller, monkeypatch):
    ci = controller
    seen: dict = {}

    def neighbourhood(col, cfg, note_id):
        seen.update(col=col, cfg=cfg, note_id=note_id)
        return ["near"]

    def plan_preview(col, cfg, scope_note_ids=None, records=None, **kwargs):
        seen.update(
            planned_col=col,
            planned_scope=scope_note_ids,
            planned_records=records,
            planned_kwargs=kwargs,
        )
        return "preview"

    monkeypatch.setattr(ci, "reviewer_neighbourhood_records", neighbourhood)
    monkeypatch.setattr(ci, "plan_preview", plan_preview)
    note_id = 1_700_000_000_000
    cfg = {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 3}

    assert ci.plan_reviewer_preview("collection", cfg, note_id) == "preview"
    # T86: one local window, no ±2 band / word-mate fetch, and the
    # same-word duplicate expansion is off so a click fixes exactly the
    # neighbourhood the quick check looked at.
    assert seen["note_id"] == note_id
    assert seen["planned_records"] == ["near"]
    assert seen["planned_scope"] == [note_id]
    assert seen["planned_col"] == "collection"
    assert seen["planned_kwargs"].get("expand_definition_duplicates", True) is False


def test_bounded_scope_records_fetch_furigana_base_word_mates(controller, monkeypatch):
    """Word-mate fetch terms include the dictionary form (Q-A2).

    The reviewed card's mined Expression is the inflected surface form
    強く； its furigana records 強い, the form this run's repair leaves
    behind and the spelling its same-word duplicates carry (card
    1726252908976, 2026-12-29). Fetching only the mined spelling left
    those duplicates invisible until a second probe.
    """
    ci = controller
    wanted = NoteRecord(
        note_id=1_700_000_000_000,
        notetype_id=42,
        fields={"Expression": "強く", "furigana": "強[つよ]い", "Sentence": "強く"},
    )
    neighbour = NoteRecord(
        note_id=1_700_000_001_000,
        notetype_id=42,
        fields={"Expression": "強い", "furigana": "強[つよ]い", "Sentence": "強い"},
    )
    # A wanted card whose furigana base sits exactly on the fetch-term
    # length cap (MAX_EXPRESSION_CHARS): included, not excluded.
    exact_cap = NoteRecord(
        note_id=1_700_000_002_000,
        notetype_id=42,
        fields={"Expression": "あ" * 24 + "く", "furigana": "あ" * 25, "Sentence": "あ"},
    )
    # A wanted card whose furigana base exceeds the fetch-term length cap
    # contributes only its mined Expression, and a wanted card with no
    # usable furigana contributes no base term at all (never an empty one).
    long_base = NoteRecord(
        note_id=1_700_000_003_000,
        notetype_id=42,
        fields={"Expression": "短い", "furigana": "あ" * 26, "Sentence": "短い"},
    )
    empty_base = NoteRecord(
        note_id=1_700_000_004_000,
        notetype_id=42,
        fields={"Expression": "空っぽ", "furigana": "", "Sentence": "空っぽ"},
    )
    seen: dict = {}

    def between(col, deck_name, note_type_name, low, high):
        return [wanted, exact_cap, long_base, empty_base]

    def matching(col, deck_name, note_type_name, expressions):
        seen["expressions"] = set(expressions)
        return [wanted, neighbour]

    monkeypatch.setattr(ci, "deck_records_between", between)
    monkeypatch.setattr(ci, "deck_records_matching_expressions", matching)

    records = ci._bounded_scope_records(
        object(),
        {"window_days": 3},
        "Deck",
        "Mining",
        [wanted.note_id, exact_cap.note_id, long_base.note_id, empty_base.note_id],
    )

    assert seen["expressions"] == {
        "強く",
        "強い",
        "あ" * 24 + "く",
        "あ" * 25,
        "短い",
        "空っぽ",
    }
    assert [r.note_id for r in records] == [
        wanted.note_id,
        exact_cap.note_id,
        long_base.note_id,
        empty_base.note_id,
        neighbour.note_id,
    ]


def test_reviewer_preview_reports_a_missing_deck(controller, monkeypatch):
    ci = controller
    monkeypatch.setattr(ci, "reviewer_neighbourhood_records", lambda *args: None)

    preview = ci.plan_reviewer_preview(
        "collection", {"deck_name": "Deck", "note_type_name": "Mining"}, 42
    )

    assert preview.plan is None
    assert preview.error is not None
    assert "not found" in preview.error


def test_reviewer_neighbourhood_records_reads_one_window_and_returns_scope(controller, monkeypatch):
    """T86: the fast path reads one ±window_days band (not ±2 bands) and
    returns only the current card + same-line scope records (default
    fix_neighbours on)."""
    ci = controller
    seen: dict = {}

    def band(col, deck, note_type, lo, hi):
        seen.update(deck=deck, note_type=note_type, lo=lo, hi=hi)
        return [
            NoteRecord(
                note_id=1000,
                notetype_id=42,
                fields={
                    "Sentence": "line one",
                    "Sentence Audio": "[sound:line.mp3]",
                },
            ),
            NoteRecord(
                note_id=1001,
                notetype_id=42,
                fields={
                    "Sentence": "other words",
                    "Sentence Audio": "[sound:line.mp3]",
                },
            ),
            NoteRecord(note_id=1002, notetype_id=42, fields={"Sentence": "unrelated"}),
        ]

    monkeypatch.setattr(ci, "deck_records_between", band)
    cfg = {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 1}
    records = ci.reviewer_neighbourhood_records("collection", cfg, 1000)

    assert seen["lo"] == 1000 - DAY_MS
    assert seen["hi"] == 1000 + DAY_MS
    assert records is not None
    assert [r.note_id for r in records] == [1000, 1001]


def test_reviewer_neighbourhood_records_includes_same_word_recovery_sources(
    controller, monkeypatch
):
    ci = controller
    target_sentence = "ある日、まったく知らない男が長谷雄の邸を訪れ、双六の勝負をしようという。"
    target = NoteRecord(
        note_id=1000,
        notetype_id=42,
        fields={
            "Expression": "いとも",
            "furigana": "いとも",
            "Sentence": target_sentence,
            "Source": "異界と日本人",
        },
    )
    neighbour = NoteRecord(
        note_id=1001,
        notetype_id=42,
        fields={
            "Expression": "供",
            "Sentence": target_sentence,
            "Source": "異界と日本人",
        },
    )
    source = NoteRecord(
        note_id=1002,
        notetype_id=42,
        fields={
            "Expression": "いとも",
            "furigana": "いとも",
            "Sentence": target_sentence + "いとも簡単に門の楼上に上る。",
            "Source": "異界と日本人",
        },
    )
    other_word = NoteRecord(
        note_id=1003,
        notetype_id=42,
        fields={
            "Expression": "別の語",
            "furigana": "別の語",
            "Sentence": target_sentence + "いとも簡単に門の楼上に上る。",
            "Source": "異界と日本人",
        },
    )
    monkeypatch.setattr(
        ci,
        "deck_records_between",
        lambda *args: [target, neighbour, source, other_word],
    )
    cfg = {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 1}
    records = ci.reviewer_neighbourhood_records("collection", cfg, 1000)
    assert records is not None
    assert [r.note_id for r in records] == [1000, 1001, 1002]


def test_reviewer_neighbourhood_records_defaults_names_and_skips_other_types(
    controller, monkeypatch
):
    ci = controller
    seen: dict = {}

    def band(col, deck, note_type, lo, hi):
        seen.update(deck=deck, nt=note_type)
        return []

    monkeypatch.setattr(ci, "deck_records_between", band)
    current = NoteRecord(note_id=1000, notetype_id=42, fields={"Sentence": "s"})
    other = NoteRecord(note_id=1000, notetype_id=99, fields={"Sentence": "s"})
    col = types.SimpleNamespace(models=types.SimpleNamespace(id_for_name=lambda n: 42))
    monkeypatch.setattr(ci, "records_by_ids", lambda c, ids: [current])
    records = ci.reviewer_neighbourhood_records(col, {}, 1000)
    assert seen == {"deck": "", "nt": ""}
    assert records is not None and [r.note_id for r in records] == [1000]

    seen.clear()
    monkeypatch.setattr(ci, "records_by_ids", lambda c, ids: [other])
    records = ci.reviewer_neighbourhood_records(col, {}, 1000)
    assert seen == {"deck": "", "nt": ""}
    assert records == []


def test_reviewer_check_errors_and_ignores_non_actionable_flags(controller, monkeypatch):
    ci = controller
    monkeypatch.setattr(ci, "reviewer_neighbourhood_records", lambda *a: None)
    check = ci.reviewer_check("collection", {}, 1)
    assert check.error == "Deck “” or note type “” not found."

    monkeypatch.setattr(
        ci,
        "reviewer_neighbourhood_records",
        lambda *a: [NoteRecord(note_id=2, notetype_id=42, fields={"Sentence": "x"})],
    )
    check = ci.reviewer_check("collection", {"deck_name": "D", "note_type_name": "M"}, 1)
    assert check.error is not None

    records = [NoteRecord(note_id=1, notetype_id=42, fields={"Sentence": "x"})]
    monkeypatch.setattr(ci, "reviewer_neighbourhood_records", lambda *a: records)
    monkeypatch.setattr(
        ci,
        "detect_issues",
        lambda *a, **k: types.SimpleNamespace(flags_by_note={1: ("blank-definition",)}),
    )
    check = ci.reviewer_check("collection", {"deck_name": "D", "note_type_name": "M"}, 1)
    assert check.error is None
    assert check.self_flags == ()
    assert check.neighbour_flags == {}


def test_reviewer_check_dataclass_is_frozen(controller):
    ci = controller
    field = "scope"
    with pytest.raises(FrozenInstanceError):
        setattr(ci.ReviewerCheck(), field, (1,))


def test_reviewer_check_in_background_refuses_missing_collection_and_operations(
    controller, monkeypatch
):
    ci = controller
    _install_operations(monkeypatch)
    monkeypatch.setattr(ci, "mw", types.SimpleNamespace(col=None))
    assert (
        ci.reviewer_check_in_background(
            parent=object(),
            cfg={},
            note_id=1,
            on_success=lambda r: None,
            on_failure=lambda e: None,
        )
        is False
    )
    assert _FakeQueryOp.instances == []

    monkeypatch.setattr(ci, "mw", types.SimpleNamespace(col=object()))
    monkeypatch.setitem(sys.modules, "aqt.operations", None)
    assert (
        ci.reviewer_check_in_background(
            parent=object(),
            cfg={},
            note_id=1,
            on_success=lambda r: None,
            on_failure=lambda e: None,
        )
        is False
    )


def test_reviewer_check_maps_actionable_flags_for_scope(controller, monkeypatch):
    ci = controller
    records = [
        NoteRecord(note_id=1, notetype_id=42, fields={"Sentence": "one"}),
        NoteRecord(note_id=2, notetype_id=42, fields={"Sentence": "two"}),
        NoteRecord(note_id=3, notetype_id=42, fields={"Sentence": "three"}),
    ]
    monkeypatch.setattr(ci, "reviewer_neighbourhood_records", lambda *args: records)
    report = types.SimpleNamespace(
        flags_by_note={
            1: ("bold", "blank-definition"),
            2: (),
            3: ("definition-shell",),
        }
    )
    monkeypatch.setattr(ci, "detect_issues", lambda *args, **kwargs: report)
    cfg = {"deck_name": "Deck", "note_type_name": "Mining"}

    check = ci.reviewer_check("collection", cfg, 1)

    assert check.error is None
    assert check.scope == (1, 2, 3)
    assert check.self_flags == ("bold",)
    assert check.neighbour_flags == {3: ("definition-shell",)}


def test_reviewer_check_in_background_wires_the_quick_check(controller, monkeypatch):
    ci = controller
    _install_operations(monkeypatch)
    seen: dict = {}

    def check(col, cfg, note_id):
        seen.update(col=col, cfg=cfg, note_id=note_id)
        return "check"

    monkeypatch.setattr(ci, "reviewer_check", check)
    started = ci.reviewer_check_in_background(
        parent=object(),
        cfg={"deck_name": "Deck"},
        note_id=42,
        on_success=lambda result: None,
        on_failure=lambda exc: None,
    )
    assert started is True
    (op,) = _FakeQueryOp.instances
    assert op.ran is True
    assert op.op("collection") == "check"
    assert seen == {"col": "collection", "cfg": {"deck_name": "Deck"}, "note_id": 42}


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


def test_furigana_generator_masks_literal_brackets_around_engine(controller, monkeypatch):
    # Real card 1767467621713: the sentence carries literal bracketed
    # insertions. Japanese Support annotates kanji inside them, nesting
    # brackets and failing Q-D11, so a stale foreign ruby survived. The
    # generator must hide those spans from MeCab and restore them verbatim.
    ci = controller
    seen: list[str] = []

    class BracketMecab:
        def reading(self, text):
            seen.append(text)
            if "[" in text or "]" in text:
                return ""  # engine mangles literal spans -> rejected upstream
            return text

    monkeypatch.setattr(ci, "_japanese_support_mecab", lambda: BracketMecab())
    generate = ci.japanese_support_furigana_generator(_fake_col())
    sentence = "あなたの妻 [ハウワーゥ ]は、自由に食べ [、良いものを楽しみ ]なさい。"
    assert generate(sentence) == sentence
    assert len(seen) == 1
    assert "[" not in seen[0] and "]" not in seen[0]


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


# --- targeted loaders + bounded scoped reads (Q-C13/Q-P1 item 8) ----------

_FIELD_NAMES = [
    "Expression",
    "reading",
    "furigana",
    "Sentence",
    "Sentence (furigana)",
    "Sentence Audio",
    "Word Audio",
    "Pitch Accent",
    "Frequency",
    "Picture",
    "Source",
    "Translation",
    "Definition",
    "Extended definition",
    "Notes",
    "context",
    "Kanji Notes",
    "cloze-prefix",
    "cloze-body",
    "cloze-suffix",
]


def _row(
    note_id: int,
    fields: dict[str, str] | None = None,
    mid: int = 42,
    tags: str = "mining",
):
    fields = fields or {}
    values = [fields.get(name, "") for name in _FIELD_NAMES]
    return (note_id, mid, "\x1f".join(values), tags, 1)


class _ScopedCollection:
    """Fake collection answering between/like/in queries from canned rows."""

    def __init__(self, rows):
        self.rows = {r[0]: r for r in rows}
        self.calls: list[tuple[str, tuple]] = []
        self.decks = types.SimpleNamespace(id_for_name=lambda name: 7 if name == "Deck" else None)
        self.models = types.SimpleNamespace(
            id_for_name=lambda name: 42 if name == "Mining" else None,
            get=lambda mid: {"flds": [{"name": n} for n in _FIELD_NAMES]},
        )
        self.db = types.SimpleNamespace(execute=self._execute)

    def _execute(self, sql, *args):
        self.calls.append((sql, args))
        if "between" in sql:
            _did, mid, lo, hi = args
            return [r for r in self.rows.values() if mid == r[1] and lo <= r[0] <= hi]
        if "like" in sql:
            _did, mid, *patterns = args
            out = []
            for r in self.rows.values():
                if r[1] != mid:
                    continue
                for pattern in patterns:
                    needle = (
                        pattern[1:-1].replace("\\%", "%").replace("\\_", "_").replace("\\\\", "\\")
                    )
                    if needle in r[2]:
                        out.append(r)
                        break
            return out
        if " in (" in sql:
            return [self.rows[i] for i in args if i in self.rows]
        raise AssertionError(f"unexpected SQL: {sql}")


def test_records_by_ids_chunks_and_groups_by_note_type(controller):
    ci = controller
    rows = [_row(i, {"Expression": f"語{i}"}, mid=42 if i % 2 else 9) for i in range(1, 503)]
    col = _ScopedCollection(rows)
    progress: list[tuple[str, int, int]] = []
    records = ci.records_by_ids(
        col,
        list(range(1, 503)),
        progress=lambda label, done, total: progress.append((label, done, total)),
    )
    assert len(records) == 502
    assert len(col.calls) == 2  # 500 + 2 chunked IN queries
    assert progress[-1] == ("Reading selection", 502, 502)
    by_id = {r.note_id: r for r in records}
    assert by_id[7].get("Expression") == "語7"
    assert by_id[8].notetype_id == 9


def test_deck_records_matching_expressions_escapes_like(controller):
    ci = controller
    col = _ScopedCollection([_row(1, {"Expression": "引き%引"})])
    records = ci.deck_records_matching_expressions(col, "Deck", "Mining", ["引き%引"])
    assert [r.note_id for r in records] == [1]
    sql, args = col.calls[-1]
    assert "escape" in sql.lower()
    assert "%引き\\%引%" in args  # the % in the expression is escaped, not a wildcard
    assert ci.deck_records_matching_expressions(col, "NoDeck", "Mining", ["x"]) is None


def test_detect_preview_counts_excluded_and_missing(controller):
    ci = controller
    col = _ScopedCollection(
        [
            _row(1, {"Expression": "走る", "Pitch Accent": ""}),
            _row(2, {"Expression": "走る"}, mid=9),
        ]
    )
    cfg = {"note_type_name": "Mining", "word_fill_fields": ["Pitch Accent"]}
    preview = ci.detect_preview(col, cfg, [1, 2, 999])
    assert preview.error is None
    assert preview.report is not None
    assert preview.report.total == 1
    assert preview.excluded == 1
    assert preview.missing == 1
    assert "different note type" in preview.scope_label
    assert "empty-word-field" in preview.report.flags_by_note[1]


def test_detect_preview_lists_same_line_neighbours(controller):
    # Owner report 2026-12-15: the batch window must show which neighbour
    # cards Fix will also touch before the user presses it. Detection
    # loads the bounded window around the selection and runs the same
    # scope expansion solving uses; a far-away card sharing the audio
    # file is outside the window and never listed.
    ci = controller
    day_ms = 24 * 60 * 60 * 1000
    t = 1_700_000_000_000
    audio = "[sound:scene.mp3]"
    selected = _row(
        t,
        {
            "Expression": "折り入って",
            "Sentence": "彼は<b>折り入って</b>頼んだ。",
            "Sentence Audio": audio,
        },
    )
    neighbour = _row(
        t + 86_000,
        {
            "Expression": "後程",
            "Sentence": "彼は折り入って頼んだ。<b>後程</b>連絡する。",
            "Sentence Audio": audio,
        },
    )
    far = _row(
        t + 30 * day_ms,
        {
            "Expression": "別",
            "Sentence": "別の場面。",
            "Sentence Audio": audio,
        },
    )
    col = _ScopedCollection([selected, neighbour, far])
    cfg = {
        "deck_name": "Deck",
        "note_type_name": "Mining",
        "fix_neighbours": True,
        "window_days": 3,
    }
    preview = ci.detect_preview(col, cfg, [t])
    assert preview.error is None
    assert preview.neighbours == (t + 86_000,)
    assert preview.neighbour_records_by_id[t + 86_000].get("Expression") == "後程"
    # The neighbour is listed, not absorbed into the selected targets.
    assert set(preview.records_by_id) == {t}


def test_plan_preview_uses_bounded_reads_and_word_mate_fetch(controller):
    # Q-P1 item 8: a small selection reads time bands around it plus
    # targeted word-mate fetches — not the whole deck. The scene parent
    # sits inside the band; the word-mate (same word, mined 100 days
    # earlier) arrives via the Expression fetch; an unrelated ancient
    # note is never loaded.
    ci = controller
    day_ms = 24 * 60 * 60 * 1000
    t = 1_700_000_000_000
    target = _row(
        t,
        {
            "Expression": "走る",
            "reading": "はしる",
            "furigana": "走[はし]る",
            "Sentence": "彼は<b>走った</b>。",
            "Sentence (furigana)": "彼[かれ]は走[はし]った。",
            "Sentence Audio": "",
            "Pitch Accent": "",
            "Source": "asbplayer://blob",
            "Definition": "to run",
            "cloze-body": "走った",
        },
    )
    parent = _row(
        t + 60_000,
        {
            "Expression": "笑う",
            "reading": "わらう",
            "furigana": "笑[わら]う",
            "Sentence": "彼は<b>走った</b>。そして笑った。",
            "Sentence (furigana)": "彼[かれ]は走[はし]った。そして笑[わら]った。",
            "Sentence Audio": "[sound:scene.mp3]",
            "Source": "show - 01.mp4 (00:01:00)",
            "Definition": "to laugh",
            "cloze-body": "笑った",
        },
    )
    mate = _row(
        t - 100 * day_ms,
        {
            "Expression": "走る",
            "reading": "はしる",
            "furigana": "走[はし]る",
            "Sentence": "遠くの文です。",
            "Pitch Accent": "2",
            "Definition": "to run",
        },
    )
    unrelated = _row(t - 200 * day_ms, {"Expression": "見る", "Sentence": "別の文です。"})
    col = _ScopedCollection([target, parent, mate, unrelated])
    cfg = {
        "deck_name": "Deck",
        "note_type_name": "Mining",
        "window_days": 3,
        "word_fill_fields": ["Pitch Accent"],
        "definition_fields": ["Definition", "Extended definition"],
    }

    preview = ci.plan_preview(col, cfg, [t])

    assert preview.error is None
    assert preview.plan is not None
    writes = {(w.field, w.new_value) for w in preview.plan.writes if w.note_id == t}
    assert ("Pitch Accent", "2") in writes  # far word-mate fetched and used
    assert any(field == "Sentence Audio" for field, _value in writes)  # in-band parent
    assert t - 100 * day_ms in preview.records_by_id  # mate loaded
    assert t - 200 * day_ms not in preview.records_by_id  # unrelated ancient note not loaded
    sql_kinds = [sql for sql, _args in col.calls]
    assert any("between" in sql for sql in sql_kinds)
    assert any("like" in sql for sql in sql_kinds)


def test_detect_preview_flags_slice_candidate_in_batch_window(controller):
    # Owner report 2026-12-23 (card 1742216763802): the batch window said
    # no issues were detected because own-field detection cannot see the
    # cleaner layout in the longer same-scene card. The bounded preview
    # now flags that candidate for the selected card itself, even with
    # neighbour expansion unticked.
    ci = controller
    t = 1_700_000_000_000
    target_sentence = (
        "ど、どうか・・・\u3000いのちだけは、<br>おたすけ\u3000ください!!<br>"
        "もう\u3000<b>人びと</b>を\u3000くるしめる\u3000ことは<br>しないと\u3000ちかうか？"
    )
    target_ruby = (
        "ど、どうか・・・\u3000いのちだけは、<br>おたすけ\u3000ください!!<br>"
        "もう\u3000 人[ひと]びとを\u3000くるしめる\u3000ことは<br>しないと\u3000ちかうか？"
    )
    donor_sentence = (
        "（鬼）ど、どうか・・・\u3000いのちだけは、おたすけください!!<br>"
        "（桃太郎）もう人びとをくるしめることはしないとちかうか？<br>"
        "（鬼）ちかいます！<b>にどと</b>しません!!<br>（桃太郎）ほんとうだな？"
    )
    target = _row(
        t,
        {
            "Expression": "人びと",
            "reading": "ひとびと",
            "furigana": "人[ひと]びと",
            "Sentence": target_sentence,
            "Sentence (furigana)": target_ruby,
            "Sentence Audio": "[sound:short.mp3]",
            "Picture": '<img src="p.webp">',
            "Source": "Show S01E01.mp4 (7m43s)",
            "Definition": "people",
            "Extended definition": "people",
        },
    )
    donor = _row(
        t + 28_466,
        {
            "Expression": "二度と",
            "reading": "にどと",
            "furigana": "二度[にど]と",
            "Sentence": donor_sentence,
            "Sentence (furigana)": target_ruby,
            "Sentence Audio": "[sound:long.mp3]",
            "Picture": '<img src="p.webp">',
            "Source": "Show S01E01.mp4 (7m43s)",
            "Definition": "never again",
            "Extended definition": "never again",
        },
    )
    col = _ScopedCollection([target, donor])
    cfg = {
        "deck_name": "Deck",
        "note_type_name": "Mining",
        "fix_neighbours": False,
        "window_days": 3,
        "scene_replace_fields": ["Source", "Sentence"],
        "scene_fill_fields": ["Sentence Audio", "Picture", "Sentence (furigana)"],
        "word_fill_fields": [],
        "sentence_repair_rules": ["strip-arrows", "strip-nbsp", "normalize-parens"],
    }
    preview = ci.detect_preview(col, cfg, [t])
    assert preview.error is None
    assert preview.report is not None
    assert preview.report.flags_by_note[t] == ("slice-layout",)
    assert preview.report.cards_with_issues == 1
    assert preview.neighbours == ()
    assert set(preview.records_by_id) == {t}


def test_detect_preview_defaults_to_fixing_neighbours(controller):
    ci = controller
    t = 1_700_000_000_000
    audio = "[sound:scene.mp3]"
    selected = _row(
        t,
        {
            "Expression": "折り入って",
            "Sentence": "彼は<b>折り入って</b>頼んだ。",
            "Sentence Audio": audio,
        },
    )
    neighbour = _row(
        t + 86_000,
        {
            "Expression": "後程",
            "Sentence": "彼は折り入って頼んだ。<b>後程</b>連絡する。",
            "Sentence Audio": audio,
        },
    )
    col = _ScopedCollection([selected, neighbour])
    cfg = {
        "deck_name": "Deck",
        "note_type_name": "Mining",
        "batch_scene_propagation": False,
        "window_days": 3,
    }
    preview = ci.detect_preview(col, cfg, [t])
    assert preview.error is None
    assert preview.neighbours == (t + 86_000,)


def test_detect_preview_empty_selection_skips_bounded_window(controller):
    ci = controller
    col = _ScopedCollection([_row(1, {"Expression": "走る"})])
    cfg = {
        "deck_name": "Deck",
        "note_type_name": "Mining",
        "fix_neighbours": True,
        "window_days": 3,
    }
    preview = ci.detect_preview(col, cfg, [])
    assert preview.error is None
    assert preview.report is not None and preview.report.total == 0
    assert preview.neighbours == ()


class _ReferenceCollection:
    """The collection calls ``plan_preview`` makes for a record snapshot."""

    def __init__(self) -> None:
        self.models = types.SimpleNamespace(id_for_name=lambda name: 1)
        self.media = types.SimpleNamespace(dir=lambda: None, strip=lambda text: text)


def _scene_cfg(**overrides) -> dict:
    return {
        **SCENE_CFG,
        "deck_name": "Mining",
        "note_type_name": "Mining",
        "fix_neighbours": False,
        **overrides,
    }


def _far_reference() -> tuple[int, NoteRecord]:
    ref_id = CHILD.note_id - 619 * DAY_MS
    return ref_id, replace(PARENT, note_id=ref_id)


def test_plan_preview_named_reference_far_outside_window_fills(controller):
    ci = controller
    ref_id, ref = _far_reference()
    cfg = _scene_cfg()

    plain = ci.plan_preview(
        _ReferenceCollection(), cfg, scope_note_ids=[CHILD.note_id], records=[ref, CHILD]
    )
    assert plain.error is None
    assert not [
        w for w in plain.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id
    ]

    preview = ci.plan_preview(
        _ReferenceCollection(),
        cfg,
        scope_note_ids=[CHILD.note_id],
        records=[ref, CHILD],
        reference_note_ids=[ref_id],
    )
    assert preview.error is None
    assert preview.reference_note_ids == (ref_id,)
    assert preview.scope == (CHILD.note_id,)
    assert f"reference note {ref_id}" in preview.scope_label
    rows = [
        w for w in preview.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id
    ]
    assert rows
    assert all("explicit-reference" in w.badges for w in rows)


def test_plan_preview_rejects_missing_and_wrong_type_reference(controller):
    ci = controller
    missing = ci.plan_preview(
        _ReferenceCollection(),
        _scene_cfg(),
        scope_note_ids=[CHILD.note_id],
        records=[CHILD],
        reference_note_ids=[123],
    )
    assert missing.error and "not found" in missing.error

    ref_id, ref = _far_reference()
    wrong = replace(ref, notetype_id=2)
    preview = ci.plan_preview(
        _ReferenceCollection(),
        _scene_cfg(),
        scope_note_ids=[CHILD.note_id],
        records=[CHILD, wrong],
        reference_note_ids=[ref_id],
    )
    assert preview.error and "different note type" in preview.error


def test_plan_preview_rebuilds_sources_missing_scope_or_reference(controller):
    ci = controller
    ref_id, ref = _far_reference()
    cfg = _scene_cfg()

    # Caller-supplied cache lacks the selected target.
    ref_only = PreparedSources.build([ref], cfg)
    p1 = ci.plan_preview(
        _ReferenceCollection(),
        cfg,
        scope_note_ids=[CHILD.note_id],
        records=[ref, CHILD],
        sources=ref_only,
        reference_note_ids=[ref_id],
    )
    assert p1.error is None
    assert [w for w in p1.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id]

    # Caller-supplied cache lacks the named reference.
    scope_only = PreparedSources.build([CHILD], cfg)
    p2 = ci.plan_preview(
        _ReferenceCollection(),
        cfg,
        scope_note_ids=[CHILD.note_id],
        records=[ref, CHILD],
        sources=scope_only,
        reference_note_ids=[ref_id],
    )
    assert p2.error is None
    assert [w for w in p2.plan.writes if w.note_id == CHILD.note_id and w.source_note_id == ref_id]


def test_plan_preview_never_promotes_reference_to_target(controller):
    ci = controller
    ref = replace(PARENT, note_id=CHILD.note_id - 1_000)
    other = replace(PARENT, note_id=CHILD.note_id - 2_000)
    preview = ci.plan_preview(
        _ReferenceCollection(),
        _scene_cfg(fix_neighbours=True),
        scope_note_ids=[CHILD.note_id],
        records=[ref, other, CHILD],
        reference_note_ids=[ref.note_id],
    )
    assert preview.error is None
    assert ref.note_id not in preview.scope
    assert ref.note_id not in preview.neighbours
    assert other.note_id in preview.neighbours
    assert preview.scope == (CHILD.note_id, other.note_id)
    assert not [w for w in preview.plan.writes if w.note_id == ref.note_id]


def test_band_intervals_merge_near_roots_and_keep_far_mates_separate(controller):
    """Roots mined minutes apart merge into one band; a word-mate mined
    months later gets its own band — never one giant min-to-max span
    (owner report 2026-12-29: a 116-day scope read 172 days / 9,197 notes)."""
    ci = controller
    day = 24 * 60 * 60 * 1000
    root = 1_700_000_000_000
    mate = root + 60 * day
    margin = 6 * day

    merged = ci._band_intervals([root, root + 50_000, mate], margin)

    assert merged == [
        (root - margin, root + 50_000 + margin),
        (mate - margin, mate + margin),
    ]
    # Overlapping/adjacent intervals collapse too.
    assert ci._merge_intervals([(0, 10), (10, 20), (30, 40)]) == [(0, 20), (30, 40)]


def test_bounded_scope_records_reads_each_root_band_not_the_whole_span(controller, monkeypatch):
    """Two roots months apart read two small bands, never the span between
    them; a mate fetched by expression contributes its own band only."""
    ci = controller
    day = 24 * 60 * 60 * 1000
    root_a = 1_700_000_000_000
    root_b = root_a + 100 * day
    mate = root_a + 200 * day
    ranges: list[tuple[int, int]] = []

    card_a = NoteRecord(
        note_id=root_a, notetype_id=42, fields={"Expression": "強い", "Sentence": "強い"}
    )
    card_b = NoteRecord(
        note_id=root_b, notetype_id=42, fields={"Expression": "弱い", "Sentence": "弱い"}
    )
    card_mate = NoteRecord(
        note_id=mate, notetype_id=42, fields={"Expression": "強い", "Sentence": "強い"}
    )

    def between(col, deck_name, note_type_name, low, high):
        ranges.append((low, high))
        return [r for r in (card_a, card_b, card_mate) if low <= r.note_id <= high]

    def matching(col, deck_name, note_type_name, expressions):
        return [card_mate] if "強い" in expressions else []

    monkeypatch.setattr(ci, "deck_records_between", between)
    monkeypatch.setattr(ci, "deck_records_matching_expressions", matching)

    records = ci._bounded_scope_records(
        object(), {"window_days": 3}, "Deck", "Mining", [root_a, root_b]
    )

    margin = 6 * day
    # Two root bands plus (at most) one mate band; no span covering the gap.
    assert all(high - low <= 2 * margin for low, high in ranges)
    assert max(high - low for low, high in ranges) <= 12 * day
    assert {r.note_id for r in records} == {root_a, root_b, mate}


def test_mate_term_cap_boundaries(controller):
    ci = controller

    def make(n):
        return {f"t{i}" for i in range(n)}

    assert ci._within_mate_term_cap(set()) is False
    assert ci._within_mate_term_cap(make(1)) is True
    assert ci._within_mate_term_cap(make(300)) is True
    assert ci._within_mate_term_cap(make(301)) is False


def test_bounded_scope_records_far_duplicate_fetches_its_band_and_word_mates(
    controller, monkeypatch
):
    """A far word-duplicate's band brings its scene neighbour; that
    neighbour's own word-mate is fetched too (closure-aware fetch)."""
    ci = controller
    day = 24 * 60 * 60 * 1000
    root_id = 1_700_000_000_000
    dup_id = root_id + 60 * day
    neigh_id = dup_id + 1_000
    neigh_dup_id = neigh_id + 90 * day
    audio = "[sound:scene.mp3]"
    root = NoteRecord(
        note_id=root_id,
        notetype_id=42,
        fields={
            "Expression": "強く",
            "reading": "つよい",
            "furigana": "強[つよ]い",
            "Definition": "<div>強さが大きいさま。</div>",
        },
    )
    dup = NoteRecord(
        note_id=dup_id,
        notetype_id=42,
        fields={
            "Expression": "強い",
            "reading": "つよい",
            "furigana": "強[つよ]い",
            "Definition": "",
            "Sentence": "こんにちは",
            "Sentence Audio": audio,
        },
    )
    neighbour = NoteRecord(
        note_id=neigh_id,
        notetype_id=42,
        fields={
            "Expression": "別",
            "reading": "べつ",
            "Definition": "<div>別のもの。</div>",
            "Sentence": "こんにちは",
            "Sentence Audio": audio,
        },
    )
    neighbour_dup = NoteRecord(
        note_id=neigh_dup_id,
        notetype_id=42,
        fields={"Expression": "別", "reading": "べつ", "Definition": ""},
    )
    all_cards = [root, dup, neighbour, neighbour_dup]
    ranges: list[tuple[int, int]] = []
    term_calls: list[set[str]] = []

    def between(col, deck_name, note_type_name, low, high):
        ranges.append((low, high))
        return [r for r in all_cards if low <= r.note_id <= high]

    def matching(col, deck_name, note_type_name, expressions):
        terms = set(expressions)
        term_calls.append(terms)
        return [r for r in all_cards if r.get("Expression") in terms]

    monkeypatch.setattr(ci, "deck_records_between", between)
    monkeypatch.setattr(ci, "deck_records_matching_expressions", matching)

    records = ci._bounded_scope_records(
        object(),
        {"window_days": 3, "fix_neighbours": True, "batch_copy_definition": True},
        "Deck",
        "Mining",
        [root_id],
    )

    assert {r.note_id for r in records} == {root_id, dup_id, neigh_id, neigh_dup_id}
    assert any(low <= dup_id <= high for low, high in ranges)
    assert any("別" in terms for terms in term_calls)


def test_bounded_scope_records_interval_edges_are_covered(controller, monkeypatch):
    """A scope member exactly on a fetched band's edge needs no extra band
    read (``lo <= nid <= hi`` on both ends)."""
    ci = controller
    day = 24 * 60 * 60 * 1000
    root_id = 1_700_000_000_000
    margin = 6 * day
    lo_id, hi_id = root_id - margin, root_id + margin
    cards = [
        NoteRecord(
            note_id=root_id,
            notetype_id=42,
            fields={
                "Expression": "縁",
                "reading": "えん",
                "Definition": "<div>人と人を結ぶ力。</div>",
            },
        ),
        NoteRecord(
            note_id=lo_id,
            notetype_id=42,
            fields={"Expression": "縁", "reading": "えん", "Definition": ""},
        ),
        NoteRecord(
            note_id=hi_id,
            notetype_id=42,
            fields={"Expression": "縁", "reading": "えん", "Definition": ""},
        ),
    ]
    ranges: list[tuple[int, int]] = []

    def between(col, deck_name, note_type_name, low, high):
        ranges.append((low, high))
        return list(cards)

    monkeypatch.setattr(ci, "deck_records_between", between)
    monkeypatch.setattr(ci, "deck_records_matching_expressions", lambda *args: [])

    records = ci._bounded_scope_records(
        object(),
        {"window_days": 3, "fix_neighbours": True, "batch_copy_definition": True},
        "Deck",
        "Mining",
        [root_id],
    )

    assert {r.note_id for r in records} == {root_id, lo_id, hi_id}
    assert len(ranges) == 1


def test_fetch_growth_into_merges_targeted_bands_and_mates(controller, monkeypatch):
    ci = controller
    grown = list(range(1, 301))
    records = {
        nid: NoteRecord(
            note_id=nid,
            notetype_id=42,
            fields={"Expression": f"語{nid}", "reading": ""},
        )
        for nid in grown
    }
    extra = NoteRecord(note_id=999, notetype_id=42, fields={"Expression": "縁", "reading": "えん"})
    mate = NoteRecord(note_id=1000, notetype_id=42, fields={"Expression": "語1", "reading": ""})
    band_calls: list[tuple[str, str, list[tuple[int, int]]]] = []
    mate_calls: list[set[str]] = []

    def fake_bands(col, deck_name, note_type_name, intervals):
        band_calls.append((deck_name, note_type_name, list(intervals)))
        return [extra]

    def fake_mates(col, deck_name, note_type_name, expressions):
        mate_calls.append(set(expressions))
        return [mate]

    monkeypatch.setattr(ci, "_fetch_band_records", fake_bands)
    monkeypatch.setattr(ci, "deck_records_matching_expressions", fake_mates)

    ci._fetch_growth_into(
        object(),
        {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 3},
        grown,
        [5],
        records,
    )

    assert band_calls and band_calls[0][0] == "Deck"
    assert band_calls[0][1] == "Mining"
    assert 999 in records and 1000 in records
    assert len(mate_calls) == 1 and len(mate_calls[0]) == 300

    # No terms (empty grown scope) -> no mate query at all.
    mate_calls.clear()
    ci._fetch_growth_into(
        object(),
        {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 3},
        [],
        [],
        records,
    )
    assert mate_calls == []

    # None reads leave the snapshot as they were without raising.
    monkeypatch.setattr(ci, "_fetch_band_records", lambda *a, **k: None)
    monkeypatch.setattr(ci, "deck_records_matching_expressions", lambda *a, **k: None)
    before = set(records)
    ci._fetch_growth_into(
        object(),
        {"deck_name": "Deck", "note_type_name": "Mining", "window_days": 3},
        grown,
        [],
        records,
    )
    assert set(records) == before
