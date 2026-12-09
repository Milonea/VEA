"use strict";

/**
 * Preflight for planned track writes. The caller passes generic ranges, and the
 * result has the shape runInsertionFlow accepts (isPreflightResponse): a
 * non-empty checks array, each with a name, ok, code and message, and an ok
 * that is true only when every check passed.
 *
 * ranges: [{ name, kind: "video" | "audio", trackIndex, durationSeconds, startOffsetFrames? }]
 * getContext(): { sequence, startTime } for the active sequence and playhead.
 *
 * Each range gets the first writable track at or after its trackIndex. Ranges
 * chosen earlier in the same call are reserved, so two ranges never share a
 * track span. Any error, including a lock state that cannot be read, fails
 * its check; nothing here writes to the host.
 */

const { createTrackSafety, formatTrackName } = require("./premiere-track-safety");

function failedCheck(name, error) {
  return {
    name,
    ok: false,
    code: (error && error.code) || "PREFLIGHT_CHECK_FAILED",
    message: (error && error.message) || String(error)
  };
}

function createPremierePreflight({ getContext, trackSafety = createTrackSafety() } = {}) {
  if (typeof getContext !== "function") throw new TypeError("getContext is required");

  async function preflight(ranges) {
    if (!Array.isArray(ranges) || ranges.length === 0) {
      return { ok: false, checks: [{ name: "plan", ok: false, code: "PREFLIGHT_PLAN_EMPTY", message: "at least one track range is required" }] };
    }
    let context;
    try {
      context = await getContext();
      if (!context || !context.sequence) throw Object.assign(new Error("no active sequence"), { code: "SEQUENCE_UNAVAILABLE" });
    } catch (error) {
      return { ok: false, checks: [failedCheck("sequence", error)] };
    }

    const checks = [];
    const reserved = [];
    for (const [position, range] of ranges.entries()) {
      const name = range && typeof range.name === "string" && range.name.trim() ? range.name : `range-${position + 1}`;
      try {
        if (!range || typeof range !== "object") throw Object.assign(new Error("range must be an object"), { code: "PREFLIGHT_RANGE_INVALID" });
        const startTime = await trackSafety.addFrameOffset(context.sequence, context.startTime, range.startOffsetFrames || 0);
        const selected = await trackSafety.findAvailableTrackIndex(context.sequence, {
          kind: range.kind,
          startTime,
          durationSeconds: range.durationSeconds,
          firstTrackIndex: range.trackIndex,
          reserved
        });
        reserved.push({ kind: range.kind, trackIndex: selected.trackIndex, start: selected.inspection.start, end: selected.inspection.end });
        checks.push({
          name,
          ok: true,
          code: "TRACK_AVAILABLE",
          message: `${formatTrackName(range.kind, selected.trackIndex)} is writable (requested ${formatTrackName(range.kind, range.trackIndex)})`,
          details: { kind: range.kind, requestedTrackIndex: range.trackIndex, selectedTrackIndex: selected.trackIndex, skipped: selected.skipped }
        });
      } catch (error) {
        checks.push(failedCheck(name, error));
      }
    }
    return { ok: checks.every((check) => check.ok === true), checks };
  }

  return { preflight };
}

module.exports = { createPremierePreflight };
