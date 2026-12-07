from __future__ import annotations

import copy
import hashlib
import json
import re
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
    is_date_time,
    load_schema,
    sha256_fingerprint,
    validate_contract,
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


def issue(binding: dict[str, str], store: dict[str, str], approval_id: str = "apr-1") -> dict:
    """Synthetic trusted UI: issue a record and register it in the verifier-side store."""
    record = create_approval_record(binding, approval_id, approved_at="2026-12-02T00:00:00Z")
    store[approval_id] = record["binding_digest"]
    return record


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
        store: dict[str, str] = {}
        record = issue(synthetic_binding(), store)
        check = verify_approval_record(record, synthetic_binding(), store)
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
        store: dict[str, str] = {}
        record = issue(synthetic_binding(), store)
        for label, (key, value) in changes.items():
            with self.subTest(change=label):
                current = dict(synthetic_binding(), **{key: value})
                check = verify_approval_record(record, current, store)
                self.assertFalse(check.ok)
                self.assertEqual(check.code, "APPROVAL_STALE")
                self.assertEqual(check.changed_fields, [expected_field[label]])
                self.assertTrue(check.reapproval_required)

    def test_tampered_or_forged_records_are_rejected(self) -> None:
        store: dict[str, str] = {}
        genuine = issue(synthetic_binding(), store)
        cases = {
            "binding edited": ("APPROVAL_RECORD_TAMPERED", lambda record: record["binding"].update(sequence_id="sequence-other")),
            "digest replaced": ("APPROVAL_RECORD_TAMPERED", lambda record: record.update(binding_digest="sha256:" + "f" * 64)),
            "digest malformed": ("APPROVAL_RECORD_INVALID", lambda record: record.update(binding_digest="approved")),
            "extra field": ("APPROVAL_RECORD_INVALID", lambda record: record.update(approved=True)),
            "missing binding field": ("APPROVAL_RECORD_INVALID", lambda record: record["binding"].pop("input_fingerprint")),
            "schema version": ("APPROVAL_RECORD_INVALID", lambda record: record.update(schema_version=2)),
            "approval id removed": ("APPROVAL_RECORD_INVALID", lambda record: record.pop("approval_id")),
            "approved_at not a date-time": ("APPROVAL_RECORD_INVALID", lambda record: record.update(approved_at="yesterday")),
            "approved_at impossible date": ("APPROVAL_RECORD_INVALID", lambda record: record.update(approved_at="2026-02-30T00:00:00Z")),
            "approval id swapped": ("APPROVAL_NOT_ISSUED", lambda record: record.update(approval_id="apr-forged")),
        }
        for label, (code, tamper) in cases.items():
            with self.subTest(case=label):
                record = copy.deepcopy(genuine)
                tamper(record)
                check = verify_approval_record(record, synthetic_binding(), store)
                self.assertFalse(check.ok)
                self.assertEqual(check.code, code)
        for value in (True, "approved", [], None):
            with self.subTest(case=repr(value)):
                self.assertEqual(verify_approval_record(value, synthetic_binding(), store).code, "APPROVAL_RECORD_INVALID")

    def test_self_consistent_record_not_in_the_store_is_rejected(self) -> None:
        store: dict[str, str] = {}
        forged = create_approval_record(synthetic_binding(), "apr-forged")
        self.assertEqual(verify_approval_record(forged, synthetic_binding(), store).code, "APPROVAL_NOT_ISSUED")
        self.assertEqual(verify_approval_record(forged, synthetic_binding(), None).code, "APPROVAL_PROVENANCE_UNAVAILABLE")

    def test_issued_id_cannot_be_reused_for_other_conditions(self) -> None:
        store: dict[str, str] = {}
        genuine = issue(dict(synthetic_binding(), operation_fingerprint="sha256:" + "a" * 64), store)
        forged = create_approval_record(synthetic_binding(), genuine["approval_id"])
        self.assertEqual(verify_approval_record(forged, synthetic_binding(), store).code, "APPROVAL_NOT_ISSUED")

    def test_approved_at_is_an_rfc3339_date_time(self) -> None:
        self.assertTrue(is_date_time("2026-12-02T09:00:00Z"))
        self.assertTrue(is_date_time("2026-12-02T09:00:00.250+09:00"))
        for value in ("2026-12-02", "2026-12-02 09:00:00Z", "2026-02-29T00:00:00Z", "2026-12-02T24:00:00Z", 1):
            with self.subTest(value=value):
                self.assertFalse(is_date_time(value))
        record = dict(self.fixture_record, approved_at="2026-02-30T00:00:00Z")
        with self.assertRaises(ContractValidationError):
            validate_contract("ApprovalRecord", record)

    def test_approved_at_follows_the_shared_date_time_vectors(self) -> None:
        vector_path = REPOSITORY_ROOT / "contracts" / "examples" / "approved-at-date-time-vectors.json"
        vectors = json.loads(vector_path.read_text(encoding="utf-8"))["vectors"]
        self.assertGreaterEqual(len(vectors), 20)
        pattern = re.compile(load_schema()["$defs"]["ApprovalRecord"]["properties"]["approved_at"]["pattern"])
        for vector in vectors:
            with self.subTest(value=vector["value"], note=vector["note"]):
                self.assertEqual(is_date_time(vector["value"]), vector["valid"])
                self.assertEqual(bool(pattern.search(vector["value"])), vector["valid"] or vector.get("calendar_only", False))
                record = dict(self.fixture_record, approved_at=vector["value"])
                if vector["valid"]:
                    validate_contract("ApprovalRecord", record)
                else:
                    with self.assertRaises(ContractValidationError):
                        validate_contract("ApprovalRecord", record)

    def test_invalid_current_binding_is_not_accepted(self) -> None:
        store: dict[str, str] = {}
        record = issue(synthetic_binding(), store)
        with self.assertRaises(ContractValidationError):
            verify_approval_record(record, dict(synthetic_binding(), input_fingerprint="not-a-hash"), store)


if __name__ == "__main__":
    unittest.main()
