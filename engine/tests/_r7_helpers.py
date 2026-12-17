"""Shared fixtures for R7 (AMO-11) distribution tests: keys, licenses, offline guard."""

from __future__ import annotations

import hashlib
import json
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from vea import distribution_build, ed25519, licensing

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
SANDBOX_KEY_ID = "sandbox-test-1"
PRODUCTION_KEY_ID = "prod-test-1"


def seed(label: str) -> bytes:
    # Deterministic test-only seeds derived at runtime; no key material is stored.
    return hashlib.sha256(f"vea-r7-test|{label}".encode("utf-8")).digest()


SANDBOX_SEED = seed("sandbox")
PRODUCTION_SEED = seed("production")
OTHER_SEED = seed("other-seller")


def keyring() -> dict[str, licensing.TrustedKey]:
    return {
        SANDBOX_KEY_ID: licensing.TrustedKey(SANDBOX_KEY_ID, ed25519.public_key(SANDBOX_SEED), "sandbox"),
        PRODUCTION_KEY_ID: licensing.TrustedKey(PRODUCTION_KEY_ID, ed25519.public_key(PRODUCTION_SEED), "production"),
    }


def issue(
    *,
    edition: str = "trial",
    license_id: str | None = None,
    issued_at: datetime = T0,
    days: int | None = 14,
    environment: str = "production",
    seed_bytes: bytes | None = None,
    key_id: str | None = None,
    **extra,
) -> dict:
    if seed_bytes is None:
        seed_bytes = PRODUCTION_SEED if environment == "production" else SANDBOX_SEED
    if key_id is None:
        key_id = PRODUCTION_KEY_ID if environment == "production" else SANDBOX_KEY_ID
    expires = issued_at + timedelta(days=days) if (edition == "trial" and days is not None) else None
    return licensing.issue_license(
        seed_bytes,
        key_id=key_id,
        license_id=license_id or f"{edition}-0001",
        edition=edition,
        environment=environment,
        issued_at=issued_at,
        expires_at=expires,
        **extra,
    )


def write(path: Path, document: dict) -> Path:
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


@pytest.fixture
def machine(monkeypatch):
    state = {"id": "test-machine-A"}
    monkeypatch.setattr(licensing, "_machine_identifier", lambda: state["id"])
    return state


@pytest.fixture
def offline(monkeypatch):
    """Fail the test if anything tries to open a network connection."""

    def refuse(*_args, **_kwargs):
        raise AssertionError("network access attempted during an offline run")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    return refuse


@pytest.fixture
def release_build(monkeypatch, tmp_path):
    """A release build: license required, test production key trusted, sandbox ignored."""
    monkeypatch.setattr(distribution_build, "BUILD_CHANNEL", "release")
    monkeypatch.setattr(distribution_build, "REQUIRE_LICENSE", True)
    monkeypatch.setattr(distribution_build, "ALLOW_SANDBOX_KEYRING", False)
    monkeypatch.setattr(
        distribution_build,
        "TRUSTED_LICENSE_KEYS",
        {PRODUCTION_KEY_ID: __import__("base64").b64encode(ed25519.public_key(PRODUCTION_SEED)).decode("ascii")},
    )
    home = tmp_path / "license-home"
    monkeypatch.setenv(licensing.LICENSE_HOME_ENV, str(home))
    monkeypatch.delenv(licensing.SANDBOX_KEYRING_ENV, raising=False)
    return home


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def advance(self, **delta) -> None:
        self.moment = self.moment + timedelta(**delta)


@pytest.fixture
def clock(monkeypatch):
    """Control the time the CLI sees (licensing reads time only through _now)."""
    current = Clock(T0)
    original = licensing._now
    monkeypatch.setattr(licensing, "_now", lambda now=None: original(now or current.moment))
    return current
