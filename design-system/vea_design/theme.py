"""Theme object, QPalette mapping and QSS generator built only from ``tokens.json``.

This module must not contain color literals. ``hexlint`` enforces that rule in
tests; every color below is a token name resolved through :class:`Theme`.
PySide6 is optional: only :func:`build_qpalette` imports it, lazily.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .tokens import load_tokens, validate_tokens

DENSITIES = ("compact", "comfortable")

# (color group, QPalette.ColorRole name, token). ``all`` applies to Active and Inactive.
PALETTE_ROLES: tuple[tuple[str, str, str], ...] = (
    ("all", "Window", "bg/app"),
    ("all", "WindowText", "text/primary"),
    ("all", "Base", "bg/panel"),
    ("all", "AlternateBase", "bg/raised"),
    ("all", "ToolTipBase", "bg/raised"),
    ("all", "ToolTipText", "text/primary"),
    ("all", "PlaceholderText", "text/disabled"),
    ("all", "Text", "text/primary"),
    ("all", "Button", "bg/raised"),
    ("all", "ButtonText", "text/primary"),
    ("all", "BrightText", "on-accent"),
    ("all", "Light", "border/control"),
    ("all", "Midlight", "border/subtle"),
    ("all", "Mid", "border/subtle"),
    ("all", "Dark", "bg/app"),
    ("all", "Shadow", "bg/app"),
    ("all", "Highlight", "bg/selected"),
    ("all", "HighlightedText", "text/primary"),
    ("all", "Link", "accent"),
    ("all", "LinkVisited", "state/mute"),
    ("disabled", "WindowText", "text/disabled"),
    ("disabled", "Text", "text/disabled"),
    ("disabled", "ButtonText", "text/disabled"),
    ("disabled", "Highlight", "bg/hover"),
    ("disabled", "HighlightedText", "text/disabled"),
)


@dataclass(frozen=True)
class StateStyle:
    """Visual encoding of an edit state. Color, icon and pattern are all mandatory."""

    name: str
    color: str
    icon: str
    glyph: str
    pattern: str
    qt_brush: str
    label_ko: str


@dataclass(frozen=True)
class Theme:
    tokens: Mapping[str, Any] = field(repr=False)

    @classmethod
    def load(cls, path: Path | str | None = None) -> "Theme":
        return cls(load_tokens(path))

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "Theme":
        validate_tokens(data)
        return cls(data)

    @property
    def name(self) -> str:
        return str(self.tokens["theme"])

    def color(self, name: str) -> str:
        try:
            return str(self.tokens["color"][name]).upper()
        except KeyError as error:
            raise KeyError(f"unknown color token {name}") from error

    def space(self, step: int) -> int:
        return int(self.tokens["space"][f"space/{step}"])

    def radius(self, name: str) -> int:
        return int(self.tokens["radius"][f"radius/{name}"])

    def layout(self, name: str) -> int:
        return int(self.tokens["layout"][name])

    def density(self, name: str) -> Mapping[str, int]:
        if name not in DENSITIES:
            raise ValueError(f"density must be one of {DENSITIES}")
        return self.tokens["density"][name]

    def font_stack(self, family: str) -> str:
        names = self.tokens["font_family"][family]
        return ", ".join(name if name in ("sans-serif", "monospace") else f'"{name}"' for name in names)

    def typography(self, name: str) -> Mapping[str, Any]:
        return self.tokens["typography"][name]

    def state(self, name: str) -> StateStyle:
        entry = self.tokens["state"][name]
        return StateStyle(
            name=name,
            color=self.color(entry["color"]),
            icon=entry["icon"],
            glyph=entry["glyph"],
            pattern=entry["pattern"],
            qt_brush=entry["qt_brush"],
            label_ko=entry["label_ko"],
        )

    def states(self) -> list[StateStyle]:
        return [self.state(name) for name in self.tokens["state"]]

    def palette_spec(self) -> list[tuple[str, str, str]]:
        """``(group, role, #RRGGBB)`` triples; usable without PySide6."""
        return [(group, role, self.color(token)) for group, role, token in PALETTE_ROLES]

    def qss(self, density: str = "compact") -> str:
        return build_qss(self, density)


def build_qpalette(theme: Theme) -> Any:
    """Return a ``PySide6.QtGui.QPalette`` built from tokens. Requires PySide6."""
    from PySide6.QtGui import QColor, QPalette  # noqa: PLC0415 - optional dependency

    palette = QPalette()
    groups = {
        "all": (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled),
        "disabled": (QPalette.ColorGroup.Disabled,),
    }
    # Apply "all" first so disabled overrides win regardless of tuple order.
    for wanted in ("all", "disabled"):
        for group, role_name, value in theme.palette_spec():
            if group != wanted:
                continue
            role = getattr(QPalette.ColorRole, role_name)
            for color_group in groups[group]:
                palette.setColor(color_group, role, QColor(value))
    return palette


def apply_theme(app: Any, theme: Theme | None = None, density: str = "compact") -> Theme:
    """Apply Fusion style, token QPalette and generated QSS to a ``QApplication``."""
    active = theme or Theme.load()
    app.setStyle("Fusion")
    app.setPalette(build_qpalette(active))
    app.setStyleSheet(active.qss(density))
    return active


def _font(theme: Theme, style: str) -> str:
    spec = theme.typography(style)
    return (
        f"font-family: {theme.font_stack(spec['family'])}; "
        f"font-size: {spec['size_px']}px; font-weight: {spec['weight']};"
    )


def build_qss(theme: Theme, density: str = "compact") -> str:
    """Generate the application style sheet for one density."""
    c = theme.color
    size = theme.density(density)
    row = size["row_height"]
    control = size["control_height"]
    ring = theme.layout("focus_ring")
    r_control = theme.radius("control")
    r_panel = theme.radius("panel")
    pad_x = theme.space(3)
    pad_y = theme.space(1)
    gap = theme.space(2)

    rules: list[str] = [
        f"/* Generated from design-system/tokens.json ({theme.name}, density={density}). Do not edit. */",
        f"QWidget {{ background-color: {c('bg/app')}; color: {c('text/primary')}; {_font(theme, 'body')} }}",
        f"QWidget:disabled {{ color: {c('text/disabled')}; }}",
        "QLabel { background-color: transparent; }",
        # Surfaces
        f'QWidget[veaSurface="panel"] {{ background-color: {c("bg/panel")}; border: 1px solid {c("border/subtle")}; border-radius: {r_panel}px; }}',
        f'QWidget[veaSurface="raised"] {{ background-color: {c("bg/raised")}; border-radius: {r_panel}px; }}',
        f'QWidget[veaSurface="bar"] {{ background-color: {c("bg/panel")}; border-bottom: 1px solid {c("border/subtle")}; }}',
        f'QWidget[veaRail="expanded"] {{ min-width: {theme.layout("rail/expanded")}px; max-width: {theme.layout("rail/expanded")}px; background-color: {c("bg/panel")}; }}',
        f'QWidget[veaRail="collapsed"] {{ min-width: {theme.layout("rail/collapsed")}px; max-width: {theme.layout("rail/collapsed")}px; background-color: {c("bg/panel")}; }}',
        f"QSplitter::handle {{ background-color: {c('border/subtle')}; }}",
        # Typography roles
        f'QLabel[veaType="caption"] {{ {_font(theme, "caption")} color: {c("text/secondary")}; }}',
        f'QLabel[veaType="label"] {{ {_font(theme, "label")} }}',
        f'QLabel[veaType="section"] {{ {_font(theme, "section")} }}',
        f'QLabel[veaType="title"] {{ {_font(theme, "title")} }}',
        f'QLabel[veaType="timecode"] {{ {_font(theme, "timecode")} }}',
        f'QLabel[veaText="secondary"] {{ color: {c("text/secondary")}; }}',
        # Buttons
        f"QPushButton, QToolButton {{ background-color: {c('bg/raised')}; color: {c('text/primary')}; "
        f"border: 1px solid {c('border/control')}; border-radius: {r_control}px; "
        f"min-height: {control - 2}px; padding: {pad_y}px {pad_x}px; {_font(theme, 'label')} }}",
        f"QPushButton:hover, QToolButton:hover {{ background-color: {c('bg/hover')}; border-color: {c('text/secondary')}; }}",
        f"QPushButton:pressed, QToolButton:pressed, QToolButton:checked {{ background-color: {c('bg/selected')}; border-color: {c('accent')}; }}",
        f"QPushButton:focus, QToolButton:focus {{ border: {ring}px solid {c('accent')}; }}",
        f"QPushButton:disabled, QToolButton:disabled {{ background-color: {c('bg/panel')}; color: {c('text/disabled')}; border-color: {c('border/subtle')}; }}",
        f'QPushButton[veaRole="primary"] {{ background-color: {c("accent")}; color: {c("on-accent")}; border-color: {c("accent")}; }}',
        f'QPushButton[veaRole="primary"]:hover {{ border-color: {c("text/primary")}; }}',
        f'QPushButton[veaRole="primary"]:disabled {{ background-color: {c("bg/raised")}; color: {c("text/disabled")}; border-color: {c("border/subtle")}; }}',
        f'QPushButton[veaRole="danger"] {{ color: {c("state/delete")}; border-color: {c("state/delete")}; }}',
        # Inputs
        f"QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{ background-color: {c('bg/panel')}; "
        f"color: {c('text/primary')}; border: 1px solid {c('border/control')}; border-radius: {r_control}px; "
        f"selection-background-color: {c('bg/selected')}; selection-color: {c('text/primary')}; padding: {pad_y}px {gap}px; }}",
        f"QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ min-height: {control - 2 - 2 * pad_y}px; }}",
        f"QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {c('text/secondary')}; }}",
        f"QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: {ring}px solid {c('accent')}; }}",
        f"QLineEdit:disabled, QComboBox:disabled {{ color: {c('text/disabled')}; border-color: {c('border/subtle')}; }}",
        f'QLineEdit[veaInvalid="true"] {{ border: {ring}px solid {c("state/delete")}; }}',
        f"QComboBox QAbstractItemView {{ background-color: {c('bg/raised')}; border: 1px solid {c('border/control')}; selection-background-color: {c('bg/selected')}; }}",
        # Lists, trees, tables
        f"QListView, QTreeView, QTableView {{ background-color: {c('bg/panel')}; alternate-background-color: {c('bg/raised')}; "
        f"border: 1px solid {c('border/subtle')}; gridline-color: {c('border/subtle')}; }}",
        f"QListView::item, QTreeView::item, QTableView::item {{ min-height: {row}px; padding: 0px {gap}px; }}",
        f"QListView::item:hover, QTreeView::item:hover, QTableView::item:hover {{ background-color: {c('bg/hover')}; }}",
        f"QListView::item:selected, QTreeView::item:selected, QTableView::item:selected {{ background-color: {c('bg/selected')}; color: {c('text/primary')}; }}",
        f"QHeaderView::section {{ background-color: {c('bg/panel')}; color: {c('text/secondary')}; border: none; "
        f"border-bottom: 1px solid {c('border/subtle')}; min-height: {row}px; padding: 0px {gap}px; {_font(theme, 'label')} }}",
        # Tabs
        f"QTabBar::tab {{ background-color: {c('bg/panel')}; color: {c('text/secondary')}; min-height: {row}px; padding: 0px {pad_x}px; border-bottom: {ring}px solid {c('bg/panel')}; }}",
        f"QTabBar::tab:hover {{ background-color: {c('bg/hover')}; color: {c('text/primary')}; }}",
        f"QTabBar::tab:selected {{ color: {c('text/primary')}; border-bottom: {ring}px solid {c('accent')}; }}",
        # Progress, scroll bars, tooltips, menus
        f"QProgressBar {{ background-color: {c('bg/raised')}; border: 1px solid {c('border/control')}; border-radius: {r_control}px; "
        f"color: {c('text/primary')}; text-align: center; min-height: {theme.space(4)}px; }}",
        f"QProgressBar::chunk {{ background-color: {c('accent')}; border-radius: {r_control}px; }}",
        f"QScrollBar:vertical {{ background: {c('bg/app')}; width: {theme.space(4)}px; }}",
        f"QScrollBar:horizontal {{ background: {c('bg/app')}; height: {theme.space(4)}px; }}",
        f"QScrollBar::handle {{ background: {c('border/control')}; border-radius: {r_control}px; min-height: {theme.space(6)}px; min-width: {theme.space(6)}px; }}",
        f"QScrollBar::handle:hover {{ background: {c('text/secondary')}; }}",
        "QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; }",
        f"QToolTip {{ background-color: {c('bg/raised')}; color: {c('text/primary')}; border: 1px solid {c('border/control')}; padding: {pad_y}px {gap}px; }}",
        f"QMenu {{ background-color: {c('bg/raised')}; border: 1px solid {c('border/control')}; }}",
        f"QMenu::item {{ min-height: {row}px; padding: 0px {theme.space(5)}px; }}",
        f"QMenu::item:selected {{ background-color: {c('bg/selected')}; }}",
        f"QMenu::item:disabled {{ color: {c('text/disabled')}; }}",
        # Banners (error/recovery/conflict) and empty state
        f'QFrame[veaBanner="error"] {{ background-color: {c("bg/raised")}; border-left: {theme.space(2)}px solid {c("state/delete")}; border-radius: {r_control}px; }}',
        f'QFrame[veaBanner="conflict"] {{ background-color: {c("bg/raised")}; border-left: {theme.space(2)}px solid {c("state/conflict")}; border-radius: {r_control}px; }}',
        f'QFrame[veaBanner="info"] {{ background-color: {c("bg/raised")}; border-left: {theme.space(2)}px solid {c("accent")}; border-radius: {r_control}px; }}',
        f'QFrame[veaEmpty="true"] {{ background-color: {c("bg/panel")}; border: 1px dashed {c("border/control")}; border-radius: {r_panel}px; }}',
    ]
    # State badges: color + glyph text + border pattern (the glyph/label is set by the widget).
    for state in theme.states():
        border_style = "dashed" if state.pattern in ("diagonal-hatch", "cross-hatch") else "dotted" if state.pattern == "dots" else "double" if state.pattern == "horizontal-lines" else "solid"
        width = 3 if border_style == "double" else 1
        rules.append(
            f'QLabel[veaState="{state.name}"] {{ color: {state.color}; background-color: {c("bg/raised")}; '
            f"border: {width}px {border_style} {state.color}; border-radius: {r_control}px; "
            f"padding: 0px {gap}px; {_font(theme, 'label')} }}"
        )
    return "\n".join(rules) + "\n"
