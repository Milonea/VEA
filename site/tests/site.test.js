"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const core = require("../assets/demo-core.js");
const i18n = require("../assets/i18n.js");

const siteRoot = path.resolve(__dirname, "..");
const { SAMPLE, INSTRUCTIONS } = core;

function plan(instructionIds, settings) {
  return core.buildPlan({
    durationMs: SAMPLE.durationMs,
    segments: SAMPLE.segments,
    settings,
    instructions: instructionIds.map((id) => INSTRUCTIONS[id])
  });
}

const text = (lang) => (id) => i18n.translate(lang, `seg.${id}`);

test("silences shorter than the threshold are never cut candidates", () => {
  const silences = core.findSilences(SAMPLE.segments, SAMPLE.durationMs, 1200);
  assert.ok(silences.length > 0);
  for (const silence of silences) assert.ok(silence.endMs - silence.startMs >= 1200);
  const strict = core.findSilences(SAMPLE.segments, SAMPLE.durationMs, 3000);
  assert.ok(strict.length < silences.length);
});

test("preserve instruction wins over silence removal", () => {
  const withPreserve = plan(["preserveJoke"]);
  const without = plan([]);
  assert.equal(withPreserve.status, "ready");
  assert.ok(withPreserve.protectedCandidates.length >= 1);
  const preserve = INSTRUCTIONS.preserveJoke;
  for (const cut of withPreserve.cuts) {
    assert.ok(cut.endMs <= preserve.startMs || cut.startMs >= preserve.endMs, "no cut inside the preserved range");
  }
  assert.ok(withPreserve.outputDurationMs > without.outputDurationMs);
});

test("speech is never cut by silence rules alone", () => {
  for (const minSilenceMs of [400, 1200, 3000]) {
    for (const paddingMs of [0, 150, 500]) {
      const result = plan([], { minSilenceMs, paddingMs });
      for (const cut of result.cuts) {
        for (const segment of SAMPLE.segments) {
          assert.ok(cut.endMs <= segment.startMs || cut.startMs >= segment.endMs, `cut overlaps ${segment.id}`);
        }
      }
    }
  }
});

test("delete instruction removes its range and keeps are its complement", () => {
  const result = plan(["deleteAside"]);
  const target = INSTRUCTIONS.deleteAside;
  assert.ok(result.cuts.some((cut) => cut.startMs <= target.startMs && cut.endMs >= target.endMs));
  const keptMs = result.keeps.reduce((sum, keep) => sum + keep.endMs - keep.startMs, 0);
  const cutMs = result.cuts.reduce((sum, cut) => sum + cut.endMs - cut.startMs, 0);
  assert.equal(keptMs + cutMs, SAMPLE.durationMs);
  assert.equal(result.outputDurationMs, keptMs);
  const cues = core.retimeCues(SAMPLE.segments, result.keeps);
  assert.ok(!cues.some((cue) => cue.segmentId === "s7"), "deleted utterance has no cue");
});

test("conflicting or invalid instructions block the plan", () => {
  const conflict = plan(["deleteAside", "conflictKeep"]);
  assert.equal(conflict.status, "blocked");
  assert.deepEqual(conflict.conflicts.map((item) => item.code), ["keep_delete_overlap"]);
  assert.deepEqual(conflict.cuts, []);
  const invalid = plan(["invalidRange"]);
  assert.equal(invalid.status, "blocked");
  assert.deepEqual(invalid.conflicts.map((item) => item.code), ["out_of_range"]);
  const reversed = core.validateInstructions([{ id: "x", kind: "delete", startMs: 5000, endMs: 1000 }], 60000);
  assert.deepEqual(reversed.map((item) => item.code), ["reversed_range"]);
  const preserveDelete = core.validateInstructions([
    { id: "a", kind: "preserve", startMs: 0, endMs: 5000 },
    { id: "b", kind: "delete", startMs: 4000, endMs: 6000 }
  ], 60000);
  assert.deepEqual(preserveDelete.map((item) => item.code), ["preserve_delete_overlap"]);
  assert.deepEqual(core.approve(conflict), { ok: false, code: "PLAN_BLOCKED" });
});

