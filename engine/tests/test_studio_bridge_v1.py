"""AMO-28 / GUI-03: ``vea-studio-bridge-v1`` integration-alpha methods.

In-process tests cover dispatch rules (request id vs job id, stale epochs,
structured errors, no progress after the end). The ``BridgeProcess`` tests
start the real bridge as a child process over stdio NDJSON and drive the
whole alpha flow on paths with Korean letters and spaces: project create,
stream listing, rough cut, transcription (fake faster-whisper module on
``PYTHONPATH``, no model download), cancellation, handoff approval and build,
checkpoints and engine errors. Synthetic FFmpeg media only.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from vea import premiere_handoff, sample_project, studio_bridge, studio_bridge_methods
from vea.studio_bridge import BridgeServer, RequestContext

ENGINE_SRC = Path(__file__).resolve().parents[1] / "src"
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
NEEDS_FFMPEG = pytest.mark.skipif(not HAS_FFMPEG, reason="FFmpeg not installed")
ALLOW_NON_WINDOWS = sys.platform not in {"win32", "darwin"}

FAKE_WHISPER = '''
import os, time
from types import SimpleNamespace
__version__ = "0.0-bridge-test"

def _delay():
    path = os.environ.get("VEA_FAKE_WHISPER_DELAY_FILE")
    try:
        return float(open(path, encoding="utf-8").read().strip()) if path else 0.0
    except (OSError, ValueError):
        return 0.0

class WhisperModel:
    def __init__(self, name, device="cpu", compute_type="int8", **options):
        self.name = name

    def transcribe(self, path, **kwargs):
        delay = _delay()
        def segments():
            for index in range(6):
                time.sleep(delay)
                yield SimpleNamespace(start=index * 0.9, end=index * 0.9 + 0.6, text=f" 합성 문장 {index}",
                                      avg_logprob=-0.1, no_speech_prob=0.0, words=None)
        return segments(), SimpleNamespace(language="ko", language_probability=0.9)
'''


def _frames(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.decode("ascii").splitlines() if line]


def _req(request_id, method, **params) -> dict:
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params:
        message["params"] = params
    return message


def _run_inprocess(*messages: object, wait: float = 0.0, sequential: bool = False) -> list[dict]:
    """Feed ``messages`` to an in-process bridge.

    ``sequential=True`` sends the next line only after the previous request was
    answered, like a host awaiting each call, so request acceptance order (and
    the epoch captured with it) never depends on worker-thread timing.
    """
    lines = [(json.dumps(item).encode("utf-8") if not isinstance(item, bytes) else item) + b"\n" for item in messages]
    ids = [item.get("id") if isinstance(item, dict) else None for item in messages]
    out = io.BytesIO()

    def answered(request_id) -> bool:
        return any(frame.get("id") == request_id and ("result" in frame or "error" in frame)
                   for frame in _frames(out.getvalue()))

    def stdin():
        for line, request_id in zip(lines, ids):
            yield line
            if sequential and request_id is not None:
                deadline = time.monotonic() + 30
                while not answered(request_id):
                    assert time.monotonic() < deadline, f"no response to request {request_id}"
                    time.sleep(0.005)
            else:
                time.sleep(0.02)  # let worker-thread calls answer in order, like a live host
        if wait:
            time.sleep(wait)

    assert BridgeServer(stdin(), out, log=io.StringIO()).serve() == 0
    return _frames(out.getvalue())


def _by_id(frames: list[dict]) -> dict:
    return {frame["id"]: frame for frame in frames if frame.get("id") is not None}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -- in-process --------------------------------------------------------------


def test_v1_errors_are_structured_and_carry_meta(tmp_path: Path) -> None:
    frames = _run_inprocess(
        _req(1, "bridge.hello", protocol="vea-studio-bridge-v9"),
        _req(2, "project.status", project_dir=str(tmp_path / "없는 프로젝트")),
        _req(3, "project.status"),
        _req(4, "job.status", job_id="job-missing"),
        _req(5, "roughcut.generate", project_dir=str(tmp_path / "없는 프로젝트")),
        _req(6, "bridge.hello", protocol="vea-studio-bridge-v0"),
    )
    by_id = _by_id(frames)
    assert by_id[1]["error"]["code"] == studio_bridge.PROTOCOL_MISMATCH
    assert by_id[2]["error"]["code"] == studio_bridge.PROJECT_ERROR
    assert by_id[2]["error"]["data"]["error_code"] == "PROJECT_NOT_FOUND"
    assert by_id[3]["error"]["data"]["error_code"] == "PROJECT_NOT_OPEN"
    assert by_id[4]["error"]["code"] == studio_bridge.JOB_NOT_FOUND
    assert by_id[5]["error"]["data"]["error_code"] == "PROJECT_NOT_FOUND"
    assert by_id[6]["result"]["protocol"] == "vea-studio-bridge-v1"
    for request_id in (2, 3, 4, 5):
        meta = by_id[request_id]["error"]["data"]["meta"]
        assert meta["request_id"] == request_id and meta["protocol"] == "vea-studio-bridge-v1"
    seqs = [_meta_of(frame)["seq"] for frame in frames if _meta_of(frame)]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)


def _meta_of(frame: dict) -> dict | None:
    for holder in (frame.get("result"), frame.get("params"), (frame.get("error") or {}).get("data")):
        if isinstance(holder, dict) and isinstance(holder.get("meta"), dict):
            return holder["meta"]
    return None


def test_engine_exception_and_system_exit_do_not_stop_the_bridge(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(self, ctx, params):
        raise RuntimeError("synthetic engine failure 한글")

    def leave(self, ctx, params):
        raise SystemExit(3)

    monkeypatch.setattr(studio_bridge_methods.EngineMethods, "checkpoint_list", boom)
    monkeypatch.setattr(studio_bridge_methods.EngineMethods, "diagnostics_check", leave)
    frames = _run_inprocess(
        _req(1, "checkpoint.list", project_dir=str(tmp_path)),
        _req(2, "diagnostics.check"),
        _req(3, "bridge.ping", echo="살아 있음"),
    )
    by_id = _by_id(frames)
    assert by_id[1]["error"]["code"] == studio_bridge.INTERNAL_ERROR
    assert by_id[1]["error"]["data"]["exception_type"] == "RuntimeError"
    assert by_id[1]["error"]["data"]["error_code"] == "ENGINE_EXCEPTION"
    assert by_id[2]["error"]["code"] == studio_bridge.INTERNAL_ERROR
    assert by_id[2]["error"]["data"]["exception_type"] == "SystemExit"
    assert by_id[3]["result"]["echo"] == "살아 있음"


def test_project_create_open_epochs_and_stale_requests(tmp_path: Path) -> None:
    first = tmp_path / "한글 경로" / "첫 프로젝트"
    second = tmp_path / "한글 경로" / "둘째 프로젝트"
    frames = _run_inprocess(
        _req(1, "project.create", project_dir=str(first), title="첫 프로젝트"),
        _req(2, "project.create", project_dir=str(first)),
        _req(3, "project.create", project_dir=str(second)),
        _req(4, "project.status", expect_project_epoch=1),
        _req(5, "project.status", expect_project_epoch=2),
        _req(6, "project.open", project_dir=str(first)),
        _req(7, "checkpoint.list"),
        sequential=True,
    )
    by_id = _by_id(frames)
    assert by_id[1]["result"]["project_epoch"] == 1
    assert by_id[1]["result"]["project"]["title"] == "첫 프로젝트"
    assert (first / "project.json").is_file() and (first / "10_REPORTS").is_dir()
    assert by_id[2]["error"]["data"]["error_code"] == "PROJECT_EXISTS"
    assert by_id[3]["result"]["project_epoch"] == 2
    assert by_id[4]["error"]["code"] == studio_bridge.STALE_REQUEST
    assert by_id[4]["error"]["data"] | {"meta": None} == {
        "error_code": "STALE_PROJECT_EPOCH", "expected_project_epoch": 1, "current_project_epoch": 2, "meta": None}
    assert by_id[5]["result"]["project"]["project_dir"] == str(second.resolve())
    assert by_id[5]["result"]["meta"]["project_epoch"] == 2
    assert by_id[6]["result"]["project_epoch"] == 3
    assert by_id[7]["result"]["readable"] is False and by_id[7]["result"]["stages"] == []
    assert not (first / "checkpoint.json").exists()  # listing never writes


def test_concurrent_project_create_for_one_folder_creates_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Two overlapping creates for one folder: one project, one PROJECT_EXISTS, no rewrite.

    Events, not sleeps, pin the overlap: the first create is held inside
    ``initialize_project`` (past the existence check) until the second create
    has reached the create lock. Whichever request wins, the other must get
    PROJECT_EXISTS and the winner's metadata must stay on disk.
    """
    target = tmp_path / "동시 생성"
    real_initialize = studio_bridge_methods.initialize_project
    real_init = studio_bridge_methods.EngineMethods.__init__
    initializing = threading.Event()  # a create passed the check and is writing
    second_at_lock = threading.Event()  # another create is at the create lock
    release = threading.Event()
    initialize_calls: list[str] = []
    arrivals: list[str] = []
    arrivals_lock = threading.Lock()

    class SpyLock:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __enter__(self):
            with arrivals_lock:
                arrivals.append(threading.current_thread().name)
                if len(arrivals) == 2:
                    second_at_lock.set()
            return self._inner.__enter__()

        def __exit__(self, *exc):
            return self._inner.__exit__(*exc)

    def spy_init(self, server) -> None:
        real_init(self, server)
        self._create_lock = SpyLock(self._create_lock)

    def held_initialize(root, title, source=None, **kwargs):
        initialize_calls.append(title)
        initializing.set()
        assert release.wait(10), "test never released the first create"
        return real_initialize(root, title, source, **kwargs)

    monkeypatch.setattr(studio_bridge_methods.EngineMethods, "__init__", spy_init)
    monkeypatch.setattr(studio_bridge_methods, "initialize_project", held_initialize)
    requests = [
        _req(1, "project.create", project_dir=str(target), title="첫 생성"),
        _req(2, "project.create", project_dir=str(target), title="둘째 생성"),
    ]
    out = io.BytesIO()
    gates: list[bool] = []

    def stdin():
        yield json.dumps(requests[0]).encode("utf-8") + b"\n"
        gates.append(initializing.wait(10))
        yield json.dumps(requests[1]).encode("utf-8") + b"\n"
        gates.append(second_at_lock.wait(10))
        release.set()  # only now may the first create finish writing

    assert BridgeServer(stdin(), out, log=io.StringIO()).serve() == 0
    assert gates == [True, True], "the two creates never overlapped at the create lock"
    by_id = _by_id(_frames(out.getvalue()))
    winners = [rid for rid in (1, 2) if "result" in by_id[rid]]
    losers = [rid for rid in (1, 2) if "error" in by_id[rid]]
    assert len(winners) == 1 and len(losers) == 1
    assert by_id[losers[0]]["error"]["data"]["error_code"] == "PROJECT_EXISTS"
    assert len(initialize_calls) == 1  # the loser never reached initialize_project
    winner = by_id[winners[0]]["result"]["project"]
    assert initialize_calls == [winner["title"]]
    metadata = json.loads((target / "project.json").read_text(encoding="utf-8"))
    assert metadata["title"] == winner["title"]
    assert metadata["project_id"] == winner["project_id"]


