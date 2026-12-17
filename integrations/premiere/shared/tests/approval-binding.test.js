"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const {
  ApprovalLedger,
  approvalBindingDigest,
  canonicalJson,
  createApprovalRecord,
  isDateTime,
  sha256Hex,
  verifyApprovalRecord
} = require("../approval-binding");
const { createExecutionPlan, runInsertionFlow, RESERVED_PREFLIGHT_KEYS } = require("../host-operation-contract");

const FIXTURES = JSON.parse(fs.readFileSync(path.resolve(__dirname, "../../../../contracts/examples/contracts-v1.json"), "utf8"));

function digestOf(text) {
  return `sha256:${crypto.createHash("sha256").update(text, "utf8").digest("hex")}`;
}

// Synthetic host: file contents and the active target can change between calls.
function syntheticHost() {
  const state = {
    files: { "/plugin/media/title.png": "synthetic-title-v1", "/fixture/audio/sting.wav": "synthetic-sting-v1" },
    target: { project_id: "project-fixture", sequence_id: "sequence-main" },
    insertions: 0,
    writes: [],
    onFingerprint: null,
    afterVideo: null
  };
  const paths = {
    getExternalRoot: async () => ({ id: "fixture-workspace" }),
    resolveExternalAssetPath: async (value) => `/fixture/${value}`,
    resolvePluginAssetPath: async (value) => `/plugin/${value}`,
    fingerprintInput: async (resolved) => {
      if (!(resolved in state.files)) throw new Error("synthetic input missing");
      const fingerprint = digestOf(state.files[resolved]);
      if (state.onFingerprint) state.onFingerprint(resolved);
      return fingerprint;
    }
  };
  const premiere = {
    getActiveTarget: async () => ({ ...state.target }),
    preflight: async () => ({ ok: true, checks: [{ name: "track-clear", ok: true }] }),
    insertMedia: async (resolved, track, duration, label, options) => {
      state.insertions += 1;
      state.writes.push({ kind: "video", path: resolved, track, duration, target: options && options.target });
      if (state.afterVideo) state.afterVideo();
      return { operation: { status: "success", stages: [] }, playerPosition: 120 };
    },
    insertAudio: async (resolved, track, position, label, offset, options) => {
      state.insertions += 1;
      state.writes.push({ kind: "audio", path: resolved, track, offset, target: options && options.target });
      return null;
    }
  };
  return { state, paths, premiere, ledger: new ApprovalLedger({ now: () => "2026-12-02T00:00:00Z" }) };
}

function baseRequest(host) {
  return {
    paths: host.paths,
    premiere: host.premiere,
    approvalLedger: host.ledger,
    planId: "plan-fixture",
    feature: "title",
    assetPath: "media/title.png",
    assetKind: "media",
    durationSeconds: 2,
    videoTrackIndex: 1,
    audio: { path: "audio/sting.wav", trackIndex: 0, durationSeconds: 1 }
  };
}

async function approve(host, request) {
  const pending = await runInsertionFlow(request);
  assert.equal(pending.status, "awaiting_approval");
  assert.equal(host.state.insertions, 0);
  return host.ledger.issue(pending.approval_request.binding);
}

test("pure SHA-256 matches node:crypto, including multibyte text", () => {
  for (const text of ["", "abc", "a".repeat(55), "a".repeat(56), "b".repeat(200), "편집 계획 🎬", "\u0000\n\"\\"]) {
    assert.equal(`sha256:${sha256Hex(text)}`, digestOf(text));
  }
});

test("canonical JSON sorts keys and omits whitespace", () => {
  assert.equal(canonicalJson({ b: 1, a: [true, null, "x"], c: { z: "", y: 2.5 } }), '{"a":[true,null,"x"],"b":1,"c":{"y":2.5,"z":""}}');
  assert.throws(() => canonicalJson({ value: Number.NaN }));
});

