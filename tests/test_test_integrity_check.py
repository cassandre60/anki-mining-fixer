"""Tests for scripts/check_test_integrity.py's diff classifier."""

from __future__ import annotations

import importlib.util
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
