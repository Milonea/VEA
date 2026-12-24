"""Studio bridge v0 compatibility surface: framing, progress streaming and cancellation (GUI-01 spike methods)."""

from __future__ import annotations

import io
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

from vea import studio_bridge
from vea.studio_bridge import BridgeServer

ENGINE_SRC = Path(__file__).resolve().parents[1] / "src"


def _frames(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.decode("ascii").splitlines() if line]


def _run_inprocess(*messages: object, wait: float = 0.0) -> list[dict]:
    lines = [
        (item if isinstance(item, bytes) else json.dumps(item).encode("utf-8")) + b"\n" for item in messages
    ]
    out = io.BytesIO()

    def stdin():
        yield from lines
        if wait:
            time.sleep(wait)  # keep the pipe open while worker threads finish, like a live host

    assert BridgeServer(stdin(), out, log=io.StringIO()).serve() == 0
    return _frames(out.getvalue())


def _req(request_id, method, **params) -> dict:
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params:
        message["params"] = params
    return message


def test_ready_hello_and_errors_are_framed_as_ascii_ndjson() -> None:
    frames = _run_inprocess(
        _req(1, "bridge.hello"),
        _req(2, "bridge.ping", echo="한글 자막 ✓"),
        b"not json",
        b"[1, 2]",
        _req(3, "missing.method"),
        _req(4, "job.simulate", steps=0),
        {"jsonrpc": "2.0", "id": True, "method": "bridge.ping"},
        {"jsonrpc": "2.0", "method": "bridge.ping"},  # notification: no response
    )
    ready = frames[0]
    assert ready["method"] == "bridge.ready"
    assert ready["params"]["protocol"] == "vea-studio-bridge-v1"
    assert ready["params"]["compatible_protocols"] == ["vea-studio-bridge-v0"]
    assert ready["params"]["engine_version"] == studio_bridge.__version__
    by_id = {frame.get("id"): frame for frame in frames[1:] if "id" in frame and frame.get("id") is not None}
    assert by_id[1]["result"]["protocol"] == "vea-studio-bridge-v1"
    assert "vea-studio-bridge-v0" in by_id[1]["result"]["compatible_protocols"]
    assert "media.waveform" in by_id[1]["result"]["methods"]
    assert by_id[2]["result"]["echo"] == "한글 자막 ✓"
    assert by_id[3]["error"]["code"] == studio_bridge.METHOD_NOT_FOUND
    assert by_id[4]["error"]["code"] == studio_bridge.INVALID_PARAMS
    null_ids = [frame["error"]["code"] for frame in frames if frame.get("id", "absent") is None]
    assert null_ids == [studio_bridge.PARSE_ERROR, studio_bridge.INVALID_REQUEST, studio_bridge.INVALID_REQUEST]
    assert len(frames) == 1 + 4 + 3


def test_progress_notifications_precede_single_response_and_are_monotonic() -> None:
    frames = _run_inprocess(_req("job-a", "job.simulate", steps=40, interval_ms=0), wait=0.5)
    progress = [frame["params"] for frame in frames if frame.get("method") == "progress"]
    responses = [frame for frame in frames if frame.get("id") == "job-a"]
    assert len(responses) == 1 and responses[0]["result"]["steps"] == 40
    assert progress and progress[-1]["fraction"] == 1.0
    fractions = [item["fraction"] for item in progress]
    assert fractions == sorted(fractions)
    assert frames.index(responses[0]) > max(i for i, f in enumerate(frames) if f.get("method") == "progress")


