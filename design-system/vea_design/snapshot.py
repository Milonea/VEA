"""Offscreen snapshot of the unified workspace skeleton (requires PySide6).

``python -m vea_design snapshot --out workspace.png [--density compact] [--rail expanded]``

This renders layout, tokens and state encodings only. It is not Windows host QA:
real DPI scaling, font fallback and GPU composition need the manual checklist.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .theme import Theme, apply_theme

WORKSPACE_SIZE = (1440, 900)
# (start fraction, end fraction, state) for the sample timeline track.
SAMPLE_SEGMENTS = (
    (0.00, 0.18, "keep"),
    (0.18, 0.26, "delete"),
    (0.26, 0.48, "keep"),
    (0.48, 0.56, "mute"),
    (0.56, 0.70, "conflict"),
    (0.70, 1.00, "approve"),
)


def _timeline_widget(theme: Theme) -> Any:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QPainter, QPen
    from PySide6.QtWidgets import QWidget

    class TimelineTrack(QWidget):
        def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(theme.color("bg/panel")))
            pad = theme.space(3)
            height = theme.density("compact")["row_height"] * 2
            width = self.width() - 2 * pad
            for start, end, name in SAMPLE_SEGMENTS:
                state = theme.state(name)
                rect = QRectF(pad + start * width, pad, (end - start) * width - theme.space(1), height)
                painter.fillRect(rect, QColor(theme.color("bg/raised")))
                painter.fillRect(rect, QBrush(QColor(state.color), getattr(Qt.BrushStyle, state.qt_brush)))
                painter.setPen(QPen(QColor(state.color), theme.space(1)))
                painter.drawRect(rect)
                # Text on a solid state fill uses on-accent (>= 4.5:1); patterned fills keep text/primary.
                text_token = "on-accent" if state.pattern == "solid" else "text/primary"
                painter.setPen(QColor(theme.color(text_token)))
                painter.drawText(rect.adjusted(theme.space(2), 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, f"{state.glyph} {state.label_ko}")
            painter.end()

    return TimelineTrack()


def build_workspace(theme: Theme, rail: str = "expanded") -> Any:
    from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

    def surface(kind: str) -> QWidget:
        widget = QWidget()
        widget.setProperty("veaSurface", kind)
        return widget

    def label(text: str, role: str | None = None, state: str | None = None) -> QLabel:
        item = QLabel(text)
        if role:
            item.setProperty("veaType", role)
        if state:
            item.setProperty("veaState", state)
        return item

    root = QWidget()
    outer = QVBoxLayout(root)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)

    top = surface("bar")
    top_layout = QHBoxLayout(top)
    top_layout.addWidget(label("VEA Studio", "title"))
    top_layout.addWidget(label("project-sample", "caption"))
    top_layout.addStretch(1)
    primary = QPushButton("승인 후 인계")
    primary.setProperty("veaRole", "primary")
    top_layout.addWidget(primary)
    outer.addWidget(top)

    body = QHBoxLayout()
    body.setSpacing(0)
    rail_widget = QWidget()
    rail_widget.setProperty("veaRail", rail)
    rail_layout = QVBoxLayout(rail_widget)
    for text in ("홈", "미디어", "전사", "컷 검토", "인계", "설정"):
        button = QPushButton(text if rail == "expanded" else text[0])
        rail_layout.addWidget(button)
    rail_layout.addStretch(1)
    body.addWidget(rail_widget)

    center = QVBoxLayout()
    preview = surface("panel")
    preview_layout = QVBoxLayout(preview)
    preview_layout.addStretch(1)
    preview_layout.addWidget(label("00:01:23:12", "timecode"))
    center.addWidget(preview, 3)
    timeline = _timeline_widget(theme)
    timeline.setMinimumHeight(theme.density("compact")["row_height"] * 2 + theme.space(3) * 2)
    center.addWidget(timeline, 1)
    body.addLayout(center, 1)

    inspector = surface("panel")
    inspector.setFixedWidth(320)
    inspector_layout = QVBoxLayout(inspector)
    inspector_layout.addWidget(label("인스펙터", "section"))
    for name in ("keep", "delete", "mute", "conflict", "approve"):
        state = theme.state(name)
        inspector_layout.addWidget(label(f"{state.glyph} {state.label_ko}", state=name))
    banner = QFrame()
    banner.setProperty("veaBanner", "conflict")
    banner_layout = QVBoxLayout(banner)
    banner_layout.addWidget(label("충돌 1건: 승인 전에 확인하세요", "label"))
    inspector_layout.addWidget(banner)
    inspector_layout.addStretch(1)
    body.addWidget(inspector)
    outer.addLayout(body, 1)

    bottom = surface("bar")
    bottom_layout = QHBoxLayout(bottom)
    bottom_layout.addWidget(label("엔진 연결됨 · vea-studio-bridge-v1", "caption"))
    bottom_layout.addStretch(1)
    bottom_layout.addWidget(label("작업 없음", "caption"))
    outer.addWidget(bottom)
    return root


def render_snapshot(out: Path, density: str = "compact", rail: str = "expanded", theme: Theme | None = None) -> Path:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    active = apply_theme(app, theme, density)
    window = build_workspace(active, rail)
    window.resize(*WORKSPACE_SIZE)
    window.show()
    app.processEvents()
    out.parent.mkdir(parents=True, exist_ok=True)
    if not window.grab().save(str(out)):
        raise OSError(f"could not write snapshot {out}")
    window.close()
    return out
