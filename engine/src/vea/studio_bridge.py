"""Experimental stdio JSON-RPC bridge for a VEA Studio desktop host (GUI-01 spike).

Protocol ``vea-studio-bridge-v0`` is a technical spike, not a public contract:

* Framing: one JSON-RPC 2.0 message per line (NDJSON) on stdin/stdout,
  UTF-8 bytes, ASCII-escaped JSON so Windows code pages and pipes never see
  raw non-ASCII bytes. ``\\n`` is the only delimiter; ``\\r\\n`` is accepted.
* stdout carries protocol frames only. ``sys.stdout`` is rebound to stderr
  while the bridge runs so a stray ``print`` in engine code cannot corrupt
  the stream. Logs go to stderr.
* Long work (``media.waveform``, ``job.simulate``) runs on a worker thread.
  The request id doubles as the job id: the host receives ``progress``
  notifications carrying that id, then exactly one response. ``job.cancel``
  ends a job with error code ``-32800`` (as in LSP ``RequestCancelled``).
* ``bridge.shutdown`` (or stdin EOF) cancels running jobs and exits 0.

The bridge never writes, moves or deletes media; ``media.*`` methods only read
through FFprobe/FFmpeg with the ``file,pipe`` protocol whitelist.
"""

from __future__ import annotations

import json
import math
import platform
import shutil
import subprocess
import sys
import threading
import time
from array import array
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Callable

from . import __version__
from .media import OFFLINE_MEDIA_PROTOCOL_WHITELIST, MediaToolError, probe_media, require_binary

PROTOCOL = "vea-studio-bridge-v0"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
MEDIA_ERROR = -32001
REQUEST_CANCELLED = -32800

MAX_WAVEFORM_BUCKETS = 20_000
PROGRESS_MIN_INTERVAL_SECONDS = 0.05


class BridgeError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class JobCancelled(Exception):
    pass


@dataclass
class Job:
    request_id: int | str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    process: subprocess.Popen[bytes] | None = None


ProgressFn = Callable[[float, str], None]


