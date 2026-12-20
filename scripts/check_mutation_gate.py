#!/usr/bin/env python3
"""Diff-scoped mutation gate for changed ``mining_fixer`` lines.

Generates small token-level mutants only on lines added or changed in the
diff (comparison, boolean, arithmetic, and identity/containment operators),
runs the fast test command for each mutant, and fails when a mutant survives
without an explicit exemption.

Equivalent mutants are allowed only through ``.gates/mutation-exemptions.json``
(protected by CODEOWNERS), with a written reason per entry. This is a focused
tripwire, not a full mutation score: it keeps changed core lines honest without
mutating the whole codebase on every PR.

Exit codes: 0 clean, 1 surviving mutants, 2 usage/setup/baseline/invalid mutant.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
from dataclasses import dataclass
from pathlib import Path

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
TOKEN_MUTATIONS: dict[str, tuple[str, ...]] = {
    "==": ("!=",),
    "!=": ("==",),
    "<": ("<=",),
    "<=": ("<",),
    ">": (">=",),
    ">=": (">",),
    "+": ("-",),
    "-": ("+",),
    "and": ("or",),
    "or": ("and",),
    "in": ("not in",),
    "is": ("is not",),
    "True": ("False",),
    "False": ("True",),
}
DEFAULT_EXEMPTIONS = Path(".gates/mutation-exemptions.json")
DEFAULT_RATCHET = Path(".gates/mutation-ratchet.json")


@dataclass(frozen=True)
class Mutant:
    path: str
    line: int
    col_start: int
    col_end: int
    original: str
    replacement: str

    @property
    def key(self) -> tuple[str, int, str, str]:
        return (self.path, self.line, self.original, self.replacement)


def parse_changed_lines(diff: str) -> dict[str, set[int]]:
    """Map each changed file to the new-file line numbers added/changed."""
    changed: dict[str, set[int]] = {}
    path: str | None = None
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            candidate = raw[6:] if raw.startswith("+++ b/") else None
            path = candidate
            continue
        if raw.startswith("@@") and path is not None:
            match = HUNK.match(raw)
            if match is None:
                continue
            start = int(match.group(1))
            count = int(match.group(2) or "1")
            if count:
                changed.setdefault(path, set()).update(range(start, start + count))
    return changed


def python_targets(paths: list[str]) -> list[str]:
    """Expand file/directory arguments to sorted Python file paths."""
    targets: set[str] = set()
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            targets.update(item.as_posix() for item in path.rglob("*.py"))
        elif path.is_file() and path.suffix == ".py":
            targets.add(path.as_posix())
        else:
            raise SystemExit(f"error: no Python target at {raw}")
    return sorted(targets)


def all_lines_for(targets: list[str]) -> dict[str, set[int]]:
    """Every line of each target file (for the nightly full-file run)."""
    result: dict[str, set[int]] = {}
    for target in targets:
        text = Path(target).read_text(encoding="utf-8")
        result[target] = set(range(1, len(text.splitlines()) + 1))
    return result


def changed_lines(base: str, head: str, paths: list[str]) -> dict[str, set[int]]:
    result = subprocess.run(
        ["git", "diff", "-U0", "--no-color", "--no-renames", f"{base}...{head}", "--", *paths],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        raise SystemExit(2)
    return parse_changed_lines(result.stdout)


def _valid_source(source: str) -> bool:
    try:
        ast.parse(source)
    except SyntaxError:
        return False
    return True


def _apply_mutant(source: str, mutant: Mutant) -> str:
    lines = source.splitlines(keepends=True)
    index = mutant.line - 1
    line = lines[index]
    lines[index] = line[: mutant.col_start] + mutant.replacement + line[mutant.col_end :]
    return "".join(lines)


def generate_mutants(source: str, path: str, lines: set[int]) -> list[Mutant]:
    """Generate valid token-level mutants on the changed line numbers."""
    mutants: list[Mutant] = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return []
    for token in tokens:
        line_no = token.start[0]
        if line_no not in lines:
            continue
        replacements = TOKEN_MUTATIONS.get(token.string)
        if not replacements:
            continue
        for replacement in replacements:
            candidate = Mutant(
                path=path,
                line=line_no,
                col_start=token.start[1],
                col_end=token.end[1],
                original=token.string,
                replacement=replacement,
            )
            if _valid_source(_apply_mutant(source, candidate)):
                mutants.append(candidate)
    return mutants


def load_exemptions(path: Path) -> dict[tuple[str, int, str, str], str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error: {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise SystemExit(f"error: {path} must contain a JSON list")
    exemptions: dict[tuple[str, int, str, str], str] = {}
    for item in data:
        if not isinstance(item, dict):
            raise SystemExit(f"error: invalid exemption entry in {path}: {item!r}")
        try:
            key = (
                str(item["file"]),
                int(item["line"]),
                str(item["original"]),
                str(item["replacement"]),
            )
            reason = str(item["reason"]).strip()
        except (KeyError, TypeError, ValueError) as exc:
            raise SystemExit(f"error: invalid exemption entry in {path}: {item!r} ({exc})") from exc
        if not reason:
            raise SystemExit(f"error: exemption needs a reason: {item!r}")
        exemptions[key] = reason
    return exemptions


def load_ratchet(path: Path) -> int:
    """Load the protected maximum number of mutation exemptions."""
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error: {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"error: {path} must contain a JSON object")
    value = data.get("max_exemptions")
    if not isinstance(value, int) or value < 0:
        raise SystemExit(f"error: {path} needs a non-negative integer max_exemptions")
    return value


def ratchet_failure(exemption_count: int, max_exemptions: int) -> str | None:
    """Return a failure message when the exemption list has grown."""
    if exemption_count <= max_exemptions:
        return None
    return (
        f"mutation exemptions grew to {exemption_count} (ratchet {max_exemptions}); "
        "justify the addition by updating the protected mutation-ratchet.json"
    )


def _run(command: str, timeout: int) -> int:
    # A mutant and its restored source often have the same size and mtime
    # second; a cached .pyc would let a later test run load the wrong
    # bytecode. Give every invocation a fresh bytecode prefix and forbid
    # writing bytecode.
    with tempfile.TemporaryDirectory(prefix="mutation-pyc-") as cache_dir:
        env = {
            **os.environ,
            "PYTHONPYCACHEPREFIX": cache_dir,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return 1  # a hang is a detected mutant
    return result.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="base revision for diff-scoped mode")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument(
        "--all-lines",
        action="store_true",
        help="mutate every line of --paths (nightly baseline) instead of only diff lines",
    )
    parser.add_argument("--paths", nargs="+", default=["mining_fixer"])
    parser.add_argument("--test-cmd", default=f"{sys.executable} -m pytest -q -x")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--exemptions", type=Path, default=DEFAULT_EXEMPTIONS)
    parser.add_argument("--ratchet", type=Path, default=DEFAULT_RATCHET)
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="print survivors but exit 0 (nightly baseline before it becomes a gate)",
    )
    args = parser.parse_args(argv)
    if not args.all_lines and not args.base:
        parser.error("--base is required unless --all-lines is set")

    exemptions = load_exemptions(args.exemptions)
    ratchet_error = ratchet_failure(len(exemptions), load_ratchet(args.ratchet))
    if ratchet_error is not None:
        print(f"error: {ratchet_error}", file=sys.stderr)
        return 2
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", *args.paths],
        capture_output=True,
        text=True,
        check=False,
    )
    if dirty.returncode != 0 or dirty.stdout.strip():
        print(
            "error: mutation gate requires a clean working tree for its paths; "
            "commit or stash changes first",
            file=sys.stderr,
        )
        return 2
    diff = (
        all_lines_for(python_targets(args.paths))
        if args.all_lines
        else changed_lines(args.base, args.head, args.paths)
    )
    mutants: list[Mutant] = []
    for path, lines in sorted(diff.items()):
        if not path.endswith(".py") or not lines:
            continue
        source = Path(path).read_text(encoding="utf-8")
        mutants.extend(generate_mutants(source, path, lines))

    if not mutants:
        print("mutation gate: no changed core lines to mutate")
        return 0

    baseline = _run(args.test_cmd, args.timeout)
    if baseline != 0:
        print("error: baseline tests must pass before mutation", file=sys.stderr)
        return 2

    killed = 0
    survivors: list[Mutant] = []
    exempted: list[tuple[Mutant, str]] = []
    invalid: list[Mutant] = []
    for mutant in mutants:
        path = Path(mutant.path)
        original_source = path.read_text(encoding="utf-8")
        if not original_source:
            invalid.append(mutant)
            continue
        try:
            mutated_source = _apply_mutant(original_source, mutant)
            if not _valid_source(mutated_source):
                invalid.append(mutant)
                continue
            path.write_text(mutated_source, encoding="utf-8")
            result = _run(args.test_cmd, args.timeout)
        finally:
            path.write_text(original_source, encoding="utf-8")
        label = f"{mutant.path}:{mutant.line} {mutant.original!r} -> {mutant.replacement!r}"
        if result != 0:
            killed += 1
            print(f"killed   {label}")
        elif mutant.key in exemptions:
            exempted.append((mutant, exemptions[mutant.key]))
            print(f"exempt   {label}: {exemptions[mutant.key]}")
        else:
            survivors.append(mutant)
            print(f"SURVIVED {label}")

    total = killed + len(survivors)
    print(
        f"mutation gate: killed {killed}/{total} on changed lines; "
        f"exempt {len(exempted)}; invalid {len(invalid)}"
    )
    if invalid:
        for mutant in invalid:
            print(f"  invalid mutant: {mutant}", file=sys.stderr)
        return 2
    if survivors:
        print(
            "Add a test that kills each survivor, or justify an equivalent mutant "
            f"in {args.exemptions}.",
            file=sys.stderr,
        )
        return 0 if args.report_only else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
