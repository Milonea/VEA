"use strict";

const { sanitizeErrorMessage, sanitizeText } = require("./error-sanitizer");
const { approvalBinding, approvalBindingDigest, sha256Fingerprint } = require("./approval-binding");
const { applyDurationAfterInsert, inspectInsertedTrackItem } = require("./premiere-insert-readback");

/**
 * Injectable boundary for the UXP panel's path -> preflight -> Premiere flow.
 * The production adapters can call UXP/Premiere, while Node tests use plain
 * objects. No adapter in this module is allowed to mutate the source before
 * preflight succeeds.
 *
 * Approval is an ApprovalRecord issued by an ApprovalLedger (see
 * approval-binding.js), not a boolean. After preflight and immediately before
 * the host mutation, the flow rebuilds the binding from live state: the plan
 * id, the active project and sequence from premiere.getActiveTarget() (read
 * before and after the inputs are fingerprinted; a change in between stops the
 * flow), the input fingerprint from paths.fingerprintInput(), and the
 * operation fingerprint from the call arguments. Any difference from the
 * approved binding stops the flow and asks for a new approval.
 *
 * The writes use exactly what was verified: the video write receives the
 * verified target and resolved path, and the audio write receives the audio
 * path resolved during binding. Before the audio write the flow re-reads the
 * target and re-fingerprints that audio file; a change stops the audio write.
 * Every caller input is normalized once on entry into a deep-frozen execution
 * plan (createExecutionPlan). Preflight, approval binding, the operation
 * fingerprint and both writes read only that plan; the function never reads
 * its original arguments again except to detect, right before the audio
 * write, that the caller changed them (which stops that write). A
 * preflightConfig key that collides with an insertion field is rejected
 * instead of overriding it. Host adapters must write only to the `target`
 * they are given.
 */

const STAGES = ["execution_plan", "external_root", "asset_resolution", "cache", "preflight", "approval", "insert", "audio", "complete"];

function clone(value) {
  if (value === undefined) return undefined;
  return JSON.parse(JSON.stringify(value));
}

function stageResult(status, stage, extra = {}) {
  return {
    schema_version: 1,
    status,
    stage,
    stages: [],
    source_mutations: 0,
    external_writes: 0,
    rollback: { status: "not_needed", residual_mutation: "none" },
    residual_mutation: "none",
    ...clone(extra)
  };
}

function addStage(result, name, ok, code, message, details = {}) {
  result.stages.push({ name, ok, code, message, ...clone(details) });
  return result;
}

function errorMessage(error) {
  return sanitizeErrorMessage(error);
}

const RESIDUAL_STATES = Object.freeze(["present", "none", "unknown"]);
// Rollback statuses that describe an attempt or a readback. "not_needed" is the
// default for an untouched timeline, so after an insert it proves nothing.
const RECORDED_ROLLBACK_STATUSES = Object.freeze(["unavailable", "failed", "completed"]);

function isPlainObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function stageIsCompletedInsert(stage) {
  return isPlainObject(stage) && stage.ok === true && (stage.stage === "insert" || stage.name === "insert");
}

// Evidence that a clip which may have been inserted is gone: the rollback
// completed, or a timeline readback confirmed it is absent (readback: "absent").
function hasNoResidualEvidence(record) {
  return isPlainObject(record) && (record.status === "completed" || record.readback === "absent");
}

/**
 * Decide what a failed host write may have left on the timeline.
 *
 * inserted is true (the host confirmed the clip went in), false (the host
 * confirmed nothing was inserted) or null (unknown, e.g. the host threw). Only
 * inserted === false may claim residual_mutation "none" without a rollback
 * record. Once a clip may exist, a missing rollback record or one that only
 * says "not_needed" is not evidence that the clip is gone, and "none" is kept
 * only with a completed rollback or a readback of "absent"; otherwise the state
 * is "unknown" and the user must inspect the timeline before retrying.
 */
