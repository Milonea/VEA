"""GUI-01 spike: PySide6 host for the VEA stdio bridge.

Runs the same ``vea-studio-bridge-v0`` sidecar the Tauri PoC uses, through
``QProcess``, so both hosts are compared on one protocol. Not part of the
repository build or CI (PySide6 is not a dependency).

    python spikes/gui-01/pyside6/vea_studio_poc.py            # window
    QT_QPA_PLATFORM=offscreen python spikes/gui-01/pyside6/vea_studio_poc.py --smoke

``--smoke`` makes a synthetic clip with FFmpeg in a temporary folder, drives
the bridge (hello, probe, waveform, cancel), loads the clip into QMediaPlayer,
renders the window once and prints JSON metrics. Nothing is written to the
repository and no user media is touched.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import PySide6
from PySide6.QtCore import QByteArray, QObject, QProcess, QProcessEnvironment, Qt, QTimer, QUrl, Signal, qVersion
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

ENGINE_SRC = Path(__file__).resolve().parents[3] / "engine" / "src"
REQUEST_CANCELLED = -32800

MESSAGES = {
    "ko": {"title": "VEA Studio 기술 검증", "open": "미디어 열기", "cancel": "취소", "language": "English",
           "connecting": "엔진 연결 중…", "connected": "엔진 연결됨", "cancelled": "취소했습니다", "failed": "실패"},
    "en": {"title": "VEA Studio spike", "open": "Open media", "cancel": "Cancel", "language": "한국어",
           "connecting": "Connecting to engine…", "connected": "Engine connected", "cancelled": "Cancelled", "failed": "Failed"},
}


class BridgeProcess(QObject):
    """QProcess transport + NDJSON JSON-RPC client (mirror of tauri/src/bridge-client.js)."""

    ready = Signal(dict)
    progress = Signal(object, float, str)
    exited = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._buffer = QByteArray()
        self._next_id = 1
        self._pending: dict[int, Callable[[dict[str, Any]], None]] = {}
        self.protocol_errors: list[str] = []
        self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONPATH", str(ENGINE_SRC))
        self.process.setProcessEnvironment(env)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.readyReadStandardError.connect(lambda: sys.stderr.write(bytes(self.process.readAllStandardError()).decode("utf-8", "replace")))
        self.process.finished.connect(lambda code, _status: self.exited.emit(code))

    def start(self) -> None:
        # A packaged app would point at a frozen interpreter or run the bridge in-process.
        self.process.start(sys.executable, ["-m", "vea.studio_bridge"])

    def request(self, method: str, params: dict[str, Any] | None, on_done: Callable[[dict[str, Any]], None]) -> int:
        request_id = self._next_id
        self._next_id += 1
        self._pending[request_id] = on_done
        frame = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}, ensure_ascii=True)
        self.process.write(QByteArray((frame + "\n").encode("ascii")))
        return request_id

    def _read(self) -> None:
        self._buffer.append(self.process.readAllStandardOutput())
        while (newline := self._buffer.indexOf(b"\n")) >= 0:
            line = bytes(self._buffer.left(newline)).strip()
            self._buffer.remove(0, newline + 1)
            if line:
                self._dispatch(line)

    def _dispatch(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            self.protocol_errors.append(line[:200].decode("utf-8", "replace"))
            return
        method = message.get("method")
        if method == "bridge.ready":
            self.ready.emit(message["params"])
        elif method == "progress":
            self.progress.emit(message["params"]["id"], message["params"]["fraction"], message["params"]["stage"])
        elif "id" in message and message["id"] in self._pending:
            self._pending.pop(message["id"])(message)


class WaveformView(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(96)
        self.peaks: tuple[list[int], list[int]] | None = None
        self.duration = 0.0
        self.playhead = 0.0

    def set_peaks(self, mins: list[int], maxs: list[int], duration: float) -> None:
        self.peaks, self.duration = (mins, maxs), duration
        self.update()

    def set_playhead(self, seconds: float) -> None:
        self.playhead = seconds
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1b1e23"))
        if self.peaks:
            mins, maxs = self.peaks
            mid, width = self.height() / 2, self.width()
            step = width / max(len(mins), 1)
            painter.setPen(QColor("#4c9dff"))
            for i, (low, high) in enumerate(zip(mins, maxs)):
                x = int(i * step)
                painter.drawLine(x, int(mid - high / 32768 * mid), x, int(mid - low / 32768 * mid))
            if self.duration > 0:
                painter.setPen(QColor("#ffcc4d"))
                x = int(self.playhead / self.duration * width)
                painter.drawLine(x, 0, x, self.height())
        painter.end()


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in {
        QPalette.ColorRole.Window: "#121417", QPalette.ColorRole.WindowText: "#e6e8eb",
        QPalette.ColorRole.Base: "#1b1e23", QPalette.ColorRole.AlternateBase: "#22262c",
        QPalette.ColorRole.Text: "#e6e8eb", QPalette.ColorRole.Button: "#1b1e23",
        QPalette.ColorRole.ButtonText: "#e6e8eb", QPalette.ColorRole.Highlight: "#4c9dff",
        QPalette.ColorRole.HighlightedText: "#121417",
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)


class MainWindow(QMainWindow):
    def __init__(self, bridge: BridgeProcess) -> None:
        super().__init__()
        self.lang = "ko"
        self.bridge = bridge
        self.job_id: int | None = None
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget()
        self.player.setVideoOutput(self.video)
        self.waveform = WaveformView()
        self.player.positionChanged.connect(lambda ms: self.waveform.set_playhead(ms / 1000))
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.status = QLabel()
        self.open_button = QPushButton()
        self.cancel_button = QPushButton()
        self.lang_button = QPushButton()
        self.open_button.clicked.connect(self.choose_media)
        self.cancel_button.clicked.connect(self.cancel_job)
        self.lang_button.clicked.connect(self.toggle_language)
        toolbar = QHBoxLayout()
        for widget in (self.open_button, self.cancel_button, self.lang_button):
            toolbar.addWidget(widget)
        toolbar.addStretch(1)
        toolbar.addWidget(self.status)
        layout = QVBoxLayout()
        layout.addLayout(toolbar)
        layout.addWidget(self.video, 1)
        layout.addWidget(self.waveform)
        layout.addWidget(self.progress)
        root = QWidget()
        root.setLayout(layout)
        self.setCentralWidget(root)
        self.resize(1280, 800)
        bridge.progress.connect(self._on_progress)
        bridge.ready.connect(lambda params: self.status.setText(f"{self.tr_('connected')} · {params['protocol']}"))
        self.relabel()
        self.status.setText(self.tr_("connecting"))

    def tr_(self, key: str) -> str:
        return MESSAGES[self.lang][key]

    def relabel(self) -> None:
        self.setWindowTitle(self.tr_("title"))
        self.open_button.setText(self.tr_("open"))
        self.cancel_button.setText(self.tr_("cancel"))
        self.lang_button.setText(self.tr_("language"))
        self.cancel_button.setEnabled(self.job_id is not None)

    def toggle_language(self) -> None:
        self.lang = "en" if self.lang == "ko" else "ko"
        self.relabel()

    def choose_media(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, self.tr_("open"), "", "Media (*.mp4 *.mov *.mkv *.m4a *.wav)")
        if path:
            self.load_media(path)

    def load_media(self, path: str, on_wave: Callable[[dict[str, Any]], None] | None = None) -> int:
        # Opening new media supersedes any waveform still in flight: cancel it and let only the
        # newest request (tracked by its request id) touch the waveform, status and cancel target.
        if self.job_id is not None:
            self.cancel_job()
        self.player.setSource(QUrl.fromLocalFile(path))
        self.progress.setValue(0)
        self.waveform.set_peaks([], [], 0.0)
        request: dict[str, int] = {}

        def done(message: dict[str, Any]) -> None:
            if request.get("id") == self.job_id:
                self.job_id = None
                self.relabel()
                if "result" in message:
                    result = message["result"]
                    self.waveform.set_peaks(result["min"], result["max"], result["duration"])
                elif message["error"]["code"] == REQUEST_CANCELLED:
                    self.status.setText(self.tr_("cancelled"))
                else:
                    self.status.setText(f"{self.tr_('failed')}: {message['error']['message']}")
            if on_wave:
                on_wave(message)

        request["id"] = self.job_id = self.bridge.request("media.waveform", {"path": path, "buckets": 2000}, done)
        self.relabel()
        return request["id"]

    def cancel_job(self) -> None:
        if self.job_id is not None:
            self.bridge.request("job.cancel", {"id": self.job_id}, lambda _m: None)

    def _on_progress(self, request_id: object, fraction: float, _stage: str) -> None:
        if request_id == self.job_id:
            self.progress.setValue(int(fraction * 1000))


def run_smoke(app: QApplication, window: MainWindow, bridge: BridgeProcess, workdir: Path) -> dict[str, Any]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg is required for --smoke")
    # OBS-style recording: one video stream and two titled audio streams (voice, game) in MKV.
    clip = workdir / "합성 클립.mkv"
    subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=20",
         "-f", "lavfi", "-i", "sine=frequency=330:duration=20", "-f", "lavfi", "-i", "sine=frequency=110:duration=20",
         "-map", "0:v", "-map", "1:a", "-map", "2:a", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-metadata:s:a:0", "title=voice", "-metadata:s:a:1", "title=game", str(clip)],
        check=True,
    )
    # A second, shorter clip opened while the first waveform is still in flight.
    second = workdir / "두 번째 클립.m4a"
    subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-f", "lavfi", "-i", "sine=frequency=550:duration=7", "-c:a", "aac", str(second)],
        check=True,
    )
    metrics: dict[str, Any] = {"pyside6": PySide6.__version__, "qt": qVersion()}
    started = time.monotonic()
    state: dict[str, Any] = {"progress_events": 0}
    bridge.progress.connect(lambda *_: state.__setitem__("progress_events", state["progress_events"] + 1))

    def step_ready(params: dict[str, Any]) -> None:
        metrics["bridge_ready_ms"] = round((time.monotonic() - started) * 1000, 1)
        sent = time.monotonic()
        bridge.request("bridge.hello", None, lambda m: step_hello(m, sent))

    def step_hello(message: dict[str, Any], sent: float) -> None:
        metrics["hello_rtt_ms"] = round((time.monotonic() - sent) * 1000, 2)
        metrics["engine_python"] = message["result"]["python"]
        step_race()

    def step_race() -> None:
        # Open the 20 s clip, then the 7 s clip before the first waveform returns. Only the
        # newest request may set the waveform and remain the cancel target.
        race: dict[str, Any] = {"pending": 2}

        def settle() -> None:
            race["pending"] -= 1
            if race["pending"] == 0:
                metrics["race_final_waveform_duration"] = round(window.waveform.duration, 2)
                metrics["race_ok"] = bool(
                    race["ids_distinct"] and race["cancel_target_ok"] and race["stale_ignored"]
                    and race["latest_applied"] and abs(window.waveform.duration - 7.0) < 0.5
                    and window.job_id is None
                )
                wave_started = time.monotonic()
                window.load_media(str(clip), lambda m: step_wave(m, wave_started))

        def stale(message: dict[str, Any]) -> None:
            metrics["race_stale_outcome"] = "result" if "result" in message else message["error"]["code"]
            # While the newer request is still running it must stay the cancel target.
            expected_target = None if race.get("b_done") else race["b"]
            race["stale_ignored"] = abs(window.waveform.duration - 20.0) > 1.0 and window.job_id == expected_target
            settle()

        def latest(message: dict[str, Any]) -> None:
            race["b_done"] = True
            race["latest_applied"] = "result" in message and abs(window.waveform.duration - 7.0) < 0.5
            settle()

        race["a"] = window.load_media(str(clip), stale)
        race["b"] = window.load_media(str(second), latest)
        race["ids_distinct"] = race["a"] != race["b"]
        race["cancel_target_ok"] = window.job_id == race["b"]

    def step_wave(message: dict[str, Any], wave_started: float) -> None:
        metrics["waveform_ok"] = "result" in message
        metrics["waveform_ms"] = round((time.monotonic() - wave_started) * 1000, 1)
        metrics["waveform_buckets"] = len(message.get("result", {}).get("min", []))
        metrics["progress_events"] = state["progress_events"]
        bridge.request("media.waveform", {"path": str(clip), "buckets": 500, "audio_stream": 1}, step_second_stream)

    def step_second_stream(message: dict[str, Any]) -> None:
        metrics["second_stream_waveform_ok"] = "result" in message and len(message["result"]["min"]) > 0
        job = bridge.request("job.simulate", {"steps": 100000, "interval_ms": 5}, step_cancelled)
        QTimer.singleShot(150, lambda: bridge.request("job.cancel", {"id": job}, lambda _m: None))

    def step_cancelled(message: dict[str, Any]) -> None:
        metrics["cancel_code"] = message.get("error", {}).get("code")
        QTimer.singleShot(800, finish)

    def finish() -> None:
        metrics["media_status"] = window.player.mediaStatus().name
        metrics["video_has_video"] = window.player.hasVideo()
        tracks = window.player.audioTracks()
        metrics["player_audio_tracks"] = [track.stringValue(track.Key.Title) for track in tracks]
        if len(tracks) > 1:
            window.player.setActiveAudioTrack(1)
        metrics["player_active_audio_track"] = window.player.activeAudioTrack()
        window.toggle_language()
        metrics["english_title"] = window.windowTitle()
        grab = window.grab()
        metrics["render_size"] = [grab.width(), grab.height()]
        metrics["protocol_errors"] = bridge.protocol_errors
        bridge.request("bridge.shutdown", None, lambda _m: bridge.process.closeWriteChannel())

    bridge.ready.connect(step_ready)
    bridge.exited.connect(lambda code: (metrics.__setitem__("bridge_exit", code), app.quit()))
    QTimer.singleShot(30_000, lambda: (metrics.__setitem__("timeout", True), app.quit()))
    bridge.start()
    app.exec()
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--smoke", action="store_true", help="headless self-test with a synthetic clip")
    args = parser.parse_args()
    started = time.monotonic()
    app = QApplication(sys.argv[:1])
    apply_dark_theme(app)
    bridge = BridgeProcess()
    window = MainWindow(bridge)
    window.show()
    startup_ms = round((time.monotonic() - started) * 1000, 1)
    if args.smoke:
        with tempfile.TemporaryDirectory(prefix="vea-gui01-") as tmp:
            metrics = run_smoke(app, window, bridge, Path(tmp))
        metrics["window_startup_ms"] = startup_ms
        metrics["platform"] = os.environ.get("QT_QPA_PLATFORM", "native")
        print(json.dumps(metrics, ensure_ascii=False, indent=2))
        checks = {
            "waveform": metrics.get("waveform_ok") is True,
            "second_audio_stream_waveform": metrics.get("second_stream_waveform_ok") is True,
            "player_audio_tracks": metrics.get("player_audio_tracks") == ["voice", "game"],
            "player_track_switch": metrics.get("player_active_audio_track") == 1,
            "superseded_request_race": metrics.get("race_ok") is True,
            "cancel": metrics.get("cancel_code") == REQUEST_CANCELLED,
            "protocol_errors": metrics.get("protocol_errors") == [],
            "bridge_exit": metrics.get("bridge_exit") == 0,
            "no_timeout": not metrics.get("timeout"),
        }
        failed = sorted(name for name, passed in checks.items() if not passed)
        print(json.dumps({"smoke": "PASS" if not failed else "FAIL", "failed_checks": failed}, ensure_ascii=False))
        return 0 if not failed else 1
    bridge.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
