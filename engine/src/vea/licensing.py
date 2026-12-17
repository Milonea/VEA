"""Offline license activation and re-verification (R7, AMO-11).

A license is a JSON document (``vea-license-v1``) whose ``payload`` is signed
with the seller's Ed25519 key. The store issues it automatically after a
trial sign-up or a purchase, so no seller step is needed. Activation copies
the document into the per-user license folder and writes an activation record
bound to this machine. Every later run re-verifies the signature, expiry,
covered version, machine binding and clock against local files only: nothing
in this module opens a network connection, so a purchased build keeps working
offline after activation.

Local files can always be edited by the machine owner; the record hash and
signature stop accidental damage and license copying, not a patched binary.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from . import __version__
from . import distribution_build
from . import ed25519
from .checkpoint import atomic_write_bytes

LICENSE_SCHEMA = "vea-license-v1"
ACTIVATION_SCHEMA = "vea-license-activation-v1"
KEYRING_SCHEMA = "vea-license-keyring-v1"
PRODUCT = "vea"
EDITIONS = ("trial", "standard")
ENVIRONMENTS = ("production", "sandbox")
INSTALLATION_SCHEMA = "vea-license-installation-v1"
# One file holds the signed license text and its activation record, so a new
# activation replaces both in a single atomic rename: an interrupted or failed
# write leaves the previous installation exactly as it was.
INSTALLATION_FILE = "installation.json"
# Activation and the last-verified update are read-modify-write steps on the
# same file; this OS lock serializes them across processes.
INSTALLATION_LOCK_FILE = ".installation.lock"
INSTALLATION_LOCK_TIMEOUT_SECONDS = 10.0
SANDBOX_KEYRING_ENV = "VEA_LICENSE_SANDBOX_KEYRING"
LICENSE_HOME_ENV = "VEA_LICENSE_HOME"
CLOCK_SKEW = timedelta(minutes=5)
CLOCK_ROLLBACK_TOLERANCE = timedelta(hours=24)
MAX_LICENSE_BYTES = 64 * 1024
_LICENSE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{3,63}$")
_KEY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_PAYLOAD_KEYS = {
    "license_id", "product", "edition", "environment", "issued_at", "not_before",
    "expires_at", "max_version", "order_ref", "machine_code",
}
_REQUIRED_PAYLOAD_KEYS = {"license_id", "product", "edition", "environment", "issued_at", "not_before", "expires_at"}


class LicenseError(Exception):
    """A license problem with a stable recovery code (see ``vea.recovery``)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class TrustedKey:
    key_id: str
    public_key: bytes
    environment: str


@dataclass
class LicenseStatus:
    valid: bool
    code: str | None
    detail: str | None = None
    edition: str | None = None
    environment: str | None = None
    license_id: str | None = None
    expires_at: str | None = None
    days_remaining: int | None = None
    required: bool = field(default_factory=lambda: distribution_build.REQUIRE_LICENSE)

    @property
    def state(self) -> str:
        if self.valid:
            return "valid"
        return "missing" if self.code == "LICENSE_MISSING" else "invalid"

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "valid": self.valid,
            "required": self.required,
            "code": self.code,
            "detail": self.detail,
            "edition": self.edition,
            "environment": self.environment,
            "license_id": self.license_id,
            "expires_at": self.expires_at,
            "days_remaining": self.days_remaining,
        }


