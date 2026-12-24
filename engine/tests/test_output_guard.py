import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from vea.cli import main
from vea.output_guard import snapshot_roughcut


WINDOWS_PRIVILEGE_NOT_HELD = 1314


def symlink_or_skip(link: Path, target: Path) -> None:
    """Create a symlink fixture, skipping only when Windows denies the privilege.

    Windows without Developer Mode or an elevated shell rejects symlink creation
    with WinError 1314. That is a host setup limit, not a guard failure, so the
    alias case is skipped with the reason instead of failing fixture setup.
    """
    try:
        link.symlink_to(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) == WINDOWS_PRIVILEGE_NOT_HELD:
            pytest.skip(
                "Windows symlink 생성 권한 없음(WinError 1314): 개발자 모드를 켜거나 관리자 셸에서 "
                "실행해야 symlink 별칭 보호 케이스를 검사합니다."
            )
        raise


def transcript(tmp_path):
    source = tmp_path / "input.json"
    source.write_text(json.dumps({"segments": [{"start": 0, "end": 1, "text": "hello"}], "duration_seconds": 2}))
    return source


@pytest.mark.parametrize("existing", ["out.srt", "out.validation.json"])
def test_subtitle_pair_collision(tmp_path, existing):
    source = transcript(tmp_path)
    target = tmp_path / "out.srt"
    old = tmp_path / existing
    old.write_bytes(b"keep")
    argv = ["subtitles", str(source), "--output", str(target)]
    assert main(argv) == 1
    assert old.read_bytes() == b"keep"
    assert len(list(tmp_path.glob("out.*"))) == 1
    assert main(argv + ["--overwrite"]) == 0
    assert target.exists() and target.with_suffix(".validation.json").exists()


def test_subtitle_first_generation(tmp_path):
    source = transcript(tmp_path)
    assert main(["subtitles", str(source)]) == 0
    assert source.with_name("transcript.srt").exists()
    assert source.with_name("transcript.validation.json").exists()


@pytest.mark.parametrize("alias", ["direct", "symlink", "hardlink", "validation"])
def test_subtitle_input_alias(tmp_path, alias):
    source = transcript(tmp_path)
    before = source.read_bytes()
    target = tmp_path / "out.srt"
    if alias == "direct":
        target = source
    elif alias == "validation":
        os.link(source, target.with_suffix(".validation.json"))
    elif alias == "symlink":
        symlink_or_skip(target, source)
    else:
        os.link(source, target)
    assert main(["subtitles", str(source), "--output", str(target), "--overwrite"]) == 1
    assert source.read_bytes() == before


def xml_source(tmp_path):
    source = tmp_path / "base.xml"
    media = tmp_path / "original.mov"
    media.write_bytes(b"original media")
    source.write_text(f"""<xmeml><sequence><media><video><track><clipitem><file id="source-1"><name>original</name><pathurl>{media.as_uri()}</pathurl><media><video/><audio/></media></file></clipitem></track></video><audio><track><clipitem><file id="sidecar"><name>audio</name><media><audio/></media></file></clipitem></track></audio></media></sequence></xmeml>""")
    return source, media


def test_xml_generation_collision_and_replace(tmp_path):
    source, _ = xml_source(tmp_path)
    target = tmp_path / "out.xml"
    argv = ["premiere-video-only-xml", str(source), "--output", str(target)]
    assert main(argv) == 0
    target.write_bytes(b"keep")
    assert main(argv) == 1
    assert target.read_bytes() == b"keep"
    assert main(argv + ["--overwrite"]) == 0
    assert target.read_bytes() != b"keep"


@pytest.mark.parametrize("kind", ["input", "media"])
@pytest.mark.parametrize("alias", ["direct", "symlink", "hardlink", "case"])
def test_xml_protected_alias(tmp_path, kind, alias):
    source, media = xml_source(tmp_path)
    protected = source if kind == "input" else media
    before = protected.read_bytes()
    target = tmp_path / "out.xml"
    if alias == "direct":
        target = protected
    elif alias == "case":
        target = protected.with_name(protected.name.upper())
    elif alias == "symlink":
        symlink_or_skip(target, protected)
    else:
        os.link(protected, target)
    assert main(["premiere-video-only-xml", str(source), "--output", str(target), "--overwrite"]) == 1
    assert protected.read_bytes() == before


