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
owner — either by restructuring the diff so the old checks stay, or by an
entry in ``.gates/test-integrity-exemptions.json`` naming the removed test,
a replacement test that exists in the tree and the reason the old checks
are obsolete. Exit codes: 0 clean, 4 findings, 2 usage or git error.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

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
CASE_NAME = re.compile(r"\bdef\s+(test_\w+)\s*\(")
SKIP = re.compile(r"pytest\.mark\.(?:skip|skipif|xfail)|@unittest\.skip|\b(?:skipif|xfail)\b")
SUPPRESS = re.compile(
    r"#\s*(?:noqa|type:\s*ignore|pyright:\s*ignore)|@ts-(?:ignore|expect-error)|"
    + "eslint"
    + "-disable"
)
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$")
_E402_MARKER = "# " + "noqa: E402"
DEFAULT_EXEMPTIONS = ".gates/test-integrity-exemptions.json"


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    text: str
    test: str | None = None


@dataclass(frozen=True)
class Exemption:
    file: str
    test: str
    reason: str
    replacement: str


def _is_e402_import(text: str) -> bool:
    """E402 on an import line is a sys.path bootstrap, not a test weakening."""
    return text.lstrip().startswith(("from ", "import ")) and _E402_MARKER in text


def scan_diff(diff: str) -> list[Finding]:
    """Classify one ``git diff -U0`` stream into test-integrity findings."""
    findings: list[Finding] = []
    path: str | None = None
    line = 0
    removed_test: str | None = None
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
            removed_test = None
            context_match = CASE_NAME.search(match.group(2)) if match else None
            if context_match:
                removed_test = context_match.group(1)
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
                    findings.append(
                        Finding(path, line, "removed assertion-like line", text, removed_test)
                    )
                elif CASE.search(text):
                    name_match = CASE_NAME.search(text)
                    removed_test = name_match.group(1) if name_match else None
                    findings.append(
                        Finding(path, line, "removed test declaration", text, removed_test)
                    )
            line += 1
    return findings


def load_exemptions(path: str | Path) -> list[Exemption]:
    """Load the owner-reviewed ledger; every replacement must exist today."""
    ledger_path = Path(path)
    if not ledger_path.is_file():
        return []
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read exemptions ledger {ledger_path}: {exc}") from exc
    if not isinstance(data, list):
        raise ValueError(f"{ledger_path}: expected a JSON list of entries")
    exemptions: list[Exemption] = []
    seen: set[tuple[str, str]] = set()
    for raw in data:
        if not isinstance(raw, dict):
            raise ValueError(f"{ledger_path}: each entry must be an object")
        fields = {}
        for key in ("file", "test", "reason", "replacement"):
            value = raw.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{ledger_path}: entry missing non-empty {key!r}")
            fields[key] = value.strip()
        key = (fields["file"], fields["test"])
        if key in seen:
            raise ValueError(f"{ledger_path}: duplicate entry for {key}")
        seen.add(key)
        source_path = Path(fields["file"])
        if not source_path.is_file():
            raise ValueError(f"{ledger_path}: unknown test file {fields['file']!r}")
        source = source_path.read_text(encoding="utf-8")
        if not re.search(rf"^\s*def {re.escape(fields['replacement'])}\(", source, re.M):
            raise ValueError(
                f"{ledger_path}: replacement test {fields['replacement']!r} "
                f"is not in {fields['file']!r}"
            )
        exemptions.append(Exemption(**fields))
    return exemptions


def apply_exemptions(
    findings: list[Finding], exemptions: list[Exemption]
) -> tuple[list[Finding], list[Exemption]]:
    """Suppress findings tied to a removed test named in the ledger.

    Suppression requires the diff to actually remove that test declaration;
    assertion-line removals from a test that still exists are never waived.
    """
    if not exemptions:
        return findings, []
    by_key = {(entry.file, entry.test): entry for entry in exemptions}
    removed_decls = {
        (finding.path, finding.test)
        for finding in findings
        if finding.kind == "removed test declaration" and finding.test
    }
    remaining: list[Finding] = []
    used: dict[tuple[str, str], Exemption] = {}
    for finding in findings:
        key = (finding.path, finding.test) if finding.test else None
        if key is not None and key in by_key and key in removed_decls:
            used[key] = by_key[key]
            continue
        remaining.append(finding)
    return remaining, list(used.values())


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
    parser.add_argument("--exemptions", default=DEFAULT_EXEMPTIONS)
    args = parser.parse_args(argv)
    try:
        exemptions = load_exemptions(args.exemptions)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    findings, used = apply_exemptions(scan_diff(diff_against(args.base, args.head)), exemptions)
    if not findings:
        print("no test-weakening patterns found")
        for entry in sorted(used, key=lambda item: item.test):
            print(
                f"  exempted removed test {entry.file}::{entry.test} "
                f"(coverage moved to {entry.replacement}) — {entry.reason}"
            )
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
