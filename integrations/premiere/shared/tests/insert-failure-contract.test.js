"use strict";

// Regression tests for failures after the host write started. A failure after
// the clip was inserted must not claim the timeline is clean unless the host
// recorded a rollback or a readback; otherwise residual_mutation is "unknown".

const assert = require("node:assert/strict");
const test = require("node:test");

const { normalizeInsertFailure, runInsertionFlow } = require("../host-operation-contract");
const { ApprovalLedger } = require("../approval-binding");

function fixtureAdapters(premiereOverrides = {}) {
  return {
    paths: {
      getExternalRoot: async () => ({ id: "fixture-workspace" }),
      resolveExternalAssetPath: async (value) => `/fixture/${value}`,
      resolvePluginAssetPath: async (value) => `/plugin/${value}`,
      fingerprintInput: async () => `sha256:${"0".repeat(64)}`
    },
    premiere: {
      getActiveTarget: async () => ({ project_id: "project-fixture", sequence_id: "sequence-fixture" }),
      preflight: async () => ({ ok: true, checks: [{ name: "track-clear", ok: true }] }),
      insertMedia: async () => ({ operation: { status: "success", stages: [] }, playerPosition: 0 }),
      insertMogrt: async () => ({ operation: { status: "success", stages: [] }, playerPosition: 0 }),
      insertAudio: async () => null,
      ...premiereOverrides
    }
  };
}

// Runs the flow once to get the binding, then again with a ledger-issued approval.
async function runApproved(premiereOverrides, { assetKind = "media" } = {}) {
  const request = {
    ...fixtureAdapters(premiereOverrides),
    planId: "plan-fixture",
    assetPath: "fixture/asset.bin",
    assetKind,
    durationSeconds: 2,
    videoTrackIndex: 1
  };
  const pending = await runInsertionFlow(request);
  assert.equal(pending.status, "awaiting_approval");
  const approvalLedger = new ApprovalLedger();
  return runInsertionFlow({ ...request, approvalLedger, approvalRecord: approvalLedger.issue(pending.approval_request.binding) });
}

function insertedThenFailed(extra = {}) {
  return {
    status: "failed",
    stages: [
      { stage: "insert", ok: true, code: "INSERTED", message: "inserted" },
      { stage: "duration", ok: false, code: "DURATION_FAILED", message: "duration update failed", ...(extra.failedStage || {}) }
    ],
    ...(extra.operation || {})
  };
}

test("a duration failure after a confirmed insert with no rollback record reports unknown", async () => {
  const result = await runApproved({ insertMedia: async () => ({ operation: insertedThenFailed() }) });
  assert.equal(result.status, "failed");
  assert.equal(result.stage, "insert");
  assert.equal(result.inserted, true);
  assert.equal(result.residual_mutation, "unknown");
  assert.deepEqual(result.rollback, { status: "unavailable", residual_mutation: "unknown" });
  assert.equal(result.user_action_required, true);
  assert.equal(result.source_mutations, 0);
  const stage = result.stages.at(-1);
  assert.equal(stage.code, "DURATION_FAILED");
  assert.equal(stage.residual_mutation, "unknown");
  assert.equal(stage.inserted, true);
});

test("a legacy not_needed/none rollback default after an insert is not trusted", async () => {
  const operation = insertedThenFailed({ operation: { rollback: { status: "not_needed", residual_mutation: "none" } } });
  const result = await runApproved({ insertMedia: async () => ({ operation }) });
  assert.equal(result.residual_mutation, "unknown");
  assert.deepEqual(result.rollback, { status: "unavailable", residual_mutation: "unknown" });
});

for (const residual of ["present", "none", "unknown"]) {
  test(`a recorded ${residual} readback after an insert is kept with its diagnostic for media and MOGRT`, async () => {
    const diagnostic = residual === "none" ? "readback found no residual clip" : "inspect the timeline before retrying";
    for (const assetKind of ["media", "mogrt"]) {
      const operation = insertedThenFailed({
        // A "none" claim carries explicit readback evidence; the other states need none.
        operation: {
          rollback: { status: "unavailable", residual_mutation: residual, ...(residual === "none" ? { readback: "absent" } : {}) },
          residual_mutation: residual,
          source_mutations: 0
        },
        failedStage: { details: { diagnostic } }
      });
      const method = assetKind === "media" ? "insertMedia" : "insertMogrt";
      const result = await runApproved({ [method]: async () => ({ operation }) }, { assetKind });
      assert.equal(result.status, "failed");
      assert.equal(result.residual_mutation, residual);
      assert.equal(result.rollback.status, "unavailable");
      assert.equal(result.rollback.residual_mutation, residual);
      assert.equal(result.user_action_required, residual !== "none");
      assert.equal(result.diagnostic, diagnostic);
      assert.equal(result.stages.at(-1).diagnostic, diagnostic);
    }
  });
}

