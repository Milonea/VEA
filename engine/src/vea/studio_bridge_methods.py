"""``vea-studio-bridge-v1`` engine methods (AMO-28 / GUI-03 integration alpha).

Every method here reuses existing engine code instead of re-implementing it:

* Pipeline work that the CLI already orchestrates (``prepare``/``roughcut``,
  ``transcribe``, ``silence-split``, ``resume``) runs the unchanged ``vea``
  CLI in a child process. The CLI keeps its checkpoints, overwrite guards,
  license gate and recovery codes; the bridge only adds progress, cancellation
  and a structured result read back from the project files the CLI wrote.
* Reads and the R5 approval flow call the engine functions directly
  (``project.initialize_project``, ``premiere_handoff.preview_plan`` /
  ``approve_plan`` / ``build_bundle``, ``setup_check.run_checks``,
  ``instruction_parser.parse_instructions``, ``media.probe_media``).
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import signal
import subprocess
import sys
import threading
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import distribution_build, licensing, premiere_handoff, recovery, setup_check
from .instruction_parser import parse_instructions
from .media import OFFLINE_MEDIA_PROTOCOL_WHITELIST, MediaToolError, probe_media
from .models import FrameRate
from .project import PROJECT_STATUS_ARTIFACTS, initialize_project

if TYPE_CHECKING:
    from .studio_bridge import BridgeServer, Job, ProgressFn, RequestContext

CHECKPOINT_POLL_SECONDS = 0.25
# Optional behaviours a host can feature-detect through bridge.hello
# ("capabilities"), keyed by method. Only additions; never remove an entry
# within vea-studio-bridge-v1.
CAPABILITIES: dict[str, list[str]] = {
    "handoff.build": ["expected_approval_id", "expected_plan_id"],
}
CANCEL_GRACE_SECONDS = 5.0
OUTPUT_TAIL_LINES = 40
RECOVERY_LINE = re.compile(r"vea recover ([A-Z][A-Z0-9_]+)")
ENGINE_EXCEPTION_LINE = re.compile(r"^vea: ([A-Za-z_][A-Za-z0-9_.]*): (.*)$")


def engine_command() -> list[str]:
    """How to start the unchanged ``vea`` CLI from this interpreter."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--vea-cli"]
    return [sys.executable, "-m", "vea"]


def _bridge():  # late import: studio_bridge imports this module
    from . import studio_bridge

    return studio_bridge


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _optional_json(path: Path) -> Any:
    try:
        return _read_json(path)
    except (OSError, ValueError):
        return None


def _tail_jsonl(path: Path, max_bytes: int = 65_536) -> dict[str, Any] | None:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


class CliOutcome:
    def __init__(self, exit_code: int, stdout_tail: list[str], stderr_tail: list[str]) -> None:
        self.exit_code = exit_code
        self.stdout_tail = stdout_tail
        self.stderr_tail = stderr_tail

    @property
    def recovery_code(self) -> str | None:
        for line in reversed(self.stderr_tail + self.stdout_tail):
            match = RECOVERY_LINE.search(line)
            if match:
                return match.group(1)
        return None

    @property
    def engine_exception(self) -> tuple[str, str] | None:
        for line in reversed(self.stderr_tail):
            match = ENGINE_EXCEPTION_LINE.match(line.strip())
            if match:
                return match.group(1), match.group(2)
        return None

    def summary(self) -> dict[str, Any]:
        return {
            "exit_code": self.exit_code,
            "outcome": "ok" if self.exit_code == 0 else "needs_review",
            "output_tail": self.stdout_tail[-10:],
        }


