import type { DedicatedChromeSession } from "../chrome/ChromeSupervisor.js";

export type AdapterOutcome = "PREPARED" | "AUTH_REQUIRED" | "LAYOUT_CHANGED" | "NEEDS_REVIEW";

export interface AdapterProgress {
  phase: string;
  message: string;
}

export interface PublishAdapterContext {
  jobId: string;
  payload: Record<string, unknown>;
  onProgress: (progress: AdapterProgress) => Promise<void>;
}

export interface PublishAdapterResult {
  outcome: AdapterOutcome;
  adapterVersion: string;
  result: Record<string, unknown>;
}

export interface PublishAdapter {
  readonly kind: string;
  readonly version: string;
  prepare(
    session: DedicatedChromeSession,
    context: PublishAdapterContext,
  ): Promise<PublishAdapterResult>;
}