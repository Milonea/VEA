import json
from pathlib import Path

import pytest

from vea import cli, relink_recovery as recovery
from vea.checkpoint import atomic_write_text


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = tmp_path / "source.bin"
    source.write_bytes(b"original")
    (root / "project.json").write_text(json.dumps({"source_file": str(source)}))
    (root / "10_REPORTS").mkdir()
    (root / "10_REPORTS" / "existing.md").write_bytes(b"before")
    return root


def inventory(root):
    return {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode)
            for p in root.rglob("*") if p.is_file() and "relink_backups" not in p.parts}


def test_rollback_only_touched_files(project):
    before = inventory(project)
    foreign = project / "10_REPORTS" / "other-worker.md"
    with pytest.raises(RuntimeError, match="RELINK_ROLLED_BACK"):
        with recovery.relink_recovery(project, []):
            atomic_write_text(project / "10_REPORTS" / "existing.md", "changed")
            atomic_write_text(project / "10_REPORTS" / "own-new.md", "new")
            foreign.write_bytes(b"other work")
            raise OSError("injected")
    assert foreign.read_bytes() == b"other work"
    foreign.unlink()
    assert inventory(project) == before


def test_rejection_before_write_does_not_restore(project, monkeypatch):
    before = inventory(project)
    def forbidden(*args, **kwargs):
        pytest.fail("rollback wrote an untouched file")
    monkeypatch.setattr(recovery, "atomic_write_bytes", forbidden)
    with pytest.raises(RuntimeError, match="SHA mismatch"):
        with recovery.relink_recovery(project, []):
            raise ValueError("SHA mismatch")
    assert inventory(project) == before


@pytest.mark.parametrize("collision", ["directory", "replace_failure"])
@pytest.mark.parametrize("writer", ["checkpoint", "relink_xml"])
def test_failed_replace_does_not_restore_unchanged_target(project, monkeypatch, collision, writer):
    from vea import checkpoint, relink

    target = project / "04_ROUGHCUT" / "cuts.csv"
    target.parent.mkdir()
    if collision == "directory":
        target.mkdir()
        (target / "keep.txt").write_bytes(b"directory content")
    else:
        target.write_bytes(b"unchanged file")
    before = inventory(project)
    target_stat = target.stat()
    real_replace = checkpoint.os.replace

    def replace(source, destination):
        if Path(destination) == target and collision == "replace_failure":
            raise PermissionError("injected replacement failure")
        return real_replace(source, destination)

    monkeypatch.setattr(checkpoint.os, "replace", replace)
    restored = []
    real_restore = recovery.atomic_write_bytes

    def restore(path, payload):
        restored.append(path)
        assert path != target, "failed replacement must not rewrite the target"
        return real_restore(path, payload)

    monkeypatch.setattr(recovery, "atomic_write_bytes", restore)
    with pytest.raises(RuntimeError, match="RELINK_ROLLED_BACK") as caught:
        with recovery.relink_recovery(project, []):
            atomic_write_text(project / "10_REPORTS" / "existing.md", "earlier change")
            write = checkpoint.atomic_write_bytes if writer == "checkpoint" else relink._atomic_write_bytes
            write(target, b"attempted replacement")
    assert "RELINK_ROLLBACK_FAILED" not in str(caught.value)
    assert project / "10_REPORTS" / "existing.md" in restored
    assert inventory(project) == before
    # inventory() reads the files, which can advance atime across a second
    # boundary. Compare identity and modification metadata at full precision.
    current = target.stat()
    assert current.st_dev == target_stat.st_dev
    assert current.st_ino == target_stat.st_ino
    assert current.st_mode == target_stat.st_mode
    assert current.st_nlink == target_stat.st_nlink
    assert current.st_uid == target_stat.st_uid
    assert current.st_gid == target_stat.st_gid
    assert current.st_size == target_stat.st_size
    assert current.st_mtime_ns == target_stat.st_mtime_ns
    assert current.st_ctime_ns == target_stat.st_ctime_ns