test("same inputs give the same fingerprint; changes make approval stale", () => {
  const first = plan(["preserveJoke", "deleteAside"]);
  const again = plan(["deleteAside", "preserveJoke"]);
  assert.equal(core.planFingerprint(first), core.planFingerprint(again));
  const approval = core.approve(first);
  assert.ok(approval.ok);
  assert.match(approval.record.approvalId, /^APR-[0-9A-F]{8}$/);
  assert.equal(core.approvalState(approval.record, again), "approved");
  assert.equal(core.approvalState(null, again), "none");
  const changed = plan(["preserveJoke", "deleteAside"], { minSilenceMs: 2000 });
  assert.equal(core.approvalState(approval.record, changed), "stale");
});

test("handoff is refused without a current approval and built from the approved plan", () => {
  const current = plan(["preserveJoke", "deleteAside"]);
  assert.deepEqual(core.buildHandoff(null, current, SAMPLE.segments, text("ko")), { ok: false, code: "APPROVAL_NOT_ISSUED" });
  const { record } = core.approve(current);
  const stale = plan(["preserveJoke"]);
  assert.deepEqual(core.buildHandoff(record, stale, SAMPLE.segments, text("ko")), { ok: false, code: "APPROVAL_STALE" });
  const blocked = plan(["invalidRange"]);
  assert.deepEqual(core.buildHandoff(record, blocked, SAMPLE.segments, text("ko")), { ok: false, code: "PLAN_BLOCKED" });

  const built = core.buildHandoff(record, current, SAMPLE.segments, text("en"));
  assert.ok(built.ok);
  assert.equal(built.approvalId, record.approvalId);
  assert.match(built.srt, /^1\n00:00:00,\d{3} --> 00:00:\d{2},\d{3}\n/);
  let previousEnd = 0;
  for (const cue of built.cues) {
    assert.ok(cue.startMs >= previousEnd, "cues are ordered and do not overlap");
    assert.ok(cue.endMs <= current.outputDurationMs);
    previousEnd = cue.endMs;
  }
  for (const row of built.timeMap) {
    assert.equal(row.endMs - row.startMs, row.outEndMs - row.outStartMs, "time map preserves durations");
  }
  assert.ok(built.srt.includes(i18n.translate("en", "seg.s8")));
});

test("srt and clock formatting", () => {
  assert.equal(core.formatSrtTime(0), "00:00:00,000");
  assert.equal(core.formatSrtTime(3723045), "01:02:03,045");
  assert.equal(core.formatClock(61500), "01:01.5");
  assert.deepEqual(core.mergeRanges([{ startMs: 5, endMs: 10 }, { startMs: 0, endMs: 6 }, { startMs: 20, endMs: 20 }]), [{ startMs: 0, endMs: 10 }]);
});

test("korean and english dictionaries have identical keys", () => {
  const ko = Object.keys(i18n.MESSAGES.ko).sort();
  const en = Object.keys(i18n.MESSAGES.en).sort();
  assert.deepEqual(en, ko);
});

test("every dynamic message the demo can show exists in both languages", () => {
  const keys = [
    "plan.ready", "plan.blocked", "approval.none", "approval.approved", "approval.stale", "approval.blocked",
    "handoff.idle", "handoff.ok", "handoff.PLAN_BLOCKED", "handoff.APPROVAL_NOT_ISSUED", "handoff.APPROVAL_STALE",
    "conflict.reversed_range", "conflict.out_of_range", "conflict.preserve_delete_overlap", "conflict.keep_delete_overlap",
    ...Object.keys(INSTRUCTIONS).map((id) => `instr.${id}`),
    ...SAMPLE.segments.map((segment) => `seg.${segment.id}`)
  ];
  for (const lang of i18n.SUPPORTED) {
    for (const key of keys) assert.ok(key in i18n.MESSAGES[lang], `${lang}:${key}`);
  }
});

test("translate falls back to korean and fills placeholders", () => {
  assert.equal(i18n.translate("en", "approval.approved", { id: "APR-1" }), "Approved: APR-1");
  assert.equal(i18n.translate("fr", "nav.demo"), i18n.MESSAGES.ko["nav.demo"]);
  assert.equal(i18n.translate("en", "missing.key"), "missing.key");
});

