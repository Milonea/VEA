"use strict";

/**
 * Set MOGRT (Essential Graphics) parameters on a track item and verify them by
 * reading them back. No template names, field names or indexes are built in:
 * the caller describes each control.
 *
 * control: {
 *   label,                       // for messages only
 *   names: ["Display name", …],  // matched exactly against ComponentParam.displayName
 *   type: "text" | "value",
 *   value,
 *   fallback?: { paramIndex, componentParamCount } // used only when no name matched
 * }
 *
 * Injected host pieces:
 *   zeroTime()                                  -> the TickTime to read values at;
 *                                                  getValueAtTime(time) resolves to { value }
 *   runTransaction(project, label, buildActions) -> false when the host rejects it
 *
 * Fail-closed rules: a name or fallback that matches more than one parameter is
 * ambiguous and is not written; applyParamUpdates refuses to write while any
 * control is missing or ambiguous unless allowPartial is true; every written
 * value is read back and a mismatch throws. Turning off time variation and
 * writing values are two host transactions, so a failure after the first one
 * reports in error.details what stayed changed (time_varying_changed), the
 * residual_mutation ("present", "none" or "unknown") and user_action_required.
 */

function paramError(code, message, details = {}) {
  return Object.assign(new Error(message), { code, details });
}

// ComponentParam.getValueAtTime resolves to { value } in the Premiere UXP API
// (ppro-reference/classes/componentparam#getvalueattime). Unwrap it here so the
// text-document handling and the readback compare the parameter value itself.
async function readParamValue(param, time) {
  const result = await param.getValueAtTime(time);
  if (result && typeof result === "object" && !Array.isArray(result) && Object.prototype.hasOwnProperty.call(result, "value")) return result.value;
  return result;
}

function parseTextDocument(value) {
  if (typeof value !== "string" || value.charAt(0) !== "{") return null;
  try {
    const parsed = JSON.parse(value);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) && parsed.textEditValue !== undefined ? parsed : null;
  } catch (error) {
    return null;
  }
}

/** Keep the host's text document shape when there is one; otherwise use plain text. */
function buildTextValue(currentValue, nextText) {
  const text = String(nextText);
  const parsed = parseTextDocument(currentValue);
  if (!parsed) return text;
  parsed.textEditValue = text;
  if (Array.isArray(parsed.fontTextRunLength)) parsed.fontTextRunLength = [text.length];
  return JSON.stringify(parsed);
}

function readTextValue(value) {
  const parsed = parseTextDocument(value);
  if (parsed) return String(parsed.textEditValue);
  return String(value === null || value === undefined ? "" : value);
}

function matchControl(entries, control) {
  for (const name of Array.isArray(control.names) ? control.names : []) {
    const matches = entries.filter((entry) => entry.displayName === name);
    if (matches.length === 1) return { entry: matches[0], via: "name" };
    if (matches.length > 1) return { ambiguous: true, via: "name" };
  }
  const fallback = control.fallback;
  if (fallback && Number.isInteger(fallback.paramIndex) && Number.isInteger(fallback.componentParamCount)) {
    const matches = entries.filter((entry) => entry.paramIndex === fallback.paramIndex && entry.componentParamCount === fallback.componentParamCount);
    if (matches.length === 1) return { entry: matches[0], via: "fallback" };
    if (matches.length > 1) return { ambiguous: true, via: "fallback" };
  }
  return null;
}

