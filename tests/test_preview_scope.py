"""Scopes that grow past the selection: same-line neighbours and word duplicates.

``collection_io`` imports ``aqt``, so it is imported behind a stub. The preview
is built from an explicit record snapshot, so no Anki, Qt or collection is
started; the fake collection only answers the model lookup and media folder.
"""

from __future__ import annotations

import importlib
import sys
import types
from typing import Any

import pytest

from mining_fixer.matching import NoteRecord

DEFINITION = (
    "人と人を結ぶ、人力を超えた不思議な力。"
    '<div>「こうなったのも何かの<span style="font-weight: bold;">━</span>」</div>'
)

CFG = {
    "deck_name": "Mining",
    "note_type_name": "Mining",
    "window_days": 3,
    "fix_neighbours": True,
}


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


class _Collection:
    """The collection calls ``plan_preview`` makes for a record snapshot."""

    def __init__(self) -> None:
        self.models = types.SimpleNamespace(id_for_name=lambda name: 1)
        self.media = types.SimpleNamespace(dir=lambda: None, strip=lambda text: text)


def _card(note_id: int, definition: str) -> NoteRecord:
    return NoteRecord(
        note_id=note_id,
        notetype_id=1,
        fields={
            "Expression": "縁",
            "reading": "えん",
            "Definition": definition,
            # Japanese, like the newest donor's gloss, so that gloss can
            # prove it adds content beyond it (script-aware gate, Q-D18);
            # the field itself is never written.
            "Extended definition": "<div>別の拡張定義</div>",
            "Sentence": "",
            "Source": "",
        },
    )


def _records() -> list[NoteRecord]:
    return [
        _card(1_728_590_093_237, "<div>older gloss</div>"),
        _card(1_758_826_213_607, DEFINITION),
        _card(1_796_829_009_791, ""),
    ]


def test_selecting_a_duplicate_adds_the_empty_definition_card(controller):
    ci = controller
    records = _records()
    donor = records[1]
    target = records[2]

    preview = ci.plan_preview(_Collection(), CFG, scope_note_ids=[donor.note_id], records=records)

    assert preview.error is None
    assert preview.word_duplicates == (target.note_id,)
    assert preview.scope == (donor.note_id, target.note_id)
    assert "same-word duplicate(s) added" in preview.scope_label
    rows = [w for w in preview.plan.writes if w.note_id == target.note_id]
    assert [(w.field, w.new_value) for w in rows] == [("Definition", DEFINITION)]
    assert rows[0].source_note_id == donor.note_id
    assert "word-duplicate" in rows[0].badges
    # The donor itself is never written, and the target did not need selecting.
    assert not [w for w in preview.plan.writes if w.note_id == donor.note_id]
    assert not [w for w in preview.plan.writes if w.field == "Extended definition"]


def test_the_duplicate_scope_does_not_depend_on_scene_neighbours(controller):
    ci = controller
    records = _records()
    donor = records[1]
    target = records[2]

    preview = ci.plan_preview(
        _Collection(),
        {**CFG, "fix_neighbours": False},
        scope_note_ids=[donor.note_id],
        records=records,
    )

    assert preview.neighbours == ()
    assert preview.word_duplicates == (target.note_id,)
    assert [w.note_id for w in preview.plan.writes if w.field == "Definition"] == [target.note_id]


def test_plan_preview_honours_expand_definition_duplicates_off(controller):
    # The flag itself still works for callers that pass it; the Reviewer
    # caller no longer does (owner decision 2026-12-16, Q-D18 — pinned in
    # tests/test_background_plan.py).
    ci = controller
    records = _records()
    donor = records[1]
    target = records[2]

    preview = ci.plan_preview(
        _Collection(),
        CFG,
        scope_note_ids=[donor.note_id],
        records=records,
        expand_definition_duplicates=False,
    )

    assert preview.word_duplicates == ()
    assert preview.scope == (donor.note_id,)
    assert "same-word duplicate" not in preview.scope_label
    assert not [w for w in preview.plan.writes if w.note_id == target.note_id]
