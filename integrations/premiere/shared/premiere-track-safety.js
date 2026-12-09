"use strict";

/**
 * Track range checks for a Premiere host adapter.
 *
 * The sequence, track and time objects are duck-typed after the Premiere UXP
 * API and are injected, so the rules run in Node.js with synthetic objects.
 *
 * Fail-closed rules:
 * - A track is writable only when its lock state reads as explicitly unlocked.
 *   A missing getter, a getter that throws, or a non-boolean value is "unknown",
 *   and an unknown lock state refuses the write the same way a lock does.
 * - A clip whose start or end cannot be read is treated as occupying the whole
 *   requested range.
 * - A track index outside the sequence's track count is refused.
 */

const TICKS_PER_SECOND = 254016000000;
const LOCK_STATES = Object.freeze({ LOCKED: "locked", UNLOCKED: "unlocked", UNKNOWN: "unknown" });

function trackError(code, message, details = {}) {
  return Object.assign(new Error(message), { code, details });
}

function formatTrackName(kind, trackIndex) {
  return `${kind === "audio" ? "A" : "V"}${Number(trackIndex) + 1}`;
}

function assertKind(kind) {
  if (kind !== "video" && kind !== "audio") throw trackError("TRACK_KIND_INVALID", "track kind must be video or audio");
}

async function timeToTicks(time) {
  if (time === null || time === undefined) return NaN;
  if (typeof time === "number" || typeof time === "string" || typeof time === "bigint") return Number(time);
  if (time.ticks !== undefined) return Number(time.ticks);
  if (typeof time.getTicks === "function") return Number(await time.getTicks());
  if (typeof time.seconds === "number") return time.seconds * TICKS_PER_SECOND;
  if (typeof time.getSeconds === "function") return Number(await time.getSeconds()) * TICKS_PER_SECOND;
  return NaN;
}

function framesToTicks(ticksPerFrame, frames) {
  const frameTicks = Number(ticksPerFrame);
  if (!Number.isSafeInteger(frameTicks) || frameTicks <= 0) throw trackError("TIMEBASE_INVALID", "sequence timebase must be a positive integer tick count");
  if (!Number.isInteger(frames)) throw trackError("FRAME_OFFSET_INVALID", "frame offset must be an integer");
  const ticks = frameTicks * frames;
  if (!Number.isSafeInteger(ticks)) throw trackError("FRAME_OFFSET_INVALID", "frame offset is outside the safe tick range");
  return ticks;
}

/**
 * Read a track's lock state. Returns "locked", "unlocked" or "unknown" with the
 * source that was used. readLock, when given, replaces the built-in getters so
 * a host adapter can supply another trusted source.
 */
async function readTrackLockState(track, readLock) {
  if (!track || typeof track !== "object") return { state: LOCK_STATES.UNKNOWN, source: "none", reason: "track is unavailable" };
  let value;
  let source;
  try {
    if (typeof readLock === "function") {
      source = "adapter";
      value = await readLock(track);
    } else if (typeof track.isLocked === "function") {
      source = "isLocked";
      value = await track.isLocked();
    } else if (typeof track.getLocked === "function") {
      source = "getLocked";
      value = await track.getLocked();
    } else if ("locked" in track) {
      source = "locked";
      value = track.locked;
    } else {
      return { state: LOCK_STATES.UNKNOWN, source: "none", reason: "no lock getter is available" };
    }
  } catch (error) {
    return { state: LOCK_STATES.UNKNOWN, source, reason: "lock getter failed" };
  }
  if (value === true) return { state: LOCK_STATES.LOCKED, source };
  if (value === false) return { state: LOCK_STATES.UNLOCKED, source };
  return { state: LOCK_STATES.UNKNOWN, source, reason: "lock getter returned a non-boolean value" };
}

/** true = locked, false = confirmed unlocked, null = unknown (treat as not writable). */
async function trackIsLocked(track, readLock) {
  const { state } = await readTrackLockState(track, readLock);
  if (state === LOCK_STATES.LOCKED) return true;
  if (state === LOCK_STATES.UNLOCKED) return false;
  return null;
}

