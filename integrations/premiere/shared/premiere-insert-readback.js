"use strict";

/**
 * Read back the timeline result of a Premiere insertion or duration write.
 * Host objects are injected so the same checks run against synthetic objects
 * in Node and Premiere objects in a UXP adapter.
 *
 * expectedStartTime and expectedEndTime are TickTime-like values (or integer
 * tick counts). toleranceTicks is an explicit non-negative integer; it defaults
 * to zero so callers must choose and document any frame-alignment tolerance.
 */

function parseTickCount(value) {
  if (typeof value === "bigint") return value;
  if (typeof value === "number") return Number.isSafeInteger(value) ? BigInt(value) : null;
  if (typeof value === "string" && /^-?\d+$/.test(value.trim())) {
    try {
      return BigInt(value.trim());
    } catch (_error) {
      return null;
    }
  }
  return null;
}

async function readTickCount(value) {
  const direct = parseTickCount(value);
  if (direct !== null) return direct;
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  try {
    if (value.ticks !== undefined) return parseTickCount(value.ticks);
    if (typeof value.getTicks === "function") return parseTickCount(await value.getTicks());
  } catch (_error) {
    return null;
  }
  return null;
}

function abs(value) {
  return value < 0n ? -value : value;
}

function expectedTicksResult(expectedStartTime, expectedEndTime, toleranceTicks) {
  return Promise.all([
    readTickCount(expectedStartTime),
    readTickCount(expectedEndTime),
    readTickCount(toleranceTicks)
  ]).then(([start, end, tolerance]) => {
    if (start === null || end === null || tolerance === null || start < 0n || tolerance < 0n || end <= start) return null;
    return { start, end, tolerance };
  });
}

function inspectionFailure(status, reason, expected = null, actualStart = null, actualEnd = null) {
  const readback = {
    status,
    reason,
    expected_start_ticks: expected ? String(expected.start) : null,
    expected_end_ticks: expected ? String(expected.end) : null,
    actual_start_ticks: actualStart === null ? null : String(actualStart),
    actual_end_ticks: actualEnd === null ? null : String(actualEnd),
    tolerance_ticks: expected ? String(expected.tolerance) : null
  };
  return {
    ok: false,
    code: status === "mismatch" ? "INSERTED_TRACK_ITEM_MISMATCH" : "INSERTED_TRACK_ITEM_READBACK_UNAVAILABLE",
    readback,
    residual_mutation: status === "mismatch" ? "present" : "unknown",
    user_action_required: true
  };
}

/**
 * Re-read an inserted track item's live start and end TickTime values.
 * A measurable mismatch is residual_mutation="present"; missing or malformed
 * evidence is "unknown". A matching readback verifies the requested range.
 */
async function inspectInsertedTrackItem({
  trackItem,
  expectedStartTime,
  expectedEndTime,
  toleranceTicks = 0
} = {}) {
  const expected = await expectedTicksResult(expectedStartTime, expectedEndTime, toleranceTicks);
  if (!expected) return inspectionFailure("unavailable", "expected range or tolerance is not a valid tick value");
  if (!trackItem || typeof trackItem.getStartTime !== "function" || typeof trackItem.getEndTime !== "function") {
    return inspectionFailure("unavailable", "track item time getters are unavailable", expected);
  }

  let actualStart;
  let actualEnd;
  try {
    actualStart = await readTickCount(await trackItem.getStartTime());
  } catch (_error) {
    return inspectionFailure("unavailable", "track item start time could not be read", expected);
  }
  try {
    actualEnd = await readTickCount(await trackItem.getEndTime());
  } catch (_error) {
    return inspectionFailure("unavailable", "track item end time could not be read", expected, actualStart);
  }
  if (actualStart === null || actualEnd === null || actualEnd < actualStart) {
    return inspectionFailure("unavailable", "track item returned an invalid TickTime range", expected, actualStart, actualEnd);
  }

  const startDelta = actualStart - expected.start;
  const endDelta = actualEnd - expected.end;
  const readback = {
    status: "matched",
    expected_start_ticks: String(expected.start),
    expected_end_ticks: String(expected.end),
    actual_start_ticks: String(actualStart),
    actual_end_ticks: String(actualEnd),
    start_delta_ticks: String(startDelta),
    end_delta_ticks: String(endDelta),
    tolerance_ticks: String(expected.tolerance)
  };
  if (abs(startDelta) > expected.tolerance || abs(endDelta) > expected.tolerance) {
    readback.status = "mismatch";
    return {
      ok: false,
      code: "INSERTED_TRACK_ITEM_MISMATCH",
      readback,
      residual_mutation: "present",
      user_action_required: true
    };
  }
  return {
    ok: true,
    code: "INSERTED_TRACK_ITEM_VERIFIED",
    readback,
    residual_mutation: "none",
    user_action_required: false
  };
}

