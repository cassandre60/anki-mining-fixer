"""Frozen-snapshot form of the scene audit (class F/G) without Anki."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from test_golden_scene import CFG as GOLDEN_CFG
from test_golden_scene import CHILD as GOLDEN_CHILD
from test_golden_scene import PARENT as GOLDEN_PARENT

from scripts.scene_audit import (
    _audit_fixture,
    _fragment_under_shared_audio,
    _records_from_fixture,
    fixpoint_records,
    residual_rows,
)

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "real_cards.json.gz"
CFG = json.loads((REPO / "mining_fixer" / "config.json").read_text(encoding="utf-8"))
with gzip.open(FIXTURE, "rt", encoding="utf-8") as _fh:
    FIXTURE_FIELD_ORDER = json.load(_fh)["field_order"]


def test_fixture_loader_dedupes_and_keeps_the_declared_field_order():
    records = _records_from_fixture(FIXTURE)
    assert records
    ids = [record.note_id for record in records]
    assert len(ids) == len(set(ids))
    assert all(set(record.fields) == set(FIXTURE_FIELD_ORDER) for record in records)


def test_frozen_snapshot_reaches_fixpoint_with_no_residual_or_abandoned_fragment():
    records = _records_from_fixture(FIXTURE)
    scope = [record.note_id for record in records]
    fixed = fixpoint_records(records, CFG, scope, max_passes=6)
    assert not residual_rows(fixed, CFG, scope)
    fields = {record.note_id: dict(record.fields) for record in fixed}
    assert _fragment_under_shared_audio(scope, fields) == {}


def test_fixture_entry_point_is_clean():
    assert _audit_fixture(FIXTURE, CFG, max_passes=6) == 0


def test_golden_scene_reaches_fixpoint_with_no_residual_or_abandoned_fragment():
    records = [GOLDEN_PARENT, GOLDEN_CHILD]
    scope = [GOLDEN_CHILD.note_id]
    fixed = fixpoint_records(records, GOLDEN_CFG, scope, max_passes=6)
    assert not residual_rows(fixed, GOLDEN_CFG, scope)
    fields = {record.note_id: dict(record.fields) for record in fixed}
    assert _fragment_under_shared_audio(scope, fields) == {}