test("shared ApprovalRecord fixture digest matches the canonical binding", () => {
  const record = FIXTURES.ApprovalRecord;
  assert.equal(approvalBindingDigest(FIXTURES.ApprovalBinding), record.binding_digest);
  assert.equal(digestOf(canonicalJson(record.binding)), record.binding_digest);
  const issuedDigest = (id) => (id === record.approval_id ? record.binding_digest : null);
  assert.equal(verifyApprovalRecord(record, FIXTURES.ApprovalBinding, { issuedDigest }).ok, true);
});

test("unchanged plan, target, inputs and operation pass and mutate once", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const approvalRecord = await approve(host, request);
  const result = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(result.status, "success");
  assert.equal(host.state.insertions, 2);
  const stage = result.stages.find((item) => item.name === "approval");
  assert.equal(stage.code, "APPROVAL_VERIFIED");
  assert.equal(stage.binding_digest, approvalRecord.binding_digest);
  assert.deepEqual(host.state.writes.map((write) => write.target), [host.state.target, host.state.target]);
  assert.deepEqual(host.state.writes.map((write) => write.path), ["/plugin/media/title.png", "/fixture/audio/sting.wav"]);
});

test("dry-run, approval request and apply share the same bound plan", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const dryRun = await runInsertionFlow({ ...request, dryRun: true });
  const pending = await runInsertionFlow(request);
  assert.equal(dryRun.status, "dry_run");
  assert.equal(host.state.insertions, 0);
  assert.deepEqual(dryRun.approval_request, pending.approval_request);

  const approvalRecord = host.ledger.issue(dryRun.approval_request.binding);
  const applied = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(applied.status, "success");
  assert.equal(host.state.insertions, 2);
  assert.equal(applied.stages.find((item) => item.name === "approval").binding_digest, dryRun.approval_request.binding_digest);
});

const CHANGES = [
  ["plan_id", "plan_id", (host, request) => ({ ...request, planId: "plan-fixture-revised" })],
  ["project", "target", (host, request) => { host.state.target.project_id = "project-other"; return request; }],
  ["sequence", "target", (host, request) => { host.state.target.sequence_id = "sequence-other"; return request; }],
  ["video input content", "input_fingerprint", (host, request) => { host.state.files["/plugin/media/title.png"] = "synthetic-title-v2"; return request; }],
  ["audio input content", "input_fingerprint", (host, request) => { host.state.files["/fixture/audio/sting.wav"] = "synthetic-sting-v2"; return request; }],
  ["operation duration", "operation_fingerprint", (host, request) => ({ ...request, durationSeconds: 3 })],
  ["operation track", "operation_fingerprint", (host, request) => ({ ...request, videoTrackIndex: 2 })],
  ["operation preflight config", "operation_fingerprint", (host, request) => ({ ...request, preflightConfig: { collisionPolicy: "overlay" } })]
];

for (const [label, field, mutate] of CHANGES) {
  test(`changed ${label} blocks the mutation and requires re-approval`, async () => {
    const host = syntheticHost();
    const request = baseRequest(host);
    const approvalRecord = await approve(host, request);
    const changedRequest = mutate(host, request);
    const result = await runInsertionFlow({ ...changedRequest, approvalRecord });
    assert.equal(result.status, "awaiting_approval");
    assert.equal(result.stage, "approval");
    assert.equal(result.reapproval_required, true);
    assert.equal(host.state.insertions, 0);
    const stage = result.stages.find((item) => item.name === "approval");
    assert.equal(stage.ok, false);
    assert.equal(stage.code, "APPROVAL_STALE");
    assert.deepEqual(stage.changed_fields, [field]);
    assert.notEqual(result.approval_request.binding_digest, approvalRecord.binding_digest);

    const reapproved = host.ledger.issue(result.approval_request.binding);
    const retried = await runInsertionFlow({ ...changedRequest, approvalRecord: reapproved });
    assert.equal(retried.status, "success");
  });
}

