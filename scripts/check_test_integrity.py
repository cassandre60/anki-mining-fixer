#!/usr/bin/env python3
"""Fail when a diff weakens the test suite or silences an analyzer.

Scans ``git diff -U0 BASE...HEAD`` and reports:
  - removed assertion-like lines in test files
  - removed test declarations in test files
  - added skip/xfail markers in test files
  - added lint/type suppressions in any file

This is a heuristic tripwire, not proof: a finding needs a human explanation
or a justified change in the protected gate files. It is deliberately noisy:
the PR author is expected to route intentional test removals through the
owner. Exit codes: 0 clean, 4 findings, 2 usage or git error.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass

TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|e2e|integration_test)/"
    r"|(^|/)test_[^/]*\.py$|_test\.py$|_spec\.py$|\.test\.|\.spec\.",
    re.IGNORECASE,
)
CODE_PATH = re.compile(
    r"\.(?:py|pyi|js|jsx|ts|tsx|sh|rs|go|java|kt|dart|swift|rb|c|cc|cpp|h|hpp)$",
    re.IGNORECASE,
)
ASSERT = re.compile(
    r"\b(assert\w*|expect\w*|should\w*|verify\w*|require\w*)\s*[(.\s]|\bassert\b",
    re.IGNORECASE,
)
CASE = re.compile(r"^\s*(?:async\s+)?def test_\w+")
SKIP = re.compile(r"pytest\.mark\.(?:skip|skipif|xfail)|@unittest\.skip|\b(?:skipif|xfail)\b")
SUPPRESS = re.compile(
    r"#\s*(?:noqa|type:\s*ignore|pyright:\s*ignore)|@ts-(?:ignore|expect-error)|"
    + "eslint"
    + "-disable"
)
HUNK = re.compile(r"\+(\d+)")
_E402_MARKER = "# " + "noqa: E402"


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    text: str


def _is_e402_import(text: str) -> bool:
    """E402 on an import line is a sys.path bootstrap, not a test weakening."""
    return text.lstrip().startswith(("from ", "import ")) and _E402_MARKER in text


def scan_diff(diff: str) -> list[Finding]:
    """Classify one ``git diff -U0`` stream into test-integrity findings."""
    findings: list[Finding] = []
    path: str | None = None
    line = 0
    for raw in diff.splitlines():
        if raw.startswith("--- "):
            candidate = raw[6:] if raw.startswith("--- a/") else None
            if candidate:
                path = candidate
            continue
        if raw.startswith("+++ "):
            candidate = raw[6:] if raw.startswith("+++ b/") else None
            if candidate:
                path = candidate
            continue
        if raw.startswith("@@"):
            match = HUNK.search(raw)
            line = int(match.group(1)) if match else 0
            continue
        if path is None:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            text = raw[1:]
            if TEST_PATH.search(path) and SKIP.search(text):
                findings.append(Finding(path, line, "added skip/ignore marker in test", text))
            elif CODE_PATH.search(path) and SUPPRESS.search(text) and not _is_e402_import(text):
                findings.append(Finding(path, line, "added suppression", text))
            line += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            text = raw[1:]
            if TEST_PATH.search(path):
                if ASSERT.search(text):
                    findings.append(Finding(path, line, "removed assertion-like line", text))
                elif CASE.search(text):
                    findings.append(Finding(path, line, "removed test declaration", text))
            line += 1
    return findings


def diff_against(base: str, head: str) -> str:
    result = subprocess.run(
        ["git", "diff", "-U0", "--no-color", "--no-renames", f"{base}...{head}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        raise SystemExit(2)
    return result.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)
    findings = scan_diff(diff_against(args.base, args.head))
    if not findings:
        print("no test-weakening patterns found")
        return 0
    print("Possible weakening (needs human judgement):")
    for finding in findings:
        print(f"  {finding.path}:{finding.line}: {finding.kind}: {finding.text[:110]}")
    print(
        "\nIf intentional, explain in the PR why the removed check is obsolete "
        "or where its coverage moved. Never weaken a check to make a gate pass."
    )
    return 4


if __name__ == "__main__":
    sys.exit(main())