test("language resolution order: query, stored choice, browser, korean", () => {
  assert.equal(i18n.resolveLanguage("?lang=en", "ko", ["ko-KR"]), "en");
  assert.equal(i18n.resolveLanguage("?lang=xx", "en", ["ko-KR"]), "en");
  assert.equal(i18n.resolveLanguage("", null, ["fr-FR", "en-US"]), "en");
  assert.equal(i18n.resolveLanguage("", null, ["fr-FR"]), "ko");
});

test("html pages only reference keys present in the dictionaries", () => {
  for (const file of ["index.html", "demo.html"]) {
    const html = fs.readFileSync(path.join(siteRoot, file), "utf8");
    const keys = new Set();
    for (const match of html.matchAll(/data-i18n(?:-title)?="([^"]+)"/g)) keys.add(match[1]);
    for (const match of html.matchAll(/data-i18n-attr="([^"]+)"/g)) {
      for (const pair of match[1].split(";")) keys.add(pair.split(":")[1].trim());
    }
    assert.ok(keys.size > 10, `${file} uses i18n keys`);
    for (const key of keys) {
      for (const lang of i18n.SUPPORTED) assert.ok(key in i18n.MESSAGES[lang], `${file} ${lang}:${key}`);
    }
  }
});

test("withLang carries the language on in-site links only", () => {
  assert.equal(i18n.withLang("demo.html", "en"), "demo.html?lang=en");
  assert.equal(i18n.withLang("index.html#features", "en"), "index.html?lang=en#features");
  assert.equal(i18n.withLang("demo.html?lang=ko&x=1#a", "en"), "demo.html?lang=en&x=1#a");
  assert.equal(i18n.withLang("#main", "en"), "#main");
  assert.equal(i18n.withLang("https://github.com/Milonea/VEA", "en"), "https://github.com/Milonea/VEA");
  assert.equal(i18n.withLang("mailto:x@example.com", "en"), "mailto:x@example.com");
  assert.equal(i18n.withLang("//example.com/a", "en"), "//example.com/a");
});

test("a refused handoff request is dropped once approval arrives; it never auto-builds", () => {
  const current = plan(["preserveJoke", "deleteAside"]);
  let request = core.requestHandoff(null, current, SAMPLE.segments, text("ko"));
  assert.equal(request.status, "refused");
  assert.equal(request.result.code, "APPROVAL_NOT_ISSUED");
  assert.equal(core.reconcileHandoffRequest(request, null, current), request, "same state keeps the refusal visible");
  const { record } = core.approve(current);
  request = core.reconcileHandoffRequest(request, record, current);
  assert.equal(request, null, "approval alone does not build");
  request = core.requestHandoff(record, current, SAMPLE.segments, text("ko"));
  assert.equal(request.status, "built");
  assert.equal(core.reconcileHandoffRequest(request, record, current), request);
});

test("a built handoff is invalidated when the plan changes and re-approval does not rebuild", () => {
  const original = plan(["preserveJoke", "deleteAside"]);
  const first = core.approve(original).record;
  let request = core.requestHandoff(first, original, SAMPLE.segments, text("ko"));
  assert.equal(request.status, "built");

  const changed = plan(["preserveJoke", "deleteAside"], { minSilenceMs: 2000 });
  request = core.reconcileHandoffRequest(request, first, changed);
  assert.equal(request.status, "refused");
  assert.equal(request.result.code, "APPROVAL_STALE");
  assert.equal(request.invalidated, true);

  const second = core.approve(changed).record;
  assert.notEqual(second.approvalId, first.approvalId);
  assert.equal(core.reconcileHandoffRequest(request, second, changed), null, "re-approval clears the stale result without building");

  const built = core.requestHandoff(second, changed, SAMPLE.segments, text("ko"));
  const reverted = core.reconcileHandoffRequest(core.reconcileHandoffRequest(built, second, original), first, original);
  assert.equal(reverted, null, "returning to an older approved plan does not resurrect a bundle");

  const blocked = plan(["invalidRange"]);
  assert.equal(core.reconcileHandoffRequest(built, second, blocked).result.code, "PLAN_BLOCKED");
});
