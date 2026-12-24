from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .write_tracking import prepare_write

CHECKPOINT_VERSION = 1
STAGE_STATUSES = {"pending", "running", "completed", "failed", "needs_review", "skipped"}


def _stat_identity(stat: os.stat_result, *, cross_api: bool = False) -> tuple[int, ...]:
    identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    # On Windows stat() and fstat() can report creation and change times
    # respectively as ctime. Keep ctime for same-handle and POSIX checks.
    if cross_api and os.name == "nt":
        return identity + (getattr(stat, "st_birthtime_ns", 0),)
    return identity + (stat.st_ctime_ns,)


def canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def file_fingerprint(path: str | Path, full_hash: bool = True) -> dict[str, Any]:
    file = Path(path).expanduser().resolve()
    stat = file.stat()
    result: dict[str, Any] = {
        "path": str(file),
        "size_bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "hash_mode": "sha256" if full_hash else "stat",
    }
    if full_hash:
        digest = hashlib.sha256()
        with file.open("rb") as handle:
            before = os.fstat(handle.fileno())
            for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
                digest.update(chunk)
            after = os.fstat(handle.fileno())
        current_path = file.stat()
        if (
            _stat_identity(before) != _stat_identity(after)
            or _stat_identity(after, cross_api=True) != _stat_identity(current_path, cross_api=True)
        ):
            raise OSError(f"파일 SHA-256 계산 중 입력이 변경되었습니다: {file}")
        result["sha256"] = digest.hexdigest()
        result["size_bytes"] = after.st_size
        result["mtime_ns"] = after.st_mtime_ns
    return result


def _replace_atomic(temporary: Path, target: Path) -> None:
    # Studio Bridge polls checkpoint.json. On Windows a reader without
    # FILE_SHARE_DELETE can briefly block the rename, even after fsync.
    for delay in (0.01, 0.02, 0.04, 0.08):
        try:
            os.replace(temporary, target)
            return
        except OSError as exc:
            if target.name != "checkpoint.json" or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
    os.replace(temporary, target)


def atomic_write_bytes(path: str | Path, payload: bytes) -> None:
    target = Path(path)
    prepare_write(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    prepare_write(temporary)
    try:
        fd = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_atomic(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def atomic_write_text(path: str | Path, value: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(path, value.encode(encoding))


def atomic_write_json(path: str | Path, value: Any) -> None:
    encoded = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    atomic_write_bytes(path, encoded)


class Checkpoint:
    def __init__(self, project_dir: str | Path, project_id: str | None = None):
        self.project_dir = Path(project_dir).expanduser().resolve()
        self.path = self.project_dir / "checkpoint.json"
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
                if self.data.get("version") != CHECKPOINT_VERSION:
                    raise ValueError("Unsupported checkpoint version")
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                backup = self.path.with_suffix(".corrupt.json")
                if backup.exists():
                    backup = self.path.with_name(f"checkpoint.corrupt.{datetime.now().strftime('%Y%m%d%H%M%S%f')}.json")
                prepare_write(self.path)
                prepare_write(backup)
                self.path.replace(backup)
                self.data = self._new(project_id)
                self.data.setdefault("errors", []).append(f"손상된 체크포인트를 보존하고 새로 시작했습니다: {exc}")
        else:
            self.data = self._new(project_id)
        metadata_path = self.project_dir / "project.json"
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if isinstance(metadata, dict) and isinstance(metadata.get("project_id"), str):
                project_id = metadata["project_id"]
        except (OSError, json.JSONDecodeError):
            pass
        if project_id is None:
            project_id = self.data.get("project_id")
        if project_id is not None:
            self.data["project_id"] = project_id
        self.data.setdefault("stages", {})
        self.save()

    @staticmethod
    def _new(project_id: str | None) -> dict[str, Any]:
        return {
            "version": CHECKPOINT_VERSION,
            "project_id": project_id,
            "created_at": _now(),
            "updated_at": _now(),
            "current_stage": None,
            "stages": {},
            "errors": [],
        }

    def save(self) -> None:
        self.data["updated_at"] = _now()
        atomic_write_json(self.path, self.data)

    def cached(self, name: str, signature: str, outputs: list[str | Path]) -> bool:
        stage = self.data.get("stages", {}).get(name, {})
        if (
            stage.get("status") != "completed"
            or stage.get("signature") != signature
            or not isinstance(stage.get("started_at"), str)
            or not stage.get("started_at")
            or not isinstance(stage.get("finished_at"), str)
            or not stage.get("finished_at")
        ):
            return False
        expected = [str(Path(output).expanduser().resolve()) for output in outputs]
        if not expected or stage.get("outputs") != expected:
            return False
        target = {"project_dir": str(self.project_dir), "project_id": self.data.get("project_id")}
        if stage.get("target") != target:
            return False
        fingerprints = stage.get("output_fingerprints")
        if not isinstance(fingerprints, list) or len(fingerprints) != len(expected):
            return False
        for output, recorded in zip(expected, fingerprints):
            if not isinstance(recorded, dict) or recorded.get("path") != output:
                return False
            try:
                current = file_fingerprint(output, full_hash=True)
            except OSError:
                return False
            if recorded.get("size_bytes") != current["size_bytes"] or recorded.get("sha256") != current.get("sha256"):
                return False
        return True

    def start(self, name: str, signature: str, outputs: list[str | Path] = ()) -> None:
        self.data["current_stage"] = name
        self.data["stages"][name] = {
            "status": "running",
            "signature": signature,
            "outputs": [str(Path(output).expanduser().resolve()) for output in outputs],
            "target": {"project_dir": str(self.project_dir), "project_id": self.data.get("project_id")},
            "output_fingerprints": [],
            "started_at": _now(),
            "finished_at": None,
            "error": None,
        }
        self.save()

    def complete(self, name: str, metadata: dict[str, Any] | None = None) -> None:
        stage = self.data["stages"].setdefault(name, {})
        stage.update({"status": "completed", "finished_at": _now(), "error": None})
        output_fingerprints = []
        for value in stage.get("outputs", []):
            try:
                fingerprint = file_fingerprint(value, full_hash=True)
            except OSError:
                output_fingerprints = []
                break
            output_fingerprints.append(
                {
                    "path": str(Path(value).expanduser().resolve()),
                    "size_bytes": fingerprint["size_bytes"],
                    "sha256": fingerprint["sha256"],
                }
            )
        stage["output_fingerprints"] = output_fingerprints
        if metadata:
            stage["metadata"] = metadata
        self.data["current_stage"] = None
        self.save()

    def fail(self, name: str, error: BaseException, status: str = "failed") -> None:
        if status not in STAGE_STATUSES:
            raise ValueError(f"Invalid stage status: {status}")
        stage = self.data["stages"].setdefault(name, {})
        stage.update(
            {
                "status": status,
                "finished_at": _now(),
                "error": f"{type(error).__name__}: {error}",
            }
        )
        self.data.setdefault("errors", []).append({"stage": name, "at": _now(), "error": stage["error"]})
        self.data["current_stage"] = None
        self.save()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
