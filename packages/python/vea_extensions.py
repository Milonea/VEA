"""Data-only Extension discovery, registration and compatibility checks.

An Extension is a directory holding ``extension.json`` (the ``ExtensionManifest``
contract) plus the schemas and asset roots it declares. This module never
imports, evaluates or executes anything from an Extension: it reads JSON,
checks paths and compares versions, and reports which declared actions a host
may expose. Executing an action still requires the Recipe → Edit Plan →
Preflight → approval flow.

Checks, in order, for each Extension directory:

1. ``extension.json`` exists, is a regular file inside the directory and passes
   ``validate_contract("ExtensionManifest", ...)``.
2. ``extension_id`` is unique across the scanned root.
3. ``framework_compatibility`` accepts the running framework version.
4. Every declared schema and asset root resolves inside the Extension
   directory, even after following symlinks; schemas are valid JSON Schema
   documents and asset roots are directories.
5. Every capability the Extension marks ``required`` is reported
   ``available`` by the host with a compatible version (same major version,
   host version at least the requested one). Missing optional capabilities
   are reported but do not block registration.

An Extension that fails any check is ``blocked`` and none of its actions are
enabled. Nothing is loaded for a blocked Extension beyond its manifest.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from vea_contracts import ContractValidationError, validate_contract

FRAMEWORK_VERSION = "0.1.0"
MANIFEST_NAME = "extension.json"
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class ExtensionRegistryError(ValueError):
    """The registry input itself (root or host report) is unusable."""


def parse_version(value: Any) -> tuple[int, int, int]:
    match = _VERSION.match(value) if isinstance(value, str) else None
    if not match:
        raise ValueError(f"version must be MAJOR.MINOR.PATCH: {value!r}")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


@dataclass
class ExtensionRegistration:
    directory: str
    extension_id: str | None
    status: str  # "registered" or "blocked"
    diagnostics: list[dict[str, str]] = field(default_factory=list)
    enabled_actions: list[str] = field(default_factory=list)
    manifest: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "directory": self.directory,
            "extension_id": self.extension_id,
            "status": self.status,
            "diagnostics": list(self.diagnostics),
            "enabled_actions": list(self.enabled_actions),
        }


def _diagnostic(code: str, message: str, severity: str = "error") -> dict[str, str]:
    return {"code": code, "severity": severity, "message": message}


def _inside(root: Path, relative: str) -> Path | None:
    """Resolve ``relative`` under ``root``; None when it escapes, symlinks included."""
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def normalize_host_capabilities(report: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """Index a host report made of ``CapabilityDeclaration`` documents.

    The report must be a JSON array (list or tuple). A mapping, string or
    ``None`` is rejected rather than iterated, so ``{}`` cannot pass as an
    empty report and ``null`` cannot end in a traceback.
    """
    if not isinstance(report, (list, tuple)):
        raise ExtensionRegistryError(
            f"host capability report must be a JSON array of CapabilityDeclaration objects, got {_json_type(report)}"
        )
    capabilities: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(report):
        try:
            validate_contract("CapabilityDeclaration", item)
        except ContractValidationError as error:
            raise ExtensionRegistryError(f"host capability [{index}] is invalid: {error}") from error
        capability_id = item["capability_id"]
        if capability_id in capabilities:
            raise ExtensionRegistryError(f"host capability {capability_id} is reported twice")
        capabilities[capability_id] = item
    return capabilities


def _framework_diagnostics(manifest: dict[str, Any], framework_version: str) -> list[dict[str, str]]:
    bounds = manifest["framework_compatibility"]
    try:
        current = parse_version(framework_version)
        minimum = parse_version(bounds["minimum"])
        maximum = parse_version(bounds["maximum"]) if "maximum" in bounds else None
    except ValueError as error:
        return [_diagnostic("FRAMEWORK_VERSION_INVALID", str(error))]
    if current < minimum:
        return [_diagnostic("FRAMEWORK_TOO_OLD", f"requires framework >= {bounds['minimum']}, running {framework_version}")]
    if maximum is not None and current > maximum:
        return [_diagnostic("FRAMEWORK_TOO_NEW", f"supports framework <= {bounds['maximum']}, running {framework_version}")]
    return []


def _path_diagnostics(directory: Path, manifest: dict[str, Any]) -> list[dict[str, str]]:
    diagnostics: list[dict[str, str]] = []
    for relative in manifest["schemas"]:
        path = _inside(directory, relative)
        if path is None:
            diagnostics.append(_diagnostic("PATH_ESCAPES_EXTENSION", f"schema {relative} resolves outside the extension"))
            continue
        if not path.is_file():
            diagnostics.append(_diagnostic("SCHEMA_MISSING", f"schema {relative} does not exist"))
            continue
        try:
            Draft202012Validator.check_schema(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, SchemaError) as error:
            diagnostics.append(_diagnostic("SCHEMA_INVALID", f"schema {relative} is not a valid JSON Schema: {error}"))
    for relative in manifest["asset_roots"]:
        path = _inside(directory, relative)
        if path is None:
            diagnostics.append(_diagnostic("PATH_ESCAPES_EXTENSION", f"asset root {relative} resolves outside the extension"))
        elif not path.is_dir():
            diagnostics.append(_diagnostic("ASSET_ROOT_MISSING", f"asset root {relative} is not a directory"))
    return diagnostics


def _capability_diagnostics(manifest: dict[str, Any], host: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    diagnostics: list[dict[str, str]] = []
    for declaration in manifest["capabilities"]:
        capability_id = declaration["capability_id"]
        severity = "error" if declaration["required"] else "warning"
        offered = host.get(capability_id)
        if offered is None or offered["availability"] != "available":
            state = "not reported" if offered is None else offered["availability"]
            diagnostics.append(_diagnostic("CAPABILITY_UNAVAILABLE", f"{capability_id} is {state} on this host", severity))
            continue
        try:
            wanted = parse_version(declaration["version"])
            present = parse_version(offered["version"])
        except ValueError as error:
            diagnostics.append(_diagnostic("CAPABILITY_VERSION_INVALID", f"{capability_id}: {error}", severity))
            continue
        if present[0] != wanted[0] or present < wanted:
            diagnostics.append(
                _diagnostic(
                    "CAPABILITY_VERSION_MISMATCH",
                    f"{capability_id} {declaration['version']} requested, host offers {offered['version']}",
                    severity,
                )
            )
    return diagnostics


def inspect_extension(
    directory: str | Path,
    host_capabilities: dict[str, dict[str, Any]],
    framework_version: str = FRAMEWORK_VERSION,
) -> ExtensionRegistration:
    folder = Path(directory).resolve()
    manifest_path = folder / MANIFEST_NAME
    registration = ExtensionRegistration(directory=folder.name, extension_id=None, status="blocked")
    if manifest_path.is_symlink() or not manifest_path.is_file():
        registration.diagnostics.append(_diagnostic("MANIFEST_MISSING", f"{MANIFEST_NAME} is missing or not a regular file"))
        return registration
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        validate_contract("ExtensionManifest", manifest)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        registration.diagnostics.append(_diagnostic("MANIFEST_UNREADABLE", str(error)))
        return registration
    except ContractValidationError as error:
        registration.diagnostics.append(_diagnostic("MANIFEST_INVALID", str(error)))
        return registration
    registration.extension_id = manifest["extension_id"]
    registration.manifest = manifest
    registration.diagnostics.extend(_framework_diagnostics(manifest, framework_version))
    registration.diagnostics.extend(_path_diagnostics(folder, manifest))
    registration.diagnostics.extend(_capability_diagnostics(manifest, host_capabilities))
    if not any(item["severity"] == "error" for item in registration.diagnostics):
        registration.status = "registered"
        registration.enabled_actions = [action["action_id"] for action in manifest["actions"]]
    return registration


def build_registry(
    root: str | Path,
    host_report: Iterable[Any],
    framework_version: str = FRAMEWORK_VERSION,
) -> dict[str, Any]:
    """Scan each direct subdirectory of ``root`` and report registrations.

    Subdirectories that are symlinks are skipped with a diagnostic so a link
    cannot pull an Extension in from outside the registered root.
    """
    base = Path(root).expanduser()
    if not base.is_dir():
        raise ExtensionRegistryError(f"extension root is not a directory: {base}")
    host = normalize_host_capabilities(host_report)
    registrations: list[ExtensionRegistration] = []
    for entry in sorted(os.scandir(base), key=lambda item: item.name):
        if entry.is_symlink():
            registrations.append(
                ExtensionRegistration(
                    directory=entry.name,
                    extension_id=None,
                    status="blocked",
                    diagnostics=[_diagnostic("EXTENSION_IS_SYMLINK", "symlinked extension directories are not loaded")],
                )
            )
            continue
        if entry.is_dir():
            registrations.append(inspect_extension(entry.path, host, framework_version))
    seen: dict[str, ExtensionRegistration] = {}
    for registration in registrations:
        if registration.extension_id is None:
            continue
        first = seen.setdefault(registration.extension_id, registration)
        if first is not registration:
            for duplicate in (first, registration):
                duplicate.status = "blocked"
                duplicate.enabled_actions = []
                duplicate.diagnostics.append(
                    _diagnostic("EXTENSION_ID_DUPLICATE", f"extension_id {registration.extension_id} is declared more than once")
                )
    return {
        "framework_version": framework_version,
        "registered": [item.to_dict() for item in registrations if item.status == "registered"],
        "blocked": [item.to_dict() for item in registrations if item.status == "blocked"],
    }


def main(argv: list[str] | None = None) -> int:
    """``python packages/python/vea_extensions.py ROOT --host HOST.json``."""
    import argparse

    parser = argparse.ArgumentParser(description="Check Extension manifests against a host capability report.")
    parser.add_argument("root", help="directory whose subdirectories are Extensions")
    parser.add_argument("--host", required=True, help="JSON list of CapabilityDeclaration documents from the host")
    parser.add_argument("--framework-version", default=FRAMEWORK_VERSION)
    args = parser.parse_args(argv)
    try:
        host_report = json.loads(Path(args.host).read_text(encoding="utf-8"))
        if not isinstance(host_report, list):
            raise ExtensionRegistryError(
                f"--host {args.host} must contain a JSON array of CapabilityDeclaration objects, "
                f"got {_json_type(host_report)}"
            )
        registry = build_registry(args.root, host_report, args.framework_version)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ExtensionRegistryError) as error:
        print(f"extension registry: FAIL ({error})")
        return 1
    print(json.dumps(registry, ensure_ascii=False, indent=2))
    return 0 if not registry["blocked"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
