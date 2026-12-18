"""``python -m vea_design`` (run from ``design-system/``): generate or check theme artifacts.

Commands:
  generate [--check]  write (or verify) generated/vea-dark-<density>.qss
  contrast            print WCAG contrast for every declared token pair
  lint [PATH ...]     fail on hardcoded colors in theme code
  snapshot --out PNG  offscreen workspace snapshot (requires PySide6)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .contrast import check_contrast
from .hexlint import lint_paths
from .theme import DENSITIES, Theme

PACKAGE_DIR = Path(__file__).resolve().parent
DESIGN_ROOT = PACKAGE_DIR.parent
GENERATED_DIR = DESIGN_ROOT / "generated"


def generated_path(theme: Theme, density: str) -> Path:
    return GENERATED_DIR / f"{theme.name}-{density}.qss"


def stale_outputs(theme: Theme) -> list[Path]:
    stale = []
    for density in DENSITIES:
        path = generated_path(theme, density)
        if not path.is_file() or path.read_text(encoding="utf-8") != theme.qss(density):
            stale.append(path)
    return stale


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vea_design")
    sub = parser.add_subparsers(dest="command", required=True)
    generate = sub.add_parser("generate")
    generate.add_argument("--check", action="store_true", help="fail if generated QSS is out of date")
    sub.add_parser("contrast")
    lint = sub.add_parser("lint")
    lint.add_argument("paths", nargs="*", type=Path)
    snapshot = sub.add_parser("snapshot")
    snapshot.add_argument("--out", type=Path, required=True)
    snapshot.add_argument("--density", choices=DENSITIES, default="compact")
    snapshot.add_argument("--rail", choices=("expanded", "collapsed"), default="expanded")
    args = parser.parse_args(argv)

    theme = Theme.load()
    if args.command == "generate":
        if args.check:
            stale = stale_outputs(theme)
            for path in stale:
                print(f"stale generated QSS: {path.relative_to(DESIGN_ROOT).as_posix()}")
            print("generated QSS: " + ("FAIL" if stale else "PASS"))
            return 1 if stale else 0
        GENERATED_DIR.mkdir(exist_ok=True)
        for density in DENSITIES:
            path = generated_path(theme, density)
            path.write_text(theme.qss(density), encoding="utf-8", newline="\n")
            print(f"wrote {path.relative_to(DESIGN_ROOT).as_posix()}")
        return 0
    if args.command == "contrast":
        results = check_contrast(theme.tokens)
        for result in results:
            mark = "PASS" if result.passed else "FAIL"
            print(f"{mark} {result.ratio:5.2f} >= {result.minimum:.1f}  {result.foreground} on {result.background} ({result.group})")
        return 0 if all(result.passed for result in results) else 1
    if args.command == "snapshot":
        from .snapshot import render_snapshot

        print(f"wrote {render_snapshot(args.out, args.density, args.rail, theme)}")
        return 0
    violations = lint_paths(args.paths or [PACKAGE_DIR])
    for violation in violations:
        print(violation)
    print("hardcoded color lint: " + ("FAIL" if violations else "PASS"))
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
