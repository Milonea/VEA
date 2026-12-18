"""VEA design system: canonical tokens, PySide6 theme and QSS generator.

Public, Core-independent design layer. It never imports ``vea`` (the engine) and
PySide6 is an optional dependency used only by :func:`build_qpalette` and
:func:`apply_theme`.
"""

from .contrast import ContrastResult, check_contrast, contrast_ratio, relative_luminance
from .hexlint import Violation, lint_paths, lint_text
from .theme import PALETTE_ROLES, StateStyle, Theme, apply_theme, build_qpalette, build_qss
from .tokens import DEFAULT_TOKENS_PATH, TOKENS_FORMAT, TokenError, load_tokens, validate_tokens

__all__ = [
    "ContrastResult",
    "DEFAULT_TOKENS_PATH",
    "PALETTE_ROLES",
    "StateStyle",
    "TOKENS_FORMAT",
    "Theme",
    "TokenError",
    "Violation",
    "apply_theme",
    "build_qpalette",
    "build_qss",
    "check_contrast",
    "contrast_ratio",
    "lint_paths",
    "lint_text",
    "load_tokens",
    "relative_luminance",
    "validate_tokens",
]
