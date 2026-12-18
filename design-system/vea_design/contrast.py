"""WCAG 2.x relative luminance and contrast checks for token pairs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


def _channel(value: int) -> float:
    srgb = value / 255
    return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4


def relative_luminance(color: str) -> float:
    """Relative luminance of a ``#RRGGBB`` color (WCAG 2.x definition)."""
    text = color.lstrip("#")
    if len(text) != 6:
        raise ValueError(f"expected #RRGGBB, got {color!r}")
    red, green, blue = (int(text[index : index + 2], 16) for index in (0, 2, 4))
    return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)


def contrast_ratio(first: str, second: str) -> float:
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


@dataclass(frozen=True)
class ContrastResult:
    group: str
    foreground: str
    background: str
    ratio: float
    minimum: float

    @property
    def passed(self) -> bool:
        return self.ratio >= self.minimum


def check_contrast(tokens: Mapping[str, Any]) -> list[ContrastResult]:
    """Evaluate every foreground/background pair declared under ``contrast``."""
    colors = tokens["color"]
    results: list[ContrastResult] = []
    for group, rule in tokens.get("contrast", {}).items():
        if group == "exempt":
            continue
        for foreground in rule["foreground"]:
            for background in rule["background"]:
                ratio = contrast_ratio(colors[foreground], colors[background])
                results.append(ContrastResult(group, foreground, background, ratio, float(rule["minimum"])))
    return results
