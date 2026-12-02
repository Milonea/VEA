"use strict";

/**
 * Binds a user approval to the exact conditions it was given for.
 *
 * An approval record holds the four binding values (plan_id, target project
 * and sequence, input fingerprint, operation fingerprint), `binding_digest`
 * (the SHA-256 of their canonical JSON) and `approval_id`. Before any host
 * mutation the caller recomputes the binding from live state and verifies the
 * record against it:
 *
 *   1. shape         -> APPROVAL_RECORD_INVALID
 *   2. digest        -> APPROVAL_RECORD_TAMPERED (digest does not match binding)
 *   3. provenance    -> APPROVAL_NOT_ISSUED / APPROVAL_ALREADY_USED /
 *                       APPROVAL_PROVENANCE_UNAVAILABLE
 *   4. conditions    -> APPROVAL_STALE (binding differs from live state)
 *
 * Provenance: the digest alone is not a signature, because anyone who can
 * write a record can compute a matching digest. The trusted approval UI
 * therefore issues records through an `ApprovalLedger`, which keeps the
 * issued approval_id -> binding_digest list on the verifier side and consumes
 * each id on its first successful verification. A record that the ledger did
 * not issue is rejected even if it is self-consistent. The ledger lives in the
 * verifier's memory: it does not survive a restart (approve again), and it
 * does not protect against code that runs in the same process with access to
 * the ledger object itself.
 *
 * The module has no dependencies so that it runs in UXP as well as Node.js;
 * the contract shape is
 * contracts/schemas/contracts-v1.schema.json#/$defs/ApprovalRecord.
 */

const BINDING_FIELDS = Object.freeze(["plan_id", "project_id", "sequence_id", "input_fingerprint", "operation_fingerprint"]);
const RECORD_FIELDS = Object.freeze(["schema_version", "approval_id", "binding", "binding_digest", "approved_at"]);
const FINGERPRINT_PATTERN = /^sha256:[0-9a-f]{64}$/;
const APPROVAL_ID_PATTERN = /^[A-Za-z0-9._-]{1,128}$/;
// RFC 3339 date-time, same pattern as the shared schema's ApprovalRecord.approved_at.
const DATE_TIME_PATTERN = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?(Z|[+-](\d{2}):(\d{2}))$/;

const SHA256_K = [
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
];

function utf8Bytes(text) {
  const bytes = [];
  for (let index = 0; index < text.length; index += 1) {
    let code = text.charCodeAt(index);
    if (code >= 0xd800 && code <= 0xdbff && index + 1 < text.length) {
      const next = text.charCodeAt(index + 1);
      if (next >= 0xdc00 && next <= 0xdfff) {
        code = 0x10000 + ((code - 0xd800) << 10) + (next - 0xdc00);
        index += 1;
      }
    }
    if (code >= 0xd800 && code <= 0xdfff) code = 0xfffd;
    if (code < 0x80) bytes.push(code);
    else if (code < 0x800) bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f));
    else if (code < 0x10000) bytes.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f));
    else bytes.push(0xf0 | (code >> 18), 0x80 | ((code >> 12) & 0x3f), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f));
  }
  return bytes;
}