@pytest.mark.parametrize("operation", ["metadata", "new_file", "xml", "source_copy", "version", "checkpoint_rename", "temporary_create"])
def test_interrupt_immediately_after_mutation_restores_state(project, monkeypatch, capsys, operation):
    from types import SimpleNamespace
    from vea import checkpoint, package, relink, versioning

    xml = project / "04_ROUGHCUT" / "roughcut.xml"
    xml.parent.mkdir()
    xml.write_bytes(b"<xml/>")
    (project / "checkpoint.json").write_bytes(b"invalid checkpoint")
    original = project.parent / "source.bin"
    before = inventory(project)
    real_replace = checkpoint.os.replace
    fired = False

    def replace(source, destination):
        nonlocal fired
        # The OS mutation completes; no caller code gets to run afterwards.
        result = real_replace(source, destination)
        if not fired:
            fired = True
            raise KeyboardInterrupt()
        return result

    monkeypatch.setattr(checkpoint.os, "replace", replace)
    if operation == "temporary_create":
        real_open = checkpoint.os.open
        def open_then_interrupt(*args, **kwargs):
            nonlocal fired
            fd = real_open(*args, **kwargs)
            checkpoint.os.close(fd)
            fired = True
            raise KeyboardInterrupt()
        monkeypatch.setattr(checkpoint.os, "open", open_then_interrupt)

    def handler(args):
        with recovery.relink_recovery(project, []):
            if operation in {"metadata", "temporary_create"}:
                atomic_write_text(project / "project.json", "changed metadata")
            elif operation == "new_file":
                atomic_write_text(project / "10_REPORTS" / "new.md", "new")
            elif operation == "xml":
                relink._atomic_write_bytes(xml, b"changed xml")
            elif operation == "source_copy":
                package.maybe_copy_source(original, project, True)
            elif operation == "version":
                versioning.create_version_snapshot(xml, project, stage="ROUGHCUT")
            else:
                checkpoint.Checkpoint(project)
    class Parser:
        def parse_args(self, argv):
            return SimpleNamespace(handler=handler)
    monkeypatch.setattr(cli, "build_parser", Parser)
    assert cli.main([]) == 130
    assert fired
    assert "RELINK_ROLLED_BACK" in capsys.readouterr().err
    assert inventory(project) == before
    assert original.read_bytes() == b"original"


@pytest.mark.parametrize("stage", ["mkdir", "mkdtemp", "copy"])
@pytest.mark.parametrize("interrupt", [False, True])
def test_backup_failure_preserves_work(project, monkeypatch, capsys, stage, interrupt):
    before = inventory(project)
    def fail(*args, **kwargs):
        raise KeyboardInterrupt() if interrupt else OSError("backup injection")
    if stage == "mkdir":
        original = Path.mkdir
        def mkdir(path, *args, **kwargs):
            if path.name == "relink_backups":
                fail()
            return original(path, *args, **kwargs)
        monkeypatch.setattr(Path, "mkdir", mkdir)
    elif stage == "mkdtemp":
        monkeypatch.setattr(recovery.tempfile, "mkdtemp", fail)
    else:
        monkeypatch.setattr(recovery.shutil, "copy2", fail)
    with pytest.raises(KeyboardInterrupt if interrupt else RuntimeError) as caught:
        with recovery.relink_recovery(project, []):
            pytest.fail("backup failure must prevent writes")
    assert "RELINK_BACKUP_FAILED" in (capsys.readouterr().err if interrupt else str(caught.value))
    assert inventory(project) == before


@pytest.mark.parametrize("rollback_fails", [False, True])
@pytest.mark.parametrize("stage", ["write", "backup"])
def test_interrupt_exit_code(project, monkeypatch, capsys, rollback_fails, stage):
    if stage == "backup" and rollback_fails:
        return  # No rollback is required before the first project write.
    before = inventory(project)
    if stage == "backup":
        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt()
        monkeypatch.setattr(recovery.shutil, "copy2", interrupt)
    def handler(args):
        with recovery.relink_recovery(project, []):
            atomic_write_text(project / "10_REPORTS" / "existing.md", "changed")
            raise KeyboardInterrupt()
    class Parser:
        def parse_args(self, argv):
            from types import SimpleNamespace
            return SimpleNamespace(handler=handler)
    monkeypatch.setattr(cli, "build_parser", Parser)
    if rollback_fails:
        def fail(*args, **kwargs):
            raise OSError("rollback injection")
        monkeypatch.setattr(recovery, "atomic_write_bytes", fail)
    assert cli.main([]) == (1 if rollback_fails else 130)
    expected = "RELINK_BACKUP_FAILED" if stage == "backup" else (
        "RELINK_ROLLBACK_FAILED" if rollback_fails else "RELINK_ROLLED_BACK")
    assert expected in capsys.readouterr().err
    if not rollback_fails:
        assert inventory(project) == before
