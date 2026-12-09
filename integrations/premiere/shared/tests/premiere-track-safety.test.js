"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const {
  LOCK_STATES,
  TICKS_PER_SECOND,
  createTrackSafety,
  findCollisions,
  framesToTicks,
  readTrackLockState,
  trackIsLocked
} = require("../premiere-track-safety");
const { clip, seconds, sequence, track } = require("./premiere-fakes");

test("trackIsLocked is null, not false, when the lock state cannot be read", async () => {
  assert.equal(await trackIsLocked(track({ lock: "missing" })), null);
  assert.equal(await trackIsLocked(track({ lock: "throws" })), null);
  assert.equal(await trackIsLocked(track({ lock: "yes" })), null);
  assert.equal(await trackIsLocked(track({ lock: null })), null);
  assert.equal(await trackIsLocked({ locked: undefined }), null);
  assert.equal(await trackIsLocked(null), null);
  assert.equal(await trackIsLocked(track({ lock: true })), true);
  assert.equal(await trackIsLocked(track({ lock: false })), false);
});

test("readTrackLockState reports the reason for an unknown lock state", async () => {
  const missing = await readTrackLockState(track({ lock: "missing" }));
  assert.equal(missing.state, LOCK_STATES.UNKNOWN);
  assert.match(missing.reason, /no lock getter/);
  const thrown = await readTrackLockState(track({ lock: "throws" }));
  assert.equal(thrown.state, LOCK_STATES.UNKNOWN);
  assert.equal(thrown.source, "isLocked");
  const property = await readTrackLockState({ locked: false });
  assert.equal(property.state, LOCK_STATES.UNLOCKED);
});

test("an injected lock reader replaces the built-in getters", async () => {
  const safety = createTrackSafety({ readLock: async () => false });
  assert.equal(await safety.trackIsLocked(track({ lock: "missing" })), false);
});

test("a track with an unknown lock state is refused for writing", async () => {
  const safety = createTrackSafety();
  const seq = sequence({ video: [track({ lock: "missing" })] });
  const range = { kind: "video", trackIndex: 0, startTime: seconds(1), durationSeconds: 2 };
  const inspection = await safety.inspectTrackRange(seq, range);
  assert.equal(inspection.writable, false);
  assert.deepEqual(inspection.blockers, ["TRACK_LOCK_UNKNOWN"]);
  await assert.rejects(safety.assertSafeRange(seq, range), { code: "TRACK_LOCK_UNKNOWN" });
});

test("a locked track and an occupied range are refused, a clear unlocked range passes", async () => {
  const safety = createTrackSafety();
  const seq = sequence({ video: [track({ lock: true }), track({ clips: [clip(0, 2)] }), track({ clips: [clip(0, 1), clip(3, 4)] })] });
  const range = (trackIndex) => ({ kind: "video", trackIndex, startTime: seconds(1), durationSeconds: 2 });
  await assert.rejects(safety.assertSafeRange(seq, range(0)), { code: "TRACK_LOCKED" });
  await assert.rejects(safety.assertSafeRange(seq, range(1)), { code: "TRACK_RANGE_OCCUPIED" });
  const clear = await safety.assertSafeRange(seq, range(2));
  assert.equal(clear.writable, true);
  assert.equal(clear.start, TICKS_PER_SECOND);
  assert.equal(clear.end, 3 * TICKS_PER_SECOND);
});

test("track indexes outside the sequence are refused", async () => {
  const safety = createTrackSafety();
  const seq = sequence({ audio: [track()] });
  await assert.rejects(safety.inspectTrackRange(seq, { kind: "audio", trackIndex: 1, startTime: seconds(0), durationSeconds: 1 }), { code: "TRACK_INDEX_OUT_OF_RANGE" });
  await assert.rejects(safety.inspectTrackRange(seq, { kind: "audio", trackIndex: -1, startTime: seconds(0), durationSeconds: 1 }), { code: "TRACK_INDEX_OUT_OF_RANGE" });
  await assert.rejects(safety.inspectTrackRange(seq, { kind: "subtitle", trackIndex: 0, startTime: seconds(0), durationSeconds: 1 }), { code: "TRACK_KIND_INVALID" });
});

test("findCollisions treats clips with unreadable times as overlapping", () => {
  const collisions = findCollisions([{ start: 0, end: 10 }, { start: 20, end: 30 }, { start: NaN, end: 5 }], 10, 20);
  assert.equal(collisions.length, 1);
  assert.ok(Number.isNaN(collisions[0].start));
});

test("findAvailableTrackIndex skips locked, unknown and reserved tracks", async () => {
  const safety = createTrackSafety();
  const seq = sequence({ video: [track(), track({ lock: true }), track({ lock: "throws" }), track(), track()] });
  const request = { kind: "video", startTime: seconds(0), durationSeconds: 1, firstTrackIndex: 1 };
  const first = await safety.findAvailableTrackIndex(seq, request);
  assert.equal(first.trackIndex, 3);
  assert.deepEqual(first.skipped.map((entry) => entry.code), ["TRACK_LOCKED", "TRACK_LOCK_UNKNOWN"]);
  const reserved = [{ kind: "video", trackIndex: 3, start: first.inspection.start, end: first.inspection.end }];
  const second = await safety.findAvailableTrackIndex(seq, { ...request, reserved });
  assert.equal(second.trackIndex, 4);
});

test("findAvailableTrackIndex fails when no track is writable", async () => {
  const safety = createTrackSafety();
  const seq = sequence({ video: [track({ lock: "missing" }), track({ lock: true })] });
  await assert.rejects(
    safety.findAvailableTrackIndex(seq, { kind: "video", startTime: seconds(0), durationSeconds: 1, firstTrackIndex: 0 }),
    (error) => error.code === "NO_WRITABLE_TRACK" && error.details.skipped.length === 2
  );
});

test("addFrameOffset moves the start by whole frames and refuses invalid offsets", async () => {
  const safety = createTrackSafety({ createTickTime: (ticks) => ({ ticks }) });
  const seq = sequence();
  const moved = await safety.addFrameOffset(seq, seconds(1), 15);
  assert.equal(Number(moved.ticks), TICKS_PER_SECOND * 1.5);
  assert.equal(await safety.addFrameOffset(seq, seconds(1), 0).then((value) => Number(value.ticks)), TICKS_PER_SECOND);
  await assert.rejects(safety.addFrameOffset(seq, seconds(0), -1), { code: "FRAME_OFFSET_BEFORE_START" });
  await assert.rejects(safety.addFrameOffset(seq, seconds(0), 1.5), { code: "FRAME_OFFSET_INVALID" });
  await assert.rejects(createTrackSafety().addFrameOffset(seq, seconds(1), 1), { code: "TICK_TIME_UNAVAILABLE" });
});

test("framesToTicks rejects a non-positive timebase", () => {
  assert.equal(framesToTicks(8467200000, 30), TICKS_PER_SECOND);
  assert.throws(() => framesToTicks(0, 1), { code: "TIMEBASE_INVALID" });
});
