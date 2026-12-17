"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { loadSchema, validateContract } = require("../contracts.cjs");

const root = path.resolve(__dirname, "../../..");
const fixtures = JSON.parse(fs.readFileSync(path.join(root, "contracts/examples/contracts-v1.json"), "utf8"));

test("each shared fixture has a schema definition and passes runtime invariants", () => {
  const definitions = loadSchema().$defs;
  assert.deepEqual(Object.keys(fixtures).sort(), Object.keys(definitions).sort());
  for (const [kind, value] of Object.entries(fixtures)) {
    assert.deepEqual(validateContract(kind, value), [], `${kind} fixture should pass`);
  }
});

test("timeline references declared tracks and uses positive frame ranges", () => {
  const timeline = structuredClone(fixtures.TimelineIR);
  timeline.clips[0].track_id = "missing-track";
  timeline.clips[0].end_frame = 0;
  const errors = validateContract("TimelineIR", timeline);
  assert.ok(errors.some((error) => error.includes("undeclared track")));
  assert.ok(errors.some((error) => error.includes("non-positive frame range")));
});

test("recipe safety policies cannot be disabled", () => {
  const recipe = structuredClone(fixtures.EditingRecipe);
  recipe.policies.approval_required = false;
  assert.ok(validateContract("EditingRecipe", recipe).some((error) => error.includes("require approval")));
});

test("audio selection keeps transcription and output targets separate", () => {
  const selection = structuredClone(fixtures.AudioSelection);
  assert.deepEqual(selection.transcribe_global_stream_indexes, [1]);
  assert.deepEqual(selection.output_global_stream_indexes, [2]);
  assert.deepEqual(validateContract("AudioSelection", selection), []);
});

test("asset paths cannot be absolute or escape the workspace", () => {
  assert.ok(validateContract("MediaAsset", { ...fixtures.MediaAsset, relative_path: "C:/private/file.mov" }).length > 0);
  assert.ok(validateContract("MediaAsset", { ...fixtures.MediaAsset, relative_path: "../../private/file.mov" }).length > 0);
});

test("approval record digest is recomputed from the canonical binding", () => {
  const record = structuredClone(fixtures.ApprovalRecord);
  assert.deepEqual(validateContract("ApprovalRecord", record), []);
  record.binding.plan_id = "plan-forged";
  assert.ok(validateContract("ApprovalRecord", record).some((error) => error.includes("binding_digest")));
});

test("approval record approved_at must be an RFC 3339 date-time", () => {
  for (const approvedAt of ["2026-12-02", "2026-02-30T00:00:00Z", "yesterday"]) {
    const record = { ...structuredClone(fixtures.ApprovalRecord), approved_at: approvedAt };
    assert.ok(validateContract("ApprovalRecord", record).some((error) => error.includes("approved_at")), approvedAt);
  }
});

test("approval record approved_at follows the shared date-time vectors", () => {
  const { vectors } = JSON.parse(fs.readFileSync(path.join(root, "contracts/examples/approved-at-date-time-vectors.json"), "utf8"));
  const pattern = new RegExp(loadSchema().$defs.ApprovalRecord.properties.approved_at.pattern);
  for (const vector of vectors) {
    const record = { ...structuredClone(fixtures.ApprovalRecord), approved_at: vector.value };
    const rejected = validateContract("ApprovalRecord", record).some((error) => error.includes("approved_at"));
    assert.equal(rejected, !vector.valid, `${vector.value} (${vector.note})`);
    assert.equal(pattern.test(vector.value), vector.valid || vector.calendar_only === true, `schema pattern: ${vector.value}`);
  }
});