const FORGERIES = [
  ["binding edited without its digest", "APPROVAL_RECORD_TAMPERED", (record) => { record.binding.sequence_id = "sequence-other"; }],
  ["digest replaced", "APPROVAL_RECORD_TAMPERED", (record) => { record.binding_digest = `sha256:${"f".repeat(64)}`; }],
  ["digest malformed", "APPROVAL_RECORD_INVALID", (record) => { record.binding_digest = "approved"; }],
  ["extra field injected", "APPROVAL_RECORD_INVALID", (record) => { record.approved = true; }],
  ["binding field removed", "APPROVAL_RECORD_INVALID", (record) => { delete record.binding.input_fingerprint; }],
  ["unknown schema version", "APPROVAL_RECORD_INVALID", (record) => { record.schema_version = 2; }],
  ["approval id removed", "APPROVAL_RECORD_INVALID", (record) => { delete record.approval_id; }],
  ["approved_at not a date-time", "APPROVAL_RECORD_INVALID", (record) => { record.approved_at = "yesterday"; }],
  ["approved_at impossible date", "APPROVAL_RECORD_INVALID", (record) => { record.approved_at = "2026-02-30T00:00:00Z"; }],
  ["approval id swapped", "APPROVAL_NOT_ISSUED", (record) => { record.approval_id = "apr-forged"; }]
];

for (const [label, code, tamper] of FORGERIES) {
  test(`tampered record (${label}) is rejected without mutation`, async () => {
    const host = syntheticHost();
    const request = baseRequest(host);
    const approvalRecord = await approve(host, request);
    tamper(approvalRecord);
    const result = await runInsertionFlow({ ...request, approvalRecord });
    assert.equal(result.status, "failed");
    assert.equal(result.reapproval_required, true);
    assert.equal(result.stages.find((item) => item.name === "approval").code, code);
    assert.equal(host.state.insertions, 0);
  });
}

test("a self-consistent record the ledger did not issue is rejected, even for the live conditions", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const pending = await runInsertionFlow(request);
  const forged = createApprovalRecord(pending.approval_request.binding, { approvalId: "apr-forged", approvedAt: "2026-12-02T00:00:00Z" });
  const result = await runInsertionFlow({ ...request, approvalRecord: forged });
  assert.equal(result.status, "failed");
  assert.equal(result.reapproval_required, true);
  assert.equal(result.stages.find((item) => item.name === "approval").code, "APPROVAL_NOT_ISSUED");
  const otherLedger = new ApprovalLedger();
  const fromOtherLedger = otherLedger.issue(pending.approval_request.binding);
  const crossLedger = await runInsertionFlow({ ...request, approvalRecord: fromOtherLedger });
  assert.equal(crossLedger.stages.find((item) => item.name === "approval").code, "APPROVAL_NOT_ISSUED");
  assert.equal(host.state.insertions, 0);
});

test("a ledger id issued for other conditions cannot be reused with a recomputed digest", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const genuine = await approve(host, { ...request, durationSeconds: 5 });
  const pending = await runInsertionFlow(request);
  const forged = createApprovalRecord(pending.approval_request.binding, { approvalId: genuine.approval_id });
  const result = await runInsertionFlow({ ...request, approvalRecord: forged });
  assert.equal(result.stages.find((item) => item.name === "approval").code, "APPROVAL_NOT_ISSUED");
  assert.equal(host.state.insertions, 0);
});

test("an approval record is single-use and needs a ledger", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const approvalRecord = await approve(host, request);
  const withoutLedger = await runInsertionFlow({ ...request, approvalLedger: null, approvalRecord });
  assert.equal(withoutLedger.stages.find((item) => item.name === "approval").code, "APPROVAL_PROVENANCE_UNAVAILABLE");
  assert.equal(host.state.insertions, 0);
  assert.equal((await runInsertionFlow({ ...request, approvalRecord })).status, "success");
  const replay = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(replay.status, "failed");
  assert.equal(replay.stages.find((item) => item.name === "approval").code, "APPROVAL_ALREADY_USED");
  assert.equal(host.state.insertions, 2);
});

test("a target switch while inputs are hashed stops the write and requires re-approval", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const approvalRecord = await approve(host, request);
  host.state.onFingerprint = (resolved) => {
    if (resolved === "/plugin/media/title.png") host.state.target = { project_id: "project-fixture", sequence_id: "sequence-other" };
  };
  const result = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(result.status, "awaiting_approval");
  assert.equal(result.reapproval_required, true);
  const stage = result.stages.find((item) => item.name === "approval");
  assert.equal(stage.code, "APPROVAL_STALE");
  assert.deepEqual(stage.changed_fields, ["target"]);
  assert.equal(host.state.insertions, 0);
});

