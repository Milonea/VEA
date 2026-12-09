"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const { buildTextValue, createMogrtParamService, readParamValue, readTextValue } = require("../premiere-mogrt-params");

// A parameter that stores its value; the write applies when the transaction
// runs its actions. getValueAtTime follows the Premiere UXP shape: Promise<{ value }>.
function param(displayName, value, { timeVarying = false, dropWrites = false } = {}) {
  const state = { value, timeVarying };
  return {
    displayName,
    state,
    isTimeVarying: () => state.timeVarying,
    createSetTimeVaryingAction: (flag) => () => { state.timeVarying = flag; },
    createKeyframe: (next) => ({ next }),
    createSetValueAction: (keyframe) => () => { if (!dropWrites) state.value = keyframe.next; },
    getValueAtTime: async () => ({ value: state.value })
  };
}

function trackItem(components) {
  return {
    getComponentChain: async () => ({
      getComponentCount: () => components.length,
      getComponentAtIndex: (index) => ({
        getParamCount: () => components[index].length,
        getParam: (paramIndex) => components[index][paramIndex]
      })
    })
  };
}

function service({ reject = false } = {}) {
  const transactions = [];
  return {
    transactions,
    api: createMogrtParamService({
      zeroTime: () => ({ ticks: "0" }),
      runTransaction: (project, label, build) => {
        transactions.push(label);
        if (reject) return false;
        for (const action of build()) action();
        return true;
      }
    })
  };
}

const textDocument = (text) => JSON.stringify({ textEditValue: text, fontTextRunLength: [text.length], fontSizeEditValue: [48] });

test("text controls keep the host text document shape and verify after the write", async () => {
  const title = param("Title Text", textDocument("placeholder"), { timeVarying: true });
  const scale = param("Scale", 100);
  const item = trackItem([[param("Opacity", 100)], [title, scale]]);
  const { api, transactions } = service();
  const prepared = await api.prepareParamUpdates({}, item, [
    { label: "title", names: ["Title Text"], type: "text", value: "Synthetic headline" },
    { label: "scale", names: ["Scale"], type: "value", value: 80 }
  ]);
  assert.deepEqual(prepared.missing, []);
  const result = await api.applyParamUpdates({}, prepared, { label: "fixture" });
  assert.equal(result.written, 2);
  assert.equal(readTextValue(title.state.value), "Synthetic headline");
  assert.deepEqual(JSON.parse(title.state.value).fontTextRunLength, ["Synthetic headline".length]);
  assert.deepEqual(JSON.parse(title.state.value).fontSizeEditValue, [48]);
  assert.equal(scale.state.value, 80);
  assert.equal(transactions.length, 2);
});

test("missing or ambiguous controls stop the write unless partial writes are allowed", async () => {
  const item = trackItem([[param("Label", "a"), param("Label", "b"), param("Other", "c")]]);
  const { api, transactions } = service();
  const prepared = await api.prepareParamUpdates({}, item, [
    { label: "dup", names: ["Label"], type: "value", value: "x" },
    { label: "gone", names: ["Nope"], type: "value", value: "y" },
    { label: "other", names: ["Other"], type: "value", value: "z" }
  ]);
  assert.deepEqual(prepared.ambiguous, ["dup"]);
  assert.deepEqual(prepared.missing, ["gone"]);
  await assert.rejects(api.applyParamUpdates({}, prepared), { code: "MOGRT_CONTROLS_UNRESOLVED" });
  assert.equal(transactions.length, 0);
  const partial = await api.applyParamUpdates({}, prepared, { allowPartial: true });
  assert.deepEqual(partial.skipped, ["gone", "dup"]);
});

test("the index fallback must name the component's exact parameter count", async () => {
  const unnamed = param("", "old");
  const item = trackItem([[param("", 1), param("", 2)], [param("", 3), unnamed, param("", 5)]]);
  const { api } = service();
  const wrongCount = await api.prepareParamUpdates({}, item, [{ label: "slot", names: [], type: "value", value: "new", fallback: { paramIndex: 1, componentParamCount: 4 } }]);
  assert.deepEqual(wrongCount.missing, ["slot"]);
  const exact = await api.prepareParamUpdates({}, item, [{ label: "slot", names: [], type: "value", value: "new", fallback: { paramIndex: 1, componentParamCount: 3 } }]);
  assert.equal(exact.updates[0].param, unnamed);
  assert.equal(exact.updates[0].via, "fallback");
});

test("a rejected transaction or a readback mismatch throws", async () => {
  const item = () => trackItem([[param("Field", "a", { dropWrites: true })]]);
  const control = [{ label: "field", names: ["Field"], type: "value", value: "b" }];
  const rejecting = service({ reject: true }).api;
  await assert.rejects(rejecting.applyParamUpdates({}, await rejecting.prepareParamUpdates({}, item(), control)), { code: "MOGRT_SET_VALUE_REJECTED" });
  const silent = service().api;
  await assert.rejects(
    silent.applyParamUpdates({}, await silent.prepareParamUpdates({}, item(), control)),
    (error) => error.code === "MOGRT_READBACK_MISMATCH" && error.details.residual_mutation === "present"
  );
});

