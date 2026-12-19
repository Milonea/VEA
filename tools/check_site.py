"""Static checks for the public homepage and demo in ``site/``.

The site must work offline from ``file://`` and on GitHub Pages without any
server, third-party script, font, tracker or network request. This checker
verifies, without a browser:

- every HTML page declares ``lang``, charset, viewport, a title and a CSP;
- no inline script, inline style, ``<style>`` block or ``on*`` handler (CSP);
- scripts, stylesheets, icons and images are local files inside ``site/``
  (icons and images may also be inline ``data:image/`` URIs, because the
  repository ignores image files);
- referenced files are not excluded by the root ``.gitignore`` name patterns;
- local links and ``#fragment`` targets exist, ids are unique;
- links to this repository's GitHub ``blob``/``tree`` paths exist locally;
- every ``data-i18n`` key used by HTML or by literal ``t("...")`` calls exists
  in both Korean and English, and both dictionaries have the same keys and
  the same ``{placeholder}`` names;
- site scripts do not make network requests.
"""

from __future__ import annotations

import fnmatch
import json
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
I18N_RELATIVE = Path("assets/i18n.js")
REPOSITORY_URL = "https://github.com/Milonea/VEA"
LANGUAGES = ("ko", "en")
I18N_BLOCK = re.compile(r"/\*\s*i18n:begin\s*\*/(.*?)/\*\s*i18n:end\s*\*/", re.DOTALL)
PLACEHOLDER = re.compile(r"\{(\w+)\}")
LITERAL_T_CALL = re.compile(r"""\bt\(\s*["']([\w.]+)["']""")
NETWORK_APIS = re.compile(r"\b(fetch\s*\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts)")


@dataclass
class PageScan:
    lang: str | None = None
    title_key: str | None = None
    has_charset: bool = False
    has_viewport: bool = False
    has_csp: bool = False
    has_title: bool = False
    ids: list[str] = field(default_factory=list)
    i18n_keys: set[str] = field(default_factory=set)
    resources: list[tuple[str, str]] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


class _PageParser(HTMLParser):
    def __init__(self, scan: PageScan) -> None:
        super().__init__(convert_charrefs=True)
        self.scan = scan
        self._in_script_without_src = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: (value or "") for name, value in attrs}
        scan = self.scan
        for name in values:
            if name.startswith("on"):
                scan.problems.append(f"inline event handler '{name}' on <{tag}>")
        if "style" in values:
            scan.problems.append(f"inline style attribute on <{tag}>")
        if "id" in values:
            scan.ids.append(values["id"])
        if "data-i18n" in values:
            scan.i18n_keys.add(values["data-i18n"])
        if "data-i18n-attr" in values:
            for pair in values["data-i18n-attr"].split(";"):
                attribute, _, key = pair.partition(":")
                if not attribute.strip() or not key.strip():
                    scan.problems.append(f"malformed data-i18n-attr '{values['data-i18n-attr']}'")
                else:
                    scan.i18n_keys.add(key.strip())
        if tag == "html":
            scan.lang = values.get("lang") or None
            if values.get("data-i18n-title"):
                scan.title_key = values["data-i18n-title"]
                scan.i18n_keys.add(scan.title_key)
        elif tag == "meta":
            if "charset" in values:
                scan.has_charset = True
            if values.get("name") == "viewport":
                scan.has_viewport = True
            if values.get("http-equiv", "").lower() == "content-security-policy":
                scan.has_csp = True
        elif tag == "title":
            scan.has_title = True
        elif tag == "style":
            scan.problems.append("inline <style> block")
        elif tag == "script":
            if values.get("src"):
                scan.resources.append(("script", values["src"]))
            else:
                self._in_script_without_src = True
        elif tag == "link" and values.get("href"):
            scan.resources.append(("link", values["href"]))
        elif tag in {"img", "source", "video", "audio", "iframe", "embed"} and values.get("src"):
            scan.resources.append((tag, values["src"]))
        elif tag == "a" and "href" in values:
            scan.links.append(values["href"])

    def handle_data(self, data: str) -> None:
        if self._in_script_without_src and data.strip():
            self.scan.problems.append("inline <script> content")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_script_without_src = False


def scan_page(path: Path) -> PageScan:
    scan = PageScan()
    parser = _PageParser(scan)
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return scan


def load_messages(site: Path) -> dict[str, dict[str, str]]:
    source = (site / I18N_RELATIVE).read_text(encoding="utf-8")
    match = I18N_BLOCK.search(source)
    if not match:
        raise ValueError(f"{I18N_RELATIVE.as_posix()} has no i18n:begin/i18n:end JSON block")
    messages = json.loads(match.group(1))
    if not isinstance(messages, dict):
        raise ValueError("i18n messages must be a JSON object")
    return messages