# ---------------------------------------------------------------------------
# encoding helpers


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def format_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(value: Any, name: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise LicenseError("LICENSE_FILE_INVALID", f"{name}은 UTC ISO 8601(…Z) 문자열이어야 합니다.")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise LicenseError("LICENSE_FILE_INVALID", f"{name} 시각을 읽을 수 없습니다.") from None
    return parsed.astimezone(timezone.utc)


def _now(now: datetime | None) -> datetime:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return moment.astimezone(timezone.utc)


def version_tuple(value: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", value.split("+", 1)[0])
    if not parts:
        raise LicenseError("LICENSE_FILE_INVALID", f"버전 형식을 읽을 수 없습니다: {value!r}")
    numbers = [int(part) for part in parts[:3]]
    return tuple(numbers + [0] * (3 - len(numbers)))


def _decode_key(value: Any, key_id: str) -> bytes:
    try:
        raw = base64.b64decode(str(value), validate=True)
    except (ValueError, TypeError):
        raise LicenseError("LICENSE_UNTRUSTED_KEY", f"공개 키 {key_id}를 읽을 수 없습니다.") from None
    if len(raw) != 32:
        raise LicenseError("LICENSE_UNTRUSTED_KEY", f"공개 키 {key_id}의 길이가 32바이트가 아닙니다.")
    return raw


# ---------------------------------------------------------------------------
# keyring and storage locations


def load_keyring(env: Mapping[str, str] | None = None) -> dict[str, TrustedKey]:
    """Production keys from the build, plus a local sandbox keyring in source builds."""
    environment = os.environ if env is None else env
    keys = {
        key_id: TrustedKey(key_id, _decode_key(value, key_id), "production")
        for key_id, value in distribution_build.TRUSTED_LICENSE_KEYS.items()
    }
    sandbox_path = environment.get(SANDBOX_KEYRING_ENV)
    if sandbox_path and distribution_build.ALLOW_SANDBOX_KEYRING:
        try:
            document = json.loads(Path(sandbox_path).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise LicenseError("LICENSE_UNTRUSTED_KEY", "시험용 키 목록 파일을 읽을 수 없습니다.") from None
        if not isinstance(document, dict) or document.get("schema") != KEYRING_SCHEMA:
            raise LicenseError("LICENSE_UNTRUSTED_KEY", f"시험용 키 목록의 schema가 {KEYRING_SCHEMA}가 아닙니다.")
        for item in document.get("keys") or []:
            if not isinstance(item, dict):
                continue
            key_id = str(item.get("key_id", ""))
            # A sandbox keyring can only add sandbox keys; it never replaces a production key.
            if item.get("environment") != "sandbox" or not key_id.startswith("sandbox-") or key_id in keys:
                raise LicenseError("LICENSE_UNTRUSTED_KEY", f"시험용 키 목록에는 sandbox- 키만 둘 수 있습니다: {key_id!r}")
            keys[key_id] = TrustedKey(key_id, _decode_key(item.get("public_key"), key_id), "sandbox")
    return keys


def license_home(env: Mapping[str, str] | None = None) -> Path:
    environment = os.environ if env is None else env
    override = environment.get(LICENSE_HOME_ENV)
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = environment.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "VEA" / "license"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "VEA" / "license"
    base = environment.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "vea" / "license"


def _machine_identifier() -> str:
    node = uuid.getnode()
    # uuid.getnode() falls back to a random number with the multicast bit set
    # when no hardware address is found; that value changes every run.
    hardware = "" if node & (1 << 40) else f"{node:012x}"
    return "|".join((platform.system(), platform.machine(), platform.node(), hardware))


def machine_code() -> str:
    """Code the buyer gives the store so a purchased license is issued for this machine.

    A one-way hash: the store learns no hardware address or host name.
    """
    material = f"vea-machine-code-v1|{_machine_identifier()}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:32]


def machine_binding(license_id: str) -> str:
    """Salted hash: the activation record never stores the raw machine identity."""
    material = f"vea-machine-v1|{license_id}|{_machine_identifier()}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


# ---------------------------------------------------------------------------
# license documents


def parse_document(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_LICENSE_BYTES:
        raise LicenseError("LICENSE_FILE_INVALID", "라이선스 파일이 너무 큽니다.")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise LicenseError("LICENSE_FILE_INVALID", "라이선스 파일이 JSON이 아닙니다.") from None
    if not isinstance(document, dict) or document.get("schema") != LICENSE_SCHEMA:
        raise LicenseError("LICENSE_FILE_INVALID", f"schema가 {LICENSE_SCHEMA}가 아닙니다.")
    if set(document) != {"schema", "payload", "signature"}:
        raise LicenseError("LICENSE_FILE_INVALID", "라이선스 최상위 항목은 schema, payload, signature만 허용합니다.")
    payload, signature = document.get("payload"), document.get("signature")
    if not isinstance(payload, dict) or not isinstance(signature, dict):
        raise LicenseError("LICENSE_FILE_INVALID", "payload와 signature는 객체여야 합니다.")
    unknown = set(payload) - _PAYLOAD_KEYS
    missing = _REQUIRED_PAYLOAD_KEYS - set(payload)
    if unknown or missing:
        raise LicenseError(
            "LICENSE_FILE_INVALID",
            f"payload 항목이 맞지 않습니다(누락={sorted(missing)}, 알 수 없음={sorted(unknown)}).",
        )
    if not isinstance(payload["license_id"], str) or not _LICENSE_ID.match(payload["license_id"]):
        raise LicenseError("LICENSE_FILE_INVALID", "license_id 형식이 맞지 않습니다.")
    if payload["edition"] not in EDITIONS:
        raise LicenseError("LICENSE_FILE_INVALID", f"edition은 {EDITIONS} 중 하나여야 합니다.")
    if payload["environment"] not in ENVIRONMENTS:
        raise LicenseError("LICENSE_FILE_INVALID", f"environment는 {ENVIRONMENTS} 중 하나여야 합니다.")
    parse_time(payload["issued_at"], "issued_at")
    parse_time(payload["not_before"], "not_before")
    if payload["expires_at"] is None:
        if payload["edition"] == "trial":
            raise LicenseError("LICENSE_FILE_INVALID", "시험판(trial) 라이선스에는 만료 시각이 있어야 합니다.")
    else:
        parse_time(payload["expires_at"], "expires_at")
    if payload.get("machine_code") is not None and (
        not isinstance(payload["machine_code"], str) or not re.fullmatch(r"[0-9a-f]{32}", payload["machine_code"])
    ):
        raise LicenseError("LICENSE_FILE_INVALID", "machine_code 형식이 맞지 않습니다.")
    if payload.get("max_version") is not None and (
        not isinstance(payload["max_version"], str) or not re.fullmatch(r"\d+(\.\d+){0,2}", payload["max_version"])
    ):
        raise LicenseError("LICENSE_FILE_INVALID", "max_version은 1, 1.2, 1.2.3 형식이어야 합니다.")
    if payload.get("order_ref") is not None and (
        not isinstance(payload["order_ref"], str) or len(payload["order_ref"]) > 64
    ):
        raise LicenseError("LICENSE_FILE_INVALID", "order_ref는 64자 이하 문자열이어야 합니다.")
    if set(signature) != {"algorithm", "key_id", "value"} or signature.get("algorithm") != "Ed25519":
        raise LicenseError("LICENSE_FILE_INVALID", "signature는 algorithm=Ed25519, key_id, value만 가져야 합니다.")
    if not isinstance(signature["key_id"], str) or not _KEY_ID.match(signature["key_id"]):
        raise LicenseError("LICENSE_FILE_INVALID", "signature.key_id 형식이 맞지 않습니다.")
    return document


def verify_document(
    document: Mapping[str, Any],
    *,
    keyring: Mapping[str, TrustedKey],
    now: datetime | None = None,
    version: str = __version__,
) -> dict[str, Any]:
    """Signature first, then product, validity window and covered version."""
    moment = _now(now)
    payload = dict(document["payload"])
    signature = document["signature"]
    key = keyring.get(signature["key_id"])
    if key is None:
        raise LicenseError("LICENSE_UNTRUSTED_KEY", f"이 빌드가 신뢰하지 않는 서명 키입니다: {signature['key_id']}")
    try:
        signature_bytes = base64.b64decode(str(signature["value"]), validate=True)
    except (ValueError, TypeError):
        raise LicenseError("LICENSE_SIGNATURE_INVALID", "서명 값을 읽을 수 없습니다.") from None
    if not ed25519.verify(key.public_key, canonical_bytes(payload), signature_bytes):
        raise LicenseError("LICENSE_SIGNATURE_INVALID", "서명이 라이선스 내용과 맞지 않습니다(수정·손상).")
    if payload["environment"] != key.environment:
        raise LicenseError(
            "LICENSE_UNTRUSTED_KEY",
            f"{payload['environment']} 라이선스를 {key.environment} 키로 확인할 수 없습니다.",
        )
    if payload["product"] != PRODUCT:
        raise LicenseError("LICENSE_PRODUCT_MISMATCH", f"다른 제품({payload['product']!r})의 라이선스입니다.")
    if parse_time(payload["not_before"], "not_before") > moment + CLOCK_SKEW:
        raise LicenseError("LICENSE_NOT_YET_VALID", f"{payload['not_before']}부터 사용할 수 있습니다.")
    if payload["expires_at"] is not None and moment >= parse_time(payload["expires_at"], "expires_at"):
        raise LicenseError("LICENSE_EXPIRED", f"{payload['expires_at']}에 만료되었습니다.")
    if payload.get("max_version") is not None and version_tuple(version) > version_tuple(payload["max_version"]):
        raise LicenseError(
            "LICENSE_VERSION_NOT_COVERED",
            f"이 라이선스는 VEA {payload['max_version']}까지 사용할 수 있습니다(현재 {version}).",
        )
    if payload.get("machine_code") is not None and payload["machine_code"] != machine_code():
        raise LicenseError("LICENSE_MACHINE_MISMATCH", "다른 컴퓨터용으로 발급된 라이선스입니다.")
    return payload


# ---------------------------------------------------------------------------
# activation and offline re-verification


def _record_hash(record: Mapping[str, Any]) -> str:
    body = {key: value for key, value in record.items() if key != "record_hash"}
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


def _status_from_payload(payload: Mapping[str, Any], moment: datetime) -> LicenseStatus:
    days = None
    if payload["expires_at"] is not None:
        remaining = parse_time(payload["expires_at"], "expires_at") - moment
        days = max(0, remaining.days)
    return LicenseStatus(
        valid=True,
        code=None,
        edition=payload["edition"],
        environment=payload["environment"],
        license_id=payload["license_id"],
        expires_at=payload["expires_at"],
        days_remaining=days,
    )


def _invalid(error: LicenseError, payload: Mapping[str, Any] | None = None) -> LicenseStatus:
    status = LicenseStatus(valid=False, code=error.code, detail=error.detail)
    if payload:
        status.edition = payload.get("edition")
        status.environment = payload.get("environment")
        status.license_id = payload.get("license_id")
        status.expires_at = payload.get("expires_at")
    return status


class InstallationBusy(Exception):
    """Another VEA process holds the license installation lock."""


@contextmanager
def _installation_lock(folder: Path, timeout: float = INSTALLATION_LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """OS advisory lock (flock / msvcrt.locking); released by the OS if the process dies."""
    folder.mkdir(parents=True, exist_ok=True)
    handle = open(folder / INSTALLATION_LOCK_FILE, "a+b")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise InstallationBusy() from None
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _record_last_verified(path: Path, raw: bytes, verified: Mapping[str, Any], moment: datetime) -> None:
    """Advance last_verified_at only if the installation is still the one verified.

    Re-read under the lock: if an activation replaced the license in the
    meantime, this (older) check must not write its license text back.
    """
    try:
        with _installation_lock(path.parent, timeout=1.0):
            try:
                current_raw, current = _read_installation(path)
            except LicenseError:
                return
            if current_raw != raw or current.get("record_hash") != verified.get("record_hash"):
                return
            updated = dict(current)
            updated["last_verified_at"] = format_time(moment)
            updated["record_hash"] = _record_hash(updated)
            _write_installation(path, current_raw, updated)
    except (InstallationBusy, OSError):
        pass  # a busy or read-only folder must not block an otherwise valid offline run


def _write_installation(path: Path, raw: bytes, record: Mapping[str, Any]) -> None:
    document = {
        "schema": INSTALLATION_SCHEMA,
        "license": raw.decode("utf-8"),
        "activation": dict(record),
    }
    atomic_write_bytes(path, json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")


def _read_installation(path: Path) -> tuple[bytes, dict[str, Any]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise LicenseError("LICENSE_ACTIVATION_TAMPERED", "인증 설치 파일(installation.json)을 읽을 수 없습니다.") from None
    if (
        not isinstance(document, dict)
        or document.get("schema") != INSTALLATION_SCHEMA
        or not isinstance(document.get("license"), str)
        or not isinstance(document.get("activation"), dict)
    ):
        raise LicenseError("LICENSE_ACTIVATION_TAMPERED", "인증 설치 파일의 형식이 맞지 않습니다.")
    return document["license"].encode("utf-8"), document["activation"]


def _before_record_update(_path: Path) -> None:
    """Test seam: runs between verification and the last-verified update."""


def check_installed(
    *,
    home: Path | None = None,
    keyring: Mapping[str, TrustedKey] | None = None,
    now: datetime | None = None,
    version: str = __version__,
    record: bool = True,
) -> LicenseStatus:
    """Re-verify the activated license from local files only (no network)."""
    moment = _now(now)
    folder = home or license_home()
    installation_path = folder / INSTALLATION_FILE
    if not installation_path.is_file():
        return _invalid(LicenseError("LICENSE_MISSING", "인증된 라이선스가 없습니다."))
    payload: dict[str, Any] | None = None
    try:
        trusted = load_keyring() if keyring is None else keyring
        raw, activation = _read_installation(installation_path)
        document = parse_document(raw)
        payload = dict(document["payload"])
        if (
            activation.get("schema") != ACTIVATION_SCHEMA
            or activation.get("record_hash") != _record_hash(activation)
            or activation.get("license_sha256") != hashlib.sha256(raw).hexdigest()
            or activation.get("license_id") != payload["license_id"]
        ):
            raise LicenseError("LICENSE_ACTIVATION_TAMPERED", "인증 기록이 설치된 라이선스와 맞지 않습니다.")
        verify_document(document, keyring=trusted, now=moment, version=version)
        if activation.get("machine_binding") != machine_binding(payload["license_id"]):
            raise LicenseError("LICENSE_MACHINE_MISMATCH", "다른 컴퓨터에서 인증한 라이선스입니다.")
        last_seen = parse_time(activation.get("last_verified_at"), "last_verified_at")
        if moment < last_seen - CLOCK_ROLLBACK_TOLERANCE:
            raise LicenseError(
                "LICENSE_CLOCK_ROLLBACK",
                f"시스템 시각이 마지막 확인 시각({activation['last_verified_at']})보다 24시간 넘게 이릅니다.",
            )
    except LicenseError as error:
        return _invalid(error, payload)
    if record and moment > last_seen:
        _before_record_update(installation_path)
        _record_last_verified(installation_path, raw, activation, moment)
    return _status_from_payload(payload, moment)


def activate(
    license_file: str | Path,
    *,
    home: Path | None = None,
    keyring: Mapping[str, TrustedKey] | None = None,
    now: datetime | None = None,
    version: str = __version__,
) -> LicenseStatus:
    """Verify a store-issued license locally and bind it to this machine."""
    moment = _now(now)
    folder = home or license_home()
    trusted = load_keyring() if keyring is None else keyring
    try:
        raw = Path(license_file).expanduser().read_bytes()
    except OSError:
        raise LicenseError("LICENSE_FILE_INVALID", "라이선스 파일을 읽을 수 없습니다.") from None
    document = parse_document(raw)
    payload = verify_document(document, keyring=trusted, now=moment, version=version)
    try:
        with _installation_lock(folder):
            current = check_installed(home=folder, keyring=trusted, now=moment, version=version, record=False)
            if (
                current.valid
                and current.edition == "standard"
                and payload["edition"] == "trial"
                and current.license_id != payload["license_id"]
            ):
                raise LicenseError("LICENSE_DOWNGRADE_REFUSED", "구매 라이선스가 유효하므로 시험판으로 바꾸지 않습니다.")
            record: dict[str, Any] = {
                "schema": ACTIVATION_SCHEMA,
                "license_id": payload["license_id"],
                "license_sha256": hashlib.sha256(raw).hexdigest(),
                "machine_binding": machine_binding(payload["license_id"]),
                "activated_at": format_time(moment),
                "last_verified_at": format_time(moment),
                "activated_with_version": version,
            }
            record["record_hash"] = _record_hash(record)
            folder.mkdir(parents=True, exist_ok=True)
            # License text and record switch together (one atomic rename); on any
            # failure the previous installation is untouched and stays valid.
            _write_installation(folder / INSTALLATION_FILE, raw, record)
    except InstallationBusy:
        raise LicenseError("LICENSE_INSTALL_BUSY", "다른 VEA 실행이 라이선스 설치를 쓰고 있습니다.") from None
    return _status_from_payload(payload, moment)


# ---------------------------------------------------------------------------
# issuing (store side; used by the purchase simulator and tests only)


def issue_license(
    seed: bytes,
    *,
    key_id: str,
    license_id: str,
    edition: str,
    environment: str,
    issued_at: datetime,
    expires_at: datetime | None,
    not_before: datetime | None = None,
    max_version: str | None = None,
    order_ref: str | None = None,
    machine: str | None = None,
    product: str = PRODUCT,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "license_id": license_id,
        "product": product,
        "edition": edition,
        "environment": environment,
        "issued_at": format_time(issued_at),
        "not_before": format_time(not_before or issued_at),
        "expires_at": format_time(expires_at) if expires_at is not None else None,
    }
    if max_version is not None:
        payload["max_version"] = max_version
    if order_ref is not None:
        payload["order_ref"] = order_ref
    if machine is not None:
        payload["machine_code"] = machine
    signature = base64.b64encode(ed25519.sign(seed, canonical_bytes(payload))).decode("ascii")
    return {
        "schema": LICENSE_SCHEMA,
        "payload": payload,
        "signature": {"algorithm": "Ed25519", "key_id": key_id, "value": signature},
    }


def keyring_document(entries: Mapping[str, bytes]) -> dict[str, Any]:
    """Sandbox keyring JSON (public keys only) for ``VEA_LICENSE_SANDBOX_KEYRING``."""
    return {
        "schema": KEYRING_SCHEMA,
        "keys": [
            {"key_id": key_id, "environment": "sandbox", "public_key": base64.b64encode(public).decode("ascii")}
            for key_id, public in sorted(entries.items())
        ],
    }