test("a completed rollback that confirms no residual clip reports none", async () => {
  const operation = insertedThenFailed({ operation: { rollback: { status: "completed", residual_mutation: "none" } } });
  const result = await runApproved({ insertMedia: async () => ({ operation }) });
  assert.equal(result.residual_mutation, "none");
  assert.equal(result.rollback.status, "completed");
  assert.equal(result.user_action_required, false);
});

for (const status of ["failed", "unavailable"]) {
  test(`a ${status} rollback that claims none without readback evidence after an insert reports unknown`, async () => {
    const operation = insertedThenFailed({ operation: { rollback: { status, residual_mutation: "none" }, residual_mutation: "none" } });
    const result = await runApproved({ insertMedia: async () => ({ operation }) });
    assert.equal(result.inserted, true);
    assert.equal(result.residual_mutation, "unknown");
    assert.deepEqual(result.rollback, { status, residual_mutation: "unknown" });
    assert.equal(result.user_action_required, true);
    assert.equal(result.stages.at(-1).user_action_required, true);
  });
}

test("a none claim is also refused when the host threw without saying whether it inserted", () => {
  const value = normalizeInsertFailure({ inserted: null, rollback: { status: "failed", residual_mutation: "none" } });
  assert.equal(value.residual_mutation, "unknown");
  const evidenced = normalizeInsertFailure({ inserted: null, rollback: { status: "failed", residual_mutation: "none", readback: "absent" } });
  assert.equal(evidenced.residual_mutation, "none");
});

test("an unrecognized residual value after an insert becomes unknown", async () => {
  const operation = insertedThenFailed({ operation: { rollback: { status: "failed", residual_mutation: "gone" } } });
  const result = await runApproved({ insertMedia: async () => ({ operation }) });
  assert.equal(result.residual_mutation, "unknown");
  assert.deepEqual(result.rollback, { status: "failed", residual_mutation: "unknown" });
});

test("a host that throws without saying whether it inserted reports unknown", async () => {
  const result = await runApproved({ insertMedia: async () => { throw new Error("host transaction failed"); } });
  assert.equal(result.inserted, null);
  assert.equal(result.residual_mutation, "unknown");
  assert.deepEqual(result.rollback, { status: "unavailable", residual_mutation: "unknown" });
  assert.equal(result.user_action_required, true);
});

test("a failed operation without insert evidence or an explicit inserted flag reports unknown", async () => {
  const result = await runApproved({ insertMedia: async () => ({ operation: { status: "failed", stages: [] } }) });
  assert.equal(result.inserted, null);
  assert.equal(result.residual_mutation, "unknown");
});

test("only an explicit inserted=false lets a failure claim no residual mutation", async () => {
  const operation = { status: "failed", inserted: false, stages: [{ stage: "import", ok: false, code: "IMPORT_FAILED", message: "import failed" }] };
  const result = await runApproved({ insertMedia: async () => ({ operation }) });
  assert.equal(result.inserted, false);
  assert.equal(result.residual_mutation, "none");
  assert.deepEqual(result.rollback, { status: "not_needed", residual_mutation: "none" });
  assert.equal(result.user_action_required, false);
});

test("diagnostics are sanitized before they reach the result", async () => {
  const nativePath = ["", "Users", "fixture-home", "clip.bin"].join("/");
  const operation = insertedThenFailed({ failedStage: { details: { diagnostic: `check ${nativePath}` } } });
  const result = await runApproved({ insertMedia: async () => ({ operation }) });
  assert.equal(result.diagnostic, "check [native path omitted]");
});

test("a preflight failure never reaches the host and keeps the timeline state at none", async () => {
  let calls = 0;
  const value = fixtureAdapters({
    preflight: async () => ({ ok: false, checks: [{ name: "track-clear", ok: false }] }),
    insertMedia: async () => { calls += 1; }
  });
  const result = await runInsertionFlow({ ...value, assetPath: "fixture/asset.bin", assetKind: "media", durationSeconds: 2 });
  assert.equal(result.status, "failed");
  assert.equal(result.stage, "preflight");
  assert.equal(result.residual_mutation, "none");
  assert.deepEqual(result.rollback, { status: "not_needed", residual_mutation: "none" });
  assert.equal(calls, 0);
});

test("normalizeInsertFailure rejects malformed counts and rollback records", () => {
  const value = normalizeInsertFailure({ inserted: true, rollback: ["not", "a", "record"], sourceMutations: -3 });
  assert.deepEqual(value.rollback, { status: "unavailable", residual_mutation: "unknown" });
  assert.equal(value.source_mutations, 0);
  assert.equal(value.diagnostic, null);
  const notInserted = normalizeInsertFailure({ inserted: false, rollback: { status: "not_needed", residual_mutation: "present" } });
  assert.deepEqual(notInserted.rollback, { status: "unavailable", residual_mutation: "present" });
});
