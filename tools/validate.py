from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


ROOT = Path(__file__).resolve().parents[1]
VALID_SCOPES = ("contracts", "engine", "js", "all")


@dataclass(frozen=True)
class ValidationStep:
    name: str
    command: tuple[str, ...]


def resolve_npm_executable() -> str:
    return shutil.which("npm") or "npm"


def steps_for_scope(
    scope: str,
    *,
    python_executable: str | None = None,
    npm_executable: str | None = None,
) -> list[ValidationStep]:
    """Return ordered validation steps for the requested scope."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"unsupported scope: {scope}")

    py = python_executable or sys.executable
    npm = npm_executable or resolve_npm_executable()

    contract_steps = [
        ValidationStep(
            name="Validate contract schemas and fixtures",
            command=(py, "tools/validate_contracts.py"),
        ),
        ValidationStep(
            name="Run Python contract and tool tests",
            command=(py, "-m", "unittest", "discover", "-s", "packages/python/tests", "-v"),
        ),
    ]
    engine_steps = [
        ValidationStep(
            name="Run media engine tests",
            command=(py, "-m", "pytest", "engine/tests", "-q"),
        ),
    ]
    js_steps = [
        ValidationStep(
            name="Run JavaScript tests",
            command=(npm, "test"),
        ),
    ]
    repo_hygiene_steps = [
        ValidationStep(
            name="Verify derived feature dashboard HTML sync",
            command=(py, "tools/generate_feature_dashboard.py", "--check"),
        ),
        ValidationStep(
            name="Check documentation links",
            command=(py, "tools/check_docs.py"),
        ),
        ValidationStep(
            name="Check homepage and demo site",
            command=(py, "tools/check_site.py"),
        ),
        ValidationStep(
            name="Check public repository hygiene",
            command=(py, "tools/check_public_hygiene.py"),
        ),
        ValidationStep(
            name="Check policy integrity",
            command=(py, "tools/check_policy_integrity.py"),
        ),
    ]

    if scope == "contracts":
        return contract_steps
    if scope == "engine":
        return engine_steps
    if scope == "js":
        return js_steps
    return [*contract_steps, *engine_steps, *js_steps, *repo_hygiene_steps]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run scoped or full local validation checks aligned with .github/workflows/validate.yml."
    )
    parser.add_argument(
        "--scope",
        choices=VALID_SCOPES,
        default="all",
        help="Validation scope to run (default: all).",
    )
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Run remaining steps even if a step fails, then exit non-zero.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print the commands that would run for the selected scope and exit.",
    )
    return parser


def run_steps(
    steps: Sequence[ValidationStep],
    *,
    cwd: Path = ROOT,
    continue_on_error: bool = False,
) -> int:
    results: list[tuple[str, str, float]] = []
    failed = False

    for step in steps:
        print(f"\n==> [{step.name}]")
        print(f"$ {' '.join(step.command)}")
        started = time.monotonic()
        completed = subprocess.run(step.command, cwd=cwd, check=False)
        elapsed = time.monotonic() - started

        if completed.returncode == 0:
            results.append((step.name, "PASS", elapsed))
        else:
            results.append((step.name, f"FAIL (exit {completed.returncode})", elapsed))
            failed = True
            if not continue_on_error:
                break

    print("\n=== Validation Summary ===")
    for name, status, elapsed in results:
        print(f"- {status} ({elapsed:.2f}s): {name}")

    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    steps = steps_for_scope(args.scope)

    if args.list:
        for step in steps:
            print(f"{step.name}: {' '.join(step.command)}")
        return 0

    return run_steps(steps, cwd=ROOT, continue_on_error=args.continue_on_error)


if __name__ == "__main__":
    raise SystemExit(main())
