from __future__ import annotations

import argparse
import html
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "docs" / "FEATURE_SUPPORT_MATRIX.md"
DEFAULT_OUTPUT = ROOT / "docs" / "feature-support-dashboard.html"

TABLE_SEPARATOR_RE = re.compile(r"^\|?[\s:\-|\t]+\|?$")
INLINE_TOKEN_RE = re.compile(r"(`[^`]+`|\[[^\]]+\]\([^)]+\))")

STATUS_DEFINITIONS: tuple[tuple[str, str, str], ...] = (
    (
        "pending_host",
        "호스트 검증 대기",
        "PENDING_HOST_VALIDATION: 자동 테스트·CI 통과만으로 완료 처리하지 않으며 실기기 체크리스트 검증이 필요합니다.",
    ),
    (
        "implemented",
        "구현됨",
        "공통 계약·모듈 또는 기본 설정이 구현되어 자동 검증 대상에 포함됩니다.",
    ),
    (
        "migrated",
        "코드 이전",
        "기존 엔진·계획기·공통 모듈이 이전되어 회귀 테스트를 보유하지만 일부 실기·코덱 확인이 남아 있습니다.",
    ),
    (
        "not_implemented",
        "미구현 / 미이전",
        "현재 브랜치에 구현·이전되지 않았거나 후속 설계·권리 검토가 필요합니다.",
    ),
    (
        "out_of_scope",
        "공개 범위 제외",
        "공개 코어 저장소 범위 밖이며 사용자 로컬 Workspace에서 별도 관리합니다.",
    ),
    (
        "unclassified",
        "미분류",
        "정본 표에 알 수 없거나 비어 있는 상태 문구가 있어 수동 분류 확인이 필요합니다.",
    ),
)

STATUS_LABELS: dict[str, str] = {key: label for key, label, _ in STATUS_DEFINITIONS}

PENDING_HOST_KEYWORDS = (
    "pending host validation",
    "pending_host_validation",
    "host 검증 대기",
    "호스트 검증 대기",
    "실제 검증 대기",
    "실기 검증 대기",
    "실기기 검증 대기",
)
OUT_OF_SCOPE_KEYWORDS = (
    "제외",
    "out of scope",
)
NOT_IMPLEMENTED_KEYWORDS = (
    "미구현",
    "미이전",
    "not implemented",
)
MIGRATED_KEYWORDS = (
    "이전",
)
IMPLEMENTED_KEYWORDS = (
    "구현",
    "설정 완료",
    "완료",
    "planner에 포함",
    "implemented",
)


@dataclass(frozen=True)
class FeatureRow:
    index: int
    feature: str
    raw_status: str
    status_key: str
    status_label: str
    evidence: str


def classify_status(raw_status: str) -> tuple[str, str]:
    """Classify a raw status string into a canonical (status_key, status_label) pair."""
    normalized = " ".join(raw_status.strip().split()).casefold()
    if not normalized:
        return "unclassified", STATUS_LABELS["unclassified"]

    if any(keyword in normalized for keyword in PENDING_HOST_KEYWORDS):
        return "pending_host", STATUS_LABELS["pending_host"]

    if any(keyword in normalized for keyword in OUT_OF_SCOPE_KEYWORDS):
        return "out_of_scope", STATUS_LABELS["out_of_scope"]

    if any(keyword in normalized for keyword in NOT_IMPLEMENTED_KEYWORDS):
        return "not_implemented", STATUS_LABELS["not_implemented"]

    if any(keyword in normalized for keyword in MIGRATED_KEYWORDS):
        return "migrated", STATUS_LABELS["migrated"]

    if any(keyword in normalized for keyword in IMPLEMENTED_KEYWORDS):
        return "implemented", STATUS_LABELS["implemented"]

    return "unclassified", STATUS_LABELS["unclassified"]


