from __future__ import annotations

import importlib.util
import tempfile
import unittest
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
GENERATOR_PATH = ROOT / "tools" / "generate_feature_dashboard.py"


def _load_generator_module():
    spec = importlib.util.spec_from_file_location("generate_feature_dashboard", GENERATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Register in sys.modules before exec_module so @dataclass resolves annotations cleanly.
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


dashboard = _load_generator_module()


class FeatureDashboardParsingTests(unittest.TestCase):
    def test_parses_canonical_feature_support_matrix_row_count_and_statuses(self) -> None:
        matrix_path = ROOT / "docs" / "FEATURE_SUPPORT_MATRIX.md"
        rows = dashboard.parse_feature_matrix(matrix_path.read_text(encoding="utf-8"))

        self.assertEqual(len(rows), 21)
        self.assertEqual(rows[0].index, 1)
        self.assertEqual(rows[-1].index, 21)

        counts = Counter(row.status_key for row in rows)
        self.assertEqual(
            counts,
            Counter(
                {
                    "implemented": 7,
                    "migrated": 6,
                    "pending_host": 5,
                    "not_implemented": 2,
                    "out_of_scope": 1,
                }
            ),
        )
        self.assertEqual(counts["unclassified"], 0)

    def test_unknown_status_is_classified_as_unclassified(self) -> None:
        sample = """# 테스트 표

| 기능 | 현재 상태 | 검증 근거 / 남은 작업 |
| --- | --- | --- |
| 실험적 기능 A | 실험 단계 | 별도 확인 필요 |
| 미정 기능 B | TBD | 초안 없음 |
| 호스트 대기 기능 C | 코드 이전, host 검증 대기 | 실기기 필요 |
"""
        rows = dashboard.parse_feature_matrix(sample)
        self.assertEqual(len(rows), 3)

        self.assertEqual((rows[0].status_key, rows[0].status_label), ("unclassified", "미분류"))
        self.assertEqual(rows[0].raw_status, "실험 단계")

        self.assertEqual((rows[1].status_key, rows[1].status_label), ("unclassified", "미분류"))
        self.assertEqual(rows[1].raw_status, "TBD")

        self.assertEqual((rows[2].status_key, rows[2].status_label), ("pending_host", "호스트 검증 대기"))

    def test_empty_cells_and_short_rows_are_handled_gracefully(self) -> None:
        sample = """# 빈 칸 테스트

| 기능 | 현재 상태 | 검증 근거 / 남은 작업 |
| --- | --- | --- |
| 상태가 빈 기능 |  | 근거만 있음 |
| 근거가 빈 기능 | 구현 |  |
|  |  |  |
| 열이 부족한 기능 | 미구현 |
| 파이프\\|포함 기능 | 코드 이전 | 이스케이프\\|확인 |
"""
        rows = dashboard.parse_feature_matrix(sample)
        self.assertEqual(len(rows), 5)

        self.assertEqual(rows[0].feature, "상태가 빈 기능")
        self.assertEqual(rows[0].raw_status, "")
        self.assertEqual((rows[0].status_key, rows[0].status_label), ("unclassified", "미분류"))
        self.assertEqual(rows[0].evidence, "근거만 있음")

        self.assertEqual(rows[1].feature, "근거가 빈 기능")
        self.assertEqual((rows[1].status_key, rows[1].status_label), ("implemented", "구현됨"))
        self.assertEqual(rows[1].evidence, "")

        self.assertEqual(rows[2].feature, "")
        self.assertEqual(rows[2].raw_status, "")
        self.assertEqual((rows[2].status_key, rows[2].status_label), ("unclassified", "미분류"))
        self.assertEqual(rows[2].evidence, "")

        self.assertEqual(rows[3].feature, "열이 부족한 기능")
        self.assertEqual((rows[3].status_key, rows[3].status_label), ("not_implemented", "미구현 / 미이전"))
        self.assertEqual(rows[3].evidence, "")

        self.assertEqual(rows[4].feature, "파이프|포함 기능")
        self.assertEqual(rows[4].evidence, "이스케이프|확인")

    def test_rendered_html_includes_legend_filters_badges_and_escapes_untrusted_input(self) -> None:
        sample = """# 보안 및 렌더링 테스트

| 기능 | 현재 상태 | 검증 근거 / 남은 작업 |
| --- | --- | --- |
| `<script>alert(1)</script>` | 알 수 없는 상태 | [위험 링크](javascript:alert(1)) 및 [안전 링크](INTEGRATION_TEST_CHECKLIST.md) |
| Premiere 실기 | Pending host validation | 체크리스트 필요 |
"""
        rows = dashboard.parse_feature_matrix(sample)
        rendered = dashboard.render_dashboard_html(rows)

        self.assertIn("CI 통과 ≠ 실기기 검증", rendered)
        self.assertIn("호스트 검증 대기만 보기 (1)", rendered)
        self.assertIn("미분류 (1)", rendered)
        self.assertIn('data-status="unclassified"', rendered)
        self.assertIn('data-status="pending_host"', rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertNotIn('href="javascript:alert(1)"', rendered)
        self.assertIn('href="INTEGRATION_TEST_CHECKLIST.md"', rendered)
        self.assertNotIn("<script src=", rendered)
        self.assertNotIn('rel="stylesheet"', rendered)

    def test_committed_dashboard_html_is_in_sync_with_canonical_markdown(self) -> None:
        exit_code = dashboard.main(["--check"])
        self.assertEqual(exit_code, 0)

    def test_cli_check_detects_stale_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            md_path = tmp_dir / "matrix.md"
            html_path = tmp_dir / "dashboard.html"
            md_path.write_text(
                "| 기능 | 현재 상태 | 검증 근거 / 남은 작업 |\n| --- | --- | --- |\n| 기능 A | 구현 | 통과 |\n",
                encoding="utf-8",
            )
            self.assertEqual(dashboard.main(["--input", str(md_path), "--output", str(html_path)]), 0)
            self.assertEqual(dashboard.main(["--input", str(md_path), "--output", str(html_path), "--check"]), 0)

            html_path.write_text("<html>stale</html>", encoding="utf-8")
            self.assertEqual(dashboard.main(["--input", str(md_path), "--output", str(html_path), "--check"]), 1)


if __name__ == "__main__":
    unittest.main()
