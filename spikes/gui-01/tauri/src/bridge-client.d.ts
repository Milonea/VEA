export const PROTOCOL: "vea-studio-bridge-v1";
export const COMPATIBLE_PROTOCOL: "vea-studio-bridge-v0";
export const REQUEST_CANCELLED: -32800;
export class BridgeRpcError extends Error {
  code: number;
  data?: unknown;
}
export type ProgressFn = (fraction: number, stage: string) => void;
export class BridgeClient {
  constructor(write: (text: string) => void);
  ready: Promise<{ protocol: string; compatible_protocols?: string[]; engine_version: string; session_id?: string }>;
  protocolErrors: string[];
  feed(chunk: string): void;
  feedLine(line: string): void;
  onNotification(listener: (message: { method: string; params: unknown }) => void): () => void;
  start<T = unknown>(method: string, params?: object, options?: { onProgress?: ProgressFn }): { id: number; promise: Promise<T> };
  request<T = unknown>(method: string, params?: object, options?: { onProgress?: ProgressFn }): Promise<T>;
  cancel(id: number): Promise<{ cancelled: boolean }>;
  close(reason?: string): void;
  readonly pendingCount: number;
}