test("an audio input changed after the video write stops the audio write and requires re-approval", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const approvalRecord = await approve(host, request);
  host.state.afterVideo = () => { host.state.files["/fixture/audio/sting.wav"] = "synthetic-sting-v2"; };
  const result = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(result.status, "partial");
  assert.equal(result.reapproval_required, true);
  const stage = result.stages.find((item) => item.name === "audio");
  assert.equal(stage.code, "APPROVAL_STALE");
  assert.deepEqual(stage.changed_fields, ["input_fingerprint"]);
  assert.deepEqual(host.state.writes.map((write) => write.kind), ["video"]);
});

test("a target switch after the video write stops the audio write", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const approvalRecord = await approve(host, request);
  host.state.afterVideo = () => { host.state.target = { project_id: "project-other", sequence_id: "sequence-main" }; };
  const result = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(result.status, "partial");
  assert.deepEqual(result.stages.find((item) => item.name === "audio").changed_fields, ["target"]);
  assert.deepEqual(host.state.writes.map((write) => write.kind), ["video"]);
});

test("the audio write uses the path verified during binding, not a re-resolved one", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const approvalRecord = await approve(host, request);
  host.state.files["/fixture/elsewhere/sting.wav"] = "synthetic-unapproved";
  host.state.afterVideo = () => { host.paths.resolveExternalAssetPath = async (value) => `/fixture/elsewhere/${value.split("/").pop()}`; };
  const result = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(result.status, "success");
  assert.equal(host.state.writes[1].path, "/fixture/audio/sting.wav");
});

const AUDIO_MUTATIONS = [
  ["track during the async video write", (host, audio) => { host.state.afterVideo = () => { audio.trackIndex = 3; }; }],
  ["offset during the async video write", (host, audio) => { host.state.afterVideo = () => { audio.startOffsetFrames = 48; }; }],
  ["track and offset during the audio re-check", (host, audio) => {
    host.state.afterVideo = () => {
      host.state.onFingerprint = (resolved) => {
        if (resolved === "/fixture/audio/sting.wav") { audio.trackIndex = 2; audio.startOffsetFrames = 12; }
      };
    };
  }],
  ["track during preflight", (host, audio) => {
    const preflight = host.premiere.preflight;
    host.premiere.preflight = async (...args) => { audio.trackIndex = 4; return preflight(...args); };
  }]
];

for (const [label, mutate] of AUDIO_MUTATIONS) {
  test(`audio options changed (${label}) never reach the audio write`, async () => {
    const host = syntheticHost();
    const request = baseRequest(host);
    const approvalRecord = await approve(host, { ...request, audio: { ...request.audio } });
    const audio = { ...request.audio };
    mutate(host, audio);
    const result = await runInsertionFlow({ ...request, audio, approvalRecord });
    assert.equal(result.status, "partial");
    assert.equal(result.reapproval_required, true);
    const stage = result.stages.find((item) => item.name === "audio");
    assert.equal(stage.code, "APPROVAL_STALE");
    assert.ok(stage.changed_fields.includes("operation_fingerprint"));
    assert.deepEqual(host.state.writes.map((write) => write.kind), ["video"]);
  });
}

test("preflight and the audio write see the frozen, approved audio options", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const seen = {};
  const preflight = host.premiere.preflight;
  host.premiere.preflight = async (config, ...rest) => {
    seen.preflight = config.audio;
    return preflight(config, ...rest);
  };
  host.premiere.insertAudio = async (resolved, track, position, label, offset) => {
    seen.write = { track, offset };
    host.state.writes.push({ kind: "audio" });
    return null;
  };
  const approvalRecord = await approve(host, request);
  const result = await runInsertionFlow({ ...request, audio: { ...request.audio, startOffsetFrames: undefined }, approvalRecord });
  assert.equal(result.status, "success");
  assert.deepEqual(seen.preflight, { trackIndex: 0, startOffsetFrames: 0 });
  assert.deepEqual(seen.write, { track: 0, offset: 0 });
});

