"""stdio JSON-RPC bridge between a VEA Studio desktop host and the VEA engine.

Protocol ``vea-studio-bridge-v1`` (see ``docs/VEA_STUDIO_BRIDGE_PROTOCOL.md``)
is the first integration-alpha contract. It keeps every
``vea-studio-bridge-v0`` method (GUI-01 spike) with the same parameters and
result fields, so v0 hosts keep working; v1 only adds fields and methods.

* Framing: one JSON-RPC 2.0 message per line (NDJSON) on stdin/stdout,
  UTF-8 in, ASCII-escaped JSON out, so Windows code pages and pipes never see
  raw non-ASCII bytes. ``\\n`` is the only delimiter; ``\\r\\n`` is accepted.
* stdout carries protocol frames only. ``sys.stdout`` is rebound to stderr
  while the bridge runs so a stray ``print`` in engine code cannot corrupt
  the stream. Logs go to stderr.
* The request ``id`` belongs to the host; the ``job_id`` belongs to the
  bridge. A v1 job method answers its request at once with a ``job_id``, then
  streams ``job.progress`` and ends with exactly one ``job.finished``. Nothing
  about a job is sent after its ``job.finished``.
* Every v1 result, error and notification carries ``meta`` (``session_id``,
  frame ``seq``, ``project_epoch``, ``request_id``/``job_id``, per-job
  ``job_seq``) so a host can drop late answers about a project or job it has
  moved away from.
* Engine failures become structured error responses; an exception in a method
  never ends the bridge. Pipeline work (rough cut, transcription, silence
  analysis, resume) runs the unchanged ``vea`` CLI in a child process, so a
  crash there stays in the child and cancellation can stop it.

The bridge never writes, moves or deletes source media. Project writes happen
only through the existing engine functions and CLI commands, with their own
overwrite and approval rules.
"""

from __future__ import annotations

import itertools
import json
import math
import platform
import shutil
import subprocess
import sys
import threading
import time
import uuid
from array import array
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Callable

from . import __version__
from .media import OFFLINE_MEDIA_PROTOCOL_WHITELIST, MediaToolError, probe_media, require_binary

PROTOCOL = "vea-studio-bridge-v1"
PROTOCOL_V0 = "vea-studio-bridge-v0"
SUPPORTED_PROTOCOLS = (PROTOCOL, PROTOCOL_V0)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
MEDIA_ERROR = -32001
PROJECT_ERROR = -32002
ENGINE_ERROR = -32003
JOB_CONFLICT = -32004
STALE_REQUEST = -32005
APPROVAL_ERROR = -32006
LICENSE_ERROR = -32007
JOB_NOT_FOUND = -32008
PROTOCOL_MISMATCH = -32009
REQUEST_CANCELLED = -32800

MAX_WAVEFORM_BUCKETS = 20_000
PROGRESS_MIN_INTERVAL_SECONDS = 0.05
FINISHED_JOBS_KEPT = 200
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})


class BridgeError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class JobCancelled(Exception):
    pass


@dataclass
class RequestContext:
    """What the bridge knew when it accepted a request."""

    request_id: int | str | None
    method: str
    project_epoch: int
    # The open project at acceptance, captured under the same lock as the
    # epoch. Methods use it when ``project_dir`` is omitted, so a call that
    # runs later on a worker thread never retargets a project opened since.
    project_dir: str | None = None


@dataclass
class Job:
    job_id: str
    request_id: int | str
    method: str
    legacy: bool = False
    project_dir: str | None = None
    project_epoch: int = 0
    cancellable: bool = True
    cancel_event: threading.Event = field(default_factory=threading.Event)
    process: subprocess.Popen[bytes] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    state: str = "running"
    job_seq: int = 0
    fraction: float | None = None
    stage: str | None = None
    message: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    result: Any = None
    error: dict[str, Any] | None = None
    last_progress_sent: float = 0.0

    def snapshot(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "job_id": self.job_id,
            "request_id": self.request_id,
            "method": self.method,
            "state": self.state,
            "job_seq": self.job_seq,
            "fraction": self.fraction,
            "stage": self.stage,
            "message": self.message,
            "project_dir": self.project_dir,
            "project_epoch": self.project_epoch,
            "cancellable": self.cancellable,
            "cancel_requested": self.cancel_event.is_set(),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }
        if self.state == "succeeded":
            data["result"] = self.result
        if self.error is not None:
            data["error"] = self.error
        return data


