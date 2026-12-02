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