function normalizeInsertFailure({ inserted, rollback, residualMutation, sourceMutations, diagnostic }) {
  const insertedState = inserted === true || inserted === false ? inserted : null;
  const mayHaveInserted = insertedState !== false;
  const fallback = mayHaveInserted
    ? { status: "unavailable", residual_mutation: "unknown" }
    : { status: "not_needed", residual_mutation: "none" };
  let record = isPlainObject(rollback) ? clone(rollback) : null;
  let residual = residualMutation !== undefined && residualMutation !== null
    ? residualMutation
    : record && record.residual_mutation;
  if (!record || (mayHaveInserted && !RECORDED_ROLLBACK_STATUSES.includes(record.status))) {
    record = clone(fallback);
    residual = fallback.residual_mutation;
  }
  if (!RESIDUAL_STATES.includes(residual)) residual = fallback.residual_mutation;
  if (!mayHaveInserted && residual !== "none" && !RECORDED_ROLLBACK_STATUSES.includes(record.status)) {
    record.status = "unavailable";
  }
  // After a possible insert, "none" needs evidence: a completed rollback or an
  // explicit readback that found no residual clip. A bare "none" next to a
  // failed or unavailable rollback is only a claim, so it becomes "unknown".
  if (mayHaveInserted && residual === "none" && !hasNoResidualEvidence(record)) residual = "unknown";
  record.residual_mutation = residual;
  return {
    inserted: insertedState,
    rollback: record,
    residual_mutation: residual,
    source_mutations: Number.isInteger(sourceMutations) && sourceMutations >= 0 ? sourceMutations : 0,
    diagnostic: typeof diagnostic === "string" && diagnostic ? sanitizeText(diagnostic) : null
  };
}

function operationFailure(result) {
  const operation = result && result.operation;
  if (!operation || operation.status === "success") return null;
  const stages = Array.isArray(operation.stages) ? operation.stages : [];
  let failedStage = null;
  for (let index = stages.length - 1; index >= 0; index -= 1) {
    const stage = stages[index];
    if (stage && stage.ok === false) {
      failedStage = stage;
      break;
    }
  }
  const failureDetails = failedStage && isPlainObject(failedStage.details) ? failedStage.details : failedStage;
  const error = new Error((failedStage && (failedStage.message || failedStage.code)) || "video operation did not finish successfully");
  error.code = (failedStage && failedStage.code) || "video_operation_failed";
  // A completed insert stage proves the clip went in. Only an explicit
  // inserted === false proves it did not; anything else stays unknown (null).
  if (operation.inserted === true || stages.some(stageIsCompletedInsert)) error.inserted = true;
  else if (operation.inserted === false) error.inserted = false;
  else error.inserted = null;
  error.rollback = operation.rollback;
  error.residual_mutation = operation.residual_mutation;
  error.source_mutations = operation.source_mutations;
  error.diagnostic = failureDetails && failureDetails.diagnostic;
  return error;
}

function isPreflightCheck(check) {
  if (!check || typeof check !== "object" || Array.isArray(check)) return false;
  if (typeof check.name !== "string" || !check.name.trim() || typeof check.ok !== "boolean") return false;
  if (check.code !== undefined && typeof check.code !== "string") return false;
  if (check.message !== undefined && typeof check.message !== "string") return false;
  return true;
}

function isPreflightResponse(preflight) {
  if (!preflight || typeof preflight !== "object" || Array.isArray(preflight)) return false;
  if (typeof preflight.ok !== "boolean" || !Array.isArray(preflight.checks) || preflight.checks.length === 0) return false;
  if (!preflight.checks.every(isPreflightCheck)) return false;
  return preflight.ok === preflight.checks.every((check) => check.ok === true);
}

function preflightIsSafe(preflight) {
  return isPreflightResponse(preflight) && preflight.ok === true;
}

// preflightConfig may not carry these: they are insertion fields owned by the plan.
const RESERVED_PREFLIGHT_KEYS = Object.freeze([
  "feature", "assetKind", "asset_kind", "assetPath", "asset_path", "durationSeconds", "duration_seconds",
  "videoTrackIndex", "video_track_index", "audio", "audioDurationSeconds", "audio_duration_seconds",
  "planId", "plan_id", "target", "dryRun", "dry_run"
]);

function deepFreeze(value) {
  if (value && typeof value === "object" && !Object.isFrozen(value)) {
    Object.freeze(value);
    for (const key of Object.keys(value)) deepFreeze(value[key]);
  }
  return value;
}

function planError(message) {
  return Object.assign(new Error(message), { code: "EXECUTION_PLAN_INVALID" });
}