function createMogrtParamService({ zeroTime, runTransaction } = {}) {
  if (typeof zeroTime !== "function" || typeof runTransaction !== "function") throw new TypeError("zeroTime and runTransaction are required");

  async function listParams(project, trackItem) {
    const chain = await trackItem.getComponentChain();
    const entries = [];
    const read = () => {
      const componentCount = chain.getComponentCount();
      for (let componentIndex = 0; componentIndex < componentCount; componentIndex += 1) {
        const component = chain.getComponentAtIndex(componentIndex);
        const paramCount = component.getParamCount();
        for (let paramIndex = 0; paramIndex < paramCount; paramIndex += 1) {
          const param = component.getParam(paramIndex);
          let displayName = "";
          try {
            displayName = String(param.displayName || "");
          } catch (error) {
            displayName = "";
          }
          entries.push({ param, displayName, componentIndex, componentParamCount: paramCount, paramIndex });
        }
      }
    };
    if (project && typeof project.lockedAccess === "function") project.lockedAccess(read);
    else read();
    return entries;
  }

  async function prepareParamUpdates(project, trackItem, controls) {
    if (!Array.isArray(controls) || controls.length === 0) throw paramError("MOGRT_CONTROLS_EMPTY", "at least one control is required");
    const entries = await listParams(project, trackItem);
    const updates = [];
    const missing = [];
    const ambiguous = [];
    for (const control of controls) {
      const match = matchControl(entries, control);
      if (!match) {
        missing.push(control.label);
        continue;
      }
      if (match.ambiguous) {
        ambiguous.push(control.label);
        continue;
      }
      let value = control.value;
      if (control.type === "text") {
        let current = "";
        try {
          current = await readParamValue(match.entry.param, zeroTime());
        } catch (error) {
          current = "";
        }
        value = buildTextValue(current, value);
      }
      updates.push({ param: match.entry.param, value, label: control.label, type: control.type, via: match.via });
    }
    return { updates, missing, ambiguous };
  }

  async function applyParamUpdates(project, prepared, { label = "MOGRT parameters", allowPartial = false } = {}) {
    if (!prepared || !Array.isArray(prepared.updates)) throw paramError("MOGRT_PREPARED_INVALID", "prepared updates are required");
    const unresolved = [...(prepared.missing || []), ...(prepared.ambiguous || [])];
    if (unresolved.length && !allowPartial) {
      throw paramError("MOGRT_CONTROLS_UNRESOLVED", `${label}: ${unresolved.length} control(s) are missing or ambiguous; nothing was written`, { missing: prepared.missing || [], ambiguous: prepared.ambiguous || [] });
    }
    if (!prepared.updates.length) throw paramError("MOGRT_NOTHING_TO_WRITE", `${label}: no parameter matched`);

    // createSetValueAction works only on parameters that are not time-varying,
    // so turn time variation off first in its own transaction.
    const varying = prepared.updates.filter(({ param }) => typeof param.isTimeVarying === "function" && param.isTimeVarying());
    const fixedLabels = [];
    if (varying.length) {
      let fixed;
      try {
        fixed = runTransaction(project, `${label}: fix time-varying parameters`, () => varying.map(({ param }) => param.createSetTimeVaryingAction(false)));
      } catch (error) {
        // The host may have applied part of the transaction before throwing.
        throw paramError("MOGRT_TIME_VARYING_FAILED", `${label}: turning off time variation failed`, {
          stage: "time_varying",
          residual_mutation: "unknown",
          time_varying_changed: varying.map((update) => update.label),
          user_action_required: true
        });
      }
      if (fixed === false) {
        throw paramError("MOGRT_TIME_VARYING_REJECTED", `${label}: Premiere rejected turning off time variation`, {
          stage: "time_varying",
          residual_mutation: "none",
          time_varying_changed: [],
          user_action_required: false
        });
      }
      fixedLabels.push(...varying.map((update) => update.label));
    }

    // The value write is a second transaction. If it fails, the time-variation
    // change above stays applied; report it so the caller can tell the user.
    let applied;
    let threw = false;
    try {
      applied = runTransaction(project, label, () => prepared.updates.map(({ param, value }) => param.createSetValueAction(param.createKeyframe(value), true)));
    } catch (error) {
      threw = true;
    }
    if (threw || applied === false) {
      const residual = threw ? "unknown" : fixedLabels.length ? "present" : "none";
      throw paramError(threw ? "MOGRT_SET_VALUE_FAILED" : "MOGRT_SET_VALUE_REJECTED", `${label}: Premiere ${threw ? "failed while applying" : "rejected"} the parameter change`, {
        stage: "set_value",
        residual_mutation: residual,
        time_varying_changed: fixedLabels,
        values_written: threw ? "unknown" : "none",
        user_action_required: residual !== "none"
      });
    }

    const mismatches = [];
    for (const update of prepared.updates) {
      let actual;
      try {
        actual = await readParamValue(update.param, zeroTime());
      } catch (error) {
        mismatches.push({ label: update.label, reason: "readback failed" });
        continue;
      }
      const same = update.type === "text" ? readTextValue(actual) === readTextValue(update.value) : String(actual) === String(update.value);
      if (!same) mismatches.push({ label: update.label, reason: "value differs after write" });
    }
    if (mismatches.length) throw paramError("MOGRT_READBACK_MISMATCH", `${label}: ${mismatches.length} parameter(s) did not verify after the write`, { mismatches, residual_mutation: "present", time_varying_changed: fixedLabels, user_action_required: true });
    return { written: prepared.updates.length, skipped: unresolved };
  }

  return { applyParamUpdates, listParams, prepareParamUpdates };
}

module.exports = { buildTextValue, createMogrtParamService, readParamValue, readTextValue };
