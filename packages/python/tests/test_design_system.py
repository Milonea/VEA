"""Tests for design-system/: tokens, WCAG contrast, Theme/QSS/QPalette generation, hex lint."""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import unittest
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
DESIGN_ROOT = REPOSITORY_ROOT / "design-system"
sys.path.insert(0, str(DESIGN_ROOT))

from vea_design import (  # noqa: E402
    PALETTE_ROLES,
    Theme,
    TokenError,
    build_qpalette,
    check_contrast,
    contrast_ratio,
    lint_paths,
    lint_text,
    load_tokens,
    validate_tokens,
)
from vea_design.__main__ import stale_outputs  # noqa: E402
from vea_design.theme import DENSITIES  # noqa: E402

try:  # PySide6 is optional and not a repository dependency.
    import PySide6  # noqa: F401

    HAS_PYSIDE6 = True
except ImportError:
    HAS_PYSIDE6 = False

SPEC_COLORS = {
    "bg/app": "#161618",
    "bg/panel": "#1F1F22",
    "bg/raised": "#28282C",
    "bg/hover": "#323238",
    "bg/selected": "#233A57",
    "border/subtle": "#33333A",
    "border/control": "#70707C",
    "text/primary": "#E6E6EA",
    "text/secondary": "#A8A8B2",
    "text/disabled": "#6E6E78",
    "accent": "#4A9BFF",
    "on-accent": "#0B1220",
    "state/keep": "#4CC38A",
    "state/delete": "#F0605A",
    "state/mute": "#A99BFF",
    "state/conflict": "#F5AE4A",
    "state/approve": "#4A9BFF",
}
HEX = re.compile(r"#[0-9A-Fa-f]{6}\b")


class TokenContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tokens = load_tokens()
        self.theme = Theme(self.tokens)

    def test_colors_match_design_spec(self) -> None:
        self.assertEqual({name: value.upper() for name, value in self.tokens["color"].items()}, SPEC_COLORS)

    def test_typography_spacing_density_radius_match_spec(self) -> None:
        typography = {
            name: (style["size_px"], style["weight"], style["family"])
            for name, style in self.tokens["typography"].items()
        }
        self.assertEqual(
            typography,
            {
                "caption": (11, 400, "ui"),
                "body": (12, 400, "ui"),
                "label": (12, 600, "ui"),
                "section": (13, 600, "ui"),
                "title": (16, 600, "ui"),
                "timecode": (12, 500, "mono"),
            },
        )
        self.assertEqual([self.theme.space(step) for step in range(1, 7)], [2, 4, 8, 12, 16, 24])
        self.assertEqual(dict(self.theme.density("compact")), {"row_height": 24, "control_height": 28})
        self.assertEqual(dict(self.theme.density("comfortable")), {"row_height": 32, "control_height": 32})
        self.assertEqual([self.theme.radius(name) for name in ("none", "control", "panel")], [0, 3, 6])
        self.assertEqual((self.theme.layout("rail/expanded"), self.theme.layout("rail/collapsed")), (168, 48))

    def test_invalid_tokens_are_rejected(self) -> None:
        cases = []
        bad = copy.deepcopy(self.tokens)
        bad["color"]["bg/app"] = "161618"
        cases.append(bad)
        bad = copy.deepcopy(self.tokens)
        del bad["color"]["state/mute"]
        cases.append(bad)
        bad = copy.deepcopy(self.tokens)
        bad["state"]["mute"]["pattern"] = bad["state"]["delete"]["pattern"]
        cases.append(bad)
        bad = copy.deepcopy(self.tokens)
        bad["state"]["mute"]["color"] = "state/delete"
        cases.append(bad)
        bad = copy.deepcopy(self.tokens)
        bad["typography"]["title"]["family"] = "missing"
        cases.append(bad)
        bad = copy.deepcopy(self.tokens)
        bad["contrast"]["text"]["foreground"].append("text/unknown")
        cases.append(bad)
        bad = copy.deepcopy(self.tokens)
        bad["format"] = "other"
        cases.append(bad)
        for case in cases:
            with self.subTest(case=case is not None), self.assertRaises(TokenError):
                validate_tokens(case)

    def test_every_state_has_color_icon_and_pattern(self) -> None:
        states = self.theme.states()
        self.assertEqual([state.name for state in states], ["keep", "delete", "mute", "conflict", "approve"])
        for field in ("color", "icon", "glyph", "pattern", "qt_brush", "label_ko"):
            values = [getattr(state, field) for state in states]
            self.assertTrue(all(values), field)
            self.assertEqual(len(set(values)), len(values), field)