function durationReadbackError(inspection, durationWriteStatus) {
  const readbackStatus = inspection.readback.status;
  const unavailable = readbackStatus === "unavailable";
  const code = unavailable
    ? "INSERTED_TRACK_ITEM_READBACK_UNAVAILABLE"
    : durationWriteStatus === "applied"
      ? "INSERTED_TRACK_ITEM_MISMATCH"
      : "DURATION_APPLY_FAILED";
  const message = unavailable
    ? "inserted track item could not be verified after the duration step"
    : durationWriteStatus === "applied"
      ? "inserted track item start or end differs from the requested TickTime range"
      : "duration write did not produce the requested TickTime range";
  const error = Object.assign(new Error(message), {
    code,
    inserted: true,
    rollback: {
      // A completed readback does not mean a rollback ran. Keep the rollback
      // status unavailable and record the readback separately.
      status: "unavailable",
      residual_mutation: inspection.residual_mutation,
      readback: unavailable ? "unavailable" : "mismatch"
    },
    residual_mutation: inspection.residual_mutation,
    source_mutations: 0,
    diagnostic: message,
    details: {
      readback: inspection.readback,
      duration_write_status: durationWriteStatus,
      user_action_required: inspection.user_action_required
    }
  });
  return error;
}

function invalidDurationRangeError() {
  const message = "inserted track item duration range or tolerance is invalid; duration write was not attempted";
  return Object.assign(new Error(message), {
    code: "DURATION_RANGE_INVALID",
    inserted: true,
    rollback: {
      status: "unavailable",
      residual_mutation: "unknown",
      readback: "unavailable"
    },
    residual_mutation: "unknown",
    source_mutations: 0,
    diagnostic: message,
    details: {
      readback: { status: "unavailable", reason: "expected range or tolerance is invalid" },
      duration_write_status: "not_attempted",
      user_action_required: true
    }
  });
}

/**
 * Apply a host-specific duration action, then verify both start and end by
 * reading them back from trackItem. setDuration(trackItem, expectedEndTime,
 * { label }) should return false when Premiere rejects the action; it may throw
 * if the host call fails. A readback that already matches is authoritative
 * even if the host reported a rejected/thrown write.
 */
async function applyDurationAfterInsert({
  trackItem,
  expectedStartTime,
  expectedEndTime,
  toleranceTicks = 0,
  setDuration,
  label = "inserted track item duration"
} = {}) {
  // Validate all requested tick values before invoking a host mutation. The
  // caller may already have inserted a clip, so an invalid expectation still
  // reports the resulting timeline state as unknown and requests inspection.
  const expected = await expectedTicksResult(expectedStartTime, expectedEndTime, toleranceTicks);
  if (!expected) throw invalidDurationRangeError();

  let durationWriteStatus = "unavailable";
  if (typeof setDuration === "function") {
    try {
      const accepted = await setDuration(trackItem, expectedEndTime, { label });
      durationWriteStatus = accepted === false ? "rejected" : "applied";
    } catch (_error) {
      // A host exception can happen after the action was applied. The readback
      // below decides whether the intended final state exists.
      durationWriteStatus = "threw";
    }
  }

  const inspection = await inspectInsertedTrackItem({
    trackItem,
    expectedStartTime,
    expectedEndTime,
    toleranceTicks
  });
  if (!inspection.ok) throw durationReadbackError(inspection, durationWriteStatus);
  return { ...inspection, duration_write_status: durationWriteStatus };
}

module.exports = { applyDurationAfterInsert, inspectInsertedTrackItem, parseTickCount, readTickCount };