class BridgeServer:
    def __init__(self, stdin: BinaryIO, stdout: BinaryIO, *, log: Any = None) -> None:
        self._stdin = stdin
        self._stdout = stdout
        self._log = log if log is not None else sys.stderr
        self._write_lock = threading.Lock()
        self._jobs: dict[int | str, Job] = {}
        self._jobs_lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._shutdown = threading.Event()
        self._sync_methods: dict[str, Callable[[dict[str, Any]], Any]] = {
            "bridge.hello": self._hello,
            "bridge.ping": self._ping,
            "bridge.shutdown": self._request_shutdown,
            "job.cancel": self._cancel,
            "media.probe": self._probe,
        }
        self._job_methods: dict[str, Callable[[Job, dict[str, Any], ProgressFn], Any]] = {
            "job.simulate": self._simulate,
            "media.waveform": self._waveform,
        }

    # -- framing -----------------------------------------------------------
    def send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=True, separators=(",", ":")) + "\n"
        with self._write_lock:
            try:
                self._stdout.write(line.encode("ascii"))
                self._stdout.flush()
            except (BrokenPipeError, ValueError, OSError):
                # Host went away; stop reading instead of raising in a worker thread.
                self._shutdown.set()

    def _respond(self, request_id: Any, result: Any) -> None:
        self.send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        self.send({"jsonrpc": "2.0", "id": request_id, "error": error})

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    # -- main loop ---------------------------------------------------------
    def serve(self) -> int:
        self.notify("bridge.ready", {"protocol": PROTOCOL, "engine_version": __version__})
        for raw in self._stdin:
            if self._shutdown.is_set():
                break
            line = raw.strip()
            if not line:
                continue
            self._handle_line(line)
            if self._shutdown.is_set():
                break
        self._cancel_all()
        for thread in list(self._threads):
            thread.join(timeout=5)
        return 0

    def _handle_line(self, line: bytes) -> None:
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(None, PARSE_ERROR, "Parse error", {"detail": type(exc).__name__})
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            request_id = message.get("id") if isinstance(message, dict) else None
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
        method = message["method"]
        if method in self._sync_methods:
            self._run_sync(request_id, method, params)
        elif method in self._job_methods:
            self._start_job(request_id, method, params)
        elif request_id is not None:
            self._error(request_id, METHOD_NOT_FOUND, "Method not found", {"method": method})

    def _run_sync(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        try:
            result = self._sync_methods[method](params)
        except BridgeError as exc:
            if request_id is not None:
                self._error(request_id, exc.code, exc.message, exc.data)
            return
        except Exception as exc:  # noqa: BLE001 - report, never crash the host link
            print(f"[bridge] {method} failed: {type(exc).__name__}", file=self._log)
            if request_id is not None:
                self._error(request_id, INTERNAL_ERROR, "Internal error", {"detail": type(exc).__name__})
            return
        if request_id is not None:
            self._respond(request_id, result)

    def _start_job(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        if request_id is None:
            return  # a job without an id could never be cancelled or answered
        job = Job(request_id)
        with self._jobs_lock:
            if request_id in self._jobs:
                self._error(request_id, INVALID_REQUEST, "Duplicate active request id")
                return
            self._jobs[request_id] = job

        last_sent = [0.0]

        def progress(fraction: float, stage: str) -> None:
            if job.cancel_event.is_set():
                raise JobCancelled()
            now = time.monotonic()
            final = fraction >= 1.0
            if not final and now - last_sent[0] < PROGRESS_MIN_INTERVAL_SECONDS:
                return
            last_sent[0] = now
            self.notify("progress", {"id": request_id, "fraction": round(min(max(fraction, 0.0), 1.0), 4), "stage": stage})

        def run() -> None:
            try:
                result = self._job_methods[method](job, params, progress)
                if job.cancel_event.is_set():
                    raise JobCancelled()
            except JobCancelled:
                self._error(request_id, REQUEST_CANCELLED, "Request cancelled")
            except BridgeError as exc:
                self._error(request_id, exc.code, exc.message, exc.data)
            except Exception as exc:  # noqa: BLE001
                print(f"[bridge] {method} failed: {type(exc).__name__}", file=self._log)
                self._error(request_id, INTERNAL_ERROR, "Internal error", {"detail": type(exc).__name__})
            else:
                self._respond(request_id, result)
            finally:
                with self._jobs_lock:
                    self._jobs.pop(request_id, None)

        thread = threading.Thread(target=run, name=f"vea-bridge-{method}", daemon=True)
        self._threads = [item for item in self._threads if item.is_alive()]
        self._threads.append(thread)
        thread.start()

    def _cancel_all(self) -> None:
        with self._jobs_lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            self._signal_cancel(job)

    @staticmethod
    def _signal_cancel(job: Job) -> None:
        job.cancel_event.set()
        if job.process is not None and job.process.poll() is None:
            job.process.terminate()

    # -- sync methods ------------------------------------------------------
    def _hello(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "protocol": PROTOCOL,
            "engine_version": __version__,
            "python": platform.python_version(),
            "platform": sys.platform,
            "machine": platform.machine(),
            "methods": sorted([*self._sync_methods, *self._job_methods]),
            "tools": {name: shutil.which(name) is not None for name in ("ffmpeg", "ffprobe")},
        }

    @staticmethod
    def _ping(params: dict[str, Any]) -> dict[str, Any]:
        return {"pong": True, "echo": params.get("echo"), "t": time.time()}

    def _request_shutdown(self, params: dict[str, Any]) -> dict[str, Any]:
        self._shutdown.set()
        return {"stopping": True}

    def _cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        target = params.get("id")
        with self._jobs_lock:
            job = self._jobs.get(target) if isinstance(target, (int, str)) and not isinstance(target, bool) else None
        if job is None:
            return {"cancelled": False}
        self._signal_cancel(job)
        return {"cancelled": True}

    @staticmethod
    def _probe(params: dict[str, Any]) -> dict[str, Any]:
        path = _require_path(params)
        try:
            return probe_media(path, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST).to_dict()
        except FileNotFoundError as exc:
            raise BridgeError(MEDIA_ERROR, "Media not found", {"detail": str(exc)}) from exc
        except MediaToolError as exc:
            raise BridgeError(MEDIA_ERROR, "Media tool failed", {"detail": str(exc)}) from exc

    # -- job methods -------------------------------------------------------
    @staticmethod
    def _simulate(job: Job, params: dict[str, Any], progress: ProgressFn) -> dict[str, Any]:
        steps = _int_param(params, "steps", 10, 1, 100_000)
        interval_ms = _int_param(params, "interval_ms", 10, 0, 10_000)
        started = time.monotonic()
        for index in range(1, steps + 1):
            if job.cancel_event.wait(interval_ms / 1000.0 if interval_ms else 0):
                raise JobCancelled()
            progress(index / steps, "simulate")
        return {"steps": steps, "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}

    @staticmethod
    def _waveform(job: Job, params: dict[str, Any], progress: ProgressFn) -> dict[str, Any]:
        path = _require_path(params)
        buckets = _int_param(params, "buckets", 1000, 1, MAX_WAVEFORM_BUCKETS)
        sample_rate = _int_param(params, "sample_rate", 8000, 1000, 48_000)
        stream = _int_param(params, "audio_stream", 0, 0, 64)
        started = time.monotonic()
        try:
            media = probe_media(path, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST)
            ffmpeg = require_binary("ffmpeg")
        except FileNotFoundError as exc:
            raise BridgeError(MEDIA_ERROR, "Media not found", {"detail": str(exc)}) from exc
        except MediaToolError as exc:
            raise BridgeError(MEDIA_ERROR, "Media tool failed", {"detail": str(exc)}) from exc
        if stream >= len(media.audio_streams):
            raise BridgeError(MEDIA_ERROR, "Audio stream not found", {"audio_streams": len(media.audio_streams)})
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
            raise BridgeError(MEDIA_ERROR, "FFmpeg decode failed", {"exit_code": code, "detail": stderr.decode("utf-8", "replace")[-400:]})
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


def _add_bucket(mins: list[int], maxs: list[int], window: array, limit: int) -> None:
    """Append one peak bucket; decoder overshoot past the probed duration folds into the last one."""
    low, high = min(window), max(window)
    if len(mins) >= limit:
        mins[-1] = min(mins[-1], low)
        maxs[-1] = max(maxs[-1], high)
    else:
        mins.append(low)
        maxs.append(high)


def _require_path(params: dict[str, Any]) -> str:
    path = params.get("path")
    if not isinstance(path, str) or not path:
        raise BridgeError(INVALID_PARAMS, "Invalid params", {"detail": "path must be a non-empty string"})
    return path


def _int_param(params: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = params.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise BridgeError(INVALID_PARAMS, "Invalid params", {"detail": f"{name} must be an integer in [{low}, {high}]"})
    return value


def main() -> int:
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    # Anything printed by engine code now lands on stderr, never in the protocol stream.
    sys.stdout = sys.stderr
    return BridgeServer(stdin, stdout).serve()


if __name__ == "__main__":
    raise SystemExit(main())
