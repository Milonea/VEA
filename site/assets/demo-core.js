/*
 * VEA 홈페이지 데모 계산 모듈 (브라우저·Node.js 공용).
 *
 * 실제 엔진(`vea` CLI)을 호출하지 않는 교육용 시뮬레이션입니다. 엔진의 공개
 * 원칙(보존 지시 우선, 충돌 시 실행 차단, 승인 뒤 변경 시 재승인, 컷 이후
 * 시간축 자막)을 합성 데이터로 보여 주기 위한 단순화된 계산만 담습니다.
 * 모든 시간은 정수 밀리초로 다룹니다.
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.VEADemo = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  /** 합성 60초 녹화. 실제 미디어나 개인 데이터가 아닙니다. */
  const SAMPLE = Object.freeze({
    durationMs: 60000,
    fps: 30,
    segments: Object.freeze([
      { id: "s1", startMs: 600, endMs: 4200 },
      { id: "s2", startMs: 5800, endMs: 10400 },
      { id: "s3", startMs: 11000, endMs: 17200 },
      { id: "s4", startMs: 20100, endMs: 22300 },
      { id: "s5", startMs: 24800, endMs: 31600 },
      { id: "s6", startMs: 35400, endMs: 41800 },
      { id: "s7", startMs: 44200, endMs: 48600 },
      { id: "s8", startMs: 50300, endMs: 57900 }
    ].map(Object.freeze))
  });

  /** 데모에서 켜고 끌 수 있는 의뢰서 지시. */
  const INSTRUCTIONS = Object.freeze({
    preserveJoke: Object.freeze({ id: "preserveJoke", kind: "preserve", startMs: 17000, endMs: 25000 }),
    deleteAside: Object.freeze({ id: "deleteAside", kind: "delete", startMs: 43800, endMs: 49200 }),
    conflictKeep: Object.freeze({ id: "conflictKeep", kind: "keep", startMs: 46000, endMs: 48000 }),
    invalidRange: Object.freeze({ id: "invalidRange", kind: "delete", startMs: 58000, endMs: 70000 })
  });

  const DEFAULT_SETTINGS = Object.freeze({ minSilenceMs: 1200, paddingMs: 150 });

  function overlaps(a, b) {
    return a.startMs < b.endMs && b.startMs < a.endMs;
  }

  /** 의뢰서 지시를 검사해 충돌 목록을 돌려줍니다. 하나라도 있으면 실행을 막습니다. */
  function validateInstructions(instructions, durationMs) {
    const conflicts = [];
    for (const item of instructions) {
      if (!(item.startMs < item.endMs)) {
        conflicts.push({ code: "reversed_range", ids: [item.id] });
      } else if (item.startMs < 0 || item.endMs > durationMs) {
        conflicts.push({ code: "out_of_range", ids: [item.id] });
      }
    }
    for (let i = 0; i < instructions.length; i += 1) {
      for (let j = i + 1; j < instructions.length; j += 1) {
        const a = instructions[i];
        const b = instructions[j];
        if (!overlaps(a, b)) continue;
        const kinds = new Set([a.kind, b.kind]);
        if (kinds.has("delete") && kinds.has("preserve")) {
          conflicts.push({ code: "preserve_delete_overlap", ids: [a.id, b.id] });
        } else if (kinds.has("delete") && kinds.has("keep")) {
          conflicts.push({ code: "keep_delete_overlap", ids: [a.id, b.id] });
        }
      }
    }
    return conflicts;
  }

  /** 발화 사이(앞·뒤 포함)의 무음 중 기준 이상인 구간을 찾습니다. */
  function findSilences(segments, durationMs, minSilenceMs) {
    const sorted = [...segments].sort((a, b) => a.startMs - b.startMs);
    const silences = [];
    let cursor = 0;
    for (const segment of sorted) {
      if (segment.startMs - cursor >= minSilenceMs) {
        silences.push({ startMs: cursor, endMs: segment.startMs });
      }
      cursor = Math.max(cursor, segment.endMs);
    }
    if (durationMs - cursor >= minSilenceMs) {
      silences.push({ startMs: cursor, endMs: durationMs });
    }
    return silences;
  }

  function mergeRanges(ranges) {
    const sorted = ranges
      .filter((range) => range.endMs > range.startMs)
      .map((range) => ({ startMs: range.startMs, endMs: range.endMs }))
      .sort((a, b) => a.startMs - b.startMs);
    const merged = [];
    for (const range of sorted) {
      const last = merged[merged.length - 1];
      if (last && range.startMs <= last.endMs) {
        last.endMs = Math.max(last.endMs, range.endMs);
      } else {
        merged.push(range);
      }
    }
    return merged;
  }

  function complement(cuts, durationMs) {
    const keeps = [];
    let cursor = 0;
    for (const cut of cuts) {
      if (cut.startMs > cursor) keeps.push({ startMs: cursor, endMs: cut.startMs });
      cursor = Math.max(cursor, cut.endMs);
    }
    if (cursor < durationMs) keeps.push({ startMs: cursor, endMs: durationMs });
    let outCursor = 0;
    return keeps.map((keep) => {
      const mapped = { ...keep, outStartMs: outCursor, outEndMs: outCursor + (keep.endMs - keep.startMs) };
      outCursor = mapped.outEndMs;
      return mapped;
    });
  }

  /**
   * 편집 계획을 만듭니다. 충돌이 있으면 `blocked` 상태로 컷 없이 돌려줍니다
   * (엔진의 `prepare` 코드 2 차단과 같은 원칙).
   */
  function buildPlan(options) {
    const durationMs = options.durationMs;
    const settings = { ...DEFAULT_SETTINGS, ...(options.settings || {}) };
    const instructions = options.instructions || [];
    const conflicts = validateInstructions(instructions, durationMs);
    const base = { durationMs, settings, instructionIds: instructions.map((item) => item.id).sort() };
    if (conflicts.length > 0) {
      return { ...base, status: "blocked", conflicts, cuts: [], protectedCandidates: [], keeps: [], outputDurationMs: null };
    }
    const preserves = instructions.filter((item) => item.kind === "preserve" || item.kind === "keep");
    const deletes = instructions.filter((item) => item.kind === "delete");
    const candidates = findSilences(options.segments, durationMs, settings.minSilenceMs)
      .map((silence) => ({
        startMs: silence.startMs === 0 ? 0 : silence.startMs + settings.paddingMs,
        endMs: silence.endMs === durationMs ? durationMs : silence.endMs - settings.paddingMs
      }))
      .filter((candidate) => candidate.endMs > candidate.startMs);
    const protectedCandidates = [];
    const silenceCuts = [];
    for (const candidate of candidates) {
      if (preserves.some((item) => overlaps(item, candidate))) {
        protectedCandidates.push({ ...candidate, reason: "preserve" });
      } else {
        silenceCuts.push({ ...candidate, source: "silence" });
      }
    }
    const cuts = mergeRanges([...silenceCuts, ...deletes]);
    const keeps = complement(cuts, durationMs);
    const outputDurationMs = keeps.reduce((total, keep) => total + (keep.endMs - keep.startMs), 0);
    return {
      ...base,
      status: "ready",
      conflicts: [],
      silenceCuts,
      deleteRanges: deletes.map((item) => ({ startMs: item.startMs, endMs: item.endMs, id: item.id })),
      cuts,
      protectedCandidates,
      keeps,
      outputDurationMs
    };
  }

  /** 원본 시간축 발화를 컷 이후 시간축 자막 큐로 옮기고, 컷에서 나눕니다. */
  function retimeCues(segments, keeps) {
    const cues = [];
    for (const segment of segments) {
      let part = 0;
      for (const keep of keeps) {
        const startMs = Math.max(segment.startMs, keep.startMs);
        const endMs = Math.min(segment.endMs, keep.endMs);
        if (endMs <= startMs) continue;
        part += 1;
        cues.push({
          segmentId: segment.id,
          part,
          startMs: keep.outStartMs + (startMs - keep.startMs),
          endMs: keep.outStartMs + (endMs - keep.startMs)
        });
      }
    }
    return cues.sort((a, b) => a.startMs - b.startMs);
  }

  function pad(value, width) {
    return String(value).padStart(width, "0");
  }

  function formatSrtTime(ms) {
    const total = Math.max(0, Math.round(ms));
    const hours = Math.floor(total / 3600000);
    const minutes = Math.floor((total % 3600000) / 60000);
    const seconds = Math.floor((total % 60000) / 1000);
    return `${pad(hours, 2)}:${pad(minutes, 2)}:${pad(seconds, 2)},${pad(total % 1000, 3)}`;
  }

  function formatClock(ms) {
    const total = Math.max(0, Math.round(ms));
    const minutes = Math.floor(total / 60000);
    const seconds = (total % 60000) / 1000;
    return `${pad(minutes, 2)}:${seconds.toFixed(1).padStart(4, "0")}`;
  }

  /** `textFor(segmentId)`로 언어별 문장을 받아 SRT 문자열을 만듭니다. */
  function toSrt(cues, textFor) {
    return cues
      .map((cue, index) => `${index + 1}\n${formatSrtTime(cue.startMs)} --> ${formatSrtTime(cue.endMs)}\n${textFor(cue.segmentId)}\n`)
      .join("\n");
  }

  /** 계획 내용의 FNV-1a 32비트 지문. 같은 입력·설정·지시이면 같은 값입니다. */
  function planFingerprint(plan) {
    const canonical = JSON.stringify({
      durationMs: plan.durationMs,
      settings: { minSilenceMs: plan.settings.minSilenceMs, paddingMs: plan.settings.paddingMs },
      instructionIds: plan.instructionIds,
      status: plan.status,
      cuts: plan.cuts.map((cut) => [cut.startMs, cut.endMs])
    });
    let hash = 0x811c9dc5;
    for (let index = 0; index < canonical.length; index += 1) {
      hash ^= canonical.charCodeAt(index);
      hash = Math.imul(hash, 0x01000193) >>> 0;
    }
    return hash.toString(16).padStart(8, "0");
  }

  /** 승인 기록을 만듭니다. 차단된 계획은 승인할 수 없습니다. */
  function approve(plan) {
    if (plan.status !== "ready") {
      return { ok: false, code: "PLAN_BLOCKED" };
    }
    const fingerprint = planFingerprint(plan);
    return { ok: true, record: { approvalId: `APR-${fingerprint.toUpperCase()}`, fingerprint } };
  }

  /** 현재 계획과 승인 기록의 결속 상태: none · approved · stale. */
  function approvalState(record, plan) {
    if (!record) return "none";
    return record.fingerprint === planFingerprint(plan) ? "approved" : "stale";
  }

  /** 인계 묶음 생성. 승인이 없거나 낡았으면 아무것도 만들지 않습니다(fail-closed). */
  function buildHandoff(record, plan, segments, textFor) {
    const state = approvalState(record, plan);
    if (plan.status !== "ready") return { ok: false, code: "PLAN_BLOCKED" };
    if (state === "none") return { ok: false, code: "APPROVAL_NOT_ISSUED" };
    if (state === "stale") return { ok: false, code: "APPROVAL_STALE" };
    const cues = retimeCues(segments, plan.keeps);
    return {
      ok: true,
      approvalId: record.approvalId,
      cues,
      srt: toSrt(cues, textFor),
      timeMap: plan.keeps.map((keep) => ({ ...keep }))
    };
  }

  function requestKey(record, plan) {
    return { approvalId: record ? record.approvalId : null, fingerprint: planFingerprint(plan) };
  }

  /**
   * "인계 묶음 생성"을 한 번 누른 결과를 요청 기록으로 남깁니다. 생성 결과나
   * 거부 사유는 그때의 승인 ID·계획 지문에만 묶이며, 나중에 승인하거나 계획을
   * 바꿔도 자동으로 다시 생성하지 않습니다.
   */
  function requestHandoff(record, plan, segments, textFor) {
    const result = buildHandoff(record, plan, segments, textFor);
    return { ...requestKey(record, plan), status: result.ok ? "built" : "refused", result };
  }

  /**
   * 화면을 다시 그릴 때 요청 기록이 아직 현재 승인·계획에 해당하는지 봅니다.
   * - 거부 기록: 승인이나 계획이 바뀌면 지웁니다(null). 다시 눌러야 합니다.
   * - 생성 기록: 승인이나 계획이 바뀌면 그때의 거부 사유로 바꿔 무효화합니다.
   *   이 거부 기록도 이후 승인·계획이 바뀌면 지워지므로 자동 재생성은 없습니다.
   */
  function reconcileHandoffRequest(request, record, plan) {
    if (!request) return null;
    const current = requestKey(record, plan);
    const unchanged = request.approvalId === current.approvalId && request.fingerprint === current.fingerprint;
    if (unchanged) return request;
    if (request.status === "refused") return null;
    const state = approvalState(record, plan);
    let code = "APPROVAL_STALE";
    if (plan.status !== "ready") code = "PLAN_BLOCKED";
    else if (state === "none") code = "APPROVAL_NOT_ISSUED";
    return { ...current, status: "refused", result: { ok: false, code }, invalidated: true };
  }

  return Object.freeze({
    SAMPLE,
    INSTRUCTIONS,
    DEFAULT_SETTINGS,
    validateInstructions,
    findSilences,
    mergeRanges,
    buildPlan,
    retimeCues,
    formatSrtTime,
    formatClock,
    toSrt,
    planFingerprint,
    approve,
    approvalState,
    buildHandoff,
    requestHandoff,
    reconcileHandoffRequest
  });
});
