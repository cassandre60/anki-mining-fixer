#!/usr/bin/env python3
"""Choose focused fast tests for the diff-scoped mutation gate.

The mutation gate runs the test command once per mutant, so running the whole
suite on large diffs is needlessly slow. Map each changed pure-core module to
the fast test files that cover it; when a changed file is unknown, fall back to
the full suite so the gate never silently loses coverage.
"""

from __future__ import annotations

import subprocess
import sys

MODULE_TESTS = {
    "mining_fixer/normalize.py": [
        "tests/test_normalize.py",
        "tests/test_plan.py",
    ],
    "mining_fixer/matching.py": [
        "tests/test_matching.py",
        "tests/test_plan.py",
    ],
    "mining_fixer/plan.py": [
        "tests/test_plan.py",
        "tests/test_real_cards.py",
    ],
    "mining_fixer/report.py": ["tests/test_report_summary.py"],
    "mining_fixer/batch.py": ["tests/test_batch.py"],
    "mining_fixer/applier.py": [
        "tests/test_applier.py",
        "tests/test_invariants.py",
        "tests/test_apply_fixpoint.py",
    ],
    "mining_fixer/fieldconfig.py": ["tests/test_fieldconfig.py"],
    "mining_fixer/replan.py": ["tests/test_replan.py"],
    "mining_fixer/reviewer_status.py": ["tests/test_reviewer_status.py"],
    "mining_fixer/settings_model.py": ["tests/test_settings_model.py"],
}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: mutation_test_command.py <base-ref>", file=sys.stderr)
        return 2
    result = subprocess.run(
        ["git", "diff", "--name-only", f"{argv[1]}...HEAD", "--", "mining_fixer"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print("python -m pytest -q -x")
        return 0
    changed = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    tests: set[str] = set()
    for path in changed:
        mapped = MODULE_TESTS.get(path)
        if mapped is None:
            print("python -m pytest -q -x")
            return 0
        tests.update(mapped)
    if not tests:
        print("python -m pytest -q -x")
        return 0
    # test_addon_load.py purges and re-imports the add-on package; existing
    # test_plan ordering relies on it running first.
    ordered = ["tests/test_addon_load.py", *sorted(tests - {"tests/test_addon_load.py"})]
    print("python -m pytest -q -x " + " ".join(ordered))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
