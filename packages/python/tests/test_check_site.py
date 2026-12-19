from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
CHECKER_PATH = ROOT / "tools" / "check_site.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("vea_check_site", CHECKER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check_site = _load_checker()


class CheckSiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.repo = Path(self._temp.name)
        shutil.copytree(ROOT / "site", self.repo / "site")
        (self.repo / "docs").mkdir()
        for relative in ("docs/INSTALL.ko.md", "docs/INSTALL.en.md", "docs/EDITOR_GUIDE.md", "docs/PREMIERE_HANDOFF.md",
                         "docs/FEATURE_SUPPORT_MATRIX.md", "docs/SECURITY_PRIVACY.md", "LICENSE", "CHANGELOG.md"):
            (self.repo / relative).write_text("x", encoding="utf-8")
        self.site = self.repo / "site"

    def tearDown(self) -> None:
        self._temp.cleanup()

    def _failures(self) -> list[str]:
        return check_site.check_site(self.site, self.repo)

    def _edit(self, relative: str, old: str, new: str) -> None:
        path = self.site / relative
        source = path.read_text(encoding="utf-8")
        self.assertIn(old, source)
        path.write_text(source.replace(old, new, 1), encoding="utf-8")

    def test_repository_site_passes(self) -> None:
        self.assertEqual(check_site.check_site(), [])
        self.assertEqual(self._failures(), [])

    def test_external_script_is_rejected(self) -> None:
        self._edit("index.html", '<script src="assets/i18n.js" defer></script>',
                   '<script src="https://cdn.example.com/x.js"></script>')
        self.assertTrue(any("external script resource" in item for item in self._failures()))

    def test_inline_script_style_and_handlers_are_rejected(self) -> None:
        self._edit("index.html", "</body>", '<script>alert(1)</script><style>p{}</style><p style="x" onclick="y">z</p></body>')
        failures = self._failures()
        for expected in ("inline <script> content", "inline <style> block", "inline style attribute", "inline event handler"):
            self.assertTrue(any(expected in item for item in failures), expected)

    def test_missing_i18n_key_and_language_mismatch_are_rejected(self) -> None:
        self._edit("index.html", 'data-i18n="hero.title"', 'data-i18n="hero.missing"')
        self._edit("assets/i18n.js", '"nav.home": "Home",', "")
        failures = self._failures()
        self.assertTrue(any("i18n key 'hero.missing' is not defined" in item for item in failures))
        self.assertTrue(any("'nav.home' exists in 'ko' but not in 'en'" in item for item in failures))

    def test_placeholder_mismatch_is_rejected(self) -> None:
        self._edit("assets/i18n.js", '"approval.approved": "Approved: {id}"', '"approval.approved": "Approved: {name}"')
        self.assertTrue(any("placeholders differ for 'approval.approved'" in item for item in self._failures()))

    def test_broken_local_links_fragments_and_repository_links_are_rejected(self) -> None:
        self._edit("index.html", 'href="#features"', 'href="#nowhere"')
        self._edit("index.html", 'href="demo.html"', 'href="missing.html"')
        (self.repo / "docs" / "EDITOR_GUIDE.md").unlink()
        failures = self._failures()
        self.assertTrue(any("'#nowhere' not found" in item for item in failures))
        self.assertTrue(any("missing or out-of-site link missing.html" in item for item in failures))
        self.assertTrue(any("repository link target does not exist: docs/EDITOR_GUIDE.md" in item for item in failures))

    def test_missing_local_asset_is_rejected(self) -> None:
        (self.site / "assets" / "styles.css").unlink()
        self.assertTrue(any("missing or out-of-site link resource assets/styles.css" in item for item in self._failures()))

    def test_gitignored_asset_is_rejected(self) -> None:
        (self.repo / ".gitignore").write_text("# media\n*.svg\nassets/local/\n", encoding="utf-8")
        (self.site / "assets" / "logo.svg").write_text("<svg/>", encoding="utf-8")
        self._edit("index.html", "</body>", '<img src="assets/logo.svg" alt=""></body>')
        self.assertTrue(any("assets/logo.svg is excluded by .gitignore" in item for item in self._failures()))

    def test_network_api_in_script_is_rejected(self) -> None:
        with (self.site / "assets" / "demo.js").open("a", encoding="utf-8") as handle:
            handle.write('\nfetch("https://example.com");\n')
        self.assertTrue(any("network API use is not allowed" in item for item in self._failures()))


if __name__ == "__main__":
    unittest.main()
