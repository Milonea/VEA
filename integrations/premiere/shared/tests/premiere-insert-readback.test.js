"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const { ApprovalLedger } = require("../approval-binding");
const { applyDurationAfterInsert, inspectInsertedTrackItem, runInsertionFlow } = require("../host-operation-contract");
const { mutableTrackItem, tickTime } = require("./premiere-fakes");

test("inspectInsertedTrackItem preserves large TickTime integers exactly", async () => {
  const start = 1_000_000_000_000_001n;
  const end = 1_000_000_000_000_101n;
  const item = mutableTrackItem(start, end);
  const result = await inspectInsertedTrackItem({
    trackItem: item,
    expectedStartTime: tickTime(start),
    expectedEndTime: tickTime(end)
  });

  assert.equal(result.ok, true);
  assert.equal(result.readback.actual_start_ticks, String(start));
  assert.equal(result.readback.actual_end_ticks, String(end));
  assert.equal(result.residual_mutation, "none");
  assert.equal(result.user_action_required, false);
});

test("inspectInsertedTrackItem accepts only deltas inside the explicit tick tolerance", async () => {
  const item = mutableTrackItem(1_002n, 1_998n);
  const result = await inspectInsertedTrackItem({
    trackItem: item,
    expectedStartTime: tickTime(1_000n),
    expectedEndTime: tickTime(2_000n),
    toleranceTicks: 2
  });
  assert.equal(result.ok, true);
  assert.equal(result.readback.start_delta_ticks, "2");
  assert.equal(result.readback.end_delta_ticks, "-2");

  item.setStartTicks(1_003n);
  const mismatch = await inspectInsertedTrackItem({
    trackItem: item,
    expectedStartTime: tickTime(1_000n),
    expectedEndTime: tickTime(2_000n),
    toleranceTicks: 2
  });
  assert.equal(mismatch.ok, false);
  assert.equal(mismatch.readback.status, "mismatch");
  assert.equal(mismatch.residual_mutation, "present");
  assert.equal(mismatch.user_action_required, true);
});

test("an unreadable track-item time is unknown and requests user inspection", async () => {
  const item = {
    getStartTime: async () => tickTime(0n),
    getEndTime: async () => { throw new Error("synthetic host readback error"); }
  };
  const result = await inspectInsertedTrackItem({
    trackItem: item,
    expectedStartTime: tickTime(0n),
    expectedEndTime: tickTime(1_000n)
  });

  assert.equal(result.ok, false);
  assert.equal(result.readback.status, "unavailable");
  assert.equal(result.residual_mutation, "unknown");
  assert.equal(result.user_action_required, true);
});

test("applyDurationAfterInsert writes the requested end and reads start and end back", async () => {
  const item = mutableTrackItem(100n, 200n);
  const expectedEndTime = tickTime(500n);
  const result = await applyDurationAfterInsert({
    trackItem: item,
    expectedStartTime: tickTime(100n),
    expectedEndTime,
    setDuration: async (target, endTime, options) => {
      assert.equal(target, item);
      assert.equal(endTime, expectedEndTime);
      assert.equal(options.label, "synthetic duration");
      item.setEndTicks(endTime.ticks);
      return true;
    },
    label: "synthetic duration"
  });

  assert.equal(result.ok, true);
  assert.equal(result.duration_write_status, "applied");
  assert.equal(result.readback.actual_start_ticks, "100");
  assert.equal(result.readback.actual_end_ticks, "500");
});

test("a matching readback is authoritative when the host rejects the write", async () => {
  const item = mutableTrackItem(100n, 500n);
  const result = await applyDurationAfterInsert({
    trackItem: item,
    expectedStartTime: tickTime(100n),
    expectedEndTime: tickTime(500n),
    setDuration: async () => false
  });

  assert.equal(result.ok, true);
  assert.equal(result.duration_write_status, "rejected");
  assert.equal(result.residual_mutation, "none");
});

