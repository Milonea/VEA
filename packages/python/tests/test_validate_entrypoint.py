from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
VALIDATE_PATH = ROOT / "tools" / "validate.py"


def _load_validate_module():
    spec = importlib.util.spec_from_file_location("vea_validate_tool", VALIDATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


validate_tool = _load_validate_module()


class ValidateEntrypointTests(unittest.TestCase):
    def test_contracts_scope_steps(self) -> None:
        steps = validate_tool.steps_for_scope("contracts", python_executable="python", npm_executable="npm")
        commands = [step.command for step in steps]
        self.assertEqual(
            commands,
            [
                ("python", "tools/validate_contracts.py"),
                ("python", "-m", "unittest", "discover", "-s", "packages/python/tests", "-v"),
            ],
        )

    def test_engine_scope_steps(self) -> None:
        steps = validate_tool.steps_for_scope("engine", python_executable="python", npm_executable="npm")
        self.assertEqual([step.command for step in steps], [("python", "-m", "pytest", "engine/tests", "-q")])

    def test_js_scope_steps(self) -> None:
        steps = validate_tool.steps_for_scope("js", python_executable="python", npm_executable="npm")
        self.assertEqual([step.command for step in steps], [("npm", "test")])

    def test_all_scope_includes_full_ci_and_dashboard_checks(self) -> None:
        steps = validate_tool.steps_for_scope("all", python_executable="python", npm_executable="npm")
        commands = [step.command for step in steps]
        self.assertIn(("python", "tools/validate_contracts.py"), commands)
        self.assertIn(("python", "-m", "unittest", "discover", "-s", "packages/python/tests", "-v"), commands)
        self.assertIn(("python", "-m", "pytest", "engine/tests", "-q"), commands)
        self.assertIn(("npm", "test"), commands)
        self.assertIn(("python", "tools/generate_feature_dashboard.py", "--check"), commands)
        self.assertIn(("python", "tools/check_docs.py"), commands)
        self.assertIn(("python", "tools/check_site.py"), commands)
        self.assertIn(("python", "tools/check_public_hygiene.py"), commands)
        self.assertIn(("python", "tools/check_policy_integrity.py"), commands)

    def test_invalid_scope_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            validate_tool.steps_for_scope("unknown")

    def test_cli_list_mode_exits_zero(self) -> None:
        self.assertEqual(validate_tool.main(["--scope", "contracts", "--list"]), 0)


if __name__ == "__main__":
    unittest.main()