@pytest.mark.parametrize("names", [("edit_map.json",), ("cuts.csv",), ("edit_map.json", "cuts.csv")])
def test_snapshot_pair(tmp_path, names):
    roughcut = tmp_path / "04_ROUGHCUT"
    roughcut.mkdir()
    for name in names:
        (roughcut / name).write_bytes(name.encode())
    snapshot = snapshot_roughcut(tmp_path, [])
    for name in names:
        assert (snapshot / name).read_bytes() == name.encode()
    with patch("vea.output_guard.shutil.copy2", side_effect=OSError("backup failed")):
        with pytest.raises(OSError, match="backup failed"):
            snapshot_roughcut(tmp_path, [])
    for name in names:
        assert (roughcut / name).read_bytes() == name.encode()
    assert len(list((roughcut / "snapshots").iterdir())) == 1


def test_subtitle_directory_preflight(tmp_path):
    source = transcript(tmp_path)
    target = tmp_path / "out.srt"
    target.write_bytes(b"old srt")
    target.with_suffix(".validation.json").mkdir()
    assert main(["subtitles", str(source), "--output", str(target), "--overwrite"]) == 1
    assert target.read_bytes() == b"old srt"


@pytest.mark.parametrize("suffix", [".prproj", ".mov", ".mp4", ".wav"])
@pytest.mark.parametrize("command", ["subtitles", "premiere-video-only-xml"])
def test_output_type_restriction(tmp_path, suffix, command):
    source = transcript(tmp_path) if command == "subtitles" else xml_source(tmp_path)[0]
    target = tmp_path / ("original" + suffix)
    target.write_bytes(b"keep original")
    assert main([command, str(source), "--output", str(target), "--overwrite"]) == 1
    assert target.read_bytes() == b"keep original"


@pytest.mark.parametrize("alias", ["direct", "symlink", "hardlink", "case", "validation"])
def test_subtitle_metadata_source_alias(tmp_path, alias):
    source = transcript(tmp_path)
    media = tmp_path / "original.srt"
    media.write_bytes(b"original")
    data = json.loads(source.read_text())
    data["metadata"] = {"requested": {"source": {"path": str(media)}}}
    source.write_text(json.dumps(data))
    target = tmp_path / "out.srt"
    if alias == "direct":
        target = media
    elif alias == "case":
        target = tmp_path / "ORIGINAL.srt"
    elif alias == "symlink":
        symlink_or_skip(target, media)
    elif alias == "validation":
        os.link(media, target.with_suffix(".validation.json"))
    else:
        os.link(media, target)
    assert main(["subtitles", str(source), "--output", str(target), "--overwrite"]) == 1
    assert media.read_bytes() == b"original"


def test_subtitle_invalid_duration_preserves_existing_pair(tmp_path):
    source = transcript(tmp_path)
    data = json.loads(source.read_text())
    data["duration_seconds"] = "invalid duration"
    source.write_text(json.dumps(data))
    target = tmp_path / "out.srt"
    report = target.with_suffix(".validation.json")
    target.write_bytes(b"previous srt")
    report.write_bytes(b"previous validation")
    assert main(["subtitles", str(source), "--output", str(target), "--overwrite"]) == 1
    assert target.read_bytes() == b"previous srt"
    assert report.read_bytes() == b"previous validation"


def test_subtitle_valid_duration_keeps_review_hold_code(tmp_path):
    source = transcript(tmp_path)
    data = json.loads(source.read_text())
    data["duration_seconds"] = 0.5
    source.write_text(json.dumps(data))
    target = tmp_path / "out.srt"
    assert main(["subtitles", str(source), "--output", str(target)]) == 2
    assert target.is_file()
    report = json.loads(target.with_suffix(".validation.json").read_text(encoding="utf-8"))
    assert any(issue["code"] == "out_of_range" for issue in report["issues"])


class _PrivilegeError(OSError):
    def __init__(self, winerror):
        super().__init__(1, "symlink denied")
        self.winerror = winerror


def test_symlink_or_skip_skips_only_missing_windows_privilege(tmp_path, monkeypatch):
    def deny(self, target, target_is_directory=False):
        raise _PrivilegeError(WINDOWS_PRIVILEGE_NOT_HELD)

    monkeypatch.setattr(Path, "symlink_to", deny)
    with pytest.raises(pytest.skip.Exception, match="WinError 1314"):
        symlink_or_skip(tmp_path / "link", tmp_path / "target")


def test_symlink_or_skip_reraises_other_errors(tmp_path, monkeypatch):
    def fail(self, target, target_is_directory=False):
        raise _PrivilegeError(5)

    monkeypatch.setattr(Path, "symlink_to", fail)
    with pytest.raises(OSError, match="symlink denied"):
        symlink_or_skip(tmp_path / "link", tmp_path / "target")