def test_stray_engine_print_never_reaches_protocol_stream() -> None:
    script = (
        "import sys; from vea import studio_bridge as b\n"
        "orig = b.BridgeServer._ping\n"
        "def noisy(ctx, params):\n"
        "    print('engine chatter on stdout')\n"
        "    return orig(ctx, params)\n"
        "b.BridgeServer._ping = staticmethod(noisy)\n"
        "raise SystemExit(b.main())\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        input=(json.dumps(_req(1, "bridge.ping")) + "\n").encode(),
        capture_output=True,
        timeout=30,
        env={**os.environ, "PYTHONPATH": str(ENGINE_SRC)},
        check=False,
    )
    assert completed.returncode == 0
    frames = _frames(completed.stdout)
    assert [frame.get("method") or frame.get("id") for frame in frames] == ["bridge.ready", 1]
    assert b"engine chatter" in completed.stderr


class BridgeProcess:
    """Minimal host-side client, as a Tauri/PySide6 host would drive the sidecar."""

    def __init__(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "vea.studio_bridge"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "PYTHONPATH": str(ENGINE_SRC)},
        )
        self.frames: queue.Queue[dict] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.frames.put(json.loads(line))

    def send(self, message: dict) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        self.process.stdin.flush()

    def until(self, predicate, timeout: float = 20.0) -> list[dict]:
        seen: list[dict] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                frame = self.frames.get(timeout=0.2)
            except queue.Empty:
                continue
            seen.append(frame)
            if predicate(frame):
                return seen
        raise AssertionError(f"timed out; saw {seen[-5:]}")

    def close(self) -> int:
        self.send(_req(999, "bridge.shutdown"))
        assert self.process.stdin is not None
        self.process.stdin.close()
        return self.process.wait(timeout=10)


def test_cancel_running_job_over_real_pipes() -> None:
    bridge = BridgeProcess()
    try:
        bridge.until(lambda f: f.get("method") == "bridge.ready")
        bridge.send(_req(7, "job.simulate", steps=10_000, interval_ms=5))
        bridge.until(lambda f: f.get("method") == "progress")
        bridge.send(_req(8, "job.cancel", id=7))
        answers: dict[int, dict] = {}

        def collect(frame: dict) -> bool:
            if frame.get("id") in (7, 8):
                answers[frame["id"]] = frame
            return len(answers) == 2

        bridge.until(collect)
        assert answers[7]["error"]["code"] == studio_bridge.REQUEST_CANCELLED
        assert answers[8]["result"]["cancelled"] is True  # v1 adds job_id, state and meta
        bridge.send(_req(9, "bridge.ping"))
        bridge.until(lambda f: f.get("id") == 9)
    finally:
        assert bridge.close() == 0


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg not installed")
@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_waveform_peaks_for_unicode_path(tmp_path: Path, form: str) -> None:
    source = tmp_path / unicodedata.normalize(form, "한글 경로/샘플 클립.m4a")
    source.parent.mkdir()
    subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
         "-c:a", "aac", str(source)],
        check=True,
        timeout=60,
    )
    before = source.stat().st_mtime_ns, source.read_bytes()
    bridge = BridgeProcess()
    try:
        bridge.send(_req(1, "media.probe", path=str(source)))
        response = bridge.until(lambda f: f.get("id") == 1)[-1]
        assert "error" not in response, response
        probe = response["result"]
        assert probe["path"] == str(source.resolve())
        assert len(probe["audio_streams"]) == 1
        bridge.send(_req(2, "media.waveform", path=str(source), buckets=300))
        seen = bridge.until(lambda f: f.get("id") == 2)
        result = seen[-1]["result"]
        assert len(result["min"]) == len(result["max"])
        assert 270 <= len(result["min"]) <= 300  # never more than requested; decoder padding varies by FFmpeg build
        assert max(result["max"]) > 1000 and min(result["min"]) < -1000
        assert [f for f in seen if f.get("method") == "progress"][-1]["params"]["fraction"] == 1.0
        bridge.send(_req(3, "media.waveform", path=str(tmp_path / "missing.m4a")))
        assert bridge.until(lambda f: f.get("id") == 3)[-1]["error"]["code"] == studio_bridge.MEDIA_ERROR
    finally:
        assert bridge.close() == 0
    assert (source.stat().st_mtime_ns, source.read_bytes()) == before