class EngineMethods:
    def __init__(self, server: "BridgeServer") -> None:
        self.server = server
        # project.create runs on a worker thread; the "project.json exists"
        # check and the write must be one step, or two creates for one folder
        # both pass the check and the later one rewrites the first project.
        self._create_lock = threading.Lock()

    def methods(self) -> dict[str, Any]:
        method = _bridge().Method
        return {
            "project.status": method("call", self.project_status),
            "project.create": method("call", self.project_create),
            "project.open": method("call", self.project_open),
            "media.streams": method("call", self.media_streams),
            "transcription.start": method("job", self.transcription_start),
            "transcription.status": method("call", self.transcription_status),
            "roughcut.preview": method("call", self.roughcut_preview),
            "roughcut.generate": method("job", self.roughcut_generate),
            "silence.analyze": method("job", self.silence_analyze),
            "handoff.preview": method("call", self.handoff_preview),
            "handoff.approve": method("call", self.handoff_approve),
            "handoff.build": method("call", self.handoff_build),
            "checkpoint.list": method("call", self.checkpoint_list),
            "checkpoint.resume": method("job", self.checkpoint_resume),
            "diagnostics.check": method("call", self.diagnostics_check),
        }

    # -- errors -------------------------------------------------------------
    def translate(self, exc: BaseException, method: str, log: Any) -> Any:
        b = _bridge()
        if isinstance(exc, premiere_handoff.ApprovalMismatch):
            return b.BridgeError(b.APPROVAL_ERROR, "Handoff approval mismatch", {
                "error_code": exc.code, "detail": str(exc), "changed_fields": list(exc.changed_fields),
                **{f"expected_{key}": value for key, value in exc.expected.items()},
                **{f"current_{key}": value for key, value in exc.current.items()}})
        if isinstance(exc, premiere_handoff.ApprovalProblem):
            return b.BridgeError(b.APPROVAL_ERROR, "Handoff approval rejected", {
                "error_code": exc.code, "detail": str(exc), "changed_fields": list(exc.changed_fields or [])})
        if isinstance(exc, premiere_handoff.HandoffError):
            return b.BridgeError(b.APPROVAL_ERROR, "Handoff on hold", {"error_code": "HANDOFF_ON_HOLD", "detail": str(exc)})
        if isinstance(exc, FileNotFoundError):
            return b.BridgeError(b.PROJECT_ERROR, "File not found", {"error_code": "FILE_NOT_FOUND", "detail": str(exc)})
        if isinstance(exc, MediaToolError):
            return b.BridgeError(b.MEDIA_ERROR, "Media tool failed", {"error_code": "MEDIA_TOOL_FAILED", "detail": str(exc)})
        if isinstance(exc, (ValueError, FileExistsError, PermissionError)):
            return b.BridgeError(b.ENGINE_ERROR, "Engine rejected the request", {
                "error_code": "ENGINE_REJECTED", "exception_type": type(exc).__name__, "detail": str(exc)})
        print(f"[bridge] {method} failed: {type(exc).__name__}: {exc}", file=log)
        return b.BridgeError(b.INTERNAL_ERROR, "Internal error", {
            "error_code": "ENGINE_EXCEPTION", "exception_type": type(exc).__name__, "detail": str(exc)[:400],
            "recovery_code": "UNEXPECTED_ERROR"})

    @staticmethod
    def _license_check() -> None:
        """Same rule as the CLI gate: a release build needs a valid license to process projects."""
        if not distribution_build.REQUIRE_LICENSE:
            return
        status = licensing.check_installed()
        if not status.valid:
            b = _bridge()
            raise b.BridgeError(b.LICENSE_ERROR, "License required", {
                "error_code": "LICENSE_REQUIRED", "recovery_code": status.code or "UNEXPECTED_ERROR", "detail": status.detail})

    # -- parameter helpers ---------------------------------------------------
    def _project_dir(self, ctx: "RequestContext", params: dict[str, Any], *, must_exist: bool = True) -> Path:
        b = _bridge()
        value = params.get("project_dir")
        if value is None:
            # The project open when the request was accepted, never the one
            # open now: a call may start after another project.open.
            if ctx.project_dir is None:
                raise b.BridgeError(b.PROJECT_ERROR, "No project open", {"error_code": "PROJECT_NOT_OPEN",
                                                                          "detail": "pass project_dir or call project.open first"})
            value = ctx.project_dir
        if not isinstance(value, str) or not value:
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": "project_dir must be a non-empty string"})
        root = Path(value).expanduser().resolve()
        if must_exist and not (root / "project.json").is_file():
            raise b.BridgeError(b.PROJECT_ERROR, "Project not found", {"error_code": "PROJECT_NOT_FOUND", "project_dir": str(root)})
        return root

    @staticmethod
    def _opt_str(params: dict[str, Any], name: str) -> str | None:
        value = params.get(name)
        if value is None:
            return None
        if not isinstance(value, str) or not value:
            b = _bridge()
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": f"{name} must be a non-empty string"})
        return value

    @staticmethod
    def _opt_number(params: dict[str, Any], name: str, *, integer: bool = False) -> float | int | None:
        value = params.get(name)
        if value is None:
            return None
        allowed = (int,) if integer else (int, float)
        if isinstance(value, bool) or not isinstance(value, allowed):
            b = _bridge()
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": f"{name} must be a number"})
        return value

    @staticmethod
    def _opt_int_list(params: dict[str, Any], name: str) -> str | None:
        value = params.get(name)
        if value is None:
            return None
        if not isinstance(value, list) or not value or any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in value):
            b = _bridge()
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": f"{name} must be a non-empty list of stream indexes"})
        return ",".join(str(item) for item in value)

    @staticmethod
    def _opt_str_list(params: dict[str, Any], name: str) -> list[str] | None:
        value = params.get(name)
        if value is None:
            return None
        if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
            b = _bridge()
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": f"{name} must be a list of strings"})
        return value

    # -- project ---------------------------------------------------------------
    def status_of(self, root: Path) -> dict[str, Any]:
        metadata = _optional_json(root / "project.json")
        if not isinstance(metadata, dict):
            b = _bridge()
            raise b.BridgeError(b.PROJECT_ERROR, "Project metadata unreadable", {
                "error_code": "PROJECT_METADATA_INVALID", "project_dir": str(root)})
        checkpoint = _optional_json(root / "checkpoint.json")
        stages = checkpoint.get("stages", {}) if isinstance(checkpoint, dict) else {}
        approval = _optional_json(root / premiere_handoff.APPROVAL_FILE)
        current, epoch = self.server.current_project()
        jobs = []
        for job in self.server.jobs_for(str(root), active_only=True):
            with job.lock:
                jobs.append({"job_id": job.job_id, "method": job.method, "state": job.state, "stage": job.stage})
        return {
            "project_dir": str(root),
            "project_id": metadata.get("project_id"),
            "title": metadata.get("title"),
            "source_file": metadata.get("source_file"),
            "progress_status": metadata.get("progress_status"),
            "next_step": metadata.get("next_step"),
            "latest_transcript": metadata.get("latest_transcript"),
            "has_request": (root / "02_INSTRUCTIONS" / "request.json").is_file(),
            "artifacts": {relative: (root / relative).exists() for relative in PROJECT_STATUS_ARTIFACTS},
            "checkpoint": {
                "current_stage": checkpoint.get("current_stage") if isinstance(checkpoint, dict) else None,
                "stage_status": {name: stage.get("status") for name, stage in stages.items() if isinstance(stage, dict)},
            },
            "handoff": {
                "approved": isinstance(approval, dict),
                "approval_id": approval.get("approval_id") if isinstance(approval, dict) else None,
            },
            "active_jobs": jobs,
            "busy_job_id": self.server.busy_owner(str(root)),
            "is_open": bool(current and current.get("project_dir") == str(root)),
            "open_project_epoch": epoch,
        }

    def project_status(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        return {"project": self.status_of(self._project_dir(ctx, params))}

    def _open(self, root: Path) -> dict[str, Any]:
        status = self.status_of(root)
        epoch = self.server.set_project({"project_dir": str(root), "project_id": status["project_id"]})
        status["is_open"] = True
        status["open_project_epoch"] = epoch
        return {"project": status, "project_epoch": epoch}

    def project_open(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        if params.get("project_dir") is None:
            b = _bridge()
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": "project_dir is required"})
        return self._open(self._project_dir(ctx, params))

    def project_create(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        b = _bridge()
        self._license_check()
        if params.get("project_dir") is None:
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": "project_dir is required"})
        root = self._project_dir(ctx, params, must_exist=False)
        source = self._opt_str(params, "source")
        title = self._opt_str(params, "title") or (Path(source).stem if source else root.name)
        with self._create_lock:
            if (root / "project.json").exists():
                # Never adopt or rewrite an existing project from "create".
                raise b.BridgeError(b.PROJECT_ERROR, "Project already exists", {"error_code": "PROJECT_EXISTS", "project_dir": str(root)})
            if source is not None and not Path(source).expanduser().is_file():
                raise b.BridgeError(b.MEDIA_ERROR, "Media not found", {"error_code": "MEDIA_NOT_FOUND", "path": source})
            initialize_project(root, title, source)
            return self._open(root)

    # -- media -----------------------------------------------------------------
    def media_streams(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        b = _bridge()
        path = self._opt_str(params, "path")
        if path is None:
            metadata = _optional_json(self._project_dir(ctx, params) / "project.json") or {}
            path = metadata.get("source_file")
            if not path:
                raise b.BridgeError(b.PROJECT_ERROR, "Project has no source", {"error_code": "PROJECT_SOURCE_MISSING"})
        try:
            media = probe_media(path, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST)
        except FileNotFoundError as exc:
            raise b.BridgeError(b.MEDIA_ERROR, "Media not found", {"error_code": "MEDIA_NOT_FOUND", "detail": str(exc)}) from exc
        except MediaToolError as exc:
            raise b.BridgeError(b.MEDIA_ERROR, "Media tool failed", {"error_code": "MEDIA_TOOL_FAILED", "detail": str(exc)}) from exc
        data = media.to_dict()
        return {
            "path": data["path"],
            "duration": data["duration"],
            "format_name": data["format_name"],
            "video": data["video"],
            "audio_streams": data["audio_streams"],
            "all_stream_count": data["all_stream_count"],
            "diagnostics": data["diagnostics"],
        }

    # -- child-process CLI jobs ---------------------------------------------------
    def _cli_job(self, ctx: "RequestContext", method: str, root: Path, argv: list[str], *,
                 line_handler: Callable[[], Callable[[str, "ProgressFn"], None]] | None = None,
                 finalize: Callable[[CliOutcome], dict[str, Any]] | None = None,
                 accept_exit_codes: tuple[int, ...] = (0, 2)) -> tuple["Job", Callable[..., Any]]:
        self._license_check()
        job = self.server.new_job(ctx, method, project_dir=str(root))
        self.server.claim_project(str(root), job.job_id)

        def run(job: "Job", progress: "ProgressFn") -> dict[str, Any]:
            progress(None, "starting", force=True)
            handler = line_handler() if line_handler is not None else None
            outcome = run_cli(job, argv, progress, project_dir=root, line_handler=handler)
            if job.cancel_event.is_set():
                raise _bridge().JobCancelled()
            if outcome.exit_code not in accept_exit_codes:
                raise cli_failure(outcome)
            result = outcome.summary()
            if finalize is not None:
                result.update(finalize(outcome))
            progress(1.0, "done", force=True)
            return result

        return job, run

    def roughcut_generate(self, ctx: "RequestContext", params: dict[str, Any]) -> tuple["Job", Callable[..., Any]]:
        b = _bridge()
        root = self._project_dir(ctx, params)
        instructions = self._opt_str(params, "instructions")
        instructions_file = self._opt_str(params, "instructions_file")
        if instructions and instructions_file:
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": "give instructions or instructions_file, not both"})
        source = self._opt_str(params, "source")
        has_request = (root / "02_INSTRUCTIONS" / "request.json").is_file()
        hash_media = ["--hash-media"] if params.get("hash_media") else []
        if has_request and not (instructions or instructions_file or source):
            argv = ["roughcut", str(root), *hash_media]
        else:
            if not (instructions or instructions_file):
                raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {
                    "error_code": "INSTRUCTIONS_REQUIRED", "detail": "a first rough cut needs instructions or instructions_file"})
            if source is None:
                source = (_optional_json(root / "project.json") or {}).get("source_file")
            if not source:
                raise b.BridgeError(b.PROJECT_ERROR, "Project has no source", {"error_code": "PROJECT_SOURCE_MISSING"})
            argv = ["prepare", "--source", source, "--project-dir", str(root), *hash_media]
            argv += ["--instructions", instructions] if instructions else ["--instructions-file", str(instructions_file)]
            for name, flag in (("title", "--title"), ("fps", "--fps")):
                value = self._opt_str(params, name)
                if value:
                    argv += [flag, value]
            for name, flag in (("transcribe_streams", "--transcribe-streams"), ("output_streams", "--output-streams")):
                value = self._opt_int_list(params, name)
                if value:
                    argv += [flag, value]

        def finalize(outcome: CliOutcome) -> dict[str, Any]:
            return {"edit_map": edit_map_summary(root), "project": self.status_of(root)}

        return self._cli_job(ctx, "roughcut.generate", root, argv, finalize=finalize)

    def transcription_start(self, ctx: "RequestContext", params: dict[str, Any]) -> tuple["Job", Callable[..., Any]]:
        b = _bridge()
        root = self._project_dir(ctx, params)
        audio = self._opt_str(params, "audio")
        full_source = bool(params.get("full_source", False))
        if audio and full_source:
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": "give audio or full_source, not both"})
        argv = ["transcribe", str(root)]
        if audio:
            if not Path(audio).expanduser().is_file():
                raise b.BridgeError(b.MEDIA_ERROR, "Media not found", {"error_code": "MEDIA_NOT_FOUND", "path": audio})
            argv += ["--audio", audio]
        if full_source:
            argv.append("--full-source")
        for name, flag in (("model", "--model"), ("fallback_models", "--fallback-models"), ("device", "--device"),
                           ("compute_type", "--compute-type"), ("language", "--language"), ("glossary", "--glossary"),
                           ("transcript_name", "--transcript-name"), ("backend", "--backend")):
            value = self._opt_str(params, name)
            if value:
                argv += [flag, value]
        for name, flag in (("beam_size", "--beam-size"), ("chunk_seconds", "--chunk-seconds"),
                           ("audio_stream_index", "--audio-stream-index")):
            value = self._opt_number(params, name, integer=True)
            if value is not None:
                argv += [flag, str(value)]
        for name, flag in (("word_timestamps", "--word-timestamps"), ("cpu_fallback", "--cpu-fallback"),
                           ("allow_non_windows", "--allow-non-windows")):
            if params.get(name):
                argv.append(flag)
        def handler() -> Callable[[str, "ProgressFn"], None]:
            # Probe on the job thread, not the request reader.
            return transcription_line_handler(audio_duration(root, audio, full_source))

        def finalize(outcome: CliOutcome) -> dict[str, Any]:
            metadata = _optional_json(root / "project.json") or {}
            return {"latest_transcript": metadata.get("latest_transcript"),
                    "progress": _tail_jsonl(root / "07_TRANSCRIPTS" / "transcription_progress.jsonl")}

        return self._cli_job(ctx, "transcription.start", root, argv, line_handler=handler, finalize=finalize,
                             accept_exit_codes=(0,))

    def transcription_status(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        b = _bridge()
        job_id = params.get("job_id")
        if job_id is not None:
            job = self.server.get_job(job_id)
            if job is None or not job.method.startswith("transcription."):
                raise b.BridgeError(b.JOB_NOT_FOUND, "Job not found", {"error_code": "JOB_NOT_FOUND", "job_id": job_id})
            with job.lock:
                snapshot = job.snapshot()
            root = Path(job.project_dir) if job.project_dir else None
        else:
            root = self._project_dir(ctx, params)
            jobs = self.server.jobs_for(str(root), "transcription.")
            snapshot = None
            if jobs:
                with jobs[-1].lock:
                    snapshot = jobs[-1].snapshot()
        record = None
        stages: dict[str, Any] = {}
        if root is not None:
            record = _tail_jsonl(root / "07_TRANSCRIPTS" / "transcription_progress.jsonl")
            checkpoint = _optional_json(root / "checkpoint.json")
            if isinstance(checkpoint, dict):
                stages = {name: stage.get("status") for name, stage in checkpoint.get("stages", {}).items()
                          if name.startswith("transcribe") and isinstance(stage, dict)}
        return {"job": snapshot, "last_progress_record": record, "chunk_stages": stages}

    def silence_analyze(self, ctx: "RequestContext", params: dict[str, Any]) -> tuple["Job", Callable[..., Any]]:
        b = _bridge()
        root = self._project_dir(ctx, params)
        argv = ["silence-split", str(root)]
        input_srt, input_json = self._opt_str(params, "input_srt"), self._opt_str(params, "input_json")
        if input_srt and input_json:
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": "give input_srt or input_json, not both"})
        for name, flag in (("input_srt", "--input-srt"), ("input_json", "--input-json"),
                           ("premiere_project", "--premiere-project"), ("sequence_name", "--sequence-name"),
                           ("caption_track", "--caption-track"), ("fps", "--fps"), ("sequence_duration", "--sequence-duration")):
            value = self._opt_str(params, name)
            if value:
                argv += [flag, value]
        for name, flag in (("min_gap", "--min-gap"), ("subtitle_tail", "--subtitle-tail")):
            value = self._opt_number(params, name)
            if value is not None:
                argv += [flag, str(value)]
        if params.get("overwrite"):
            argv.append("--overwrite")

        def finalize(outcome: CliOutcome) -> dict[str, Any]:
            candidates = _optional_json(root / "10_REPORTS" / "silence_candidates.json")
            summary = None
            if isinstance(candidates, dict):
                summary = {key: value for key, value in candidates.items() if not isinstance(value, (list, dict))}
                items = candidates.get("candidates")
                if isinstance(items, list):
                    summary["candidate_count"] = len(items)
            return {"candidates": summary, "reports": {
                name: str(root / "10_REPORTS" / name) for name in
                ("silence_candidates.json", "silence_candidates.csv", "silence_split_plan.json", "silence_split_validation.md")
                if (root / "10_REPORTS" / name).exists()}}

        return self._cli_job(ctx, "silence.analyze", root, argv, finalize=finalize)

    def checkpoint_resume(self, ctx: "RequestContext", params: dict[str, Any]) -> tuple["Job", Callable[..., Any]]:
        root = self._project_dir(ctx, params)
        argv = ["resume", str(root)]
        handler: Callable[[], Callable[[str, "ProgressFn"], None]] | None = None
        if params.get("transcribe"):
            argv.append("--transcribe")
            for name, flag in (("model", "--model"), ("device", "--device"), ("compute_type", "--compute-type"),
                               ("language", "--language"), ("backend", "--backend")):
                value = self._opt_str(params, name)
                if value:
                    argv += [flag, value]
            if params.get("allow_non_windows"):
                argv.append("--allow-non-windows")
            handler = lambda: transcription_line_handler(audio_duration(root, None, False))  # noqa: E731
        if params.get("hash_media"):
            argv.append("--hash-media")

        def finalize(outcome: CliOutcome) -> dict[str, Any]:
            return {"project": self.status_of(root)}

        return self._cli_job(ctx, "checkpoint.resume", root, argv, line_handler=handler, finalize=finalize)

    # -- rough cut preview (read only) ----------------------------------------------
    def roughcut_preview(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        from .cli import _media_from_dict, _parse_fps

        b = _bridge()
        self._license_check()
        root = self._project_dir(ctx, params)
        request = _optional_json(root / "02_INSTRUCTIONS" / "request.json") or {}
        text = self._opt_str(params, "instructions")
        if text is None:
            relative = request.get("instruction_file")
            if not relative:
                raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {
                    "error_code": "INSTRUCTIONS_REQUIRED", "detail": "no saved request; pass instructions"})
            text = (root / relative).read_text(encoding="utf-8-sig")
        media_data = _optional_json(root / "03_ANALYSIS" / "media_info.json")
        metadata = _optional_json(root / "project.json") or {}
        source = request.get("source") or metadata.get("source_file")
        duration = fps = None
        notes: list[str] = []
        try:
            media = _media_from_dict(media_data) if isinstance(media_data, dict) else (
                probe_media(source, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST) if source else None)
        except (OSError, MediaToolError, ValueError) as exc:
            media = None
            notes.append(f"media unavailable: {type(exc).__name__}")
        if media is not None:
            duration = Fraction(str(media.duration))
            try:
                fps = _parse_fps(self._opt_str(params, "fps") or request.get("fps") or None, media)
            except ValueError as exc:
                notes.append(str(exc))
        elif self._opt_str(params, "fps"):
            fps = FrameRate.parse(self._opt_str(params, "fps"))
        parsed = parse_instructions(text, source_file=source, fps=fps, duration=duration)
        return {"instructions": parsed.to_dict(), "current_edit_map": edit_map_summary(root), "notes": notes,
                "writes_files": False}

    # -- handoff (R5 approval flow, in process) -----------------------------------
    def _handoff_options(self, params: dict[str, Any]) -> dict[str, Any]:
        timebase = params.get("srt_timebase", "roughcut")
        if timebase not in premiere_handoff.SUBTITLE_TIMEBASES:
            b = _bridge()
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {"detail": f"srt_timebase must be one of {list(premiere_handoff.SUBTITLE_TIMEBASES)}"})
        return {
            "subtitle": self._opt_str(params, "srt"),
            "subtitle_timebase": timebase,
            "checkpoints": self._opt_str_list(params, "checkpoints"),
            "source_checkpoints": self._opt_str_list(params, "source_checkpoints"),
            "sequence_name": self._opt_str(params, "sequence_name"),
        }

    def handoff_preview(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        self._license_check()
        root = self._project_dir(ctx, params)
        plan, binding, notes = premiere_handoff.preview_plan(root, **self._handoff_options(params))
        return {"plan_id": plan["plan_id"], "plan": plan, "binding": binding, "notes": notes,
                "approvable": not notes, "writes_files": False}

    def _with_project_lock(self, ctx: "RequestContext", root: Path, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        token = f"call-{self.server.session_id}-{ctx.request_id}"
        self.server.claim_project(str(root), token)
        try:
            return work()
        finally:
            self.server.release_project(str(root), token)

    def handoff_approve(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        b = _bridge()
        self._license_check()
        root = self._project_dir(ctx, params)
        expected = params.get("expected_plan_id")
        if params.get("confirm") is not True or not isinstance(expected, str) or not expected:
            raise b.BridgeError(b.INVALID_PARAMS, "Invalid params", {
                "error_code": "APPROVAL_CONFIRMATION_REQUIRED",
                "detail": "approve needs confirm=true and expected_plan_id from handoff.preview"})
        options = self._handoff_options(params)

        def work() -> dict[str, Any]:
            plan, _binding, notes = premiere_handoff.preview_plan(root, **options)
            if plan["plan_id"] != expected:
                # The user approved a plan they saw; never approve a different one.
                raise b.BridgeError(b.APPROVAL_ERROR, "Plan changed since preview", {
                    "error_code": "PLAN_CHANGED", "expected_plan_id": expected, "current_plan_id": plan["plan_id"]})
            approved = premiere_handoff.approve_plan(root, **options)
            return {"plan_id": approved["plan"]["plan_id"], "approval": approved["approval"],
                    "approval_file": str(root / premiere_handoff.APPROVAL_FILE)}

        return self._with_project_lock(ctx, root, work)

    def handoff_build(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        self._license_check()
        root = self._project_dir(ctx, params)
        expected = {
            "expected_approval_id": self._opt_str(params, "expected_approval_id"),
            "expected_plan_id": self._opt_str(params, "expected_plan_id"),
        }

        def work() -> dict[str, Any]:
            # build_bundle compares the expectations with the approval in effect
            # before it writes anything (APPROVAL_MISMATCH otherwise).
            result = premiere_handoff.build_bundle(root, **expected)
            manifest = result["manifest"]
            return {
                "status": result["status"],
                "reused": result["reused"],
                "folder": str(result["folder"]),
                "approval_id": manifest.get("approval_id"),
                "plan_id": manifest.get("plan_id"),
                "files": sorted(premiere_handoff.BUNDLE_FILES.values()),
                "clip_count": manifest.get("clip_count"),
                "cue_count": manifest.get("cue_count"),
                "dropped_cue_count": manifest.get("dropped_cue_count"),
                "media_check": result["media_check"],
            }

        return self._with_project_lock(ctx, root, work)

    # -- checkpoints and diagnostics ------------------------------------------------
    def checkpoint_list(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        root = self._project_dir(ctx, params)
        # Read the file directly: ``Checkpoint(...)`` would save (and may
        # quarantine a damaged file), and listing must not write.
        data = _optional_json(root / "checkpoint.json")
        if data is None:
            return {"exists": (root / "checkpoint.json").exists(), "readable": False, "stages": [], "current_stage": None, "errors": []}
        stages = []
        for name, stage in (data.get("stages") or {}).items():
            if isinstance(stage, dict):
                stages.append({
                    "name": name,
                    "status": stage.get("status"),
                    "started_at": stage.get("started_at"),
                    "finished_at": stage.get("finished_at"),
                    "error": stage.get("error"),
                    "outputs": stage.get("outputs", []),
                })
        errors = data.get("errors") or []
        return {
            "exists": True,
            "readable": True,
            "project_id": data.get("project_id"),
            "current_stage": data.get("current_stage"),
            "updated_at": data.get("updated_at"),
            "stages": stages,
            "errors": errors[-20:],
            "resumable": bool((root / "02_INSTRUCTIONS" / "request.json").is_file()),
        }

    def diagnostics_check(self, ctx: "RequestContext", params: dict[str, Any]) -> dict[str, Any]:
        from .cli import _setup_report

        language = params.get("language")
        language = recovery.resolve_language(language if isinstance(language, str) else None)
        report = _setup_report(argparse.Namespace(
            config=self._opt_str(params, "config"), profile=self._opt_str(params, "profile"),
            video_workspace_root=self._opt_str(params, "video_workspace_root")))
        guidance = {item["code"]: recovery.guidance(item["code"], language) for item in report["checks"] if item.get("code")}
        return {"report": report, "exit_code": setup_check.exit_code(report), "recovery": guidance, "language": language}


# -- helpers shared by the job methods ------------------------------------------


def edit_map_summary(root: Path) -> dict[str, Any] | None:
    data = _optional_json(root / "04_ROUGHCUT" / "edit_map.json")
    if not isinstance(data, dict):
        return None
    clips = data.get("clips") if isinstance(data.get("clips"), list) else []
    return {
        "clip_count": len(clips),
        "fps": data.get("fps"),
        "duration_frames": data.get("duration_frames"),
        "duration_seconds": data.get("duration_seconds"),
        "source_duration_seconds": data.get("source_duration_seconds"),
    }


def audio_duration(root: Path, audio: str | None, full_source: bool) -> float | None:
    """Total seconds the transcription will cover, for a real progress fraction."""
    if audio:
        target: str | None = audio
    elif full_source:
        target = (_optional_json(root / "project.json") or {}).get("source_file")
    else:
        target = str(root / "05_AUDIO" / "roughcut_voice.wav")
    if not target:
        return None
    try:
        duration = probe_media(target, protocol_whitelist=OFFLINE_MEDIA_PROTOCOL_WHITELIST).duration
    except (OSError, MediaToolError, ValueError):
        return None
    return duration if duration > 0 else None


def transcription_line_handler(total_seconds: float | None) -> Callable[[str, "ProgressFn"], None]:
    """Turn the transcriber's JSON progress lines (``ChunkProgress``) into progress."""

    def handle(line: str, progress: "ProgressFn") -> None:
        text = line.strip()
        if not text.startswith("{") or "chunk_range_seconds" not in text:
            return
        try:
            record = json.loads(text)
        except ValueError:
            return
        chunk = record.get("chunk_range_seconds") or {}
        start = float(chunk.get("start") or 0.0)
        end = float(chunk.get("end") or start)
        if record.get("terminal_status") == "completed":
            position = end
        else:
            position = start + float(record.get("decoded_until_seconds") or 0.0)
        fraction = min(position / total_seconds, 0.999) if total_seconds else None
        message = record.get("progress_note") or f"chunk {record.get('chunk_index')} segments {record.get('segments_yielded')}"
        progress(fraction, f"transcribe:{record.get('phase')}", message)

    return handle


def cli_failure(outcome: CliOutcome) -> Any:
    b = _bridge()
    data: dict[str, Any] = {
        "error_code": "ENGINE_COMMAND_FAILED",
        "exit_code": outcome.exit_code,
        "recovery_code": outcome.recovery_code,
        "stderr_tail": outcome.stderr_tail[-10:],
    }
    exception = outcome.engine_exception
    if exception is not None:
        data["exception_type"], data["detail"] = exception
    elif outcome.stderr_tail:
        data["detail"] = outcome.stderr_tail[-1]
    return b.BridgeError(b.ENGINE_ERROR, "Engine command failed", data)


def run_cli(job: "Job", argv: list[str], progress: "ProgressFn", *, project_dir: Path | None = None,
            line_handler: Callable[[str, "ProgressFn"], None] | None = None) -> CliOutcome:
    """Run ``vea <argv>`` in a child process; stream progress; stop it on cancel."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    process = subprocess.Popen(
        [*engine_command(), *argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, **kwargs)
    stdout_tail: collections.deque[str] = collections.deque(maxlen=OUTPUT_TAIL_LINES)
    stderr_tail: collections.deque[str] = collections.deque(maxlen=OUTPUT_TAIL_LINES)
    JobCancelled = _bridge().JobCancelled

    def pump(stream: Any, tail: collections.deque[str], handler: Callable[[str], None] | None) -> None:
        for raw in stream:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            tail.append(line)
            if handler is not None:
                try:
                    handler(line)
                except JobCancelled:
                    pass  # the poll loop below stops the child
                except Exception:  # noqa: BLE001 - a bad progress line must not end the job
                    pass
        stream.close()

    def on_stdout(line: str) -> None:
        if line_handler is not None:
            line_handler(line, progress)

    readers = [
        threading.Thread(target=pump, args=(process.stdout, stdout_tail, on_stdout), daemon=True),
        threading.Thread(target=pump, args=(process.stderr, stderr_tail, None), daemon=True),
    ]
    for reader in readers:
        reader.start()
    last_stage = None
    checkpoint_path = project_dir / "checkpoint.json" if project_dir else None
    while process.poll() is None:
        if job.cancel_event.wait(CHECKPOINT_POLL_SECONDS):
            _stop_child(process)
            break
        if checkpoint_path is not None:
            data = _optional_json(checkpoint_path)
            stage = data.get("current_stage") if isinstance(data, dict) else None
            if stage and stage != last_stage:
                last_stage = stage
                try:
                    progress(job.fraction, f"stage:{stage}")
                except JobCancelled:
                    continue
    code = process.wait()
    for reader in readers:
        reader.join(timeout=5)
    return CliOutcome(code, list(stdout_tail), list(stderr_tail))


def _stop_child(process: subprocess.Popen[bytes]) -> None:
    """Ask the CLI to stop like Ctrl+C (it keeps finished checkpoints), then force it."""
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            process.terminate()
        else:
            process.send_signal(signal.SIGINT)
        process.wait(timeout=CANCEL_GRACE_SECONDS)
        return
    except subprocess.TimeoutExpired:
        pass
    except OSError:
        return
    process.terminate()
    try:
        process.wait(timeout=CANCEL_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()

