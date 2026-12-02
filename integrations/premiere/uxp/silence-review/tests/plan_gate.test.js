const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(require.resolve("../main.js"), "utf8");
const gate = source.slice(source.indexOf("function verifyPlanShape("), source.indexOf("function sequenceGuid("));
const verify = vm.runInNewContext(`${gate}; verifyPlanShape`);
const valid = () => ({
  schema_version: 1, reviewed_input: true, validation_status: "analysis_ready",
  actions: { auto_delete: false, implemented_mode: "review_markers_only" },
  analysis: { blocked: false, candidates: [{}] },
  premiere_project: { path: "fixture.prproj", sequence_name: "Fixture" },
});
test("reviewed ready plan passes, legacy and held plans are rejected", () => {
  verify(valid());
  for (const patch of [{ reviewed_input: false }, { reviewed_input: undefined }, { validation_status: "needs_review" }]) {
    assert.throws(() => verify({ ...valid(), ...patch }));
  }
});
test("apply reads disk plan and checks it before active context", () => {
  const apply = source.slice(source.indexOf("const { planFile, plan, splitMode: preparedSplitMode } = pending;"));
  assert.ok(apply.indexOf("await planFile.read()") < apply.indexOf("await getActiveContext(plan)"));
  assert.ok(apply.indexOf("verifyPlanShape(currentPlan)") < apply.indexOf("await getActiveContext(plan)"));
  assert.ok(apply.includes("JSON.stringify(currentPlan) !== JSON.stringify(plan)"));
});

test("plan changed during output selection prevents Save As", async () => {
  for (const change of [
    (plan) => { plan.validation_status = "needs_review"; },
    (plan) => { plan.analysis.candidates.push({ changed: true }); },
    () => {},
  ]) {
    const plan = valid();
    let diskPlan = structuredClone(plan);
    let saves = 0;
    const project = { path: "fixture.prproj", saveAs: async () => { saves += 1; return false; } };
    const context = {
      pending: { plan, planFile: { read: async () => JSON.stringify(diskPlan) }, splitMode: false },
      prepareButton: {}, applyButton: {}, selectedTargets: [],
      setStatus: () => {},
      getActiveContext: async () => ({ project }),
      chooseSplitMode: () => false,
      chooseOutput: async () => { change(diskPlan); return { path: "review.prproj" }; },
    };
    const applySource = source.slice(source.indexOf("async function applyReview()"), source.indexOf('prepareButton.addEventListener("click"'));
    const apply = vm.runInNewContext(`${gate}\n${applySource}\napplyReview`, context);
    await apply();
    assert.equal(saves, diskPlan.validation_status === "analysis_ready" && diskPlan.analysis.candidates.length === 1 ? 1 : 0);
  }
});
