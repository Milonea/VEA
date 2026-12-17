"""Local stand-in for the license store (R7, AMO-11) — sandbox only.

The real store signs licenses on the seller side after a trial sign-up or a
payment and e-mails the file automatically. This simulator does the same
locally so the trial → purchase → activate → offline re-run flow can be
checked without a payment provider or network:

    python tools/license_store_simulator.py init --dir <SANDBOX_DIR>
    python tools/license_store_simulator.py issue --dir <SANDBOX_DIR> --edition trial --output trial.json
    python tools/license_store_simulator.py issue --dir <SANDBOX_DIR> --edition standard \
        --machine-code "$(vea license machine-code)" --output purchased.json
    VEA_LICENSE_SANDBOX_KEYRING=<SANDBOX_DIR>/keyring.json vea license activate trial.json

The sandbox seed stays in <SANDBOX_DIR> (keep it outside the repository); only
source builds accept the sandbox keyring, release builds ignore it.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine" / "src"))

from vea import ed25519, licensing  # noqa: E402

SEED_FILE = "sandbox_seed.bin"
KEYRING_FILE = "keyring.json"
KEY_ID = "sandbox-local-1"


def _init(folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    seed_path = folder / SEED_FILE
    if seed_path.exists():
        print(f"이미 초기화된 시험 판매처입니다: {folder}", file=sys.stderr)
        return 2
    seed = secrets.token_bytes(32)
    fd = os.open(seed_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(seed)
    keyring = licensing.keyring_document({KEY_ID: ed25519.public_key(seed)})
    (folder / KEYRING_FILE).write_text(json.dumps(keyring, indent=2) + "\n", encoding="utf-8")
    print(f"시험 판매처 준비: {folder / KEYRING_FILE}")
    print(f"사용: {licensing.SANDBOX_KEYRING_ENV}={folder / KEYRING_FILE}")
    return 0


def _issue(args: argparse.Namespace) -> int:
    folder = Path(args.dir)
    seed = (folder / SEED_FILE).read_bytes()
    output = Path(args.output)
    if output.exists():
        print(f"기존 파일을 덮어쓰지 않습니다: {output}", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=args.days) if args.edition == "trial" else None
    document = licensing.issue_license(
        seed,
        key_id=KEY_ID,
        license_id=f"{args.edition}-{uuid.uuid4().hex[:16]}",
        edition=args.edition,
        environment="sandbox",
        issued_at=now,
        expires_at=expires,
        max_version=args.max_version,
        order_ref=f"sim-{uuid.uuid4().hex[:12]}",
        machine=args.machine_code,
    )
    output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"발급: {output} ({args.edition})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VEA 라이선스 판매처 시뮬레이터 (sandbox 전용)")
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init", help="시험용 서명 키와 공개 키 목록 만들기")
    init.add_argument("--dir", required=True)
    issue = sub.add_parser("issue", help="시험판 신청 또는 구매 완료 시 자동 발급되는 라이선스 파일 만들기")
    issue.add_argument("--dir", required=True)
    issue.add_argument("--edition", choices=licensing.EDITIONS, required=True)
    issue.add_argument("--days", type=int, default=14, help="시험판 기간(일)")
    issue.add_argument("--max-version", help="구매 라이선스가 포함하는 최고 VEA 버전")
    issue.add_argument("--machine-code", help="`vea license machine-code` 값(구매 라이선스를 이 컴퓨터에 묶음)")
    issue.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    if args.action == "init":
        return _init(Path(args.dir))
    return _issue(args)


if __name__ == "__main__":
    raise SystemExit(main())
