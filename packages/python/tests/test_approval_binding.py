from __future__ import annotations

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = PACKAGE_ROOT.parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

from vea_contracts import (  # noqa: E402
    ContractValidationError,
    approval_binding_digest,
    canonical_json,
    create_approval_record,
    sha256_fingerprint,
    verify_approval_record,
)


def synthetic_binding() -> dict[str, str]:
    return {
        "plan_id": "plan-fixture",
        "project_id": "project-fixture",
        "sequence_id": "sequence-main",
        "input_fingerprint": sha256_fingerprint([{"role": "video", "fingerprint": "synthetic-title-v1"}]),
        "operation_fingerprint": sha256_fingerprint({"asset_kind": "media", "duration_seconds": 2, "video_track_index": 1}),
    }


class ApprovalBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        fixtures = json.loads((REPOSITORY_ROOT / "contracts" / "examples" / "contracts-v1.json").read_text(encoding="utf-8"))
        cls.fixture_binding = fixtures["ApprovalBinding"]
        cls.fixture_record = fixtures["ApprovalRecord"]

    def test_fixture_digest_is_the_shared_canonical_form(self) -> None:
        expected = "sha256:" + hashlib.sha256(
            '{"input_fingerprint":"%s","operation_fingerprint":"%s","plan_id":"plan-sample","project_id":"project-sample","sequence_id":"sequence-main"}'
            .encode("utf-8")
            % (self.fixture_binding["input_fingerprint"].encode(), self.fixture_binding["operation_fingerprint"].encode())
        ).hexdigest()
        self.assertEqual(approval_binding_digest(self.fixture_binding), expected)
        self.assertEqual(self.fixture_record["binding_digest"], expected)

    def test_canonical_json_sorts_keys_and_keeps_unicode(self) -> None:
        self.assertEqual(canonical_json({"b": 1, "a": ["편집", None]}), '{"a":["편집",null],"b":1}')

    def test_unchanged_binding_passes(self) -> None:
        record = create_approval_record(synthetic_binding(), approved_at="2026-12-02T00:00:00Z")
        check = verify_approval_record(record, synthetic_binding())
        self.assertTrue(check.ok)
        self.assertEqual(check.code, "APPROVAL_VERIFIED")
        self.assertFalse(check.reapproval_required)

    def test_each_changed_element_requires_reapproval(self) -> None:
        changes = {
            "plan_id": ("plan_id", "plan-fixture-revised"),
            "project": ("project_id", "project-other"),
            "sequence": ("sequence_id", "sequence-other"),
            "input": ("input_fingerprint", sha256_fingerprint("synthetic-title-v2")),
            "operation": ("operation_fingerprint", sha256_fingerprint({"duration_seconds": 3})),
        }
        expected_field = {"plan_id": "plan_id", "project": "target", "sequence": "target", "input": "input_fingerprint", "operation": "operation_fingerprint"}
        record = create_approval_record(synthetic_binding())
        for label, (key, value) in changes.items():
            with self.subTest(change=label):
                current = dict(synthetic_binding(), **{key: value})
                check = verify_approval_record(record, current)
                self.assertFalse(check.ok)
                self.assertEqual(check.code, "APPROVAL_STALE")
                self.assertEqual(check.changed_fields, [expected_field[label]])
                self.assertTrue(check.reapproval_required)

    def test_tampered_or_forged_records_are_rejected(self) -> None:
        genuine = create_approval_record(synthetic_binding())
        cases = {
            "binding edited": ("APPROVAL_RECORD_TAMPERED", lambda record: record["binding"].update(sequence_id="sequence-other")),
            "digest replaced": ("APPROVAL_RECORD_TAMPERED", lambda record: record.update(binding_digest="sha256:" + "f" * 64)),
            "digest malformed": ("APPROVAL_RECORD_INVALID", lambda record: record.update(binding_digest="approved")),
            "extra field": ("APPROVAL_RECORD_INVALID", lambda record: record.update(approved=True)),
            "missing binding field": ("APPROVAL_RECORD_INVALID", lambda record: record["binding"].pop("input_fingerprint")),
            "schema version": ("APPROVAL_RECORD_INVALID", lambda record: record.update(schema_version=2)),
        }
        for label, (code, tamper) in cases.items():
            with self.subTest(case=label):
                record = copy.deepcopy(genuine)
                tamper(record)
                check = verify_approval_record(record, synthetic_binding())
                self.assertFalse(check.ok)
                self.assertEqual(check.code, code)
        for value in (True, "approved", [], None):
            with self.subTest(case=repr(value)):
                self.assertEqual(verify_approval_record(value, synthetic_binding()).code, "APPROVAL_RECORD_INVALID")

    def test_self_consistent_record_for_other_conditions_is_stale(self) -> None:
        forged = create_approval_record(dict(synthetic_binding(), operation_fingerprint="sha256:" + "a" * 64))
        self.assertEqual(verify_approval_record(forged, synthetic_binding()).code, "APPROVAL_STALE")

    def test_invalid_current_binding_is_not_accepted(self) -> None:
        record = create_approval_record(synthetic_binding())
        with self.assertRaises(ContractValidationError):
            verify_approval_record(record, dict(synthetic_binding(), input_fingerprint="not-a-hash"))


if __name__ == "__main__":
    unittest.main()
