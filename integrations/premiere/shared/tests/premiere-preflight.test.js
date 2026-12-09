"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const { createPremierePreflight } = require("../premiere-preflight");
const { createTrackSafety } = require("../premiere-track-safety");
const { isPreflightResponse } = require("../host-operation-contract");
const { clip, seconds, sequence, track } = require("./premiere-fakes");

function preflightFor(seq, startSeconds = 0) {
  return createPremierePreflight({
    getContext: async () => ({ sequence: seq, startTime: seconds(startSeconds) }),
    trackSafety: createTrackSafety({ createTickTime: (ticks) => ({ ticks, add() { throw new Error("unused"); } }) })
  });
}

test("preflight passes and records the selected tracks for clear ranges", async () => {
  const seq = sequence({ video: [track({ clips: [clip(0, 5)] }), track()], audio: [track()] });
  const result = await preflightFor(seq).preflight([
    { name: "overlay", kind: "video", trackIndex: 0, durationSeconds: 2 },
    { name: "sound", kind: "audio", trackIndex: 0, durationSeconds: 1 }
  ]);
  assert.equal(result.ok, true);
  assert.ok(isPreflightResponse(result));
  assert.equal(result.checks[0].details.selectedTrackIndex, 1);
  assert.equal(result.checks[1].details.selectedTrackIndex, 0);
});

test("preflight fails when the only candidate track has an unknown lock state", async () => {
  const seq = sequence({ video: [track({ lock: "missing" })] });
  const result = await preflightFor(seq).preflight([{ name: "overlay", kind: "video", trackIndex: 0, durationSeconds: 1 }]);
  assert.equal(result.ok, false);
  assert.ok(isPreflightResponse(result));
  assert.equal(result.checks[0].code, "NO_WRITABLE_TRACK");
});

test("two ranges in one plan never share a track span", async () => {
  const seq = sequence({ video: [track(), track()] });
  const ranges = [
    { name: "first", kind: "video", trackIndex: 0, durationSeconds: 2 },
    { name: "second", kind: "video", trackIndex: 0, durationSeconds: 2 },
    { name: "third", kind: "video", trackIndex: 0, durationSeconds: 2 }
  ];
  const result = await preflightFor(seq).preflight(ranges);
  assert.deepEqual(result.checks.map((check) => check.ok), [true, true, false]);
  assert.equal(result.checks[1].details.selectedTrackIndex, 1);
  assert.equal(result.ok, false);
});

test("an empty plan, a missing sequence or an invalid range fails closed", async () => {
  const seq = sequence({ video: [track()] });
  const empty = await preflightFor(seq).preflight([]);
  assert.equal(empty.ok, false);
  assert.equal(empty.checks[0].code, "PREFLIGHT_PLAN_EMPTY");
  const noSequence = await createPremierePreflight({ getContext: async () => ({}) }).preflight([{ name: "x", kind: "video", trackIndex: 0, durationSeconds: 1 }]);
  assert.equal(noSequence.checks[0].code, "SEQUENCE_UNAVAILABLE");
  const invalid = await preflightFor(seq).preflight([null, { kind: "video", trackIndex: 0, durationSeconds: 0 }]);
  assert.deepEqual(invalid.checks.map((check) => check.name), ["range-1", "range-2"]);
  assert.equal(invalid.checks[1].code, "RANGE_DURATION_INVALID");
  for (const response of [empty, noSequence, invalid]) assert.ok(isPreflightResponse(response));
});
