// One waveform request at a time per view. Opening new media supersedes the
// request in flight: the old one is cancelled and its late progress, result or
// error never reaches the UI, so the newest media keeps both the waveform and
// the cancel target. Shared by the Tauri PoC and Node tests.

import { REQUEST_CANCELLED } from "./bridge-client.js";

export class WaveformSession {
  #client;
  #ui;
  #current = null;

  /**
   * @param {import("./bridge-client.js").BridgeClient} client
   * @param {{ onWave?: Function, onProgress?: Function, onStatus?: Function, onJobChange?: Function }} ui
   */
  constructor(client, ui = {}) {
    this.#client = client;
    this.#ui = ui;
  }

  /** Request id that the cancel button targets, or null when idle. */
  get currentJobId() {
    return this.#current;
  }

  /** Start a waveform for `path`; resolves with how this request ended. */
  async open(path, { buckets = 2000 } = {}) {
    if (this.#current !== null) void this.cancel();
    this.#ui.onWave?.(null);
    this.#ui.onProgress?.(0);
    const isCurrent = () => this.#current === job.id;
    const job = this.#client.start("media.waveform", { path, buckets }, {
      onProgress: (fraction) => {
        if (isCurrent()) this.#ui.onProgress?.(fraction);
      },
    });
    this.#current = job.id;
    this.#ui.onJobChange?.(job.id);
    try {
      const wave = await job.promise;
      if (!isCurrent()) return { id: job.id, outcome: "superseded" };
      this.#ui.onWave?.(wave);
      return { id: job.id, outcome: "done" };
    } catch (error) {
      if (!isCurrent()) return { id: job.id, outcome: "superseded" };
      this.#ui.onStatus?.(error?.code === REQUEST_CANCELLED ? "cancelled" : "failed", error);
      return { id: job.id, outcome: error?.code === REQUEST_CANCELLED ? "cancelled" : "failed" };
    } finally {
      if (isCurrent()) {
        this.#current = null;
        this.#ui.onJobChange?.(null);
      }
    }
  }

  cancel() {
    const id = this.#current;
    return id === null ? Promise.resolve({ cancelled: false }) : this.#client.cancel(id);
  }
}