def test_delayed_call_keeps_the_project_open_at_acceptance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A handoff.build accepted for A must not write into B when B opens before it runs."""
    first = tmp_path / "프로젝트 A"
    second = tmp_path / "프로젝트 B"
    gate = threading.Event()
    built_for: list[Path] = []
    original_spawn = BridgeServer._spawn

    def delayed_spawn(self, name, target):
        if name == "vea-bridge-handoff.build":
            def held() -> None:
                assert gate.wait(10)  # the call runs only after project.open B finished
                target()
            return original_spawn(self, name, held)
        return original_spawn(self, name, target)

    def spy_build(project_dir, **expected):
        root = Path(project_dir)
        built_for.append(root)
        folder = root / "06_HANDOFF" / "premiere" / "spy-approval"
        folder.mkdir(parents=True)  # stands in for the bundle the real build writes
        return {"status": "ready", "reused": False, "folder": folder, "media_check": {"status": "complete"},
                "manifest": {"approval_id": "spy-approval", "clip_count": 0, "cue_count": 0, "dropped_cue_count": 0}}

    monkeypatch.setattr(BridgeServer, "_spawn", delayed_spawn)
    monkeypatch.setattr(studio_bridge_methods.premiere_handoff, "build_bundle", spy_build)
    lines = [
        _req(1, "project.create", project_dir=str(first)),
        _req(2, "project.create", project_dir=str(second)),
        _req(3, "project.open", project_dir=str(first)),
        _req(4, "handoff.build", expect_project_epoch=3),
        _req(5, "project.open", project_dir=str(second)),
    ]
    out = io.BytesIO()

    def stdin():
        for line in lines:
            yield json.dumps(line).encode("utf-8") + b"\n"
            time.sleep(0.1)
        time.sleep(0.2)
        gate.set()
        time.sleep(0.5)

    assert BridgeServer(stdin(), out, log=io.StringIO()).serve() == 0
    by_id = _by_id(_frames(out.getvalue()))
    assert by_id[5]["result"]["project_epoch"] == 4
    assert built_for == [first.resolve()]
    assert by_id[4]["result"]["folder"].startswith(str(first.resolve()))
    assert by_id[4]["result"]["meta"]["project_epoch"] == 3
    assert by_id[4]["result"]["meta"]["current_project_epoch"] == 4
    assert not (second / "06_HANDOFF" / "premiere").exists()


def test_hello_advertises_handoff_build_expectations() -> None:
    by_id = _by_id(_run_inprocess(_req(1, "bridge.hello")))
    capabilities = by_id[1]["result"]["capabilities"]
    assert capabilities["handoff.build"] == ["expected_approval_id", "expected_plan_id"]
    assert set(capabilities) <= set(by_id[1]["result"]["methods"])


def test_handoff_build_rejects_malformed_expectations(tmp_path: Path) -> None:
    by_id = _by_id(_run_inprocess(
        _req(1, "project.create", project_dir=str(tmp_path / "p")),
        _req(2, "handoff.build", expected_approval_id=""),
        _req(3, "handoff.build", expected_plan_id=7),
        sequential=True,
    ))
    for request_id in (2, 3):
        assert by_id[request_id]["error"]["code"] == studio_bridge.INVALID_PARAMS


def test_no_progress_after_job_finished_and_job_seq_is_monotonic() -> None:
    out = io.BytesIO()
    server = BridgeServer(iter(()), out, log=io.StringIO())
    ctx = RequestContext("req-1", "test.job", 0)
    job = server.new_job(ctx, "test.job")
    server._register(job)
    progress = server._progress_fn(job)
    progress(0.25, "a")
    progress(0.1, "b")  # never moves backwards
    server._finish(job, "succeeded", result={"ok": True})
    progress(0.9, "late")  # a late report after the end is dropped
    server._finish(job, "failed", error={"code": 1})  # only one terminal frame
    frames = _frames(out.getvalue())
    assert [frame["method"] for frame in frames] == ["job.progress", "job.progress", "job.finished"]
    assert [frame["params"]["job_seq"] for frame in frames] == [1, 2, 3]
    assert frames[1]["params"]["fraction"] == 0.25
    assert all(frame["params"]["job_id"] == job.job_id and frame["params"]["request_id"] == "req-1" for frame in frames)
    assert frames[-1]["params"]["state"] == "succeeded"


def test_handoff_approve_requires_confirmation(tmp_path: Path) -> None:
    project = tmp_path / "프로젝트"
    frames = _run_inprocess(
        _req(1, "project.create", project_dir=str(project)),
        _req(2, "handoff.approve"),
        _req(3, "handoff.approve", confirm=True),
        _req(4, "handoff.build"),
        sequential=True,
    )
    by_id = _by_id(frames)
    assert by_id[2]["error"]["data"]["error_code"] == "APPROVAL_CONFIRMATION_REQUIRED"
    assert by_id[3]["error"]["data"]["error_code"] == "APPROVAL_CONFIRMATION_REQUIRED"
    assert by_id[4]["error"]["code"] == studio_bridge.APPROVAL_ERROR
    assert by_id[4]["error"]["data"]["error_code"] == "APPROVAL_REQUIRED"
    assert not (project / "06_HANDOFF" / "premiere").exists()


# -- real child process ----------------------------------------------------------


class BridgeProcess:
    """Host-side client that records every frame, as a GUI host would."""

    def __init__(self, extra_path: Path | None = None, env: dict[str, str] | None = None) -> None:
        python_path = [str(ENGINE_SRC)]
        if extra_path is not None:
            python_path.insert(0, str(extra_path))
        self.process = subprocess.Popen(
            [sys.executable, "-m", "vea.studio_bridge"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, **(env or {}), "PYTHONPATH": os.pathsep.join(python_path)},
        )
        self.frames: list[dict] = []
        self._queue: queue.Queue[dict] = queue.Queue()
        self._next_id = 100
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            line.decode("ascii")  # protocol frames are ASCII-only
            frame = json.loads(line)
            self.frames.append(frame)
            self._queue.put(frame)

    def send(self, message: dict) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        self.process.stdin.flush()

    def until(self, predicate, timeout: float = 90.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                frame = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if predicate(frame):
                return frame
        raise AssertionError(f"timed out; last frames {self.frames[-5:]}")

    def call(self, method: str, timeout: float = 90.0, **params) -> dict:
        self._next_id += 1
        request_id = f"r-{self._next_id}"
        self.send(_req(request_id, method, **params))
        return self.until(lambda frame: frame.get("id") == request_id, timeout)

    def finished(self, job_id: str, timeout: float = 120.0) -> dict:
        for frame in self.frames:
            if frame.get("method") == "job.finished" and frame["params"]["job_id"] == job_id:
                return frame["params"]
        return self.until(lambda f: f.get("method") == "job.finished" and f["params"]["job_id"] == job_id, timeout)["params"]

    def job_frames(self, job_id: str) -> list[dict]:
        return [f for f in self.frames if f.get("method", "").startswith("job.") and f["params"].get("job_id") == job_id]

    def close(self) -> int:
        self.send(_req("bye", "bridge.shutdown"))
        assert self.process.stdin is not None
        self.process.stdin.close()
        return self.process.wait(timeout=30)


def _assert_job_stream(bridge: BridgeProcess, accepted: dict, finished: dict) -> None:
    """Request id and job id stay separate; nothing about a job follows its end."""
    job_id = accepted["result"]["job_id"]
    assert job_id != accepted["id"] and job_id.startswith("job-")
    frames = bridge.job_frames(job_id)
    assert frames[-1]["method"] == "job.finished"
    assert all(frame["params"]["request_id"] == accepted["id"] for frame in frames)
    seqs = [frame["params"]["job_seq"] for frame in frames]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    accepted_seq = accepted["result"]["meta"]["seq"]
    assert all(frame["params"]["meta"]["seq"] > accepted_seq for frame in frames)
    assert finished["meta"]["job_id"] == job_id


@pytest.fixture
def fake_modules(tmp_path: Path) -> Path:
    folder = tmp_path / "fake modules"
    (folder / "faster_whisper").mkdir(parents=True)
    (folder / "faster_whisper" / "__init__.py").write_text(FAKE_WHISPER, encoding="utf-8")
    return folder


@NEEDS_FFMPEG
def test_alpha_flow_over_real_process_with_korean_paths(tmp_path: Path, fake_modules: Path) -> None:
    workspace = tmp_path / "VEA 작업 공간"
    sample = workspace / "원본 폴더"
    sample_project.create_sample(sample)
    source = sample / sample_project.SOURCE_NAME
    source_before = (_sha256(source), source.stat().st_mtime_ns)
    project = workspace / "고객 A 프로젝트"
    delay_file = tmp_path / "delay.txt"
    delay_file.write_text("0", encoding="utf-8")
    bridge = BridgeProcess(fake_modules, {"VEA_FAKE_WHISPER_DELAY_FILE": str(delay_file)})
    try:
        ready = bridge.until(lambda f: f.get("method") == "bridge.ready")
        assert ready["params"]["protocol"] == "vea-studio-bridge-v1"

        created = bridge.call("project.create", project_dir=str(project), source=str(source), title="고객 A 프로젝트")
        assert created["result"]["project"]["source_file"] == str(source.resolve())
        epoch = created["result"]["project_epoch"]

        streams = bridge.call("media.streams")["result"]
        assert [item["title"] for item in streams["audio_streams"]] == ["Voice", "BGM"]
        assert streams["path"] == str(source.resolve())

        preview = bridge.call("roughcut.preview", instructions=sample_project.INSTRUCTIONS)["result"]
        assert preview["writes_files"] is False and len(preview["instructions"]["edits"]) == 3
        assert preview["current_edit_map"] is None

        accepted = bridge.call("roughcut.generate", expect_project_epoch=epoch,
                               instructions_file=str(sample / sample_project.INSTRUCTIONS_NAME),
                               transcribe_streams=[1], output_streams=[1])
        finished = bridge.finished(accepted["result"]["job_id"])
        assert finished["state"] == "succeeded", finished
        _assert_job_stream(bridge, accepted, finished)
        assert finished["result"]["edit_map"]["clip_count"] == 3
        assert finished["result"]["project"]["artifacts"]["04_ROUGHCUT/roughcut.xml"] is True

        listing = bridge.call("checkpoint.list")["result"]
        assert listing["resumable"] is True
        assert {item["name"]: item["status"] for item in listing["stages"]}["media_probe"] == "completed"

        resumed = bridge.call("checkpoint.resume")
        resumed_done = bridge.finished(resumed["result"]["job_id"])
        assert resumed_done["state"] == "succeeded", resumed_done
        assert resumed_done["result"]["exit_code"] == 0
        assert resumed_done["result"]["project"]["artifacts"]["04_ROUGHCUT/edit_map.json"] is True

        accepted = bridge.call("transcription.start", device="cpu", model="tiny", allow_non_windows=ALLOW_NON_WINDOWS)
        job_id = accepted["result"]["job_id"]
        finished = bridge.finished(job_id)
        assert finished["state"] == "succeeded", finished
        _assert_job_stream(bridge, accepted, finished)
        fractions = [f["params"]["fraction"] for f in bridge.job_frames(job_id)
                     if f["method"] == "job.progress" and f["params"]["fraction"] is not None]
        assert fractions and fractions == sorted(fractions) and fractions[-1] == 1.0
        assert any(f["params"]["stage"].startswith("transcribe:") for f in bridge.job_frames(job_id) if f["method"] == "job.progress")
        status = bridge.call("transcription.status", job_id=job_id)["result"]
        assert status["job"]["state"] == "succeeded" and status["last_progress_record"]["terminal_status"] == "completed"
        assert (project / "07_TRANSCRIPTS" / "transcript.srt").is_file()

        silence = bridge.call("silence.analyze")
        silence_done = bridge.finished(silence["result"]["job_id"])
        # No human-reviewed SRT yet: the CLI holds with exit code 2, which is a
        # finished job that needs review, not a failure.
        assert silence_done["state"] == "succeeded", silence_done
        assert (silence_done["result"]["exit_code"], silence_done["result"]["outcome"]) == (2, "needs_review")

        handoff = bridge.call("handoff.preview")["result"]
        assert handoff["approvable"] is True and handoff["writes_files"] is False
        refused = bridge.call("handoff.approve", confirm=True, expected_plan_id="plan-that-was-never-shown")
        assert refused["error"]["data"]["error_code"] == "PLAN_CHANGED"
        assert not (project / premiere_handoff.APPROVAL_FILE).exists()
        hello = bridge.call("bridge.hello")["result"]
        assert {"expected_approval_id", "expected_plan_id"} <= set(hello["capabilities"]["handoff.build"])
        replaced = bridge.call("handoff.approve", confirm=True, expected_plan_id=handoff["plan_id"])["result"]
        approved = bridge.call("handoff.approve", confirm=True, expected_plan_id=handoff["plan_id"])["result"]
        assert approved["plan_id"] == handoff["plan_id"]
        stale_id, current_id = replaced["approval"]["approval_id"], approved["approval"]["approval_id"]
        assert stale_id != current_id  # the second approval replaced the first
        bundle_root = project / premiere_handoff.BUNDLE_ROOT

        def bundle_entries() -> list[str]:
            return sorted(path.name for path in bundle_root.iterdir()) if bundle_root.exists() else []

        # A host still holding the replaced approval (or another plan) is refused
        # before anything is written: no folder for either approval appears.
        for expectation, changed in (
            ({"expected_approval_id": stale_id}, ["approval_id"]),
            ({"expected_plan_id": "plan-that-was-never-shown"}, ["plan_id"]),
            ({"expected_approval_id": stale_id, "expected_plan_id": handoff["plan_id"]}, ["approval_id"]),
        ):
            refused = bridge.call("handoff.build", **expectation)
            assert refused["error"]["code"] == studio_bridge.APPROVAL_ERROR, refused
            data = refused["error"]["data"]
            assert data["error_code"] == "APPROVAL_MISMATCH" and data["changed_fields"] == changed
            assert data["current_approval_id"] == current_id and data["current_plan_id"] == handoff["plan_id"]
            assert bundle_entries() == []

        built = bridge.call("handoff.build", expected_approval_id=current_id,
                            expected_plan_id=handoff["plan_id"])["result"]
        assert built["status"] == "ready" and built["approval_id"] == current_id
        assert built["plan_id"] == handoff["plan_id"]
        assert Path(built["folder"]).is_dir() and Path(built["folder"]).is_relative_to(project.resolve())
        assert bundle_entries() == [current_id]
        refused = bridge.call("handoff.build", expected_approval_id=stale_id)
        assert refused["error"]["data"]["error_code"] == "APPROVAL_MISMATCH"
        assert bundle_entries() == [current_id]
        rebuilt = bridge.call("handoff.build")["result"]  # no expectation: unchanged behaviour
        assert rebuilt["reused"] is True  # an existing bundle is checked, never overwritten

        diagnostics = bridge.call("diagnostics.check")["result"]
        assert diagnostics["report"]["checks"] and diagnostics["exit_code"] in (0, 1, 2)
    finally:
        assert bridge.close() == 0
    assert (_sha256(source), source.stat().st_mtime_ns) == source_before


@NEEDS_FFMPEG
def test_cancel_conflict_and_engine_errors_over_real_process(tmp_path: Path, fake_modules: Path) -> None:
    project = tmp_path / "취소 시험 프로젝트"
    audio_dir = tmp_path / "음성 파일"
    audio_dir.mkdir()
    audio = audio_dir / "긴 녹음 파일.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "sine=frequency=300:duration=6",
                    "-ar", "16000", "-ac", "1", str(audio)], check=True, timeout=60)
    delay_file = tmp_path / "delay.txt"
    delay_file.write_text("3", encoding="utf-8")
    bridge = BridgeProcess(fake_modules, {"VEA_FAKE_WHISPER_DELAY_FILE": str(delay_file)})
    try:
        bridge.until(lambda f: f.get("method") == "bridge.ready")
        bridge.call("project.create", project_dir=str(project))

        bad = bridge.call("roughcut.generate")
        assert bad["error"]["data"]["error_code"] == "INSTRUCTIONS_REQUIRED"

        failing = bridge.call("transcription.start", audio=str(audio), backend="no-such-backend",
                              allow_non_windows=ALLOW_NON_WINDOWS)
        failed = bridge.finished(failing["result"]["job_id"])
        assert failed["state"] == "failed"
        assert failed["error"]["code"] == studio_bridge.ENGINE_ERROR
        assert failed["error"]["data"]["error_code"] == "ENGINE_COMMAND_FAILED"
        assert failed["error"]["data"]["exit_code"] == 1
        assert failed["error"]["data"]["recovery_code"] == "UNEXPECTED_ERROR"

        accepted = bridge.call("transcription.start", audio=str(audio), device="cpu", model="tiny",
                               transcript_name="cancel_probe", allow_non_windows=ALLOW_NON_WINDOWS)
        job_id = accepted["result"]["job_id"]
        bridge.until(lambda f: f.get("method") == "job.progress" and f["params"]["job_id"] == job_id
                     and f["params"]["stage"].startswith("transcribe:"))
        conflict = bridge.call("silence.analyze")
        assert conflict["error"]["code"] == studio_bridge.JOB_CONFLICT
        assert conflict["error"]["data"]["job_id"] == job_id
        running = bridge.call("job.status", job_id=job_id)["result"]["job"]
        assert running["state"] == "running"
        started = time.monotonic()
        cancel = bridge.call("job.cancel", job_id=job_id)
        assert cancel["result"]["cancelled"] is True and cancel["result"]["job_id"] == job_id
        finished = bridge.finished(job_id, timeout=30)
        assert finished["state"] == "cancelled"
        assert finished["error"]["code"] == studio_bridge.REQUEST_CANCELLED
        assert time.monotonic() - started < 15
        _assert_job_stream(bridge, accepted, finished)
        again = bridge.call("job.cancel", job_id=job_id)["result"]
        assert again == {**again, "cancelled": False, "reason": "already_finished"}

        time.sleep(1.0)  # anything late would have arrived by now
        assert bridge.job_frames(job_id)[-1]["method"] == "job.finished"
        status = bridge.call("project.status")["result"]["project"]
        assert status["busy_job_id"] is None and status["active_jobs"] == []
        assert not (project / "07_TRANSCRIPTS" / "cancel_probe.srt").exists()
        assert bridge.call("bridge.ping", echo="취소 뒤에도 응답")["result"]["echo"] == "취소 뒤에도 응답"
    finally:
        assert bridge.close() == 0