class ContrastTests(unittest.TestCase):
    def test_reference_ratios(self) -> None:
        self.assertAlmostEqual(contrast_ratio("#FFFFFF", "#000000"), 21.0, places=6)
        self.assertAlmostEqual(contrast_ratio("#777777", "#777777"), 1.0, places=6)
        # WCAG reference: #767676 on white is the classic 4.54:1 boundary gray.
        self.assertAlmostEqual(contrast_ratio("#767676", "#FFFFFF"), 4.54, places=2)

    def test_declared_pairs_meet_wcag(self) -> None:
        results = check_contrast(load_tokens())
        self.assertGreaterEqual(len(results), 40)
        failures = [f"{r.foreground} on {r.background}: {r.ratio:.2f} < {r.minimum}" for r in results if not r.passed]
        self.assertEqual(failures, [])

    def test_text_pairs_use_aa_body_threshold(self) -> None:
        tokens = load_tokens()
        self.assertEqual(tokens["contrast"]["text"]["minimum"], 4.5)
        self.assertEqual(tokens["contrast"]["on_fill"]["minimum"], 4.5)
        self.assertGreaterEqual(tokens["contrast"]["control_boundary"]["minimum"], 3.0)

    def test_disabled_text_is_dimmer_than_secondary(self) -> None:
        colors = load_tokens()["color"]
        for background in ("bg/app", "bg/panel", "bg/raised"):
            self.assertLess(
                contrast_ratio(colors["text/disabled"], colors[background]),
                contrast_ratio(colors["text/secondary"], colors[background]),
            )


class ThemeGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.theme = Theme.load()
        self.token_values = {value.upper() for value in self.theme.tokens["color"].values()}

    def test_qss_uses_only_token_colors(self) -> None:
        for density in DENSITIES:
            qss = self.theme.qss(density)
            used = {match.upper() for match in HEX.findall(qss)}
            self.assertTrue(used)
            self.assertLessEqual(used, self.token_values, density)
            for required in ("bg/app", "bg/panel", "bg/selected", "accent", "on-accent", "state/delete"):
                self.assertIn(self.theme.color(required), qss)

    def test_qss_reflects_density_and_typography(self) -> None:
        compact = self.theme.qss("compact")
        comfortable = self.theme.qss("comfortable")
        self.assertIn("min-height: 24px", compact)
        self.assertIn("min-height: 32px", comfortable)
        self.assertIn("min-height: 26px", compact)  # 28px control minus 1px borders
        self.assertIn("font-size: 16px; font-weight: 600", compact)
        self.assertIn('"JetBrains Mono"', compact)
        for state in ("keep", "delete", "mute", "conflict", "approve"):
            self.assertIn(f'QLabel[veaState="{state}"]', compact)
        with self.assertRaises(ValueError):
            self.theme.qss("roomy")

    def test_qss_follows_token_changes(self) -> None:
        tokens = json.loads(json.dumps(self.theme.tokens))
        tokens["color"]["bg/app"] = "#101012"
        changed = Theme.from_mapping(tokens).qss()
        self.assertIn("#101012", changed)
        self.assertNotIn(self.theme.color("bg/app") + ";", changed.split("\n")[1])

    def test_generated_qss_is_in_sync(self) -> None:
        self.assertEqual(stale_outputs(self.theme), [], "run: cd design-system && python -m vea_design generate")

    def test_palette_spec_maps_roles_to_tokens(self) -> None:
        spec = {(group, role): value for group, role, value in self.theme.palette_spec()}
        self.assertEqual(len(spec), len(PALETTE_ROLES))
        self.assertEqual(spec[("all", "Window")], self.theme.color("bg/app"))
        self.assertEqual(spec[("all", "Text")], self.theme.color("text/primary"))
        self.assertEqual(spec[("all", "Highlight")], self.theme.color("bg/selected"))
        self.assertEqual(spec[("disabled", "Text")], self.theme.color("text/disabled"))
        self.assertLessEqual(set(spec.values()), self.token_values)

    @unittest.skipUnless(HAS_PYSIDE6, "PySide6 not installed (optional; not a repository dependency)")
    def test_qpalette_and_offscreen_snapshot(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

        from vea_design import apply_theme

        app = QApplication.instance() or QApplication([])
        palette = build_qpalette(self.theme)
        self.assertEqual(palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Window).name().upper(), self.theme.color("bg/app"))
        self.assertEqual(palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text).name().upper(), self.theme.color("text/disabled"))
        self.assertEqual(palette.color(QPalette.ColorGroup.Inactive, QPalette.ColorRole.Highlight).name().upper(), self.theme.color("bg/selected"))

        apply_theme(app, self.theme, "compact")
        window = QWidget()
        layout = QVBoxLayout(window)
        badge = QLabel("delete")
        badge.setProperty("veaState", "delete")
        layout.addWidget(badge)
        window.resize(160, 80)
        window.show()
        app.processEvents()
        image = window.grab().toImage()
        self.assertEqual(image.pixelColor(2, 2).name().upper(), self.theme.color("bg/app"))
        window.close()

        from PySide6.QtCore import Qt

        for state in self.theme.states():
            self.assertTrue(hasattr(Qt.BrushStyle, state.qt_brush), state.qt_brush)

        import tempfile

        from vea_design.snapshot import WORKSPACE_SIZE, render_snapshot

        with tempfile.TemporaryDirectory() as folder:
            out = render_snapshot(Path(folder) / "workspace.png", "compact", "expanded", self.theme)
            from PySide6.QtGui import QImage

            snapshot = QImage(str(out))
            self.assertEqual((snapshot.width(), snapshot.height()), WORKSPACE_SIZE)
            # Left rail (168px, bg/panel) and app background on the right of the rail.
            self.assertEqual(snapshot.pixelColor(4, 450).name().upper(), self.theme.color("bg/panel"))
        app.setStyleSheet("")


class HardcodedColorLintTests(unittest.TestCase):
    def test_theme_code_has_no_hardcoded_colors(self) -> None:
        violations = lint_paths([DESIGN_ROOT / "vea_design"])
        self.assertEqual([str(v) for v in violations], [])

    def test_lint_detects_literals(self) -> None:
        sample = "\n".join(
            [
                'BG = "#161618"',
                "x = QColor(22, 22, 24)",
                'qss = "color: rgba(0, 0, 0, 0.5)"',
                "pen = Qt.white",
                "short = '#fff'",
                "ok = theme.color('bg/app')",
                "issue = 'see PR #42 and anchor #section'",
            ]
        )
        kinds = [(v.line, v.kind) for v in lint_text(sample, Path("sample.py"))]
        self.assertEqual(
            kinds,
            [
                (1, "hex color literal"),
                (2, "numeric QColor"),
                (3, "rgb()/rgba() literal"),
                (4, "Qt global color"),
                (5, "hex color literal"),
            ],
        )

    def test_design_system_does_not_import_engine(self) -> None:
        engine_import = re.compile(r"^\s*(?:from|import)\s+vea(?:\.|\s|$)", re.MULTILINE)
        for path in (DESIGN_ROOT / "vea_design").rglob("*.py"):
            self.assertIsNone(engine_import.search(path.read_text(encoding="utf-8")), path.name)


if __name__ == "__main__":
    unittest.main()