function normalizeAudioOptions(audio) {
  if (audio === null || audio === undefined || audio === false) return null;
  if (typeof audio !== "object" || Array.isArray(audio)) throw planError("audio must be an object");
  return {
    path: audio.path === undefined ? null : audio.path,
    trackIndex: audio.trackIndex === undefined ? null : audio.trackIndex,
    startOffsetFrames: audio.startOffsetFrames || 0,
    durationSeconds: audio.durationSeconds === undefined ? null : audio.durationSeconds,
    required: audio.required === true
  };
}

function normalizePreflightConfig(config) {
  if (config === null || config === undefined) return {};
  if (typeof config !== "object" || Array.isArray(config)) throw planError("preflightConfig must be an object");
  const copy = JSON.parse(JSON.stringify(config));
  const conflicts = Object.keys(copy).filter((key) => RESERVED_PREFLIGHT_KEYS.includes(key));
  if (conflicts.length) {
    throw Object.assign(new Error(`preflightConfig must not override insertion fields: ${conflicts.join(", ")}`), {
      code: "PREFLIGHT_CONFIG_CONFLICT",
      conflicts
    });
  }
  return copy;
}

/**
 * Normalizes every caller input once into a deep-frozen plan. Adapters
 * (paths, premiere, approvalLedger) are kept by reference; everything else is
 * a value copy.
 */
function createExecutionPlan(input = {}) {
  const plan = {
    feature: input.feature || null,
    assetPath: input.assetPath,
    assetKind: input.assetKind === undefined ? "mogrt" : input.assetKind,
    durationSeconds: input.durationSeconds === undefined ? null : input.durationSeconds,
    videoTrackIndex: input.videoTrackIndex === undefined ? null : input.videoTrackIndex,
    audio: normalizeAudioOptions(input.audio),
    dryRun: input.dryRun === true,
    planId: input.planId === undefined ? null : input.planId,
    approvalRecord: input.approvalRecord === null || input.approvalRecord === undefined ? null : clone(input.approvalRecord),
    booleanApproval: input.approval === true,
    preflightConfig: normalizePreflightConfig(input.preflightConfig)
  };
  return deepFreeze(plan);
}

/** Fields whose change after entry would alter the approved operation. */
function operationInputs(plan) {
  return {
    feature: plan.feature,
    assetPath: plan.assetPath,
    assetKind: plan.assetKind,
    durationSeconds: plan.durationSeconds,
    videoTrackIndex: plan.videoTrackIndex,
    audio: plan.audio,
    preflightConfig: plan.preflightConfig
  };
}

/** True when the caller's original arguments no longer normalize to the plan. */
function callerInputsChanged(input, plan) {
  try {
    return JSON.stringify(operationInputs(createExecutionPlan(input))) !== JSON.stringify(operationInputs(plan));
  } catch (_error) {
    return true;
  }
}

function preflightRequest(plan) {
  return clone({
    ...plan.preflightConfig,
    feature: plan.feature,
    videoTrackIndex: plan.videoTrackIndex,
    assetKind: plan.assetKind,
    audio: plan.audio ? { trackIndex: plan.audio.trackIndex, startOffsetFrames: plan.audio.startOffsetFrames } : null
  });
}

function operationDescriptor(plan) {
  return {
    feature: plan.feature,
    asset_kind: plan.assetKind,
    asset_path: plan.assetPath,
    duration_seconds: plan.durationSeconds,
    video_track_index: plan.videoTrackIndex,
    audio: plan.audio ? {
      path: plan.audio.path,
      track_index: plan.audio.trackIndex,
      start_offset_frames: plan.audio.startOffsetFrames,
      duration_seconds: plan.audio.durationSeconds,
      required: plan.audio.required
    } : null,
    preflight_config: clone(plan.preflightConfig)
  };
}

function staleError(message, changedFields) {
  return Object.assign(new Error(message), { code: "APPROVAL_STALE", changed_fields: changedFields });
}

async function readTarget(premiere) {
  const target = await premiere.getActiveTarget();
  return { project_id: target && target.project_id, sequence_id: target && target.sequence_id };
}

function sameTarget(left, right) {
  return left.project_id === right.project_id && left.sequence_id === right.sequence_id;
}

async function fingerprintFile(paths, resolvedPath) {
  const fingerprint = await paths.fingerprintInput(resolvedPath);
  if (!/^sha256:[0-9a-f]{64}$/.test(String(fingerprint))) throw new Error("paths.fingerprintInput must return a sha256 fingerprint");
  return fingerprint;
}