test("a write that throws after taking effect is verified by the final readback", async () => {
  const item = mutableTrackItem(100n, 200n);
  const result = await applyDurationAfterInsert({
    trackItem: item,
    expectedStartTime: tickTime(100n),
    expectedEndTime: tickTime(500n),
    setDuration: async () => {
      item.setEndTicks(500n);
      throw new Error("synthetic host rejected after applying");
    }
  });

  assert.equal(result.ok, true);
  assert.equal(result.duration_write_status, "threw");
  assert.equal(result.readback.actual_end_ticks, "500");
});

test("invalid expected ranges and tolerances are rejected before calling the duration writer", async () => {
  const invalidInputs = [
    { expectedStartTime: tickTime(100n), expectedEndTime: tickTime(99n), toleranceTicks: 0 },
    { expectedStartTime: tickTime(100n), expectedEndTime: tickTime(500n), toleranceTicks: -1 }
  ];

  for (const input of invalidInputs) {
    let writeCalls = 0;
    await assert.rejects(
      applyDurationAfterInsert({
        trackItem: mutableTrackItem(100n, 200n),
        ...input,
        setDuration: async () => { writeCalls += 1; return true; }
      }),
      (error) => {
        assert.equal(error.code, "DURATION_RANGE_INVALID");
        assert.equal(error.details.duration_write_status, "not_attempted");
        assert.equal(error.rollback.status, "unavailable");
        assert.equal(error.rollback.readback, "unavailable");
        assert.equal(error.residual_mutation, "unknown");
        assert.equal(error.details.user_action_required, true);
        return true;
      }
    );
    assert.equal(writeCalls, 0);
  }
});

test("a failed duration write with a mismatched readback reports residual mutation", async () => {
  const item = mutableTrackItem(100n, 200n);
  await assert.rejects(
    applyDurationAfterInsert({
      trackItem: item,
      expectedStartTime: tickTime(100n),
      expectedEndTime: tickTime(500n),
      setDuration: async () => false
    }),
    (error) => {
      assert.equal(error.code, "DURATION_APPLY_FAILED");
      assert.equal(error.inserted, true);
      assert.equal(error.rollback.status, "unavailable");
      assert.equal(error.rollback.readback, "mismatch");
      assert.equal(error.residual_mutation, "present");
      assert.equal(error.details.user_action_required, true);
      return true;
    }
  );
});

test("a duration readback failure passes through the insertion contract as fail-closed", async () => {
  const item = mutableTrackItem(0n, 1n);
  const adapters = {
    paths: {
      getExternalRoot: async () => ({ id: "synthetic-root" }),
      resolvePluginAssetPath: async (value) => `/synthetic/${value}`,
      fingerprintInput: async () => `sha256:${"0".repeat(64)}`
    },
    premiere: {
      getActiveTarget: async () => ({ project_id: "synthetic-project", sequence_id: "synthetic-sequence" }),
      preflight: async () => ({ ok: true, checks: [{ name: "synthetic-clear", ok: true }] }),
      insertMedia: async () => applyDurationAfterInsert({
        trackItem: item,
        expectedStartTime: tickTime(0n),
        expectedEndTime: tickTime(2n),
        setDuration: async () => false
      }),
      insertMogrt: async () => null,
      insertAudio: async () => null
    }
  };
  const request = {
    ...adapters,
    planId: "synthetic-plan",
    assetPath: "asset.bin",
    assetKind: "media",
    durationSeconds: 1,
    videoTrackIndex: 0
  };
  const pending = await runInsertionFlow(request);
  const approvalLedger = new ApprovalLedger();
  const result = await runInsertionFlow({
    ...request,
    approvalLedger,
    approvalRecord: approvalLedger.issue(pending.approval_request.binding)
  });

  assert.equal(result.status, "failed");
  assert.equal(result.inserted, true);
  assert.equal(result.rollback.status, "unavailable");
  assert.equal(result.residual_mutation, "present");
  assert.equal(result.rollback.readback, "mismatch");
  assert.equal(result.user_action_required, true);
});
