"""Browser tests for the homepage and demo (Playwright, Chromium).

Run: ``python -m unittest discover -s site/tests -p "test_*.py" -v``

The pages are served both over HTTP (as on GitHub Pages) and from ``file://``.
Each scenario uses a fresh browser context with a Korean browser locale, so a
language that survives navigation or reload must come from the page itself.

If Playwright or a Chromium browser is missing the tests are skipped, unless
``VEA_REQUIRE_BROWSER_TESTS=1`` (CI), in which case they fail. Set
``VEA_BROWSER_CHANNEL=chrome`` to use an installed Google Chrome instead of
Playwright's bundled Chromium.
"""

from __future__ import annotations

import functools
import http.server
import os
import threading
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
REQUIRE = os.environ.get("VEA_REQUIRE_BROWSER_TESTS") == "1"

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - depends on the environment
    sync_playwright = None


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def _launch(playwright):
    channel = os.environ.get("VEA_BROWSER_CHANNEL")
    if channel:
        return playwright.chromium.launch(channel=channel)
    return playwright.chromium.launch()


class SiteBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if sync_playwright is None:
            if REQUIRE:
                raise RuntimeError("playwright is not installed")
            raise unittest.SkipTest("playwright is not installed")
        cls._playwright = sync_playwright().start()
        try:
            cls._browser = _launch(cls._playwright)
        except Exception as error:  # pragma: no cover - depends on the environment
            cls._playwright.stop()
            if REQUIRE:
                raise
            raise unittest.SkipTest(f"no Chromium browser available: {type(error).__name__}")
        handler = functools.partial(_QuietHandler, directory=str(SITE))
        cls._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls._thread = threading.Thread(target=cls._server.serve_forever, daemon=True)
        cls._thread.start()
        cls.bases = {
            "http": f"http://127.0.0.1:{cls._server.server_address[1]}/",
            "file": SITE.as_uri() + "/",
        }

    @classmethod
    def tearDownClass(cls) -> None:
        cls._server.shutdown()
        cls._server.server_close()
        cls._browser.close()
        cls._playwright.stop()

    def _page(self):
        context = self._browser.new_context(locale="ko-KR")
        self.addCleanup(context.close)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: message.type == "error" and errors.append(message.text))
        self.addCleanup(lambda: self.assertEqual(errors, [], "browser console errors"))
        return page

    def _lang(self, page) -> str:
        return page.evaluate("document.documentElement.lang")

    # 1. Language is kept across home ↔ demo navigation and reloads.

    def test_query_language_follows_navigation_to_demo_and_back(self) -> None:
        for scheme, base in self.bases.items():
            with self.subTest(scheme=scheme):
                page = self._page()
                page.goto(base + "index.html?lang=en")
                self.assertEqual(self._lang(page), "en")
                page.click("nav a[data-i18n='nav.demo']")
                page.wait_for_load_state()
                self.assertTrue(page.url.split("?")[0].endswith("demo.html"))
                self.assertEqual(self._lang(page), "en")
                self.assertEqual(page.text_content("h1"), "Interactive demo")
                page.click("nav a[data-i18n='nav.home']")
                page.wait_for_load_state()
                self.assertEqual(self._lang(page), "en")
                self.assertIn("lang=en", page.url)

    def test_switch_then_reload_keeps_the_new_language(self) -> None:
        for scheme, base in self.bases.items():
            for start in ("index.html?lang=en", "demo.html?lang=en"):
                with self.subTest(scheme=scheme, start=start):
                    page = self._page()
                    page.goto(base + start)
                    self.assertEqual(self._lang(page), "en")
                    page.click("[data-lang-option=ko]")
                    self.assertEqual(self._lang(page), "ko")
                    page.reload()
                    self.assertEqual(self._lang(page), "ko")
                    self.assertEqual(page.get_attribute("[data-lang-option=ko]", "aria-pressed"), "true")
                    page.click("[data-lang-option=en]")
                    page.reload()
                    self.assertEqual(self._lang(page), "en")

    def test_switch_on_home_then_navigate_keeps_the_switched_language(self) -> None:
        page = self._page()
        page.goto(self.bases["http"] + "index.html")
        self.assertEqual(self._lang(page), "ko")
        page.click("[data-lang-option=en]")
        page.click(".hero a[href*='demo.html']")
        page.wait_for_load_state()
        self.assertEqual(self._lang(page), "en")
        page.goto(self.bases["http"] + "index.html")
        self.assertEqual(self._lang(page), "en", "stored choice applies to a URL without lang")

    # 2. A handoff request is never fulfilled implicitly.

    def _demo(self):
        page = self._page()
        page.goto(self.bases["http"] + "demo.html?lang=en")
        return page

    def _handoff(self, page) -> tuple[str, bool]:
        return page.get_attribute("#handoff-status", "data-state"), page.is_visible("#handoff-output")

    def _set_min_gap(self, page, value: str) -> None:
        page.fill("#min-gap", value)
        page.dispatch_event("#min-gap", "input")

    def test_refused_build_is_not_fulfilled_by_a_later_approval(self) -> None:
        page = self._demo()
        page.click("#build")
        self.assertEqual(self._handoff(page), ("refused", False))
        self.assertIn("APPROVAL_NOT_ISSUED", page.text_content("#handoff-status"))
        page.click("#approve")
        self.assertEqual(self._handoff(page), ("idle", False))
        page.click("#build")
        self.assertEqual(self._handoff(page), ("ok", True))

    def test_plan_change_invalidates_bundle_and_reapproval_does_not_rebuild(self) -> None:
        page = self._demo()
        page.click("#approve")
        first_id = page.text_content("#approval-status")
        page.click("#build")
        self.assertEqual(self._handoff(page), ("ok", True))

        self._set_min_gap(page, "2000")
        self.assertEqual(self._handoff(page), ("refused", False))
        self.assertIn("APPROVAL_STALE", page.text_content("#handoff-status"))
        page.click("#approve")
        self.assertNotEqual(page.text_content("#approval-status"), first_id)
        self.assertEqual(self._handoff(page), ("idle", False))
        page.click("#build")
        self.assertEqual(self._handoff(page), ("ok", True))

        self._set_min_gap(page, "1200")
        self.assertEqual(self._handoff(page), ("refused", False))
        self._set_min_gap(page, "2000")
        self.assertEqual(self._handoff(page), ("idle", False), "returning to the approved plan does not rebuild")

    def test_blocking_instruction_invalidates_bundle(self) -> None:
        page = self._demo()
        page.click("#approve")
        page.click("#build")
        self.assertEqual(self._handoff(page), ("ok", True))
        page.check("[data-instruction=conflictKeep]")
        self.assertEqual(self._handoff(page), ("refused", False))
        page.uncheck("[data-instruction=conflictKeep]")
        self.assertEqual(self._handoff(page), ("idle", False))

    def test_language_switch_keeps_a_valid_bundle_and_translates_it(self) -> None:
        page = self._demo()
        page.click("#approve")
        page.click("#build")
        self.assertIn("Hi, today", page.text_content("#srt-output"))
        page.click("[data-lang-option=ko]")
        self.assertEqual(self._handoff(page), ("ok", True))
        self.assertIn("안녕하세요", page.text_content("#srt-output"))


if __name__ == "__main__":
    unittest.main()
