"""Tests for scripts/check_mutation_gate.py's diff and mutant generators."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_mutation_gate.py"
_SPEC = importlib.util.spec_from_file_location("check_mutation_gate", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_CHECK = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _CHECK
_SPEC.loader.exec_module(_CHECK)


def test_parse_changed_lines_maps_hunks_to_new_lines():
    diff = (
        "--- a/mining_fixer/example.py\n"
        "+++ b/mining_fixer/example.py\n"
        "@@ -1,2 +1,3 @@\n"
        "@@ -10 +11,0 @@\n"
    )
    assert _CHECK.parse_changed_lines(diff) == {"mining_fixer/example.py": {1, 2, 3}}


def test_generate_mutants_only_on_changed_lines():
    source = "def f(a, b):\n    return a < b and a == 1\n"
    mutants = _CHECK.generate_mutants(source, "mining_fixer/example.py", {2})
    pairs = {(m.line, m.original, m.replacement) for m in mutants}
    assert pairs == {
        (2, "<", "<="),
        (2, "and", "or"),
        (2, "==", "!="),
    }
    assert _CHECK.generate_mutants(source, "mining_fixer/example.py", {1}) == []


def test_containment_mutation_keeps_valid_syntax_only():
    source = "def f(a, b):\n    if a in b:\n        return True\n"
    mutants = _CHECK.generate_mutants(source, "mining_fixer/example.py", {2})
    assert [(m.original, m.replacement) for m in mutants] == [("in", "not in")]
    loop = "for x in range(3):\n    pass\n"
    assert _CHECK.generate_mutants(loop, "mining_fixer/example.py", {1}) == []


def test_apply_mutant_changes_only_the_token_span():
    source = "def f(a, b):\n    return a <= b\n"
    mutant = _CHECK.generate_mutants(source, "mining_fixer/example.py", {2})[0]
    assert _CHECK._apply_mutant(source, mutant) == "def f(a, b):\n    return a < b\n"


def test_ratchet_accepts_the_baseline_and_rejects_growth():
    assert _CHECK.ratchet_failure(0, 0) is None
    assert _CHECK.ratchet_failure(1, 1) is None
    message = _CHECK.ratchet_failure(2, 1)
    assert message is not None and "ratchet" in message


def test_load_ratchet_reads_the_protected_limit(tmp_path: Path):
    path = tmp_path / "ratchet.json"
    path.write_text(json.dumps({"max_exemptions": 2}), encoding="utf-8")
    assert _CHECK.load_ratchet(path) == 2
    path.write_text(json.dumps({"max_exemptions": -1}), encoding="utf-8")
    try:
        _CHECK.load_ratchet(path)
    except SystemExit as exc:
        assert "non-negative" in str(exc)
    else:
        raise AssertionError("negative ratchet should fail")


def test_load_exemptions_requires_a_reason(tmp_path: Path):
    path = tmp_path / "exemptions.json"
    path.write_text(
        json.dumps(
            [
                {
                    "file": "mining_fixer/example.py",
                    "line": 2,
                    "original": "<",
                    "replacement": "<=",
                    "reason": "equivalent boundary",
                }
            ]
        ),
        encoding="utf-8",
    )
    assert _CHECK.load_exemptions(path) == {
        ("mining_fixer/example.py", 2, "<", "<="): "equivalent boundary"
    }
    path.write_text(json.dumps([{"file": "x", "line": 1, "original": "<", "replacement": "<="}]))
    try:
        _CHECK.load_exemptions(path)
    except SystemExit as exc:
        assert "reason" in str(exc)
    else:
        raise AssertionError("missing reason should fail")
