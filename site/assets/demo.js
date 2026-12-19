/*
 * VEA 데모 화면 연결. 계산은 demo-core.js, 문구는 i18n.js에 있습니다.
 * 네트워크 요청을 하지 않습니다.
 */
(function () {
  "use strict";

  const core = window.VEADemo;
  const segments = core.SAMPLE.segments;

  function byId(id) {
    return document.getElementById(id);
  }

  function seconds(ms) {
    return `${(ms / 1000).toFixed(2).replace(/0$/, "")} s`;
  }

  function percent(ms) {
    return `${(ms / core.SAMPLE.durationMs) * 100}%`;
  }

  function rangeLabel(range) {
    return `${core.formatClock(range.startMs)} – ${core.formatClock(range.endMs)}`;
  }

  window.VEAI18n.ready.then((i18n) => {
    const minGap = byId("min-gap");
    const padding = byId("padding");
    const checks = Array.from(document.querySelectorAll("[data-instruction]"));
    let approval = null;
    let handoffRequest = null;
    const textFor = (id) => i18n.t(`seg.${id}`);

    function currentPlan() {
      const instructions = checks.filter((box) => box.checked).map((box) => core.INSTRUCTIONS[box.getAttribute("data-instruction")]);
      return core.buildPlan({
        durationMs: core.SAMPLE.durationMs,
        segments,
        settings: { minSilenceMs: Number(minGap.value), paddingMs: Number(padding.value) },
        instructions
      });
    }

    function block(className, range, title) {
      const element = document.createElement("span");
      element.className = `block ${className}`;
      element.style.left = percent(range.startMs);
      element.style.width = percent(range.endMs - range.startMs);
      element.title = `${title} ${rangeLabel(range)}`;
      return element;
    }

    function renderTimeline(plan) {
      const timeline = byId("timeline");
      timeline.replaceChildren();
      for (const segment of segments) timeline.append(block("speech", segment, i18n.t("legend.speech")));
      if (plan.status !== "ready") return;
      for (const cut of plan.silenceCuts) timeline.append(block("cut", cut, i18n.t("legend.cut")));
      for (const range of plan.deleteRanges) timeline.append(block("delete", range, i18n.t("legend.delete")));
      for (const range of plan.protectedCandidates) timeline.append(block("protected", range, i18n.t("legend.protected")));
    }

    function renderHandoff(plan) {
      const status = byId("handoff-status");
      const output = byId("handoff-output");
      handoffRequest = core.reconcileHandoffRequest(handoffRequest, approval, plan);
      if (!handoffRequest) {
        status.textContent = i18n.t("handoff.idle");
        status.dataset.state = "idle";
        output.hidden = true;
        return;
      }
      if (handoffRequest.status !== "built") {
        status.textContent = i18n.t(`handoff.${handoffRequest.result.code}`);
        status.dataset.state = "refused";
        output.hidden = true;
        return;
      }
      /* 언어가 바뀌었을 수 있으므로 같은 승인·계획으로 자막 문구만 다시 만듭니다. */
      const result = core.buildHandoff(approval, plan, segments, textFor);
      status.textContent = i18n.t("handoff.ok", { id: result.approvalId });
      status.dataset.state = "ok";
      byId("srt-output").textContent = result.srt;
      const body = byId("timemap-body");
      body.replaceChildren();
      result.timeMap.forEach((row, index) => {
        const tr = document.createElement("tr");
        for (const text of [String(index + 1), rangeLabel(row), rangeLabel({ startMs: row.outStartMs, endMs: row.outEndMs })]) {
          const td = document.createElement("td");
          td.textContent = text;
          tr.append(td);
        }
        body.append(tr);
      });
      output.hidden = false;
    }

    function render() {
      const plan = currentPlan();
      byId("min-gap-value").textContent = seconds(Number(minGap.value));
      byId("padding-value").textContent = seconds(Number(padding.value));

      const planStatus = byId("plan-status");
      planStatus.textContent = i18n.t(plan.status === "ready" ? "plan.ready" : "plan.blocked");
      planStatus.dataset.state = plan.status;

      const conflictList = byId("conflicts");
      conflictList.replaceChildren();
      for (const conflict of plan.conflicts) {
        const item = document.createElement("li");
        const ids = conflict.ids.map((id) => `“${i18n.t(`instr.${id}`)}”`).join(" ↔ ");
        item.textContent = i18n.t(`conflict.${conflict.code}`, { ids });
        conflictList.append(item);
      }

      renderTimeline(plan);
      const ready = plan.status === "ready";
      byId("sum-source").textContent = core.formatClock(plan.durationMs);
      byId("sum-output").textContent = ready ? core.formatClock(plan.outputDurationMs) : "—";
      byId("sum-saved").textContent = ready ? seconds(plan.durationMs - plan.outputDurationMs) : "—";
      byId("sum-cuts").textContent = ready ? String(plan.cuts.length) : "—";
      byId("sum-protected").textContent = ready ? String(plan.protectedCandidates.length) : "—";

      const approvalStatus = byId("approval-status");
      byId("approve").disabled = !ready;
      const state = core.approvalState(approval, plan);
      if (!ready) {
        approvalStatus.textContent = i18n.t("approval.blocked");
        approvalStatus.dataset.state = "blocked";
      } else if (state === "approved") {
        approvalStatus.textContent = i18n.t("approval.approved", { id: approval.approvalId });
        approvalStatus.dataset.state = "approved";
      } else if (state === "stale") {
        approvalStatus.textContent = i18n.t("approval.stale", { id: approval.approvalId });
        approvalStatus.dataset.state = "stale";
      } else {
        approvalStatus.textContent = i18n.t("approval.none");
        approvalStatus.dataset.state = "none";
      }
      renderHandoff(plan);
    }

    minGap.addEventListener("input", render);
    padding.addEventListener("input", render);
    for (const box of checks) box.addEventListener("change", render);
    byId("approve").addEventListener("click", () => {
      const result = core.approve(currentPlan());
      if (result.ok) approval = result.record;
      render();
    });
    byId("build").addEventListener("click", () => {
      handoffRequest = core.requestHandoff(approval, currentPlan(), segments, textFor);
      render();
    });
    byId("reset").addEventListener("click", () => {
      minGap.value = String(core.DEFAULT_SETTINGS.minSilenceMs);
      padding.value = String(core.DEFAULT_SETTINGS.paddingMs);
      for (const box of checks) box.checked = box.defaultChecked;
      approval = null;
      handoffRequest = null;
      render();
    });
    i18n.onChange(render);
    render();
  });
})();