def split_markdown_row(line: str) -> list[str]:
    """Split a Markdown pipe table row while preserving escaped pipes and empty cells."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]

    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for ch in stripped:
        if escaped:
            if ch == "|":
                current.append("|")
            else:
                current.append("\\" + ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "|":
            cells.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    if escaped:
        current.append("\\")
    cells.append("".join(current).strip())
    return cells


def _is_separator_row(line: str) -> bool:
    stripped = line.strip()
    if "|" not in stripped or "-" not in stripped:
        return False
    if not TABLE_SEPARATOR_RE.match(stripped):
        return False
    cells = split_markdown_row(stripped)
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", cell) is not None for cell in cells if cell != "")


def parse_feature_matrix(markdown_text: str) -> list[FeatureRow]:
    """Parse the primary Markdown table in FEATURE_SUPPORT_MATRIX.md into FeatureRow items."""
    lines = markdown_text.splitlines()
    table_start: int | None = None
    for idx in range(len(lines) - 1):
        if "|" in lines[idx] and _is_separator_row(lines[idx + 1]):
            table_start = idx + 2
            break

    if table_start is None:
        return []

    rows: list[FeatureRow] = []
    for line in lines[table_start:]:
        if not line.strip() or "|" not in line:
            break
        cells = split_markdown_row(line)
        if len(cells) < 3:
            cells.extend([""] * (3 - len(cells)))
        elif len(cells) > 3:
            cells = [cells[0], cells[1], " | ".join(cells[2:])]

        feature, raw_status, evidence = cells[0], cells[1], cells[2]
        status_key, status_label = classify_status(raw_status)
        rows.append(
            FeatureRow(
                index=len(rows) + 1,
                feature=feature,
                raw_status=raw_status,
                status_key=status_key,
                status_label=status_label,
                evidence=evidence,
            )
        )
    return rows


def _is_safe_href(href: str) -> bool:
    cleaned = href.strip()
    if not cleaned:
        return False
    lower = cleaned.casefold()
    if lower.startswith(("https://", "http://", "#")):
        return True
    # Allow relative paths without a URI scheme before the first slash or fragment.
    prefix = cleaned.split("#", 1)[0].split("?", 1)[0]
    first_segment = prefix.split("/", 1)[0]
    return ":" not in first_segment


def format_inline_markdown(text: str) -> str:
    """Render inline code spans and safe Markdown links with full HTML escaping."""
    if not text:
        return '<span class="empty-cell" aria-label="비어 있음">—</span>'

    parts: list[str] = []
    last_end = 0
    for match in INLINE_TOKEN_RE.finditer(text):
        if match.start() > last_end:
            parts.append(html.escape(text[last_end : match.start()], quote=True))

        token = match.group(0)
        if token.startswith("`") and token.endswith("`"):
            code_body = html.escape(token[1:-1], quote=True)
            parts.append(f"<code>{code_body}</code>")
        else:
            bracket_end = token.find("](")
            label = token[1:bracket_end]
            href = token[bracket_end + 2 : -1].strip()
            escaped_label = html.escape(label, quote=True)
            if _is_safe_href(href):
                escaped_href = html.escape(href, quote=True)
                external_attrs = (
                    ' target="_blank" rel="noopener noreferrer"'
                    if href.casefold().startswith(("https://", "http://"))
                    else ""
                )
                parts.append(f'<a href="{escaped_href}"{external_attrs}>{escaped_label}</a>')
            else:
                parts.append(html.escape(token, quote=True))
        last_end = match.end()

    if last_end < len(text):
        parts.append(html.escape(text[last_end:], quote=True))
    return "".join(parts)


def render_dashboard_html(
    rows: Sequence[FeatureRow],
    *,
    source_label: str = "docs/FEATURE_SUPPORT_MATRIX.md",
    source_href: str = "FEATURE_SUPPORT_MATRIX.md",
) -> str:
    """Render a standalone, dependency-free, accessible static HTML status dashboard."""
    counts = Counter(row.status_key for row in rows)
    total = len(rows)

    summary_cards_html: list[str] = [
        (
            f'<button type="button" class="summary-card is-active" data-filter="all" aria-pressed="true">'
            f'<span class="summary-label">전체 기능</span>'
            f'<span class="summary-count">{total}</span>'
            f"</button>"
        )
    ]
    filter_buttons_html: list[str] = [
        f'<button type="button" class="filter-btn is-active" data-filter="all" aria-pressed="true">전체 보기 ({total})</button>'
    ]
    legend_items_html: list[str] = []

    for status_key, status_label, description in STATUS_DEFINITIONS:
        count = counts.get(status_key, 0)
        button_text = (
            f"호스트 검증 대기만 보기 ({count})"
            if status_key == "pending_host"
            else f"{status_label} ({count})"
        )
        summary_cards_html.append(
            f'<button type="button" class="summary-card summary-{status_key}" '
            f'data-filter="{status_key}" aria-pressed="false">'
            f'<span class="summary-label">{html.escape(status_label)}</span>'
            f'<span class="summary-count">{count}</span>'
            f"</button>"
        )
        filter_buttons_html.append(
            f'<button type="button" class="filter-btn filter-{status_key}" '
            f'data-filter="{status_key}" aria-pressed="false">{html.escape(button_text)}</button>'
        )
        legend_items_html.append(
            f'<li class="legend-item">'
            f'<span class="status-badge status-{status_key}">'
            f'<span class="status-dot" aria-hidden="true"></span>'
            f"{html.escape(status_label)}"
            f"</span>"
            f'<span class="legend-desc">{html.escape(description)}</span>'
            f"</li>"
        )

    table_rows_html: list[str] = []
    for row in rows:
        search_blob = html.escape(
            f"{row.feature} {row.raw_status} {row.status_label} {row.evidence}".casefold(),
            quote=True,
        )
        raw_status_html = (
            f'<div class="raw-status">{format_inline_markdown(row.raw_status)}</div>'
            if row.raw_status
            else '<div class="raw-status"><span class="empty-cell">상태 미기재</span></div>'
        )
        table_rows_html.append(
            f'        <tr data-status="{row.status_key}" data-search="{search_blob}">\n'
            f'          <td class="col-index" data-label="#">{row.index}</td>\n'
            f'          <td class="col-feature" data-label="기능">{format_inline_markdown(row.feature)}</td>\n'
            f'          <td class="col-status" data-label="현재 상태">\n'
            f'            <span class="status-badge status-{row.status_key}">'
            f'<span class="status-dot" aria-hidden="true"></span>{html.escape(row.status_label)}</span>\n'
            f"            {raw_status_html}\n"
            f"          </td>\n"
            f'          <td class="col-evidence" data-label="검증 근거 / 남은 작업">{format_inline_markdown(row.evidence)}</td>\n'
            f"        </tr>"
        )

    escaped_source_label = html.escape(source_label, quote=True)
    escaped_source_href = html.escape(source_href, quote=True)

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>VEA 기능 지원 상태판</title>
  <style>
    :root {{
      --bg: #f8fafc;
      --surface: #ffffff;
      --surface-muted: #f1f5f9;
      --text: #0f172a;
      --text-muted: #475569;
      --border: #cbd5e1;
      --accent: #1d4ed8;
      --focus: #2563eb;
      --warn-bg: #fffbeb;
      --warn-border: #d97706;
      --warn-text: #78350f;
      --badge-implemented-bg: #d1e7dd;
      --badge-implemented-text: #0f5132;
      --badge-implemented-border: #75b798;
      --badge-migrated-bg: #cfe2ff;
      --badge-migrated-text: #084298;
      --badge-migrated-border: #6ea8fe;
      --badge-pending-bg: #fff3cd;
      --badge-pending-text: #664d03;
      --badge-pending-border: #e0a800;
      --badge-notimpl-bg: #f8d7da;
      --badge-notimpl-text: #842029;
      --badge-notimpl-border: #ea868f;
      --badge-out-bg: #e9ecef;
      --badge-out-text: #343a40;
      --badge-out-border: #adb5bd;
      --badge-unclassified-bg: #e2d9f3;
      --badge-unclassified-text: #432874;
      --badge-unclassified-border: #a370f7;
    }}

    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0b1120;
        --surface: #111827;
        --surface-muted: #1e293b;
        --text: #f8fafc;
        --text-muted: #cbd5e1;
        --border: #334155;
        --accent: #93c5fd;
        --focus: #60a5fa;
        --warn-bg: #3b2606;
        --warn-border: #f59e0b;
        --warn-text: #fef3c7;
        --badge-implemented-bg: #0d3b26;
        --badge-implemented-text: #bbf7d0;
        --badge-implemented-border: #22c55e;
        --badge-migrated-bg: #102a54;
        --badge-migrated-text: #bfdbfe;
        --badge-migrated-border: #60a5fa;
        --badge-pending-bg: #422b04;
        --badge-pending-text: #fde68a;
        --badge-pending-border: #f59e0b;
        --badge-notimpl-bg: #451219;
        --badge-notimpl-text: #fecaca;
        --badge-notimpl-border: #f87171;
        --badge-out-bg: #1f2937;
        --badge-out-text: #e5e7eb;
        --badge-out-border: #9ca3af;
        --badge-unclassified-bg: #2e1065;
        --badge-unclassified-text: #e9d5ff;
        --badge-unclassified-border: #c084fc;
      }}
    }}

    * {{
      box-sizing: border-box;
    }}

    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Apple SD Gothic Neo", "Noto Sans KR", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
    }}

    a {{
      color: var(--accent);
      text-decoration: underline;
      text-underline-offset: 2px;
    }}

    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.9em;
      background: var(--surface-muted);
      padding: 0.12rem 0.35rem;
      border-radius: 4px;
    }}

    .container {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 1.5rem 1rem 3rem;
    }}

    .page-header {{
      margin-bottom: 1.25rem;
    }}

    .eyebrow {{
      display: inline-block;
      font-size: 0.82rem;
      font-weight: 700;
      letter-spacing: 0.03em;
      color: var(--text-muted);
      background: var(--surface-muted);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 0.2rem 0.7rem;
      margin-bottom: 0.5rem;
    }}

    h1 {{
      margin: 0 0 0.5rem;
      font-size: clamp(1.5rem, 2.8vw, 2.05rem);
      line-height: 1.25;
    }}

    .subtitle {{
      margin: 0;
      color: var(--text-muted);
      font-size: 0.96rem;
    }}

    .callout-ci {{
      margin: 1.25rem 0;
      padding: 1rem 1.15rem;
      background: var(--warn-bg);
      color: var(--warn-text);
      border: 1px solid var(--warn-border);
      border-left: 5px solid var(--warn-border);
      border-radius: 8px;
    }}

    .callout-ci strong {{
      display: block;
      font-size: 1rem;
      margin-bottom: 0.25rem;
    }}

    .callout-ci p {{
      margin: 0;
      font-size: 0.93rem;
    }}

    .summary-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
      gap: 0.65rem;
      margin: 1.25rem 0;
    }}

    .summary-card {{
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: 0.2rem;
      padding: 0.75rem 0.9rem;
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 10px;
      cursor: pointer;
      text-align: left;
      font: inherit;
    }}

    .summary-card:hover {{
      border-color: var(--focus);
    }}

    .summary-card.is-active {{
      border-color: var(--focus);
      box-shadow: 0 0 0 2px var(--focus);
    }}

    .summary-label {{
      font-size: 0.82rem;
      color: var(--text-muted);
      font-weight: 600;
    }}

    .summary-count {{
      font-size: 1.45rem;
      font-weight: 800;
      line-height: 1.15;
    }}

    .controls {{
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
      padding: 1rem;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      margin-bottom: 1.1rem;
    }}

    .filter-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
    }}

    .filter-btn {{
      appearance: none;
      border: 1px solid var(--border);
      background: var(--surface-muted);
      color: var(--text);
      border-radius: 999px;
      padding: 0.42rem 0.85rem;
      font: inherit;
      font-size: 0.87rem;
      font-weight: 600;
      cursor: pointer;
    }}

    .filter-btn:hover {{
      border-color: var(--focus);
    }}

    .filter-btn.is-active {{
      background: var(--text);
      color: var(--surface);
      border-color: var(--text);
    }}

    .filter-btn:focus-visible,
    .summary-card:focus-visible,
    #search-input:focus-visible {{
      outline: 3px solid var(--focus);
      outline-offset: 2px;
    }}

    .search-row {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
    }}

    .search-label {{
      display: flex;
      align-items: center;
      gap: 0.5rem;
      flex: 1 1 260px;
      font-size: 0.9rem;
      font-weight: 600;
    }}

    #search-input {{
      flex: 1 1 auto;
      min-width: 180px;
      padding: 0.5rem 0.75rem;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--bg);
      color: var(--text);
      font: inherit;
    }}

    .result-counter {{
      font-size: 0.88rem;
      color: var(--text-muted);
      font-weight: 600;
    }}

    .table-wrap {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
    }}

    table {{
      width: 100%;
      border-collapse: collapse;
    }}

    thead th {{
      text-align: left;
      font-size: 0.85rem;
      font-weight: 700;
      color: var(--text-muted);
      background: var(--surface-muted);
      padding: 0.8rem 0.9rem;
      border-bottom: 1px solid var(--border);
    }}

    tbody td {{
      padding: 0.85rem 0.9rem;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
      font-size: 0.93rem;
    }}

    tbody tr:last-child td {{
      border-bottom: none;
    }}

    tbody tr[hidden] {{
      display: none;
    }}

    .col-index {{
      width: 3rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
    }}

    .col-feature {{
      width: 30%;
      font-weight: 600;
    }}

    .col-status {{
      width: 24%;
    }}

    .status-badge {{
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      font-size: 0.82rem;
      font-weight: 700;
      padding: 0.22rem 0.65rem;
      border-radius: 999px;
      border: 1px solid transparent;
      white-space: nowrap;
    }}

    .status-dot {{
      width: 0.52rem;
      height: 0.52rem;
      border-radius: 50%;
      background: currentColor;
      flex: 0 0 auto;
    }}

    .status-implemented {{
      background: var(--badge-implemented-bg);
      color: var(--badge-implemented-text);
      border-color: var(--badge-implemented-border);
    }}

    .status-migrated {{
      background: var(--badge-migrated-bg);
      color: var(--badge-migrated-text);
      border-color: var(--badge-migrated-border);
    }}

    .status-pending_host {{
      background: var(--badge-pending-bg);
      color: var(--badge-pending-text);
      border-color: var(--badge-pending-border);
    }}

    .status-not_implemented {{
      background: var(--badge-notimpl-bg);
      color: var(--badge-notimpl-text);
      border-color: var(--badge-notimpl-border);
    }}

    .status-out_of_scope {{
      background: var(--badge-out-bg);
      color: var(--badge-out-text);
      border-color: var(--badge-out-border);
    }}

    .status-unclassified {{
      background: var(--badge-unclassified-bg);
      color: var(--badge-unclassified-text);
      border-color: var(--badge-unclassified-border);
    }}

    .raw-status {{
      margin-top: 0.35rem;
      font-size: 0.83rem;
      color: var(--text-muted);
    }}

    .empty-cell {{
      color: var(--text-muted);
    }}

    .empty-state {{
      padding: 2rem 1rem;
      text-align: center;
      color: var(--text-muted);
      font-weight: 600;
    }}

    .legend-section {{
      margin-top: 1.5rem;
      padding: 1rem 1.15rem;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
    }}

    .legend-section h2 {{
      margin: 0 0 0.75rem;
      font-size: 1rem;
    }}

    .legend-list {{
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      gap: 0.6rem;
    }}

    .legend-item {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.6rem;
      font-size: 0.9rem;
    }}

    .legend-desc {{
      color: var(--text-muted);
    }}

    footer {{
      margin-top: 1.25rem;
      font-size: 0.85rem;
      color: var(--text-muted);
    }}

    @media (max-width: 720px) {{
      .table-wrap {{
        background: transparent;
        border: none;
      }}

      table, thead, tbody, tr, td {{
        display: block;
        width: 100%;
      }}

      thead {{
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip: rect(0 0 0 0);
      }}

      tbody tr {{
        background: var(--surface);
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 0.85rem;
        margin-bottom: 0.75rem;
      }}

      tbody td {{
        border: none;
        padding: 0.3rem 0;
        width: 100%;
      }}

      tbody td::before {{
        content: attr(data-label);
        display: block;
        font-size: 0.76rem;
        font-weight: 700;
        color: var(--text-muted);
        margin-bottom: 0.15rem;
      }}

      .col-index {{
        display: none;
      }}
    }}
  </style>
</head>
<body>
  <main class="container">
    <header class="page-header">
      <span class="eyebrow">정본 파생 HTML · 외부 의존성 없음</span>
      <h1>VEA 기능 지원 상태판</h1>
      <p class="subtitle">
        정본 마크다운 <a href="{escaped_source_href}"><code>{escaped_source_label}</code></a>에서
        <code>tools/generate_feature_dashboard.py</code>로 생성된 정적 HTML 상태판입니다.
        상태를 수정할 때는 마크다운 정본을 편집한 뒤 재생성하세요.
      </p>
    </header>

    <section class="callout-ci" role="note" aria-label="검증 경계 범례">
      <strong>CI 통과 ≠ 실기기 검증</strong>
      <p>
        자동 테스트와 CI(<code>validate.yml</code>) 통과는 실제 Windows, Premiere Pro 27.0, GPU(CUDA),
        Apple Silicon, 외장 SSD 환경 검증을 뜻하지 않습니다.
        <code>호스트 검증 대기</code>(<code>PENDING_HOST_VALIDATION</code>) 항목은
        <a href="INTEGRATION_TEST_CHECKLIST.md">통합 실기 테스트 체크리스트</a> 수행 전까지 완료로 간주하지 않습니다.
      </p>
    </section>

    <section class="summary-grid" aria-label="상태별 기능 요약">
      {"".join(summary_cards_html)}
    </section>

    <section class="controls" aria-label="상태 필터 및 검색">
      <div class="filter-bar" role="toolbar" aria-label="기능 상태 필터">
        {"".join(filter_buttons_html)}
      </div>
      <div class="search-row">
        <label class="search-label" for="search-input">
          <span>검색</span>
          <input id="search-input" type="search" placeholder="기능명, 상태, 검증 근거 키워드 입력..." autocomplete="off">
        </label>
        <div id="result-counter" class="result-counter" aria-live="polite">총 {total}개 중 {total}개 표시</div>
      </div>
    </section>

    <section class="table-wrap" aria-label="기능 지원 목록">
      <table>
        <thead>
          <tr>
            <th scope="col">#</th>
            <th scope="col">기능</th>
            <th scope="col">현재 상태</th>
            <th scope="col">검증 근거 / 남은 작업</th>
          </tr>
        </thead>
        <tbody id="feature-tbody">
{chr(10).join(table_rows_html)}
        </tbody>
      </table>
      <p id="empty-state" class="empty-state" hidden>선택한 필터와 검색 조건에 해당하는 기능 항목이 없습니다.</p>
    </section>

    <section class="legend-section" aria-labelledby="legend-title">
      <h2 id="legend-title">상태 배지 범례</h2>
      <ul class="legend-list">
        {"".join(legend_items_html)}
      </ul>
    </section>

    <footer>
      정본 기준: <a href="{escaped_source_href}"><code>{escaped_source_label}</code></a> ·
      재생성 명령: <code>python3 tools/generate_feature_dashboard.py</code> ·
      일치 확인: <code>python3 tools/generate_feature_dashboard.py --check</code>
    </footer>
  </main>

  <script>
    (function () {{
      const rows = Array.from(document.querySelectorAll("#feature-tbody tr"));
      const filterButtons = Array.from(document.querySelectorAll("[data-filter]"));
      const searchInput = document.getElementById("search-input");
      const counter = document.getElementById("result-counter");
      const emptyState = document.getElementById("empty-state");
      const total = rows.length;
      let activeFilter = "all";

      function applyFilter() {{
        const query = (searchInput.value || "").trim().toLowerCase();
        let visible = 0;

        for (const row of rows) {{
          const matchesStatus = activeFilter === "all" || row.dataset.status === activeFilter;
          const matchesQuery = !query || (row.dataset.search || "").includes(query);
          const show = matchesStatus && matchesQuery;
          row.hidden = !show;
          if (show) {{
            visible += 1;
          }}
        }}

        for (const button of filterButtons) {{
          const active = button.dataset.filter === activeFilter;
          button.classList.toggle("is-active", active);
          button.setAttribute("aria-pressed", active ? "true" : "false");
        }}

        counter.textContent = "총 " + total + "개 중 " + visible + "개 표시";
        emptyState.hidden = visible !== 0;
      }}

      for (const button of filterButtons) {{
        button.addEventListener("click", function () {{
          activeFilter = button.dataset.filter || "all";
          applyFilter();
        }});
      }}

      searchInput.addEventListener("input", applyFilter);
      applyFilter();
    }})();
  </script>
</body>
</html>
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a standalone static HTML dashboard from docs/FEATURE_SUPPORT_MATRIX.md."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="Path to the canonical Markdown feature support matrix.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Path to write the derived static HTML dashboard.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check that the output HTML matches the freshly generated content without modifying files.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    input_path: Path = args.input
    output_path: Path = args.output

    if not input_path.is_file():
        print(f"feature dashboard: FAIL (missing input: {input_path})", file=sys.stderr)
        return 1

    markdown_text = input_path.read_text(encoding="utf-8")
    rows = parse_feature_matrix(markdown_text)
    if not rows:
        print(f"feature dashboard: FAIL (no feature table found in {input_path})", file=sys.stderr)
        return 1

    try:
        source_label = input_path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        source_label = input_path.name

    try:
        source_href = Path(input_path.resolve()).relative_to(output_path.resolve().parent).as_posix()
    except ValueError:
        source_href = input_path.name

    rendered = render_dashboard_html(rows, source_label=source_label, source_href=source_href)

    if args.check:
        if not output_path.is_file():
            print(f"feature dashboard: FAIL (missing generated file: {output_path})")
            return 1
        existing = output_path.read_text(encoding="utf-8")
        if existing != rendered:
            print(
                f"feature dashboard: FAIL ({output_path} is out of sync with {input_path}; "
                "run `python3 tools/generate_feature_dashboard.py`)"
            )
            return 1
        print(f"feature dashboard: PASS ({len(rows)} rows in sync)")
        return 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")
    print(f"feature dashboard: GENERATED {output_path} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