/** Clips overlapping [start, end). Clips with unreadable times count as overlapping. */
function findCollisions(clips, start, end) {
  return (Array.isArray(clips) ? clips : []).filter((clip) => {
    if (!clip || !Number.isFinite(clip.start) || !Number.isFinite(clip.end)) return true;
    return clip.start < end && clip.end > start;
  });
}

function createTrackSafety({ clipItemType, readLock, createTickTime } = {}) {
  async function trackCount(sequence, kind) {
    assertKind(kind);
    const method = kind === "audio" ? "getAudioTrackCount" : "getVideoTrackCount";
    if (!sequence || typeof sequence[method] !== "function") throw trackError("TRACK_COUNT_UNAVAILABLE", `sequence.${method} is required`);
    const count = Number(await sequence[method]());
    if (!Number.isInteger(count) || count < 0) throw trackError("TRACK_COUNT_UNAVAILABLE", "track count could not be read");
    return count;
  }

  async function getTrack(sequence, kind, trackIndex) {
    const count = await trackCount(sequence, kind);
    if (!Number.isInteger(trackIndex) || trackIndex < 0 || trackIndex >= count) {
      throw trackError("TRACK_INDEX_OUT_OF_RANGE", `${formatTrackName(kind, trackIndex)} is outside the sequence's ${count} ${kind} tracks`, { trackIndex, trackCount: count });
    }
    const track = kind === "audio" ? await sequence.getAudioTrack(trackIndex) : await sequence.getVideoTrack(trackIndex);
    if (!track) throw trackError("TRACK_UNAVAILABLE", `${formatTrackName(kind, trackIndex)} could not be read`);
    return track;
  }

  async function readClips(track, start, end) {
    if (typeof track.getTrackItems !== "function") throw trackError("TRACK_ITEMS_UNAVAILABLE", "track.getTrackItems is required");
    const items = (await track.getTrackItems(clipItemType, false)) || [];
    const clips = [];
    for (const item of items) {
      let clipStart = NaN;
      let clipEnd = NaN;
      try {
        clipStart = await timeToTicks(await item.getStartTime());
        clipEnd = await timeToTicks(await item.getEndTime());
      } catch (error) {
        // Unreadable times are kept as NaN and counted as a collision below.
      }
      let name = null;
      try {
        if (typeof item.getName === "function") name = String(await item.getName());
      } catch (error) {
        name = null;
      }
      clips.push({ name, start: clipStart, end: clipEnd });
    }
    return findCollisions(clips, start, end);
  }

  async function rangeTicks(startTime, durationSeconds) {
    const seconds = Number(durationSeconds);
    if (!Number.isFinite(seconds) || seconds <= 0) throw trackError("RANGE_DURATION_INVALID", "duration must be a positive number of seconds");
    const start = await timeToTicks(startTime);
    if (!Number.isFinite(start) || start < 0) throw trackError("RANGE_START_INVALID", "range start could not be read as a non-negative tick count");
    return { start, end: start + Math.round(seconds * TICKS_PER_SECOND) };
  }

  async function inspectTrackRange(sequence, { kind, trackIndex, startTime, durationSeconds }) {
    assertKind(kind);
    const { start, end } = await rangeTicks(startTime, durationSeconds);
    const track = await getTrack(sequence, kind, trackIndex);
    const lock = await readTrackLockState(track, readLock);
    const collisions = await readClips(track, start, end);
    const blockers = [];
    if (lock.state === LOCK_STATES.LOCKED) blockers.push("TRACK_LOCKED");
    if (lock.state === LOCK_STATES.UNKNOWN) blockers.push("TRACK_LOCK_UNKNOWN");
    if (collisions.length) blockers.push("TRACK_RANGE_OCCUPIED");
    return { kind, trackIndex, track: formatTrackName(kind, trackIndex), lock, start, end, collisions, blockers, writable: blockers.length === 0 };
  }

  async function assertSafeRange(sequence, range) {
    const inspection = await inspectTrackRange(sequence, range);
    if (!inspection.writable) {
      const code = inspection.blockers[0];
      const reason = {
        TRACK_LOCKED: "is locked",
        TRACK_LOCK_UNKNOWN: "has a lock state that could not be read, so the write is refused",
        TRACK_RANGE_OCCUPIED: `has ${inspection.collisions.length} clip(s) in the requested range`
      }[code];
      throw trackError(code, `${inspection.track} ${reason}`, { blockers: inspection.blockers });
    }
    return inspection;
  }

  /**
   * First writable track at or after firstTrackIndex. reserved lists ranges
   * ({ kind, trackIndex, start, end }) already chosen in the same plan, so two
   * planned writes never share a track range.
   */
  async function findAvailableTrackIndex(sequence, { kind, startTime, durationSeconds, firstTrackIndex, reserved = [] }) {
    assertKind(kind);
    if (!Number.isInteger(firstTrackIndex) || firstTrackIndex < 0) throw trackError("TRACK_INDEX_INVALID", "first track index must be a non-negative integer");
    // Input errors are the caller's, not a track's: report them instead of skipping every track.
    await rangeTicks(startTime, durationSeconds);
    const count = await trackCount(sequence, kind);
    const skipped = [];
    for (let index = firstTrackIndex; index < count; index += 1) {
      let inspection;
      try {
        inspection = await inspectTrackRange(sequence, { kind, trackIndex: index, startTime, durationSeconds });
      } catch (error) {
        skipped.push({ track: formatTrackName(kind, index), code: error.code || "TRACK_INSPECTION_FAILED" });
        continue;
      }
      const clash = reserved.some((range) => range.kind === kind && range.trackIndex === index && range.start < inspection.end && range.end > inspection.start);
      if (clash) {
        skipped.push({ track: inspection.track, code: "TRACK_RESERVED_IN_PLAN" });
        continue;
      }
      if (inspection.writable) return { trackIndex: index, inspection, skipped };
      skipped.push({ track: inspection.track, code: inspection.blockers[0] });
    }
    throw trackError("NO_WRITABLE_TRACK", `no writable ${kind} track from ${formatTrackName(kind, firstTrackIndex)}; add an unlocked, empty track`, { skipped });
  }

  async function addFrameOffset(sequence, startTime, offsetFrames = 0) {
    const frames = Number(offsetFrames);
    if (!Number.isInteger(frames)) throw trackError("FRAME_OFFSET_INVALID", "frame offset must be an integer");
    if (frames === 0) return startTime;
    if (!sequence || typeof sequence.getTimebase !== "function") throw trackError("TIMEBASE_UNAVAILABLE", "sequence.getTimebase is required");
    const offsetTicks = framesToTicks(await sequence.getTimebase(), frames);
    const startTicks = await timeToTicks(startTime);
    if (!Number.isFinite(startTicks)) throw trackError("RANGE_START_INVALID", "range start could not be read");
    if (startTicks + offsetTicks < 0) throw trackError("FRAME_OFFSET_BEFORE_START", "the offset moves the range before the sequence start");
    if (typeof createTickTime !== "function" || !startTime || typeof startTime.add !== "function") {
      throw trackError("TICK_TIME_UNAVAILABLE", "createTickTime and startTime.add are required to apply a frame offset");
    }
    return startTime.add(createTickTime(String(offsetTicks)));
  }

  return { addFrameOffset, assertSafeRange, findAvailableTrackIndex, inspectTrackRange, readTrackLockState: (track) => readTrackLockState(track, readLock), trackIsLocked: (track) => trackIsLocked(track, readLock) };
}

module.exports = {
  LOCK_STATES,
  TICKS_PER_SECOND,
  createTrackSafety,
  findCollisions,
  formatTrackName,
  framesToTicks,
  readTrackLockState,
  timeToTicks,
  trackIsLocked
};
