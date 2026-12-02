"use strict";

const { sanitizeErrorMessage } = require("./error-sanitizer");
const { approvalBinding, approvalBindingDigest, sha256Fingerprint } = require("./approval-binding");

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
 * Audio options are normalized and frozen once on entry; preflight, the
 * operation fingerprint and the audio write use that copy, and a change to
 * the caller's original object before the audio write stops that write.
 * Host adapters must write only to the `target` they are given.
 */

const STAGES = ["external_root", "asset_resolution", "cache", "preflight", "approval", "insert", "audio", "complete"];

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

function operationFailure(result) {
  const operation = result && result.operation;
  if (!operation || operation.status === "success") return null;
  const stages = Array.isArray(operation.stages) ? operation.stages : [];
  for (let index = stages.length - 1; index >= 0; index -= 1) {
    const stage = stages[index];
    if (stage && stage.ok === false) {
      return Object.assign(new Error(stage.message || stage.code || "video operation failed"), {
        code: stage.code || "video_operation_failed",
        rollback: clone(operation.rollback),
        residual_mutation: operation.rollback && operation.rollback.residual_mutation
          ? operation.rollback.residual_mutation
          : "unknown"
      });
    }
  }
  return Object.assign(new Error("video operation did not finish successfully"), {
    rollback: clone(operation.rollback),
    residual_mutation: operation.rollback && operation.rollback.residual_mutation
      ? operation.rollback.residual_mutation
      : "unknown"
  });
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

/**
 * One normalized, frozen copy of the caller's audio options. Preflight, the
 * operation fingerprint and the audio write all read this copy, so a caller
 * mutating its own object during an await cannot redirect the write.
 */
function normalizeAudioOptions(audio) {
  if (!audio) return null;
  return Object.freeze({
    path: audio.path === undefined ? null : audio.path,
    trackIndex: audio.trackIndex === undefined ? null : audio.trackIndex,
    startOffsetFrames: audio.startOffsetFrames || 0,
    durationSeconds: audio.durationSeconds === undefined ? null : audio.durationSeconds,
    required: audio.required === true
  });
}

function audioOptionsChanged(original, frozen) {
  try {
    return JSON.stringify(normalizeAudioOptions(original)) !== JSON.stringify(frozen);
  } catch (_error) {
    return true;
  }
}

function operationDescriptor({ feature, assetPath, assetKind, durationSeconds, videoTrackIndex, audio, preflightConfig }) {
  return {
    feature: feature || null,
    asset_kind: assetKind,
    asset_path: assetPath,
    duration_seconds: durationSeconds === undefined ? null : durationSeconds,
    video_track_index: videoTrackIndex === undefined ? null : videoTrackIndex,
    audio: audio ? {
      path: audio.path,
      track_index: audio.trackIndex,
      start_offset_frames: audio.startOffsetFrames,
      duration_seconds: audio.durationSeconds,
      required: audio.required
    } : null,
    preflight_config: clone(preflightConfig) || {}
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

async function runInsertionFlow({
  paths,
  premiere,
  feature,
  assetPath,
  assetKind = "mogrt",
  durationSeconds,
  videoTrackIndex,
  audio: audioInput = null,
  dryRun = false,
  planId,
  approvalRecord = null,
  approvalLedger = null,
  approval,
  preflightConfig = {}
} = {}) {
  const audio = normalizeAudioOptions(audioInput);
  const result = stageResult("failed", "external_root", {
    feature: feature || null,
    asset_kind: assetKind,
    dry_run: dryRun,
    cache: null
  });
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
    preflight = await premiere.preflight({
      feature,
      videoTrackIndex,
      assetKind,
      audio: audio ? { trackIndex: audio.trackIndex, startOffsetFrames: audio.startOffsetFrames } : null,
      ...clone(preflightConfig)
    }, durationSeconds, audio && audio.durationSeconds ? audio.durationSeconds : 1);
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
      operation: operationDescriptor({ feature, assetPath, assetKind, durationSeconds, videoTrackIndex, audio, preflightConfig })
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
    if (approval === true) {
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
    result.video = await method.call(premiere, resolvedAsset, videoTrackIndex, durationSeconds, `${feature || "asset"} video insertion`, { target: clone(context.target) });
    const videoFailure = operationFailure(result.video);
    if (videoFailure) throw videoFailure;
    addStage(result, "insert", true, "VIDEO_INSERTED", "video/MOGRT insertion completed");
  } catch (error) {
    result.stage = "insert";
    const rollback = clone(error.rollback || {
      status: "unavailable",
      residual_mutation: error.residual_mutation || "unknown"
    });
    result.rollback = rollback;
    result.residual_mutation = error.residual_mutation || rollback.residual_mutation || "unknown";
    return addStage(result, "insert", false, error.code || "video_insert_error", errorMessage(error), {
      rollback,
      residual_mutation: result.residual_mutation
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
    if (audioOptionsChanged(audioInput, audio)) drift.push("operation_fingerprint");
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

module.exports = { STAGES, addStage, operationDescriptor, isPreflightCheck, isPreflightResponse, preflightIsSafe, runInsertionFlow, stageResult };