for (const key of ["videoTrackIndex", "audio", "assetKind", "feature", "durationSeconds", "assetPath", "target", "planId", "video_track_index"]) {
  test(`preflightConfig.${key} is rejected instead of overriding the insertion field`, async () => {
    const host = syntheticHost();
    let adapterCalls = 0;
    host.paths.getExternalRoot = async () => { adapterCalls += 1; return { id: "fixture-workspace" }; };
    const preflight = host.premiere.preflight;
    host.premiere.preflight = async (...args) => { adapterCalls += 1; return preflight(...args); };
    const request = { ...baseRequest(host), preflightConfig: { collisionPolicy: "block", [key]: 7 } };
    const result = await runInsertionFlow(request);
    assert.equal(result.status, "failed");
    assert.equal(result.stage, "execution_plan");
    const stage = result.stages.find((item) => item.name === "execution_plan");
    assert.equal(stage.code, "PREFLIGHT_CONFIG_CONFLICT");
    assert.deepEqual(stage.conflicts, [key]);
    assert.equal(adapterCalls, 0);
    assert.equal(host.state.insertions, 0);
  });
}

test("every reserved preflight key is rejected by createExecutionPlan", () => {
  for (const key of RESERVED_PREFLIGHT_KEYS) {
    assert.throws(() => createExecutionPlan({ assetPath: "a", preflightConfig: { [key]: 1 } }), (error) => error.code === "PREFLIGHT_CONFIG_CONFLICT");
  }
  assert.throws(() => createExecutionPlan({ preflightConfig: [] }), (error) => error.code === "EXECUTION_PLAN_INVALID");
  assert.throws(() => createExecutionPlan({ audio: "track-1" }), (error) => error.code === "EXECUTION_PLAN_INVALID");
});

test("the execution plan is deep-frozen and detached from the caller's objects", () => {
  const input = { assetPath: "media/title.png", audio: { path: "audio/sting.wav", trackIndex: 0 }, preflightConfig: { nested: { margin: 2 } } };
  const plan = createExecutionPlan(input);
  assert.ok(Object.isFrozen(plan) && Object.isFrozen(plan.audio) && Object.isFrozen(plan.preflightConfig.nested));
  input.audio.trackIndex = 5;
  input.preflightConfig.nested.margin = 9;
  assert.equal(plan.audio.trackIndex, 0);
  assert.equal(plan.preflightConfig.nested.margin, 2);
});

test("changes made during an async preflight do not leak into preflight, binding or the writes", async () => {
  const host = syntheticHost();
  const request = { ...baseRequest(host), preflightConfig: { collisionPolicy: "block", nested: { margin: 2 } } };
  const approvalRecord = await approve(host, { ...request, audio: { ...request.audio }, preflightConfig: { collisionPolicy: "block", nested: { margin: 2 } } });
  const seen = [];
  const preflight = host.premiere.preflight;
  host.premiere.preflight = async (config, ...rest) => {
    await Promise.resolve();
    request.videoTrackIndex = 9;
    request.durationSeconds = 30;
    request.audio.trackIndex = 5;
    request.preflightConfig.collisionPolicy = "overlay";
    request.preflightConfig.nested.margin = 0;
    request.preflightConfig.videoTrackIndex = 9;
    seen.push(JSON.parse(JSON.stringify(config)));
    return preflight(config, ...rest);
  };
  const result = await runInsertionFlow({ ...request, approvalRecord, preflightConfig: request.preflightConfig, audio: request.audio, get videoTrackIndex() { return request.videoTrackIndex; } });
  assert.deepEqual(seen[0], { collisionPolicy: "block", nested: { margin: 2 }, feature: "title", videoTrackIndex: 1, assetKind: "media", audio: { trackIndex: 0, startOffsetFrames: 0 } });
  assert.equal(result.stages.find((item) => item.name === "approval").code, "APPROVAL_VERIFIED");
  assert.equal(host.state.writes[0].kind, "video");
  assert.equal(host.state.writes[0].track, 1);
  assert.equal(host.state.writes[0].duration, 2);
  // The caller changed its inputs, so the audio write stops for re-approval (previous round's behaviour).
  assert.equal(result.status, "partial");
  assert.equal(result.reapproval_required, true);
  assert.deepEqual(result.stages.find((item) => item.name === "audio").changed_fields, ["operation_fingerprint"]);
  assert.deepEqual(host.state.writes.map((write) => write.kind), ["video"]);
});

