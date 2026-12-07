from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

from vea_extensions import (  # noqa: E402
    ExtensionRegistryError,
    build_registry,
    inspect_extension,
    normalize_host_capabilities,
)

WINDOWS_PRIVILEGE_NOT_HELD = 1314


def symlink_or_skip(case: unittest.TestCase, link: Path, target: Path) -> None:
    """Create a directory symlink, skipping only when Windows lacks the privilege.

    Only WinError 1314 (no Developer Mode or elevated shell) is a host setup
    limit; every other OSError is a real failure and is raised.
    """
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as error:
        if getattr(error, "winerror", None) == WINDOWS_PRIVILEGE_NOT_HELD:
            case.skipTest(f"Windows symlink 생성 권한 없음(WinError 1314): {error}")
        raise


REPOSITORY_ROOT = PACKAGE_ROOT.parents[1]
FIXTURE_MANIFEST = json.loads(
    (REPOSITORY_ROOT / "contracts" / "examples" / "contracts-v1.json").read_text(encoding="utf-8")
)["ExtensionManifest"]
HOST = [
    {"capability_id": "timeline.insert_media", "version": "1.2.0", "required": True, "availability": "available"},
    {"capability_id": "timeline.split_at_frame", "version": "1.0.0", "required": False, "availability": "unavailable",
     "evidence": "Razor API is not exposed by Premiere Pro 27.0 UXP."},
]


def codes(registration):
    return [item["code"] for item in registration.diagnostics]


class ExtensionRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name) / "extensions"
        self.root.mkdir()
        self.host = normalize_host_capabilities(HOST)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def make(self, name: str = "interview", manifest: dict | None = None) -> Path:
        folder = self.root / name
        (folder / "assets").mkdir(parents=True)
        (folder / "schemas").mkdir()
        (folder / "schemas" / "interview.json").write_text(json.dumps({"type": "object"}), encoding="utf-8")
        (folder / "extension.json").write_text(
            json.dumps(manifest if manifest is not None else FIXTURE_MANIFEST), encoding="utf-8"
        )
        return folder

    def manifest(self, **changes) -> dict:
        value = copy.deepcopy(FIXTURE_MANIFEST)
        value.update(changes)
        return value

    def test_contract_fixture_registers_on_a_capable_host(self) -> None:
        registration = inspect_extension(self.make(), self.host)
        self.assertEqual(registration.status, "registered", registration.diagnostics)
        self.assertEqual(registration.enabled_actions, ["insert-intro"])

    def test_missing_required_capability_blocks_every_action(self) -> None:
        host = normalize_host_capabilities([dict(HOST[0], availability="unknown")])
        registration = inspect_extension(self.make(), host)
        self.assertEqual(registration.status, "blocked")
        self.assertEqual(registration.enabled_actions, [])
        self.assertIn("CAPABILITY_UNAVAILABLE", codes(registration))

    def test_missing_optional_capability_is_only_a_warning(self) -> None:
        capabilities = FIXTURE_MANIFEST["capabilities"] + [
            {"capability_id": "timeline.split_at_frame", "version": "1.0.0", "required": False, "availability": "unknown"}
        ]
        registration = inspect_extension(self.make(manifest=self.manifest(capabilities=capabilities)), self.host)
        self.assertEqual(registration.status, "registered")
        self.assertEqual([d["severity"] for d in registration.diagnostics], ["warning"])

    def test_capability_major_version_must_match(self) -> None:
        capabilities = [dict(FIXTURE_MANIFEST["capabilities"][0], version="2.0.0")]
        registration = inspect_extension(self.make(manifest=self.manifest(capabilities=capabilities)), self.host)
        self.assertIn("CAPABILITY_VERSION_MISMATCH", codes(registration))
        self.assertEqual(registration.status, "blocked")

    def test_framework_bounds_are_enforced(self) -> None:
        too_new = self.manifest(framework_compatibility={"minimum": "0.2.0"})
        too_old = self.manifest(framework_compatibility={"minimum": "0.0.1", "maximum": "0.0.9"})
        self.assertIn("FRAMEWORK_TOO_OLD", codes(inspect_extension(self.make("a", too_new), self.host)))
        self.assertIn("FRAMEWORK_TOO_NEW", codes(inspect_extension(self.make("b", too_old), self.host)))

    def test_invalid_manifest_is_blocked_without_loading_anything(self) -> None:
        registration = inspect_extension(self.make(manifest=self.manifest(asset_roots=["../outside"])), self.host)
        self.assertEqual(registration.status, "blocked")
        self.assertIn("MANIFEST_INVALID", codes(registration))
        self.assertIsNone(registration.extension_id)

    def test_symlinked_asset_root_cannot_escape_the_extension(self) -> None:
        folder = self.make()
        outside = Path(self._temp.name) / "outside"
        outside.mkdir()
        (folder / "assets").rmdir()
        symlink_or_skip(self, folder / "assets", outside)
        registration = inspect_extension(folder, self.host)
        self.assertIn("PATH_ESCAPES_EXTENSION", codes(registration))
        self.assertEqual(registration.status, "blocked")

    def test_missing_or_invalid_schema_blocks(self) -> None:
        folder = self.make()
        (folder / "schemas" / "interview.json").write_text(json.dumps({"type": 7}), encoding="utf-8")
        self.assertIn("SCHEMA_INVALID", codes(inspect_extension(folder, self.host)))
        (folder / "schemas" / "interview.json").unlink()
        self.assertIn("SCHEMA_MISSING", codes(inspect_extension(folder, self.host)))

    def test_registry_blocks_duplicate_ids_and_symlinked_extensions(self) -> None:
        self.make("first")
        self.make("second")
        (self.root / "notes.txt").write_text("ignored", encoding="utf-8")
        registry = build_registry(self.root, HOST)
        self.assertEqual(registry["registered"], [])
        blocked = {item["directory"]: item for item in registry["blocked"]}
        self.assertEqual(set(blocked), {"first", "second"})
        self.assertTrue(all("EXTENSION_ID_DUPLICATE" in [d["code"] for d in item["diagnostics"]] for item in blocked.values()))

        other = Path(self._temp.name) / "elsewhere"
        other.mkdir()
        symlink_or_skip(self, self.root / "linked", other)
        registry = build_registry(self.root, HOST)
        linked = next(item for item in registry["blocked"] if item["directory"] == "linked")
        self.assertEqual(linked["diagnostics"][0]["code"], "EXTENSION_IS_SYMLINK")

    def test_host_report_must_use_the_capability_contract(self) -> None:
        with self.assertRaises(ExtensionRegistryError):
            normalize_host_capabilities([{"capability_id": "timeline.insert_media"}])
        with self.assertRaises(ExtensionRegistryError):
            normalize_host_capabilities([HOST[0], HOST[0]])
        for not_a_list in ({}, None, "timeline.insert_media", 7, {"capability_id": "timeline.insert_media"}):
            with self.subTest(report=not_a_list), self.assertRaisesRegex(ExtensionRegistryError, "JSON array"):
                normalize_host_capabilities(not_a_list)

    def test_registry_output_is_json_serialisable(self) -> None:
        self.make()
        registry = build_registry(self.root, HOST)
        json.dumps(registry)
        self.assertEqual(registry["registered"][0]["extension_id"], "example.interview")


    def test_command_line_exit_codes(self) -> None:
        from contextlib import redirect_stdout
        from io import StringIO

        from vea_extensions import main

        self.make()
        host = Path(self._temp.name) / "host.json"
        host.write_text(json.dumps(HOST), encoding="utf-8")
        with redirect_stdout(StringIO()):
            self.assertEqual(main([str(self.root), "--host", str(host)]), 0)
            host.write_text(json.dumps([]), encoding="utf-8")
            self.assertEqual(main([str(self.root), "--host", str(host)]), 2)
            self.assertEqual(main([str(self.root / "missing"), "--host", str(host)]), 1)

    def test_command_line_rejects_a_host_report_that_is_not_an_array(self) -> None:
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO

        from vea_extensions import main

        self.make()
        host = Path(self._temp.name) / "host.json"
        for payload, kind in (("{}", "object"), ("null", "null"), ('"x"', "string")):
            with self.subTest(payload=payload):
                host.write_text(payload, encoding="utf-8")
                out, err = StringIO(), StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(main([str(self.root), "--host", str(host)]), 1)
                self.assertIn("FAIL", out.getvalue())
                self.assertIn(f"JSON array of CapabilityDeclaration objects, got {kind}", out.getvalue())
                self.assertNotIn("Traceback", out.getvalue() + err.getvalue())
                self.assertNotIn('"registered"', out.getvalue())

    def test_symlink_helper_skips_only_windows_privilege_errors(self) -> None:
        from unittest import mock

        target = Path(self._temp.name) / "target"
        target.mkdir()
        denied = OSError("A required privilege is not held by the client")
        denied.winerror = WINDOWS_PRIVILEGE_NOT_HELD
        with mock.patch("os.symlink", side_effect=denied), self.assertRaises(unittest.SkipTest):
            symlink_or_skip(self, Path(self._temp.name) / "a", target)
        other = OSError("disk error")
        other.winerror = 5
        with mock.patch("os.symlink", side_effect=other), self.assertRaises(OSError) as raised:
            symlink_or_skip(self, Path(self._temp.name) / "b", target)
        self.assertNotIsInstance(raised.exception, unittest.SkipTest)
        with mock.patch("os.symlink", side_effect=PermissionError("denied")), self.assertRaises(PermissionError):
            symlink_or_skip(self, Path(self._temp.name) / "c", target)


if __name__ == "__main__":
    unittest.main()
