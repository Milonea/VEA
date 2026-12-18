"""Load and validate the canonical design tokens (``design-system/tokens.json``)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

TOKENS_FORMAT = "vea-design-tokens-v1"
DEFAULT_TOKENS_PATH = Path(__file__).resolve().parents[1] / "tokens.json"

REQUIRED_COLORS = (
    "bg/app",
    "bg/panel",
    "bg/raised",
    "bg/hover",
    "bg/selected",
    "border/subtle",
    "border/control",
    "text/primary",
    "text/secondary",
    "text/disabled",
    "accent",
    "on-accent",
    "state/keep",
    "state/delete",
    "state/mute",
    "state/conflict",
    "state/approve",
)
REQUIRED_TYPOGRAPHY = ("caption", "body", "label", "section", "title", "timecode")
REQUIRED_SPACE = tuple(f"space/{index}" for index in range(1, 7))
REQUIRED_DENSITY = ("compact", "comfortable")
REQUIRED_RADIUS = ("radius/none", "radius/control", "radius/panel")
REQUIRED_STATES = ("keep", "delete", "mute", "conflict", "approve")
STATE_FIELDS = ("color", "icon", "glyph", "pattern", "qt_brush", "label_ko")

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


class TokenError(ValueError):
    """Raised when ``tokens.json`` breaks the design token contract."""


def load_tokens(path: Path | str | None = None) -> dict[str, Any]:
    """Read and validate tokens. Raises :class:`TokenError` on any violation."""
    token_path = Path(path) if path is not None else DEFAULT_TOKENS_PATH
    with token_path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    validate_tokens(data)
    return data


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_tokens(data: Mapping[str, Any]) -> None:
    errors: list[str] = []
    if data.get("format") != TOKENS_FORMAT:
        errors.append(f"format must be {TOKENS_FORMAT!r}")

    colors = data.get("color", {})
    for name in REQUIRED_COLORS:
        if name not in colors:
            errors.append(f"missing color token {name}")
    for name, value in colors.items():
        if not isinstance(value, str) or not _HEX_COLOR.match(value):
            errors.append(f"color {name} must be #RRGGBB, got {value!r}")

    families = data.get("font_family", {})
    for family in ("ui", "mono"):
        stack = families.get(family)
        if not isinstance(stack, list) or not stack or not all(isinstance(item, str) and item for item in stack):
            errors.append(f"font_family.{family} must be a non-empty list of names")

    typography = data.get("typography", {})
    for name in REQUIRED_TYPOGRAPHY:
        style = typography.get(name)
        if not isinstance(style, Mapping):
            errors.append(f"missing typography token {name}")
            continue
        if not _positive_int(style.get("size_px")) or style["size_px"] == 0:
            errors.append(f"typography.{name}.size_px must be a positive integer")
        if style.get("weight") not in (100, 200, 300, 400, 500, 600, 700, 800, 900):
            errors.append(f"typography.{name}.weight must be a CSS weight")
        if style.get("family") not in families:
            errors.append(f"typography.{name}.family must reference font_family")

    space = data.get("space", {})
    for name in REQUIRED_SPACE:
        if not _positive_int(space.get(name)):
            errors.append(f"missing or invalid space token {name}")

    density = data.get("density", {})
    for name in REQUIRED_DENSITY:
        entry = density.get(name, {})
        for field in ("row_height", "control_height"):
            if not _positive_int(entry.get(field)) or entry.get(field) == 0:
                errors.append(f"density.{name}.{field} must be a positive integer")

    radius = data.get("radius", {})
    for name in REQUIRED_RADIUS:
        if not _positive_int(radius.get(name)):
            errors.append(f"missing or invalid radius token {name}")

    layout = data.get("layout", {})
    for name in ("rail/expanded", "rail/collapsed", "focus_ring"):
        if not _positive_int(layout.get(name)) or layout.get(name) == 0:
            errors.append(f"missing or invalid layout token {name}")

    states = data.get("state", {})
    for name in REQUIRED_STATES:
        entry = states.get(name)
        if not isinstance(entry, Mapping):
            errors.append(f"missing state {name}")
            continue
        for field in STATE_FIELDS:
            if not isinstance(entry.get(field), str) or not entry[field]:
                errors.append(f"state.{name}.{field} must be a non-empty string")
        if entry.get("color") not in colors:
            errors.append(f"state.{name}.color must reference a color token")
    # Color alone must never carry meaning: color, icon and pattern each differ per state.
    for field in ("color", "icon", "glyph", "pattern", "qt_brush"):
        values = [states[name].get(field) for name in REQUIRED_STATES if isinstance(states.get(name), Mapping)]
        resolved = [colors.get(value, value) for value in values] if field == "color" else values
        if len(set(resolved)) != len(resolved):
            errors.append(f"state {field} values must be unique across states")

    contrast = data.get("contrast", {})
    for group, rule in contrast.items():
        if group == "exempt":
            for name in rule:
                if name not in colors:
                    errors.append(f"contrast.exempt references unknown color {name}")
            continue
        if not isinstance(rule.get("minimum"), (int, float)) or rule["minimum"] < 3.0:
            errors.append(f"contrast.{group}.minimum must be >= 3.0")
        for side in ("foreground", "background"):
            for name in rule.get(side, []):
                if name not in colors:
                    errors.append(f"contrast.{group}.{side} references unknown color {name}")

    if errors:
        raise TokenError("; ".join(errors))