test("a preflight adapter mutating its own argument cannot change the plan", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const approvalRecord = await approve(host, request);
  const preflight = host.premiere.preflight;
  host.premiere.preflight = async (config, ...rest) => {
    config.videoTrackIndex = 6;
    config.audio.trackIndex = 6;
    return preflight(config, ...rest);
  };
  const result = await runInsertionFlow({ ...request, approvalRecord });
  assert.equal(result.status, "success");
  assert.deepEqual(host.state.writes.map((write) => write.track), [1, 0]);
});

test("approved_at accepts only RFC 3339 date-times", () => {
  assert.equal(isDateTime("2026-12-02T09:00:00Z"), true);
  assert.equal(isDateTime("2026-12-02T09:00:00.250+09:00"), true);
  for (const value of ["2026-12-02", "2026-12-02 09:00:00Z", "2026-13-01T00:00:00Z", "2026-02-29T00:00:00Z", "2026-12-02T24:00:00Z", 1]) {
    assert.equal(isDateTime(value), false, String(value));
  }
  assert.throws(() => createApprovalRecord(FIXTURES.ApprovalBinding, { approvalId: "apr-1", approvedAt: "yesterday" }));
});

test("non-object and boolean approvals never mutate", async () => {
  const host = syntheticHost();
  const request = baseRequest(host);
  const legacy = await runInsertionFlow({ ...request, approval: true });
  assert.equal(legacy.status, "awaiting_approval");
  assert.equal(legacy.stages.find((item) => item.name === "approval").code, "APPROVAL_BINDING_REQUIRED");
  for (const approvalRecord of [true, "approved", [], 1]) {
    const result = await runInsertionFlow({ ...request, approvalRecord });
    assert.equal(result.status, "failed");
    assert.equal(result.stages.find((item) => item.name === "approval").code, "APPROVAL_RECORD_INVALID");
  }
  assert.equal(host.state.insertions, 0);
});

test("missing binding adapters or plan id stop before mutation", async () => {
  for (const strip of [
    (request) => ({ ...request, planId: undefined }),
    (request) => ({ ...request, premiere: { ...request.premiere, getActiveTarget: undefined } }),
    (request) => ({ ...request, paths: { ...request.paths, fingerprintInput: undefined } }),
    (request) => ({ ...request, premiere: { ...request.premiere, getActiveTarget: async () => ({ project_id: "", sequence_id: "s" }) } }),
    (request) => ({ ...request, paths: { ...request.paths, fingerprintInput: async () => "not-a-hash" } })
  ]) {
    const host = syntheticHost();
    const request = baseRequest(host);
    const approvalRecord = await approve(host, request);
    const result = await runInsertionFlow({ ...strip(request), approvalRecord });
    assert.equal(result.status, "failed");
    assert.equal(result.stage, "approval");
    assert.equal(host.state.insertions, 0);
  }
});

test("approved_at follows the shared date-time vectors", () => {
  const { vectors } = JSON.parse(fs.readFileSync(path.resolve(__dirname, "../../../../contracts/examples/approved-at-date-time-vectors.json"), "utf8"));
  assert.ok(vectors.length >= 20);
  for (const vector of vectors) {
    assert.equal(isDateTime(vector.value), vector.valid, `${vector.value} (${vector.note})`);
    const make = () => createApprovalRecord(FIXTURES.ApprovalBinding, { approvalId: "apr-vector", approvedAt: vector.value });
    if (vector.valid) assert.equal(make().approved_at, vector.value);
    else assert.throws(make, `${vector.value} (${vector.note})`);
  }
});
