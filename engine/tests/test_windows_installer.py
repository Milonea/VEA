from __future__ import annotations

from pathlib import Path

INSTALLER = Path(__file__).resolve().parents[1] / "scripts" / "install-windows.ps1"
UTF8_BOM = b"\xef\xbb\xbf"


def test_windows_installer_is_utf8_with_bom() -> None:
    # Windows PowerShell 5.1 reads a BOM-less script in the system code page (e.g. CP949),
    # which garbles the Korean messages in this installer.
    data = INSTALLER.read_bytes()
    assert data.startswith(UTF8_BOM)
    data[len(UTF8_BOM):].decode("utf-8")


def test_windows_installer_runs_ascii_safe_doctor_json() -> None:
    # `vea doctor --json` prints ensure_ascii JSON, so a CP949 console cannot fail on
    # characters that the text report may contain.
    text = INSTALLER.read_text(encoding="utf-8-sig")
    doctor_calls = [line.strip() for line in text.splitlines() if "$VeaExe doctor" in line]
    assert doctor_calls == ["& $VeaExe doctor --json"]
