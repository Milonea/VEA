import type { BridgeClient } from "./bridge-client.js";

export type WaveformOutcome = { id: number; outcome: "done" | "cancelled" | "failed" | "superseded" };
export class WaveformSession<W = unknown> {
  constructor(
    client: BridgeClient,
    ui?: {
      onWave?: (wave: W | null) => void;
      onProgress?: (fraction: number) => void;
      onStatus?: (status: "cancelled" | "failed", error: Error & { code?: number }) => void;
      onJobChange?: (id: number | null) => void;
    },
  );
  readonly currentJobId: number | null;
  open(path: string, options?: { buckets?: number }): Promise<WaveformOutcome>;
  cancel(): Promise<{ cancelled: boolean }>;
}