function sha256Hex(text) {
  const bytes = utf8Bytes(String(text));
  const bitLength = bytes.length * 8;
  bytes.push(0x80);
  while (bytes.length % 64 !== 56) bytes.push(0);
  const high = Math.floor(bitLength / 0x100000000);
  const low = bitLength >>> 0;
  bytes.push((high >>> 24) & 0xff, (high >>> 16) & 0xff, (high >>> 8) & 0xff, high & 0xff);
  bytes.push((low >>> 24) & 0xff, (low >>> 16) & 0xff, (low >>> 8) & 0xff, low & 0xff);

  const hash = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  const words = new Array(64);
  const rotate = (value, amount) => (value >>> amount) | (value << (32 - amount));
  for (let offset = 0; offset < bytes.length; offset += 64) {
    for (let index = 0; index < 16; index += 1) {
      const at = offset + index * 4;
      words[index] = ((bytes[at] << 24) | (bytes[at + 1] << 16) | (bytes[at + 2] << 8) | bytes[at + 3]) >>> 0;
    }
    for (let index = 16; index < 64; index += 1) {
      const s0 = rotate(words[index - 15], 7) ^ rotate(words[index - 15], 18) ^ (words[index - 15] >>> 3);
      const s1 = rotate(words[index - 2], 17) ^ rotate(words[index - 2], 19) ^ (words[index - 2] >>> 10);
      words[index] = (words[index - 16] + s0 + words[index - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = hash;
    for (let index = 0; index < 64; index += 1) {
      const s1 = rotate(e, 6) ^ rotate(e, 11) ^ rotate(e, 25);
      const choice = (e & f) ^ (~e & g);
      const temp1 = (h + s1 + choice + SHA256_K[index] + words[index]) >>> 0;
      const s0 = rotate(a, 2) ^ rotate(a, 13) ^ rotate(a, 22);
      const majority = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (s0 + majority) >>> 0;
      h = g; g = f; f = e; e = (d + temp1) >>> 0;
      d = c; c = b; b = a; a = (temp1 + temp2) >>> 0;
    }
    hash[0] = (hash[0] + a) >>> 0; hash[1] = (hash[1] + b) >>> 0;
    hash[2] = (hash[2] + c) >>> 0; hash[3] = (hash[3] + d) >>> 0;
    hash[4] = (hash[4] + e) >>> 0; hash[5] = (hash[5] + f) >>> 0;
    hash[6] = (hash[6] + g) >>> 0; hash[7] = (hash[7] + h) >>> 0;
  }
  return hash.map((value) => value.toString(16).padStart(8, "0")).join("");
}

/** JSON with sorted object keys and no whitespace; same output as Python's
 * json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False) for
 * strings, integers, booleans, null, arrays and objects. */
function canonicalJson(value) {
  if (value === null) return "null";
  if (typeof value === "string" || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new TypeError("canonical JSON does not accept non-finite numbers");
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return `[${value.map((item) => canonicalJson(item === undefined ? null : item)).join(",")}]`;
  if (typeof value === "object") {
    const keys = Object.keys(value).filter((key) => value[key] !== undefined).sort();
    return `{${keys.map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(",")}}`;
  }
  throw new TypeError(`canonical JSON does not accept ${typeof value}`);
}

function sha256Fingerprint(value) {
  return `sha256:${sha256Hex(canonicalJson(value))}`;
}

function bindingErrors(binding) {
  if (!binding || typeof binding !== "object" || Array.isArray(binding)) return ["binding must be an object"];
  const errors = [];
  for (const key of Object.keys(binding)) if (!BINDING_FIELDS.includes(key)) errors.push(`binding has an unknown field: ${key}`);
  for (const field of BINDING_FIELDS) {
    const value = binding[field];
    if (typeof value !== "string" || !value.trim()) errors.push(`binding.${field} must be a non-empty string`);
    else if (field.endsWith("_fingerprint") && !FINGERPRINT_PATTERN.test(value)) errors.push(`binding.${field} must be a sha256 fingerprint`);
  }
  return errors;
}

function approvalBinding(values) {
  const binding = {};
  for (const field of BINDING_FIELDS) binding[field] = values ? values[field] : undefined;
  const errors = bindingErrors(binding);
  if (errors.length) throw Object.assign(new TypeError(errors.join("; ")), { code: "APPROVAL_BINDING_INVALID", errors });
  return binding;
}

function approvalBindingDigest(binding) {
  return sha256Fingerprint(approvalBinding(binding));
}

function isDateTime(value) {
  if (typeof value !== "string") return false;
  const match = DATE_TIME_PATTERN.exec(value);
  if (!match) return false;
  const [year, month, day, hour, minute, second] = match.slice(1, 7).map(Number);
  if (month < 1 || month > 12 || hour > 23 || minute > 59 || second > 59) return false;
  if (match[9] !== undefined && (Number(match[9]) > 23 || Number(match[10]) > 59)) return false;
  // Supported range 0001-01-01 .. 9999-12-31; leap years follow the proleptic Gregorian calendar.
  if (year < 1 || year > 9999) return false;
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  const daysInMonth = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
  return day >= 1 && day <= daysInMonth;
}

function createApprovalRecord(binding, { approvalId, approvedAt } = {}) {
  const normalized = approvalBinding(binding);
  if (typeof approvalId !== "string" || !APPROVAL_ID_PATTERN.test(approvalId)) {
    throw Object.assign(new TypeError("approvalId must match the approval id pattern"), { code: "APPROVAL_RECORD_INVALID" });
  }
  const record = { schema_version: 1, approval_id: approvalId, binding: normalized, binding_digest: approvalBindingDigest(normalized) };
  if (approvedAt !== undefined) {
    if (!isDateTime(approvedAt)) throw Object.assign(new TypeError("approvedAt must be an RFC 3339 date-time"), { code: "APPROVAL_RECORD_INVALID" });
    record.approved_at = approvedAt;
  }
  return record;
}

function reject(code, message, changed = []) {
  return { ok: false, code, message, changed_fields: changed, reapproval_required: true };
}

/**
 * Returns { ok, code, message, changed_fields, reapproval_required }.
 * `issuedDigest(approvalId)` must return the binding_digest the verifier issued
 * for that id, or null. Every non-ok result requires a new approval.
 */
function verifyApprovalRecord(record, currentBinding, { issuedDigest } = {}) {
  const current = approvalBinding(currentBinding);
  if (!record || typeof record !== "object" || Array.isArray(record)) {
    return reject("APPROVAL_RECORD_INVALID", "approval record must be an object");
  }
  const unknown = Object.keys(record).filter((key) => !RECORD_FIELDS.includes(key));
  if (record.schema_version !== 1 || unknown.length) {
    return reject("APPROVAL_RECORD_INVALID", "approval record has an unsupported shape");
  }
  if (typeof record.approval_id !== "string" || !APPROVAL_ID_PATTERN.test(record.approval_id)) {
    return reject("APPROVAL_RECORD_INVALID", "approval record approval_id is missing or malformed");
  }
  if (bindingErrors(record.binding).length || typeof record.binding_digest !== "string" || !FINGERPRINT_PATTERN.test(record.binding_digest)) {
    return reject("APPROVAL_RECORD_INVALID", "approval record binding or digest is malformed");
  }
  if (record.approved_at !== undefined && !isDateTime(record.approved_at)) {
    return reject("APPROVAL_RECORD_INVALID", "approval record approved_at must be an RFC 3339 date-time");
  }
  if (approvalBindingDigest(record.binding) !== record.binding_digest) {
    return reject("APPROVAL_RECORD_TAMPERED", "approval record digest does not match its binding");
  }
  if (typeof issuedDigest !== "function") {
    return reject("APPROVAL_PROVENANCE_UNAVAILABLE", "no verifier-side approval ledger was supplied");
  }
  if (issuedDigest(record.approval_id) !== record.binding_digest) {
    return reject("APPROVAL_NOT_ISSUED", "approval record was not issued by the approval ledger for this binding");
  }
  const changed = [];
  if (record.binding.plan_id !== current.plan_id) changed.push("plan_id");
  if (record.binding.project_id !== current.project_id || record.binding.sequence_id !== current.sequence_id) changed.push("target");
  if (record.binding.input_fingerprint !== current.input_fingerprint) changed.push("input_fingerprint");
  if (record.binding.operation_fingerprint !== current.operation_fingerprint) changed.push("operation_fingerprint");
  if (changed.length) {
    return reject("APPROVAL_STALE", `approved conditions changed: ${changed.join(", ")}`, changed);
  }
  return { ok: true, code: "APPROVAL_VERIFIED", message: "approval matches the current plan, target, inputs and operation", changed_fields: [], reapproval_required: false };
}

function defaultApprovalId() {
  const random = globalThis.crypto && typeof globalThis.crypto.getRandomValues === "function"
    ? Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("")
    : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  return `apr-${random}`;
}

/**
 * Verifier-side list of issued approvals. Only the trusted approval UI calls
 * issue(); the insertion flow calls verify(), which consumes the id on success.
 */
class ApprovalLedger {
  constructor({ newId = defaultApprovalId, now = () => new Date().toISOString() } = {}) {
    this._issued = new Map();
    this._used = new Set();
    this._newId = newId;
    this._now = now;
  }

  issue(binding) {
    let approvalId = this._newId();
    while (this._issued.has(approvalId)) approvalId = this._newId();
    const record = createApprovalRecord(binding, { approvalId, approvedAt: this._now() });
    this._issued.set(approvalId, record.binding_digest);
    return JSON.parse(JSON.stringify(record));
  }

  verify(record, currentBinding) {
    if (record && typeof record === "object" && this._used.has(record.approval_id)) {
      return reject("APPROVAL_ALREADY_USED", "approval record was already used; approve again");
    }
    const verdict = verifyApprovalRecord(record, currentBinding, { issuedDigest: (id) => (this._issued.has(id) ? this._issued.get(id) : null) });
    if (verdict.ok) this._used.add(record.approval_id);
    return verdict;
  }

  revoke(approvalId) {
    this._issued.delete(approvalId);
  }
}

module.exports = {
  ApprovalLedger,
  BINDING_FIELDS,
  approvalBinding,
  approvalBindingDigest,
  canonicalJson,
  createApprovalRecord,
  isDateTime,
  sha256Fingerprint,
  sha256Hex,
  verifyApprovalRecord
};