def check_messages(messages: dict[str, dict[str, str]]) -> list[str]:
    failures: list[str] = []
    for lang in LANGUAGES:
        if not isinstance(messages.get(lang), dict):
            failures.append(f"i18n: missing language table '{lang}'")
    if failures:
        return failures
    reference = messages[LANGUAGES[0]]
    for lang in LANGUAGES:
        table = messages[lang]
        for key, value in table.items():
            if not isinstance(value, str) or not value.strip():
                failures.append(f"i18n: empty or non-string message {lang}:{key}")
        for other in LANGUAGES:
            if other == lang:
                continue
            for key in sorted(set(messages[other]) - set(table)):
                failures.append(f"i18n: key '{key}' exists in '{other}' but not in '{lang}'")
    for key, value in reference.items():
        for lang in LANGUAGES[1:]:
            other = messages[lang].get(key)
            if isinstance(value, str) and isinstance(other, str):
                if sorted(PLACEHOLDER.findall(value)) != sorted(PLACEHOLDER.findall(other)):
                    failures.append(f"i18n: placeholders differ for '{key}' between {LANGUAGES[0]} and {lang}")
    return failures


def _ignored_name_patterns(repo_root: Path) -> list[str]:
    """Simple file-name patterns (e.g. ``*.svg``) from the root ``.gitignore``."""
    path = repo_root / ".gitignore"
    if not path.is_file():
        return []
    patterns = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "!")) and "/" not in line:
            patterns.append(line)
    return patterns


def _is_external(url: str) -> bool:
    parts = urlsplit(url)
    return bool(parts.scheme) or url.startswith("//")


def _repository_path(url: str) -> str | None:
    prefix = REPOSITORY_URL + "/"
    if not url.startswith(prefix):
        return None
    rest = url[len(prefix):].split("#", 1)[0].split("?", 1)[0]
    match = re.fullmatch(r"(?:blob|tree)/main/(.+)", rest)
    return unquote(match.group(1)) if match else None


def check_site(site: Path = SITE, repo_root: Path = ROOT) -> list[str]:
    failures: list[str] = []
    pages = sorted(site.rglob("*.html"))
    if not pages:
        return [f"no HTML pages found under {site.name}/"]
    try:
        messages = load_messages(site)
    except (OSError, ValueError) as error:
        return [f"i18n: {error}"]
    failures.extend(check_messages(messages))
    known_keys = set(messages.get(LANGUAGES[0], {}))
    scans = {page.resolve(): scan_page(page) for page in pages}
    ignored_patterns = _ignored_name_patterns(repo_root)

    for page, scan in scans.items():
        name = page.relative_to(site.resolve()).as_posix()
        failures.extend(f"{name}: {problem}" for problem in scan.problems)
        if scan.lang not in LANGUAGES:
            failures.append(f"{name}: <html lang> must be one of {', '.join(LANGUAGES)}")
        for flag, label in (
            (scan.has_charset, "meta charset"),
            (scan.has_viewport, "meta viewport"),
            (scan.has_csp, "Content-Security-Policy meta"),
            (scan.has_title, "<title>"),
        ):
            if not flag:
                failures.append(f"{name}: missing {label}")
        duplicates = sorted({value for value in scan.ids if scan.ids.count(value) > 1})
        for value in duplicates:
            failures.append(f"{name}: duplicate id '{value}'")
        for key in sorted(scan.i18n_keys - known_keys):
            failures.append(f"{name}: i18n key '{key}' is not defined")

        for kind, url in scan.resources:
            if kind in {"link", "img"} and url.startswith("data:image/"):
                continue
            if _is_external(url):
                failures.append(f"{name}: external {kind} resource is not allowed: {url}")
                continue
            target = (page.parent / unquote(url.split("#", 1)[0].split("?", 1)[0])).resolve()
            if not target.is_file() or site.resolve() not in target.parents:
                failures.append(f"{name}: missing or out-of-site {kind} resource {url}")
            elif any(fnmatch.fnmatch(target.name, pattern) for pattern in ignored_patterns):
                failures.append(f"{name}: {kind} resource {url} is excluded by .gitignore and would not be published")

        for url in scan.links:
            if url.startswith("mailto:"):
                continue
            if url.startswith("http://"):
                failures.append(f"{name}: insecure link {url}")
                continue
            if _is_external(url):
                repository_path = _repository_path(url)
                if url.startswith(REPOSITORY_URL + "/") and repository_path is None:
                    failures.append(f"{name}: repository link must use blob/main or tree/main: {url}")
                elif repository_path is not None and not (repo_root / repository_path).exists():
                    failures.append(f"{name}: repository link target does not exist: {repository_path}")
                continue
            path_part, _, fragment = url.partition("#")
            target_page = page if not path_part else (page.parent / unquote(path_part)).resolve()
            if path_part and (not target_page.is_file() or site.resolve() not in target_page.parents):
                failures.append(f"{name}: missing or out-of-site link {url}")
                continue
            if fragment:
                target_scan = scans.get(target_page)
                if target_scan is None or fragment not in target_scan.ids:
                    failures.append(f"{name}: link fragment '#{fragment}' not found in {url or name}")

    for script in sorted(site.rglob("*.js")):
        name = script.relative_to(site).as_posix()
        source = script.read_text(encoding="utf-8")
        if NETWORK_APIS.search(source):
            failures.append(f"{name}: network API use is not allowed in the static site")
        for key in sorted(set(LITERAL_T_CALL.findall(source)) - known_keys):
            failures.append(f"{name}: i18n key '{key}' is not defined")
    return failures


def main() -> int:
    failures = check_site()
    if failures:
        print("site: FAIL")
        print("\n".join(f"- {failure}" for failure in failures))
        return 1
    pages = len(list(SITE.rglob("*.html")))
    print(f"site: PASS ({pages} pages; local assets, links, CSP and ko/en messages checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
