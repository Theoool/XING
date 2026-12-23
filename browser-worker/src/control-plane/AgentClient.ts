import type { ClaimedAuthorSyncJob } from "../adapters/author-sync/contract.js";
import type { ClaimedCommentSyncJob } from "../adapters/comment-sync/contract.js";
import { normalizeApiBase } from "./DeviceStore.js";

export class AgentApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "AgentApiError";
    this.status = status;
    this.code = code;
  }
}

export interface AgentPairResponse {
  device_id: string;
  workspace_id: string;
  token: string;
  token_prefix: string;
}

export interface ClaimedPublishJob {
  id: string;
  workspace_id: string;
  job_kind: string;
  platform: string;
  payload: Record<string, unknown>;
  lease_id: string;
  fencing_token: number;
  lease_expires_at: string;
  adapter_version: string;
  account: {
    id: string;
    workspace_id: string;
    device_id: string;
    platform: string;
    profile_key: string;
    display_name: string;
    status: string;
    last_checked_at: string | null;
    created_at: string;
  };
}

export interface ClaimedCollectionJob {
  id: string;
  workspace_id: string;
  publication_id: string;
  collection_kind: string;
  age_bucket: string;
  due_at: string;
  lease_id: string;
  fencing_token: number;
  lease_expires_at: string;
  publication_title: string;
  publication_url: string | null;
  account: ClaimedPublishJob["account"];
}


export class AgentClient {
  readonly apiBase: string;

  constructor(apiBase: string) {
    this.apiBase = normalizeApiBase(apiBase);
  }

  private async request<T>(
    method: "GET" | "POST",
    path: string,
    options: { token?: string; body?: Record<string, unknown>; timeoutMs?: number } = {},
  ): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (options.body) {
      headers["Content-Type"] = "application/json";
    }
    if (options.token) {
      headers.Authorization = `Bearer ${options.token}`;
    }
    const init: RequestInit = {
      method,
      headers,
      signal: AbortSignal.timeout(options.timeoutMs ?? 20_000),
    };
    if (options.body) {
      init.body = JSON.stringify(options.body);
    }
    let response: Response;
    try {
      response = await fetch(`${this.apiBase}${path}`, init);
    } catch (error) {
      throw new AgentApiError(
        0,
        "API_UNREACHABLE",
        error instanceof Error ? error.message : String(error),
      );
    }
    const raw = await response.text();
    let payload: Record<string, unknown> = {};
    if (raw) {
      try {
        payload = JSON.parse(raw) as Record<string, unknown>;
      } catch {
        payload = {};
      }
    }
    if (!response.ok) {
      const code = typeof payload.code === "string" ? payload.code : `HTTP_${response.status}`;
      const detail =
        typeof payload.detail === "string"
          ? payload.detail
          : typeof payload.message === "string"
            ? payload.message
            : `API 返回 HTTP ${response.status}`;
      throw new AgentApiError(response.status, code, detail);
    }
    return payload as T;
  }

  pair(payload: Record<string, unknown>): Promise<AgentPairResponse> {
    return this.request<AgentPairResponse>("POST", "/api/v1/browser-agent/pair", { body: payload });
  }

  heartbeatDevice(token: string, payload: Record<string, unknown>): Promise<Record<string, unknown>> {
    return this.request("POST", "/api/v1/browser-agent/heartbeat", { token, body: payload });
  }

  claimJob(token: string): Promise<ClaimedPublishJob | null> {
    return this.request<ClaimedPublishJob | null>("POST", "/api/v1/browser-agent/jobs/claim", {
      token,
      body: {},
    });
  }

  heartbeatJob(
    token: string,
    jobId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/jobs/${jobId}/heartbeat`, {
      token,
      body: payload,
      timeoutMs: 10_000,
    });
  }

  completeJob(
    token: string,
    jobId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/jobs/${jobId}/complete`, {
      token,
      body: payload,
      timeoutMs: 20_000,
    });
  }

  claimCollection(token: string): Promise<ClaimedCollectionJob | null> {
    return this.request<ClaimedCollectionJob | null>(
      "POST",
      "/api/v1/browser-agent/collections/claim",
      { token, body: {} },
    );
  }

  heartbeatCollection(
    token: string,
    collectionId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/collections/${collectionId}/heartbeat`, {
      token,
      body: payload,
      timeoutMs: 10_000,
    });
  }

  completeCollection(
    token: string,
    collectionId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/collections/${collectionId}/complete`, {
      token,
      body: payload,
      timeoutMs: 20_000,
    });
  }

  claimAuthorSync(token: string): Promise<ClaimedAuthorSyncJob | null> {
    return this.request<ClaimedAuthorSyncJob | null>(
      "POST",
      "/api/v1/browser-agent/author-sync/claim",
      { token, body: {} },
    );
  }

  heartbeatAuthorSync(
    token: string,
    jobId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/author-sync/${jobId}/heartbeat`, {
      token,
      body: payload,
      timeoutMs: 10_000,
    });
  }

  completeAuthorSync(
    token: string,
    jobId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/author-sync/${jobId}/complete`, {
      token,
      body: payload,
      timeoutMs: 20_000,
    });
  }

  claimCommentSync(token: string): Promise<ClaimedCommentSyncJob | null> {
    return this.request<ClaimedCommentSyncJob | null>(
      "POST",
      "/api/v1/browser-agent/comment-sync/claim",
      { token, body: {} },
    );
  }

  heartbeatCommentSync(
    token: string,
    jobId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/comment-sync/${jobId}/heartbeat`, {
      token,
      body: payload,
      timeoutMs: 10_000,
    });
  }

  completeCommentSync(
    token: string,
    jobId: string,
    payload: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    return this.request("POST", `/api/v1/browser-agent/comment-sync/${jobId}/complete`, {
      token,
      body: payload,
      timeoutMs: 20_000,
    });
  }
}
