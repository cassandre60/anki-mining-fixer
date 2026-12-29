"""Tests for scripts/check_test_integrity.py's diff classifier."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_test_integrity.py"
_SPEC = importlib.util.spec_from_file_location("test_integrity_check", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_CHECK = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _CHECK
_SPEC.loader.exec_module(_CHECK)


def test_removed_assertion_is_reported():
    diff = """--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,2 +1,1 @@
 def test_x():
-    assert value == 1
"""
    findings = _CHECK.scan_diff(diff)
    assert [(f.path, f.kind) for f in findings] == [
        ("tests/test_x.py", "removed assertion-like line")
    ]


def test_removed_test_declaration_is_reported():
    diff = """--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,1 +0,0 @@
-def test_removed():
"""
    findings = _CHECK.scan_diff(diff)
    assert [f.kind for f in findings] == ["removed test declaration"]


def test_added_skip_and_suppression_are_reported():
    # Build the markers at runtime so this test file's own diff never carries
    # the literal patterns the gate looks for.
    diff = (
        "--- a/tests/test_x.py\n"
        "+++ b/tests/test_x.py\n"
        "@@ -1,1 +1,2 @@\n"
        "+@pytest.mark." + 'skip(reason="broken")\n'
        "+# " + "noqa: F401\n"
        " def test_x():\n"
    )
    findings = _CHECK.scan_diff(diff)
    assert [f.kind for f in findings] == [
        "added skip/ignore marker in test",
        "added suppression",
    ]


def test_added_test_is_clean():
    diff = """--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,1 +1,2 @@
 def test_x():
+    assert value == 2
"""
    assert _CHECK.scan_diff(diff) == []


def test_non_test_file_suppression_is_reported():
    diff = (
        "--- a/mining_fixer/example.py\n"
        "+++ b/mining_fixer/example.py\n"
        "@@ -1,1 +1,2 @@\n"
        " def example():\n"
        "+    return 1  # type: " + "ignore\n"
    )
    findings = _CHECK.scan_diff(diff)
    assert [(f.path, f.kind) for f in findings] == [
        ("mining_fixer/example.py", "added suppression")
    ]


def test_e402_import_suppression_is_a_bootstrap_not_a_weakening():
    diff = (
        "--- a/scripts/example.py\n"
        "+++ b/scripts/example.py\n"
        "@@ -1,1 +1,2 @@\n"
        " sys.path.insert(0, root)\n"
        "+from mining_fixer.plan import build_plan  # " + "noqa: E402\n"
    )
    assert _CHECK.scan_diff(diff) == []


def test_markdown_mentioning_a_suppression_is_not_code():
    diff = (
        "--- a/TEST_STRATEGY.md\n"
        "+++ b/TEST_STRATEGY.md\n"
        "@@ -1,1 +1,2 @@\n"
        " explanation\n"
        "+- never write `# " + "noqa` in production code\n"
    )
    assert _CHECK.scan_diff(diff) == []


def _removed_test_diff():
    return """--- a/tests/test_test_integrity_check.py
+++ b/tests/test_test_integrity_check.py
@@ -10,2 +10,0 @@
-def test_removed_thing():
-    assert value == 1
"""


def test_exemption_ledger_requires_an_existing_replacement_test(tmp_path):
    findings = _CHECK.scan_diff(_removed_test_diff())
    assert [f.test for f in findings] == ["test_removed_thing", "test_removed_thing"]

    ledger = tmp_path / "exemptions.json"
    ledger.write_text(
        json.dumps(
            [
                {
                    "file": "tests/test_test_integrity_check.py",
                    "test": "test_removed_thing",
                    "reason": "obsolete with its production path",
                    "replacement": "test_added_test_is_clean",
                }
            ]
        ),
        encoding="utf-8",
    )
    exemptions = _CHECK.load_exemptions(ledger)
    remaining, used = _CHECK.apply_exemptions(findings, exemptions)
    assert remaining == []
    assert [entry.test for entry in used] == ["test_removed_thing"]

    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps(
            [
                {
                    "file": "tests/test_test_integrity_check.py",
                    "test": "test_removed_thing",
                    "reason": "obsolete",
                    "replacement": "test_does_not_exist",
                }
            ]
        ),
        encoding="utf-8",
    )
    try:
        _CHECK.load_exemptions(bad)
    except ValueError as exc:
        assert "replacement test" in str(exc)
    else:
        raise AssertionError("a ledger entry with no replacement test must be rejected")


def test_exemption_only_waives_findings_of_a_removed_declaration(tmp_path):
    # Assertions removed from a test that still exists are never waived.
    diff = """--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,2 +1,1 @@
 def test_x():
-    assert value == 1
"""
    findings = _CHECK.scan_diff(diff)
    ledger = tmp_path / "exemptions.json"
    ledger.write_text(
        json.dumps(
            [
                {
                    "file": "tests/test_x.py",
                    "test": "test_x",
                    "reason": "not actually removed",
                    "replacement": "test_added_test_is_clean",
                }
            ]
        ),
        encoding="utf-8",
    )
    # Replacement must live in the ledger entry's file; write a temp test file.
    fake = tmp_path / "test_x.py"
    fake.write_text("def test_replacement():\n    assert True\n", encoding="utf-8")
    ledger.write_text(
        json.dumps(
            [
                {
                    "file": str(fake),
                    "test": "test_x",
                    "reason": "not actually removed",
                    "replacement": "test_replacement",
                }
            ]
        ),
        encoding="utf-8",
    )
    remaining, used = _CHECK.apply_exemptions(findings, _CHECK.load_exemptions(ledger))
    assert [f.kind for f in remaining] == ["removed assertion-like line"]
    assert used == []