ProgressFn = Callable[..., None]
JobRunner = Callable[[Job, ProgressFn], Any]


@dataclass(frozen=True)
class Method:
    """``kind``: inline (reader thread), call (worker thread, one response),
    job (v1: accepted response + job notifications), legacy (v0 job: progress
    keyed by request id, then one response)."""

    kind: str
    handler: Callable[..., Any]


class BridgeServer:
    def __init__(self, stdin: BinaryIO, stdout: BinaryIO, *, log: Any = None) -> None:
        from . import studio_bridge_methods as engine_methods

        self._stdin = stdin
        self._stdout = stdout
        self._log = log if log is not None else sys.stderr
        self._write_lock = threading.Lock()
        self._seq = itertools.count(1)
        self._job_counter = itertools.count(1)
        self.session_id = uuid.uuid4().hex[:12]
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._legacy_jobs: dict[int | str, Job] = {}
        self._jobs_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._shutdown = threading.Event()
        self._state_lock = threading.Lock()
        self.project_epoch = 0
        self.project: dict[str, Any] | None = None
        self._busy_projects: dict[str, str] = {}
        self.engine = engine_methods.EngineMethods(self)
        self.engine_capabilities = engine_methods.CAPABILITIES
        self._methods: dict[str, Method] = {
            # v0 surface, unchanged parameters and result fields.
            "bridge.hello": Method("inline", self._hello),
            "bridge.ping": Method("inline", self._ping),
            "bridge.shutdown": Method("inline", self._request_shutdown),
            "job.cancel": Method("inline", self._cancel),
            "media.probe": Method("call", self._probe),
            "job.simulate": Method("legacy", self._simulate),
            "media.waveform": Method("legacy", self._waveform),
            # v1 additions.
            "job.status": Method("inline", self._job_status),
            "job.list": Method("inline", self._job_list),
            **self.engine.methods(),
        }

    # -- framing -----------------------------------------------------------
    def send(self, message: dict[str, Any]) -> None:
        with self._write_lock:
            meta = _frame_meta(message)
            if meta is not None:
                meta["seq"] = next(self._seq)
            line = json.dumps(message, ensure_ascii=True, separators=(",", ":"), default=str) + "\n"
            try:
                self._stdout.write(line.encode("ascii"))
                self._stdout.flush()
            except (BrokenPipeError, ValueError, OSError):
                # Host went away; stop reading instead of raising in a worker thread.
                self._shutdown.set()

    def meta(self, ctx: RequestContext | None = None, job: Job | None = None) -> dict[str, Any]:
        with self._state_lock:
            current = self.project_epoch
        data: dict[str, Any] = {
            "protocol": PROTOCOL,
            "session_id": self.session_id,
            "seq": None,  # filled in send() so it follows the real frame order
            "project_epoch": job.project_epoch if job else (ctx.project_epoch if ctx else current),
            "current_project_epoch": current,
        }
        if job is not None:
            data.update({"request_id": job.request_id, "job_id": job.job_id, "job_seq": job.job_seq})
        elif ctx is not None:
            data["request_id"] = ctx.request_id
        return data

    def _respond(self, ctx: RequestContext, result: Any, job: Job | None = None) -> None:
        if ctx.request_id is None:
            return
        if isinstance(result, dict):
            result = {**result, "meta": self.meta(ctx, job)}
        self.send({"jsonrpc": "2.0", "id": ctx.request_id, "result": result})

    def _error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        self.send({"jsonrpc": "2.0", "id": request_id, "error": error})

    def _error_for(self, ctx: RequestContext, exc: BridgeError, job: Job | None = None) -> None:
        if ctx.request_id is None:
            return
        data = dict(exc.data) if isinstance(exc.data, dict) else ({"detail": exc.data} if exc.data is not None else {})
        data["meta"] = self.meta(ctx, job)
        self._error(ctx.request_id, exc.code, exc.message, data)

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    # -- main loop ---------------------------------------------------------
    def serve(self) -> int:
        self.notify(
            "bridge.ready",
            {
                "protocol": PROTOCOL,
                "compatible_protocols": [PROTOCOL_V0],
                "engine_version": __version__,
                "session_id": self.session_id,
            },
        )
        for raw in self._stdin:
            if self._shutdown.is_set():
                break
            line = raw.strip()
            if not line:
                continue
            try:
                self._handle_line(line)
            except Exception as exc:  # noqa: BLE001 - the reader loop must survive anything
                print(f"[bridge] dispatch failed: {type(exc).__name__}: {exc}", file=self._log)
                self._error(None, INTERNAL_ERROR, "Internal error", {"error_code": "BRIDGE_DISPATCH_FAILED", "exception_type": type(exc).__name__})
            if self._shutdown.is_set():
                break
        self._cancel_all()
        deadline = time.monotonic() + 20
        for thread in list(self._threads):
            thread.join(timeout=max(0.1, deadline - time.monotonic()))
        return 0

    def _handle_line(self, line: bytes) -> None:
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(None, PARSE_ERROR, "Parse error", {"detail": type(exc).__name__})
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            request_id = message.get("id") if isinstance(message, dict) else None
            if isinstance(request_id, bool) or not isinstance(request_id, (int, str)):
                request_id = None
            self._error(request_id, INVALID_REQUEST, "Invalid Request")
            return
        request_id = message.get("id")
        if request_id is not None and (isinstance(request_id, bool) or not isinstance(request_id, (int, str))):
            self._error(None, INVALID_REQUEST, "Invalid Request", {"detail": "id must be an integer or string"})
            return
        params = message.get("params", {})
        if not isinstance(params, dict):
            self._error(request_id, INVALID_PARAMS, "Invalid params", {"detail": "params must be an object"})
            return
        method_name = message["method"]
        method = self._methods.get(method_name)
        if method is None:
            if request_id is not None:
                self._error(request_id, METHOD_NOT_FOUND, "Method not found", {"method": method_name})
            return
        with self._state_lock:
            ctx = RequestContext(request_id, method_name, self.project_epoch,
                                 self.project["project_dir"] if self.project else None)
        try:
            self._check_expected_epoch(params, ctx.project_epoch)
        except BridgeError as exc:
            self._error_for(ctx, exc)
            return
        if method.kind == "inline":
            self._run_inline(ctx, method, params)
        elif method.kind == "call":
            self._spawn(f"vea-bridge-{method_name}", lambda: self._run_inline(ctx, method, params))
        elif method.kind == "job":
            self._start_job(ctx, method, params)
        else:
            self._start_legacy_job(ctx, method, params)

    @staticmethod
    def _check_expected_epoch(params: dict[str, Any], current: int) -> None:
        """Compare with the epoch captured together with ``ctx.project_dir``."""
        expected = params.get("expect_project_epoch")
        if expected is None:
            return
        if isinstance(expected, bool) or not isinstance(expected, int):
            raise BridgeError(INVALID_PARAMS, "Invalid params", {"detail": "expect_project_epoch must be an integer"})
        if expected != current:
            raise BridgeError(
                STALE_REQUEST,
                "Stale request",
                {"error_code": "STALE_PROJECT_EPOCH", "expected_project_epoch": expected, "current_project_epoch": current},
            )

    def _spawn(self, name: str, target: Callable[[], None]) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        self._threads = [item for item in self._threads if item.is_alive()]
        self._threads.append(thread)
        thread.start()

    def _run_inline(self, ctx: RequestContext, method: Method, params: dict[str, Any]) -> None:
        try:
            result = method.handler(ctx, params)
        except BaseException as exc:  # noqa: BLE001 - report, never crash the host link
            if isinstance(exc, KeyboardInterrupt):
                raise
            self._error_for(ctx, self.translate(exc, ctx.method))
            return
        self._respond(ctx, result)

    def translate(self, exc: BaseException, method: str) -> BridgeError:
        """Map an engine exception to a structured bridge error."""
        if isinstance(exc, BridgeError):
            return exc
        return self.engine.translate(exc, method, self._log)

    # -- v1 jobs -----------------------------------------------------------
    def new_job(self, ctx: RequestContext, method: str, *, legacy: bool = False, project_dir: str | None = None,
                cancellable: bool = True) -> Job:
        job = Job(
            job_id=f"job-{self.session_id}-{next(self._job_counter)}",
            request_id=ctx.request_id if ctx.request_id is not None else "",
            method=method,
            legacy=legacy,
            project_dir=project_dir,
            project_epoch=ctx.project_epoch,
            cancellable=cancellable,
        )
        return job

    def _register(self, job: Job) -> None:
        with self._jobs_lock:
            self._jobs[job.job_id] = job
            finished = [key for key, item in self._jobs.items() if item.state in TERMINAL_STATES]
            for key in finished[: max(0, len(finished) - FINISHED_JOBS_KEPT)]:
                self._jobs.pop(key, None)

    def _start_job(self, ctx: RequestContext, method: Method, params: dict[str, Any]) -> None:
        if ctx.request_id is None:
            return  # a job without an id could never be acknowledged
        try:
            job, runner = method.handler(ctx, params)
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, KeyboardInterrupt):
                raise
            self._error_for(ctx, self.translate(exc, ctx.method))
            return
        self._register(job)
        self._respond(ctx, {"job_id": job.job_id, "state": job.state, "method": job.method, "project_dir": job.project_dir}, job)

        def run() -> None:
            try:
                result = runner(job, self._progress_fn(job))
                if job.cancel_event.is_set() and job.cancellable:
                    raise JobCancelled()
            except JobCancelled:
                self._finish(job, "cancelled", error={"code": REQUEST_CANCELLED, "message": "Request cancelled"})
            except BaseException as exc:  # noqa: BLE001
                error = self.translate(exc, job.method)
                self._finish(job, "failed", error={"code": error.code, "message": error.message, "data": error.data})
            else:
                self._finish(job, "succeeded", result=result)
            finally:
                self.release_project(job.project_dir, job.job_id)

        self._spawn(f"vea-bridge-{job.method}", run)

    def _progress_fn(self, job: Job) -> ProgressFn:
        def progress(fraction: float | None, stage: str, message: str | None = None, *, force: bool = False) -> None:
            if job.cancel_event.is_set() and job.cancellable:
                raise JobCancelled()
            with job.lock:
                if job.state in TERMINAL_STATES:
                    return  # never report on a finished job
                now = time.monotonic()
                value = None if fraction is None else round(min(max(float(fraction), 0.0), 1.0), 4)
                changed = stage != job.stage
                if value is not None and job.fraction is not None and value < job.fraction:
                    value = job.fraction  # progress never moves backwards
                if not (force or changed or (value is not None and value >= 1.0)) and now - job.last_progress_sent < PROGRESS_MIN_INTERVAL_SECONDS:
                    job.fraction, job.message = value, message
                    return
                job.fraction, job.stage, job.message = value, stage, message
                job.last_progress_sent = now
                job.job_seq += 1
                if job.legacy:
                    self.notify("progress", {"id": job.request_id, "fraction": value, "stage": stage,
                                             "job_id": job.job_id, "job_seq": job.job_seq})
                else:
                    self.notify("job.progress", {"job_id": job.job_id, "request_id": job.request_id,
                                                 "job_seq": job.job_seq, "fraction": value, "stage": stage,
                                                 "message": message, "meta": self.meta(job=job)})

        return progress

    def _finish(self, job: Job, state: str, *, result: Any = None, error: dict[str, Any] | None = None) -> None:
        with job.lock:
            if job.state in TERMINAL_STATES:
                return
            job.state = state
            job.finished_at = time.time()
            job.job_seq += 1
            job.result = result
            job.error = error
            if state == "succeeded":
                job.fraction = 1.0
            payload: dict[str, Any] = {"job_id": job.job_id, "request_id": job.request_id, "job_seq": job.job_seq,
                                       "method": job.method, "state": state}
            if state == "succeeded":
                payload["result"] = result
            else:
                payload["error"] = error
            payload["meta"] = self.meta(job=job)
            self.notify("job.finished", payload)

    def claim_project(self, project_dir: str, job_id: str) -> None:
        with self._state_lock:
            owner = self._busy_projects.get(project_dir)
            if owner is not None:
                raise BridgeError(JOB_CONFLICT, "Project busy", {"error_code": "PROJECT_BUSY", "project_dir": project_dir, "job_id": owner})
            self._busy_projects[project_dir] = job_id

    def release_project(self, project_dir: str | None, job_id: str) -> None:
        if project_dir is None:
            return
        with self._state_lock:
            if self._busy_projects.get(project_dir) == job_id:
                self._busy_projects.pop(project_dir, None)

    def busy_owner(self, project_dir: str) -> str | None:
        with self._state_lock:
            return self._busy_projects.get(project_dir)

    def set_project(self, project: dict[str, Any]) -> int:
        with self._state_lock:
            self.project_epoch += 1
            self.project = project
            return self.project_epoch

    def current_project(self) -> tuple[dict[str, Any] | None, int]:
        with self._state_lock:
            return self.project, self.project_epoch

    def jobs_for(self, project_dir: str | None = None, method_prefix: str | None = None, *, active_only: bool = False) -> list[Job]:
        with self._jobs_lock:
            jobs = list(self._jobs.values())
        return [
            job for job in jobs
            if (project_dir is None or job.project_dir == project_dir)
            and (method_prefix is None or job.method.startswith(method_prefix))
            and (not active_only or job.state not in TERMINAL_STATES)
        ]

    def get_job(self, job_id: Any) -> Job | None:
        if not isinstance(job_id, str):
            return None
        with self._jobs_lock:
            return self._jobs.get(job_id)

    # -- v0 legacy jobs ----------------------------------------------------
    def _start_legacy_job(self, ctx: RequestContext, method: Method, params: dict[str, Any]) -> None:
        if ctx.request_id is None:
            return  # a job without an id could never be cancelled or answered
        job = self.new_job(ctx, ctx.method, legacy=True)
        with self._jobs_lock:
            if ctx.request_id in self._legacy_jobs:
                self._error(ctx.request_id, INVALID_REQUEST, "Duplicate active request id")
                return
            self._legacy_jobs[ctx.request_id] = job
        self._register(job)

        def run() -> None:
            try:
                result = method.handler(job, params, self._progress_fn(job))
                if job.cancel_event.is_set():
                    raise JobCancelled()
            except JobCancelled:
                self._close_legacy(job, "cancelled")
                self._error_for(ctx, BridgeError(REQUEST_CANCELLED, "Request cancelled"), job)
            except BaseException as exc:  # noqa: BLE001
                error = self.translate(exc, job.method)
                self._close_legacy(job, "failed", error={"code": error.code, "message": error.message})
                self._error_for(ctx, error, job)
            else:
                self._close_legacy(job, "succeeded", result=None)
                self._respond(ctx, result, job)
            finally:
                with self._jobs_lock:
                    self._legacy_jobs.pop(ctx.request_id, None)

        self._spawn(f"vea-bridge-{ctx.method}", run)

    @staticmethod
    def _close_legacy(job: Job, state: str, *, result: Any = None, error: dict[str, Any] | None = None) -> None:
        with job.lock:
            job.state = state
            job.finished_at = time.time()
            job.job_seq += 1
            job.result = result
            job.error = error

    def _cancel_all(self) -> None:
        with self._jobs_lock:
            jobs = [job for job in self._jobs.values() if job.state not in TERMINAL_STATES]
        for job in jobs:
            self._signal_cancel(job)

    @staticmethod
    def _signal_cancel(job: Job) -> None:
        job.cancel_event.set()
        if job.process is not None and job.process.poll() is None:
            job.process.terminate()

    # -- inline methods ----------------------------------------------------
    def _hello(self, ctx: RequestContext, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocol")
        if requested is not None and requested not in SUPPORTED_PROTOCOLS:
            raise BridgeError(PROTOCOL_MISMATCH, "Unsupported protocol",
                              {"error_code": "PROTOCOL_UNSUPPORTED", "requested": requested, "supported": list(SUPPORTED_PROTOCOLS)})
        return {
            "protocol": PROTOCOL,
            "compatible_protocols": [PROTOCOL_V0],
            "engine_version": __version__,
            "session_id": self.session_id,
            "python": platform.python_version(),
            "platform": sys.platform,
            "machine": platform.machine(),
            "methods": sorted(self._methods),
            "job_methods": sorted(name for name, item in self._methods.items() if item.kind == "job"),
            "tools": {name: shutil.which(name) is not None for name in ("ffmpeg", "ffprobe")},
            "capabilities": {name: list(items) for name, items in self.engine_capabilities.items()},
        }

    @staticmethod
    def _ping(ctx: RequestContext, params: dict[str, Any]) -> dict[str, Any]:
        return {"pong": True, "echo": params.get("echo"), "t": time.time()}

    def _request_shutdown(self, ctx: RequestContext, params: dict[str, Any]) -> dict[str, Any]:
        self._shutdown.set()
        return {"stopping": True}

    def _find_cancel_target(self, params: dict[str, Any]) -> Job | None:
        if "job_id" in params:
            return self.get_job(params.get("job_id"))
        target = params.get("id")
        if isinstance(target, bool) or not isinstance(target, (int, str)):
            return None
        with self._jobs_lock:
            legacy = self._legacy_jobs.get(target)
            if legacy is not None:
                return legacy
            # v0 hosts may also cancel a v1 job by the id of the request that started it.
            matches = [job for job in self._jobs.values() if job.request_id == target and job.state not in TERMINAL_STATES]
        return matches[-1] if len(matches) == 1 else None

    def _cancel(self, ctx: RequestContext, params: dict[str, Any]) -> dict[str, Any]:
        job = self._find_cancel_target(params)
        if job is None:
            return {"cancelled": False, "reason": "not_found"}
        if job.state in TERMINAL_STATES:
            return {"cancelled": False, "reason": "already_finished", "job_id": job.job_id, "state": job.state}
        if not job.cancellable:
            return {"cancelled": False, "reason": "not_cancellable", "job_id": job.job_id, "state": job.state}
        self._signal_cancel(job)
        return {"cancelled": True, "job_id": job.job_id, "state": job.state}

    def _job_status(self, ctx: RequestContext, params: dict[str, Any]) -> dict[str, Any]:
        job = self.get_job(params.get("job_id"))
        if job is None:
            raise BridgeError(JOB_NOT_FOUND, "Job not found", {"error_code": "JOB_NOT_FOUND", "job_id": params.get("job_id")})
        with job.lock:
            return {"job": job.snapshot()}

    def _job_list(self, ctx: RequestContext, params: dict[str, Any]) -> dict[str, Any]:
        active_only = bool(params.get("active_only", False))
        jobs = self.jobs_for(active_only=active_only)
        snapshots = []
        for job in jobs:
            with job.lock:
                item = job.snapshot()
            item.pop("result", None)
            snapshots.append(item)
        return {"jobs": snapshots}

    # -- v0 call and job methods --------------------------------------------
    @staticmethod
    def _probe(ctx: RequestContext, params: dict[str, Any]) -> dict[str, Any]:
        path = require_path(params)
        try:
            return probe_media(path, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST).to_dict()
        except FileNotFoundError as exc:
            raise BridgeError(MEDIA_ERROR, "Media not found", {"error_code": "MEDIA_NOT_FOUND", "detail": str(exc)}) from exc
        except MediaToolError as exc:
            raise BridgeError(MEDIA_ERROR, "Media tool failed", {"error_code": "MEDIA_TOOL_FAILED", "detail": str(exc)}) from exc

    @staticmethod
    def _simulate(job: Job, params: dict[str, Any], progress: ProgressFn) -> dict[str, Any]:
        steps = int_param(params, "steps", 10, 1, 100_000)
        interval_ms = int_param(params, "interval_ms", 10, 0, 10_000)
        started = time.monotonic()
        for index in range(1, steps + 1):
            if job.cancel_event.wait(interval_ms / 1000.0 if interval_ms else 0):
                raise JobCancelled()
            progress(index / steps, "simulate")
        return {"steps": steps, "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}

    @staticmethod
    def _waveform(job: Job, params: dict[str, Any], progress: ProgressFn) -> dict[str, Any]:
        path = require_path(params)
        buckets = int_param(params, "buckets", 1000, 1, MAX_WAVEFORM_BUCKETS)
        sample_rate = int_param(params, "sample_rate", 8000, 1000, 48_000)
        stream = int_param(params, "audio_stream", 0, 0, 64)
        started = time.monotonic()
        try:
            media = probe_media(path, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST)
            ffmpeg = require_binary("ffmpeg")
        except FileNotFoundError as exc:
            raise BridgeError(MEDIA_ERROR, "Media not found", {"error_code": "MEDIA_NOT_FOUND", "detail": str(exc)}) from exc
        except MediaToolError as exc:
            raise BridgeError(MEDIA_ERROR, "Media tool failed", {"error_code": "MEDIA_TOOL_FAILED", "detail": str(exc)}) from exc
        if stream >= len(media.audio_streams):
            raise BridgeError(MEDIA_ERROR, "Audio stream not found", {"error_code": "AUDIO_STREAM_NOT_FOUND", "audio_streams": len(media.audio_streams)})
        expected_samples = max(1, math.ceil(media.duration * sample_rate))
        per_bucket = max(1, math.ceil(expected_samples / buckets))
        command = [
            ffmpeg, "-v", "error", "-nostdin", "-protocol_whitelist", OFFLINE_MEDIA_PROTOCOL_WHITELIST,
            "-i", media.path, "-map", f"0:a:{stream}", "-ac", "1", "-ar", str(sample_rate),
            "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1",
        ]
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        job.process = process
        mins: list[int] = []
        maxs: list[int] = []
        pending = array("h")
        carry = b""
        read_samples = 0
        chunk_bytes = per_bucket * 2 * 64
        try:
            assert process.stdout is not None
            while True:
                if job.cancel_event.is_set():
                    raise JobCancelled()
                chunk = process.stdout.read(chunk_bytes)
                if not chunk:
                    break
                chunk = carry + chunk
                usable = len(chunk) - (len(chunk) % 2)
                carry = chunk[usable:]
                samples = array("h")
                samples.frombytes(chunk[:usable])
                if sys.byteorder != "little":
                    samples.byteswap()
                read_samples += len(samples)
                pending.extend(samples)
                whole = (len(pending) // per_bucket) * per_bucket
                for offset in range(0, whole, per_bucket):
                    _add_bucket(mins, maxs, pending[offset:offset + per_bucket], buckets)
                del pending[:whole]
                progress(min(read_samples / expected_samples, 0.999), "decode")
            if pending:
                _add_bucket(mins, maxs, pending, buckets)
            stderr = process.stderr.read() if process.stderr is not None else b""
            code = process.wait()
        except JobCancelled:
            if process.poll() is None:
                process.terminate()
            process.wait()
            raise
        finally:
            for stream_handle in (process.stdout, process.stderr):
                if stream_handle is not None:
                    stream_handle.close()
        if job.cancel_event.is_set():
            raise JobCancelled()
        if code != 0:
            raise BridgeError(MEDIA_ERROR, "FFmpeg decode failed", {"error_code": "FFMPEG_DECODE_FAILED", "exit_code": code, "detail": stderr.decode("utf-8", "replace")[-400:]})
        progress(1.0, "done")
        return {
            "sample_rate": sample_rate,
            "samples": read_samples,
            "duration": media.duration,
            "samples_per_bucket": per_bucket,
            "min": mins,
            "max": maxs,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        }


def _frame_meta(message: dict[str, Any]) -> dict[str, Any] | None:
    for holder in (message.get("result"), message.get("params"), (message.get("error") or {}).get("data")):
        if isinstance(holder, dict) and isinstance(holder.get("meta"), dict):
            return holder["meta"]
    return None


def _add_bucket(mins: list[int], maxs: list[int], window: array, limit: int) -> None:
    """Append one peak bucket; decoder overshoot past the probed duration folds into the last one."""
    low, high = min(window), max(window)
    if len(mins) >= limit:
        mins[-1] = min(mins[-1], low)
        maxs[-1] = max(maxs[-1], high)
    else:
        mins.append(low)
        maxs.append(high)


def require_path(params: dict[str, Any], name: str = "path") -> str:
    path = params.get(name)
    if not isinstance(path, str) or not path:
        raise BridgeError(INVALID_PARAMS, "Invalid params", {"detail": f"{name} must be a non-empty string"})
    return path


def int_param(params: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = params.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise BridgeError(INVALID_PARAMS, "Invalid params", {"detail": f"{name} must be an integer in [{low}, {high}]"})
    return value


# Kept for callers of the GUI-01 spike names.
_require_path = require_path
_int_param = int_param


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--vea-cli"]:
        # A frozen (PyInstaller) build has no ``python -m vea``; the bridge
        # re-runs itself with this flag to reach the unchanged CLI.
        from .cli import main as cli_main

        return cli_main(args[1:])
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    # Anything printed by engine code now lands on stderr, never in the protocol stream.
    sys.stdout = sys.stderr
    return BridgeServer(stdin, stdout).serve()


if __name__ == "__main__":
    # ``python -m vea.studio_bridge`` runs this file as ``__main__``; serve from
    # the importable module so engine methods and the server share one set of
    # classes (``BridgeError``, ``JobCancelled``).
    from vea.studio_bridge import main as _module_main

    raise SystemExit(_module_main())