test("a value write rejected after time variation was turned off reports what stayed changed", async () => {
  const title = param("Title Text", "old", { timeVarying: true });
  const item = trackItem([[title, param("Scale", 100)]]);
  let calls = 0;
  const api = createMogrtParamService({
    zeroTime: () => ({ ticks: "0" }),
    runTransaction: (project, label, build) => {
      calls += 1;
      if (calls === 2) return false;
      for (const action of build()) action();
      return true;
    }
  });
  const prepared = await api.prepareParamUpdates({}, item, [
    { label: "title", names: ["Title Text"], type: "value", value: "new" },
    { label: "scale", names: ["Scale"], type: "value", value: 80 }
  ]);
  await assert.rejects(api.applyParamUpdates({}, prepared), (error) => {
    assert.equal(error.code, "MOGRT_SET_VALUE_REJECTED");
    assert.deepEqual(error.details, {
      stage: "set_value",
      residual_mutation: "present",
      time_varying_changed: ["title"],
      values_written: "none",
      user_action_required: true
    });
    return true;
  });
  assert.equal(title.state.timeVarying, false);
  assert.equal(title.state.value, "old");
});

test("a value write that throws after time variation was turned off reports an unknown state", async () => {
  const item = trackItem([[param("Field", "a", { timeVarying: true })]]);
  let calls = 0;
  const api = createMogrtParamService({
    zeroTime: () => ({ ticks: "0" }),
    runTransaction: (project, label, build) => {
      calls += 1;
      if (calls === 2) throw new Error("host transaction failed");
      for (const action of build()) action();
      return true;
    }
  });
  const prepared = await api.prepareParamUpdates({}, item, [{ label: "field", names: ["Field"], type: "value", value: "b" }]);
  await assert.rejects(
    api.applyParamUpdates({}, prepared),
    (error) => error.code === "MOGRT_SET_VALUE_FAILED"
      && error.details.residual_mutation === "unknown"
      && error.details.values_written === "unknown"
      && error.details.user_action_required === true
      && error.details.time_varying_changed[0] === "field"
  );
});

test("a rejected value write with no earlier change reports no residual mutation", async () => {
  const item = trackItem([[param("Field", "a")]]);
  const { api } = service({ reject: true });
  const prepared = await api.prepareParamUpdates({}, item, [{ label: "field", names: ["Field"], type: "value", value: "b" }]);
  await assert.rejects(
    api.applyParamUpdates({}, prepared),
    (error) => error.code === "MOGRT_SET_VALUE_REJECTED" && error.details.residual_mutation === "none" && error.details.user_action_required === false
  );
});

test("a time-variation transaction that throws reports an unknown state", async () => {
  const item = trackItem([[param("Field", "a", { timeVarying: true })]]);
  const api = createMogrtParamService({ zeroTime: () => ({ ticks: "0" }), runTransaction: () => { throw new Error("host failed"); } });
  const prepared = await api.prepareParamUpdates({}, item, [{ label: "field", names: ["Field"], type: "value", value: "b" }]);
  await assert.rejects(
    api.applyParamUpdates({}, prepared),
    (error) => error.code === "MOGRT_TIME_VARYING_FAILED" && error.details.residual_mutation === "unknown" && error.details.user_action_required === true
  );
});

test("a numeric value written and read back in the official { value } shape verifies", async () => {
  const opacity = param("Opacity", 100);
  const item = trackItem([[opacity]]);
  const { api } = service();
  const prepared = await api.prepareParamUpdates({}, item, [{ label: "opacity", names: ["Opacity"], type: "value", value: 30 }]);
  const result = await api.applyParamUpdates({}, prepared);
  assert.equal(result.written, 1);
  assert.equal(opacity.state.value, 30);
  assert.deepEqual(await opacity.getValueAtTime({ ticks: "0" }), { value: 30 });
});

test("an existing text document read in the { value } shape is preserved", async () => {
  const original = JSON.stringify({ textEditValue: "placeholder", fontTextRunLength: [11], fontSizeEditValue: [36], fontFaceEditValue: ["Synthetic Sans"] });
  const title = param("Title Text", original);
  const item = trackItem([[title]]);
  const { api } = service();
  const prepared = await api.prepareParamUpdates({}, item, [{ label: "title", names: ["Title Text"], type: "text", value: "Synthetic line" }]);
  assert.equal(typeof prepared.updates[0].value, "string");
  await api.applyParamUpdates({}, prepared);
  const stored = JSON.parse(title.state.value);
  assert.equal(stored.textEditValue, "Synthetic line");
  assert.deepEqual(stored.fontTextRunLength, ["Synthetic line".length]);
  assert.deepEqual(stored.fontSizeEditValue, [36]);
  assert.deepEqual(stored.fontFaceEditValue, ["Synthetic Sans"]);
});

test("readParamValue unwraps { value } and passes other results through", async () => {
  assert.equal(await readParamValue({ getValueAtTime: async () => ({ value: 0 }) }, null), 0);
  assert.equal(await readParamValue({ getValueAtTime: async () => ({ value: "" }) }, null), "");
  assert.equal(await readParamValue({ getValueAtTime: async () => 7 }, null), 7);
});

test("plain and malformed text values fall back to plain text", () => {
  assert.equal(buildTextValue("plain", "next"), "next");
  assert.equal(buildTextValue("{not json", "next"), "next");
  assert.equal(readTextValue(undefined), "");
  assert.equal(readTextValue(textDocument("kept")), "kept");
});
