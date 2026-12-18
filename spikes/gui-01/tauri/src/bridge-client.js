// Transport-neutral client for the VEA Studio stdio JSON-RPC sidecar. Written
// against the GUI-01 `vea-studio-bridge-v0` methods, which the bridge still
// serves unchanged under `vea-studio-bridge-v1` (docs/VEA_STUDIO_BRIDGE_PROTOCOL.md).
//
// The same file runs in the Tauri webview (fed by @tauri-apps/plugin-shell
// stdout events) and in Node tests (fed by child_process). It only needs a
// `write(text)` function and calls to `feed(chunk)` with whatever stdout gives.

export const PROTOCOL = "vea-studio-bridge-v1";
export const COMPATIBLE_PROTOCOL = "vea-studio-bridge-v0";
export const REQUEST_CANCELLED = -32800;

export class BridgeRpcError extends Error {
  constructor(error) {
    super(error.message);
    this.name = "BridgeRpcError";
    this.code = error.code;
    this.data = error.data;
  }
}

export class BridgeClient {
  #write;
  #buffer = "";
  #nextId = 1;
  #pending = new Map();
  #listeners = new Set();
  #readyResolve;

  constructor(write) {
    if (typeof write !== "function") throw new TypeError("write must be a function");
    this.#write = write;
    this.ready = new Promise((resolve) => {
      this.#readyResolve = resolve;
    });
    this.protocolErrors = [];
  }

  /** Feed raw stdout text. Partial lines are buffered until a newline arrives. */
  feed(chunk) {
    this.#buffer += chunk;
    let newline;
    while ((newline = this.#buffer.indexOf("\n")) >= 0) {
      const line = this.#buffer.slice(0, newline).replace(/\r$/, "");
      this.#buffer = this.#buffer.slice(newline + 1);
      if (line.trim()) this.#handleLine(line);
    }
  }

  /** Feed one already-split line (plugin-shell emits stdout per line). */
  feedLine(line) {
    this.feed(line.endsWith("\n") ? line : `${line}\n`);
  }

  onNotification(listener) {
    this.#listeners.add(listener);
    return () => this.#listeners.delete(listener);
  }

  /**
   * Send a request. `onProgress(fraction, stage)` receives progress for this
   * request id only. Returns `{ id, promise }` so a caller can cancel by id.
   */
  start(method, params = {}, { onProgress } = {}) {
    const id = this.#nextId++;
    const promise = new Promise((resolve, reject) => {
      this.#pending.set(id, { resolve, reject, onProgress });
    });
    this.#write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
    return { id, promise };
  }

  request(method, params = {}, options = {}) {
    return this.start(method, params, options).promise;
  }

  cancel(id) {
    return this.request("job.cancel", { id });
  }

  /** Reject every outstanding request, e.g. when the sidecar exits. */
  close(reason = "bridge closed") {
    for (const { reject } of this.#pending.values()) reject(new Error(reason));
    this.#pending.clear();
  }

  get pendingCount() {
    return this.#pending.size;
  }

  #handleLine(line) {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      this.protocolErrors.push(line.slice(0, 200));
      return;
    }
    if (message === null || typeof message !== "object" || message.jsonrpc !== "2.0") {
      this.protocolErrors.push(line.slice(0, 200));
      return;
    }
    if (typeof message.method === "string") {
      if (message.method === "bridge.ready") this.#readyResolve(message.params);
      if (message.method === "progress") {
        const entry = this.#pending.get(message.params?.id);
        entry?.onProgress?.(message.params.fraction, message.params.stage);
      }
      for (const listener of this.#listeners) listener(message);
      return;
    }
    const entry = this.#pending.get(message.id);
    if (!entry) {
      if (message.error) this.protocolErrors.push(line.slice(0, 200));
      return;
    }
    this.#pending.delete(message.id);
    if (message.error) entry.reject(new BridgeRpcError(message.error));
    else entry.resolve(message.result);
  }
}