/**
 * Captures the binding plus the exact target and inputs the writes must use.
 * The active target is read before and after fingerprinting so that a switch
 * during the (asynchronous) hashing cannot slip past the comparison.
 */
async function captureApprovalContext({ planId, paths, premiere, resolvedAsset, audio, operation }) {
  if (typeof planId !== "string" || !planId.trim()) throw new Error("planId is required to bind approval");
  if (typeof premiere.getActiveTarget !== "function") throw new Error("premiere.getActiveTarget is required to bind approval to a project and sequence");
  if (typeof paths.fingerprintInput !== "function") throw new Error("paths.fingerprintInput is required to bind approval to inputs");
  const before = await readTarget(premiere);
  const videoFingerprint = await fingerprintFile(paths, resolvedAsset);
  const inputs = [{ role: "video", fingerprint: videoFingerprint }];
  let audioPath = null;
  let audioFingerprint = null;
  if (audio) {
    try {
      audioPath = typeof paths.resolveExternalAssetPath === "function" ? await paths.resolveExternalAssetPath(audio.path) : null;
    } catch (_error) {
      audioPath = null;
    }
    audioFingerprint = audioPath ? await fingerprintFile(paths, audioPath) : "missing";
    inputs.push({ role: "audio", fingerprint: audioFingerprint });
  }
  const after = await readTarget(premiere);
  if (!sameTarget(before, after)) throw staleError("the active project or sequence changed while inputs were fingerprinted", ["target"]);
  const binding = approvalBinding({
    plan_id: planId,
    project_id: after.project_id,
    sequence_id: after.sequence_id,
    input_fingerprint: sha256Fingerprint(inputs),
    operation_fingerprint: sha256Fingerprint(operation)
  });
  return { binding, target: after, audioPath, audioFingerprint };
}

/** Re-reads the target and the audio fingerprint right before the audio write. */
async function audioDrift(paths, premiere, context) {
  const changed = [];
  try {
    const before = await readTarget(premiere);
    let fingerprint = null;
    try {
      fingerprint = await fingerprintFile(paths, context.audioPath);
    } catch (_error) {
      fingerprint = null;
    }
    const after = await readTarget(premiere);
    if (!sameTarget(before, context.target) || !sameTarget(after, context.target)) changed.push("target");
    if (fingerprint !== context.audioFingerprint) changed.push("input_fingerprint");
  } catch (_error) {
    changed.push("target");
  }
  return changed;
}

async function runInsertionFlow(input = {}) {
  const callerInput = input || {};
  const { paths, premiere, approvalLedger = null } = callerInput;
  // The caller's object stays reachable only for change detection before the audio write.
  const original = callerInput;
  let plan;
  try {
    plan = createExecutionPlan(callerInput);
  } catch (error) {
    const rejected = stageResult("failed", "execution_plan", { feature: null, asset_kind: null, dry_run: false, cache: null });
    return addStage(rejected, "execution_plan", false, error.code || "EXECUTION_PLAN_INVALID", errorMessage(error), error.conflicts ? { conflicts: error.conflicts } : {});
  }
  const { feature, assetPath, assetKind, durationSeconds, videoTrackIndex, audio, dryRun, planId, approvalRecord } = plan;
  const result = stageResult("failed", "external_root", {
    feature,
    asset_kind: assetKind,
    dry_run: dryRun,
    cache: null
  });
  addStage(result, "execution_plan", true, "EXECUTION_PLAN_READY", "caller inputs normalized and frozen");
  if (!paths || typeof paths !== "object" || !premiere || typeof premiere !== "object") {
    return addStage(result, "external_root", false, "invalid_adapters", "paths and premiere adapters are required");
  }

  let root;
  try {
    if (typeof paths.getExternalRoot !== "function") throw new Error("paths.getExternalRoot is required");
    root = await paths.getExternalRoot();
  } catch (error) {
    result.stage = "external_root";
    return addStage(result, "external_root", false, error.code || "external_root_error", errorMessage(error));
  }
  if (!root) {
    result.stage = "external_root";
    return addStage(result, "external_root", false, "external_root_not_selected", "an external root must be selected before insertion");
  }
  addStage(result, "external_root", true, "EXTERNAL_ROOT_READY", "external root selected");

  let resolvedAsset;
  try {
    if (typeof assetPath !== "string" || !assetPath.trim()) throw new Error("assetPath is required");
    const resolver = assetKind === "external" ? paths.resolveExternalAssetPath : paths.resolvePluginAssetPath;
    if (typeof resolver !== "function") throw new Error(`${assetKind === "external" ? "paths.resolveExternalAssetPath" : "paths.resolvePluginAssetPath"} is required`);
    resolvedAsset = await resolver(assetPath);
    if (!resolvedAsset) throw new Error(`asset was not found: ${assetPath}`);
  } catch (error) {
    result.stage = "asset_resolution";
    return addStage(result, "asset_resolution", false, error.code || "asset_resolution_error", errorMessage(error), { config_path: assetPath || null });
  }
  addStage(result, "asset_resolution", true, "ASSET_READY", "asset resolved", { config_path: assetPath });

  if (typeof premiere.getCacheDiagnostics === "function") {
    result.cache = clone(await premiere.getCacheDiagnostics());
    addStage(result, "cache", true, "CACHE_INSPECTED", "project cache diagnostics captured", { diagnostics: result.cache });
  } else {
    addStage(result, "cache", true, "CACHE_NOT_EXPOSED", "project cache adapter is not exposed");
  }

  let preflight;
  try {
    if (typeof premiere.preflight !== "function") throw new Error("premiere.preflight is required");
    preflight = await premiere.preflight(preflightRequest(plan), durationSeconds === null ? undefined : durationSeconds, audio && audio.durationSeconds ? audio.durationSeconds : 1);
  } catch (error) {
    result.stage = "preflight";
    return addStage(result, "preflight", false, error.code || "preflight_error", errorMessage(error));
  }
  if (!preflightIsSafe(preflight)) {
    result.stage = "preflight";
    return addStage(result, "preflight", false, "PREFLIGHT_BLOCKED", "preflight blocked the operation", { checks: clone(preflight && Array.isArray(preflight.checks) ? preflight.checks : []) });
  }
  addStage(result, "preflight", true, "PREFLIGHT_OK", "preflight passed", { checks: clone(preflight.checks || []) });
  // Rebuilt from live state right before mutation; never taken from the caller's record.
  let context = null;
  try {
    context = await captureApprovalContext({
      planId,
      paths,
      premiere,
      resolvedAsset,
      audio,
      operation: operationDescriptor(plan)
    });
  } catch (error) {
    if (!dryRun) {
      result.stage = "approval";
      if (error.code === "APPROVAL_STALE") {
        result.status = "awaiting_approval";
        result.reapproval_required = true;
        return addStage(result, "approval", false, error.code, errorMessage(error), { changed_fields: error.changed_fields });
      }
      return addStage(result, "approval", false, error.code || "APPROVAL_BINDING_UNAVAILABLE", errorMessage(error));
    }
  }
  const binding = context ? context.binding : null;
  result.approval_request = binding ? { binding: clone(binding), binding_digest: approvalBindingDigest(binding) } : null;
  if (dryRun) {
    result.status = "dry_run";
    result.stage = "complete";
    addStage(result, "complete", true, "DRY_RUN", "no Premiere mutation was requested");
    return result;
  }
  if (approvalRecord === null || approvalRecord === undefined) {
    result.status = "awaiting_approval";
    result.stage = "approval";
    result.reapproval_required = false;
    if (plan.booleanApproval) {
      addStage(result, "approval", true, "APPROVAL_BINDING_REQUIRED", "a boolean approval is not accepted; approve the bound approval_request instead");
    } else {
      addStage(result, "approval", true, "APPROVAL_REQUIRED", "explicit user approval is required before Premiere mutation");
    }
    return result;
  }
  const verdict = approvalLedger && typeof approvalLedger.verify === "function"
    ? approvalLedger.verify(approvalRecord, binding)
    : { ok: false, code: "APPROVAL_PROVENANCE_UNAVAILABLE", message: "a verifier-side approval ledger is required", changed_fields: [] };
  if (!verdict.ok) {
    result.status = verdict.code === "APPROVAL_STALE" ? "awaiting_approval" : "failed";
    result.stage = "approval";
    result.reapproval_required = true;
    return addStage(result, "approval", false, verdict.code, verdict.message, { changed_fields: verdict.changed_fields });
  }
  addStage(result, "approval", true, verdict.code, verdict.message, { binding_digest: result.approval_request.binding_digest });

  try {
    const methodName = assetKind === "media" ? "insertMedia" : "insertMogrt";
    const method = premiere[methodName];
    if (typeof method !== "function") throw new Error(`premiere.${methodName} is required`);
    result.video = await method.call(premiere, resolvedAsset, videoTrackIndex === null ? undefined : videoTrackIndex, durationSeconds === null ? undefined : durationSeconds, `${feature || "asset"} video insertion`, { target: clone(context.target) });
    const videoFailure = operationFailure(result.video);
    if (videoFailure) throw videoFailure;
    addStage(result, "insert", true, "VIDEO_INSERTED", "video/MOGRT insertion completed");
  } catch (error) {
    result.stage = "insert";
    const failure = normalizeInsertFailure({
      inserted: error && error.inserted,
      rollback: error && error.rollback,
      residualMutation: error && error.residual_mutation,
      sourceMutations: error && error.source_mutations,
      diagnostic: error && error.diagnostic
    });
    result.inserted = failure.inserted;
    result.rollback = failure.rollback;
    result.residual_mutation = failure.residual_mutation;
    result.source_mutations = failure.source_mutations;
    result.user_action_required = failure.residual_mutation !== "none";
    if (failure.diagnostic) result.diagnostic = failure.diagnostic;
    return addStage(result, "insert", false, (error && error.code) || "video_insert_error", errorMessage(error), {
      inserted: failure.inserted,
      rollback: failure.rollback,
      residual_mutation: failure.residual_mutation,
      source_mutations: failure.source_mutations,
      user_action_required: result.user_action_required,
      ...(failure.diagnostic ? { diagnostic: failure.diagnostic } : {})
    });
  }

  if (audio) {
    // Use the audio path resolved and fingerprinted during binding; never re-resolve after the video write.
    const audioPath = context.audioPath;
    if (!audioPath) {
      const message = `audio asset was not found: ${audio.path}`;
      result.status = "partial";
      result.audio = { ok: false, warning: message };
      addStage(result, "audio", false, "AUDIO_MISSING", message, { required: audio.required === true });
      result.stage = "complete";
      addStage(result, "complete", true, "PARTIAL_SUCCESS", "video succeeded; audio was skipped");
      return result;
    }
    const drift = await audioDrift(paths, premiere, context);
    if (callerInputsChanged(original, plan)) drift.push("operation_fingerprint");
    if (drift.length) {
      const message = `approved conditions changed before the audio write: ${drift.join(", ")}`;
      result.status = "partial";
      result.reapproval_required = true;
      result.audio = { ok: false, warning: message };
      addStage(result, "audio", false, "APPROVAL_STALE", message, { changed_fields: drift, required: audio.required === true });
      result.stage = "complete";
      addStage(result, "complete", true, "PARTIAL_SUCCESS", "video succeeded; audio stopped for re-approval");
      return result;
    }
    try {
      if (typeof premiere.insertAudio !== "function") throw new Error("premiere.insertAudio is required");
      const warning = await premiere.insertAudio(audioPath, audio.trackIndex, result.video && result.video.playerPosition, `${feature || "asset"} audio insertion`, audio.startOffsetFrames, { target: clone(context.target) });
      if (warning) throw new Error(String(warning));
      result.audio = { ok: true };
      addStage(result, "audio", true, "AUDIO_INSERTED", "audio insertion completed");
    } catch (error) {
      result.status = "partial";
      result.audio = { ok: false, warning: errorMessage(error) };
      addStage(result, "audio", false, "AUDIO_FAILED", errorMessage(error), { required: audio.required === true });
      result.stage = "complete";
      addStage(result, "complete", true, "PARTIAL_SUCCESS", "video succeeded; audio failed");
      return result;
    }
  }

  result.status = "success";
  result.stage = "complete";
  addStage(result, "complete", true, "SUCCESS", "insertion completed");
  return result;
}

module.exports = { STAGES, addStage, applyDurationAfterInsert, createExecutionPlan, inspectInsertedTrackItem, normalizeInsertFailure, operationDescriptor, RESERVED_PREFLIGHT_KEYS, isPreflightCheck, isPreflightResponse, preflightIsSafe, runInsertionFlow, stageResult };

