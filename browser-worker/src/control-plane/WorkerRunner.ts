import { WorkerError } from "../errors.js";
import { ensureDedicatedChrome, type DedicatedChromeSession } from "../chrome/ChromeSupervisor.js";
import type {
  PublishAdapter,
  PublishAdapterContext,
  PublishAdapterResult,
} from "../adapters/contract.js";
import { wechatDraftAdapter } from "../adapters/wechat/WechatDraft.js";
import { collectWechatPostMetrics } from "../adapters/wechat/WechatMetrics.js";
import { xiaohongshuDraftAdapter } from "../adapters/web/WebDraftAdapter.js";
import { douyinAuthorSync } from "../adapters/douyin/DouyinAuthorSync.js";
import { douyinCommentSync } from "../adapters/douyin/DouyinCommentSync.js";
import { wechatAuthorSync } from "../adapters/wechat/WechatAuthorSync.js";
import type {
  AuthorSyncAdapter,
  AuthorSyncResult,
  ClaimedAuthorSyncJob,
} from "../adapters/author-sync/contract.js";
import type {
  ClaimedCommentSyncJob,
  CommentSyncAdapter,
  CommentSyncResult,
} from "../adapters/comment-sync/contract.js";
import {
  AgentApiError,
  AgentClient,
  type ClaimedCollectionJob,
  type ClaimedPublishJob,
} from "./AgentClient.js";
import { loadPairedDevice } from "./DeviceStore.js";

export const AGENT_VERSION = "0.3.0";
export const AGENT_CAPABILITIES = {
  platforms: ["WECHAT", "XIAOHONGSHU", "DOUYIN"],
  job_kinds: ["WECHAT_DRAFT", "XIAOHONGSHU_DRAFT"],
  collection_kinds: ["WECHAT_POST_METRICS"],
  author_sync: ["douyin", "wechat_mp"],
  comment_sync: ["douyin"],
  browser_control: "playwright-cdp",
} as const;

export interface WorkerRunOptions {
  profilesRoot?: string;
  chromePath?: string;
  pollMs?: number;
  deviceHeartbeatMs?: number;
  signal?: AbortSignal;
  onEvent?: (event: Record<string, unknown>) => void;
}

export interface WorkerRunResult {
  claimed: boolean;
  jobId?: string;
  collectionJobId?: string;
  authorSyncJobId?: string;
  commentSyncJobId?: string;
  outcome?: string;
  state?: string;
  leaseLost?: boolean;
}

interface FailureInfo {
  outcome: PublishAdapterResult["outcome"];
  code: string;
  message: string;
  category: string;
}

function emit(options: WorkerRunOptions, event: Record<string, unknown>): void {
  options.onEvent?.(event);
}

function adapterFor(kind: string): PublishAdapter {
  if (kind === "WECHAT_DRAFT") return wechatDraftAdapter;
  if (kind === "XIAOHONGSHU_DRAFT") return xiaohongshuDraftAdapter;
  throw new WorkerError("ADAPTER_NOT_FOUND", `没有可用的发布 Adapter：${kind}`);
}

function classifyError(error: unknown): FailureInfo {
  if (error instanceof WorkerError) {
    const code = error.code;
    if (code.includes("AUTH_REQUIRED") || code.includes("HOME_NOT_FOUND")) {
      return { outcome: "AUTH_REQUIRED", code, message: error.message, category: "AUTH" };
    }
    if (
      code.includes("LAYOUT_CHANGED") ||
      code.includes("CREATE_ENTRY_CHANGED") ||
      code.includes("SAVE_DRAFT_MISSING") ||
      code.includes("IMAGE_CONTROL_MISSING")
    ) {
      return {
        outcome: "LAYOUT_CHANGED",
        code,
        message: error.message,
        category: "PLATFORM_LAYOUT",
      };
    }
    if (
      code.includes("CONTENT_MISMATCH") ||
      code.includes("PAYLOAD_INVALID") ||
      code.includes("DRAFT_ALREADY_EXISTS") ||
      code.includes("DRAFT_DUPLICATED") ||
      code.includes("FILL_READBACK_FAILED")
    ) {
      return { outcome: "NEEDS_REVIEW", code, message: error.message, category: "CONTENT" };
    }
    if (
      code.includes("ADAPTER_") ||
      code.includes("CHROME_NOT_FOUND") ||
      code === "INVALID_PROFILE_KEY"
    ) {
      return { outcome: "NEEDS_REVIEW", code, message: error.message, category: "CONFIG" };
    }
    if (code.startsWith("CDP_") || code.startsWith("PROFILE_") || code === "CHROME_SPAWN_FAILED") {
      return { outcome: "NEEDS_REVIEW", code, message: error.message, category: "DEVICE" };
    }
    return { outcome: "NEEDS_REVIEW", code, message: error.message, category: "AMBIGUOUS" };
  }
  return {
    outcome: "NEEDS_REVIEW",
    code: "UNEXPECTED_WORKER_ERROR",
    message: error instanceof Error ? error.message : String(error),
    category: "AMBIGUOUS",
  };
}

async function disconnectChrome(session: DedicatedChromeSession | null): Promise<void> {
  if (session) {
    // connectOverCDP 的 browser.close() 只断开 Playwright，不关闭外部 Chrome。
    await session.browser.close().catch(() => undefined);
  }
}

async function executeClaimedJob(
  job: ClaimedPublishJob,
  token: string,
  client: AgentClient,
  options: WorkerRunOptions,
): Promise<WorkerRunResult> {
  emit(options, { event: "job.claimed", jobId: job.id, jobKind: job.job_kind });
  let adapter: PublishAdapter | null = null;
  let session: DedicatedChromeSession | null = null;
  let heartbeatTimer: NodeJS.Timeout | null = null;
  let leaseLost = false;
  let currentPhase = "CLAIMED";
  let currentMessage = "Worker 已领取任务";
  let mutationStarted = false;

  const heartbeatOnce = async (): Promise<void> => {
    try {
      await client.heartbeatJob(token, job.id, {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
        phase: currentPhase,
        message: currentMessage,
      });
    } catch (error) {
      if (error instanceof AgentApiError && error.status === 409) {
        leaseLost = true;
      } else {
        emit(options, {
          event: "job.heartbeat_error",
          jobId: job.id,
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
  };

  let result: PublishAdapterResult | null = null;
  let errorCode: string | undefined;
  let errorMessage: string | undefined;
  let failureCategory: string | undefined;
  try {
    adapter = adapterFor(job.job_kind);
    if (job.adapter_version !== adapter.version) {
      throw new WorkerError(
        "ADAPTER_VERSION_MISMATCH",
        `服务端期望 Adapter ${job.adapter_version}，本机为 ${adapter.version}`,
      );
    }
    session = await ensureDedicatedChrome({
      profileKey: job.account.profile_key,
      ...(options.profilesRoot !== undefined ? { profilesRoot: options.profilesRoot } : {}),
      ...(options.chromePath !== undefined ? { chromePath: options.chromePath } : {}),
    });
    heartbeatTimer = setInterval(() => {
      void heartbeatOnce();
    }, Math.max(5_000, Math.floor((options.deviceHeartbeatMs ?? 15_000) * 0.8)));

    const context: PublishAdapterContext = {
      jobId: job.id,
      payload: job.payload,
      onProgress: async ({ phase, message }) => {
        currentPhase = phase;
        currentMessage = message;
        if (["OPENING_EDITOR", "FILLING", "SAVING_DRAFT", "VERIFYING"].includes(phase)) {
          mutationStarted = true;
        }
        emit(options, { event: "job.progress", jobId: job.id, phase, message });
        await heartbeatOnce();
      },
    };
    result = await adapter.prepare(session, context);
  } catch (error) {
    const failure = classifyError(error);
    errorCode = failure.code;
    errorMessage = failure.message;
    failureCategory = failure.category;
    result = {
      outcome: failure.outcome,
      adapterVersion: adapter?.version ?? job.adapter_version,
      result: {},
    };
  } finally {
    if (heartbeatTimer) clearInterval(heartbeatTimer);
    await disconnectChrome(session);
  }

  if (!result) {
    throw new WorkerError("PUBLISH_RESULT_MISSING", "发布 Adapter 没有返回结果");
  }
  const errorFields =
    result.outcome === "PREPARED"
      ? {}
      : {
          error_code: errorCode ?? result.outcome,
          error_message: errorMessage ?? "",
          failure_category: failureCategory ?? "AMBIGUOUS",
          mutation_started: mutationStarted,
        };
  try {
    const completed = await client.completeJob(token, job.id, {
      lease_id: job.lease_id,
      fencing_token: job.fencing_token,
      outcome: result.outcome,
      adapter_version: result.adapterVersion,
      result: result.result,
      mutation_started: mutationStarted,
      ...errorFields,
    });
    emit(options, {
      event: "job.completed",
      jobId: job.id,
      outcome: result.outcome,
      state: completed.state,
    });
    return {
      claimed: true,
      jobId: job.id,
      outcome: result.outcome,
      ...(typeof completed.state === "string" ? { state: completed.state } : {}),
      leaseLost,
    };
  } catch (error) {
    if (error instanceof AgentApiError && error.status === 409) {
      emit(options, { event: "job.lease_lost", jobId: job.id });
      return { claimed: true, jobId: job.id, outcome: result.outcome, leaseLost: true };
    }
    throw error;
  }
}

async function executeCollectionJob(
  job: ClaimedCollectionJob,
  token: string,
  client: AgentClient,
  options: WorkerRunOptions,
): Promise<WorkerRunResult> {
  emit(options, {
    event: "collection.claimed",
    collectionJobId: job.id,
    kind: job.collection_kind,
    ageBucket: job.age_bucket,
  });
  let session: DedicatedChromeSession | null = null;
  let heartbeatTimer: NodeJS.Timeout | null = null;
  let metrics: Record<string, unknown> | null = null;
  let errorCode: string | undefined;
  let errorMessage: string | undefined;
  const heartbeatOnce = async (): Promise<void> => {
    try {
      await client.heartbeatCollection(token, job.id, {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
      });
    } catch (error) {
      if (!(error instanceof AgentApiError && error.status === 409)) {
        emit(options, {
          event: "collection.heartbeat_error",
          collectionJobId: job.id,
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
  };
  try {
    if (job.collection_kind !== "WECHAT_POST_METRICS") {
      throw new WorkerError("COLLECTION_ADAPTER_NOT_FOUND", "没有对应的采样 Adapter");
    }
    session = await ensureDedicatedChrome({
      profileKey: job.account.profile_key,
      ...(options.profilesRoot !== undefined ? { profilesRoot: options.profilesRoot } : {}),
      ...(options.chromePath !== undefined ? { chromePath: options.chromePath } : {}),
    });
    heartbeatTimer = setInterval(() => void heartbeatOnce(), 12_000);
    const collected = await collectWechatPostMetrics(session, {
      jobId: job.id,
      title: job.publication_title,
      publishUrl: job.publication_url,
    });
    metrics = { ...collected };
  } catch (error) {
    if (error instanceof WorkerError) {
      errorCode = error.code;
      errorMessage = error.message;
    } else {
      errorCode = "UNEXPECTED_COLLECTION_ERROR";
      errorMessage = error instanceof Error ? error.message : String(error);
    }
  } finally {
    if (heartbeatTimer) clearInterval(heartbeatTimer);
    await disconnectChrome(session);
  }

  try {
    const completed = await client.completeCollection(token, job.id, {
      lease_id: job.lease_id,
      fencing_token: job.fencing_token,
      outcome: metrics ? "SUCCEEDED" : "FAILED",
      ...(metrics ?? {}),
      ...(metrics ? {} : { error_code: errorCode, error_message: errorMessage }),
    });
    emit(options, {
      event: "collection.completed",
      collectionJobId: job.id,
      state: completed.state,
    });
    return {
      claimed: true,
      collectionJobId: job.id,
      outcome: metrics ? "SUCCEEDED" : "FAILED",
      ...(typeof completed.state === "string" ? { state: completed.state } : {}),
    };
  } catch (error) {
    if (error instanceof AgentApiError && error.status === 409) {
      emit(options, { event: "collection.lease_lost", collectionJobId: job.id });
      return { claimed: true, collectionJobId: job.id, leaseLost: true };
    }
    throw error;
  }
}

function authorSyncAdapterFor(platform: string): AuthorSyncAdapter | null {
  if (platform === "douyin") return douyinAuthorSync;
  if (platform === "wechat_mp") return wechatAuthorSync;
  return null;
}

function commentSyncAdapterFor(platform: string): CommentSyncAdapter | null {
  if (platform === "douyin") return douyinCommentSync;
  return null;
}

async function executeCommentSyncJob(
  job: ClaimedCommentSyncJob,
  token: string,
  client: AgentClient,
  options: WorkerRunOptions,
): Promise<WorkerRunResult> {
  emit(options, {
    event: "comment_sync.claimed",
    commentSyncJobId: job.id,
    platform: job.platform,
  });
  let session: DedicatedChromeSession | null = null;
  let heartbeatTimer: NodeJS.Timeout | null = null;
  let result: CommentSyncResult | null = null;
  let errorCode: string | undefined;
  let errorMessage: string | undefined;

  const heartbeatOnce = async (): Promise<void> => {
    try {
      await client.heartbeatCommentSync(token, job.id, {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
      });
    } catch (error) {
      if (!(error instanceof AgentApiError && error.status === 409)) {
        emit(options, {
          event: "comment_sync.heartbeat_error",
          commentSyncJobId: job.id,
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
  };

  try {
    const adapter = commentSyncAdapterFor(job.platform);
    if (adapter === null) {
      throw new WorkerError(
        "COMMENT_SYNC_ADAPTER_NOT_FOUND",
        `没有对应的评论采集 Adapter：${job.platform}`,
      );
    }
    session = await ensureDedicatedChrome({
      profileKey: job.account.profile_key,
      ...(options.profilesRoot !== undefined ? { profilesRoot: options.profilesRoot } : {}),
      ...(options.chromePath !== undefined ? { chromePath: options.chromePath } : {}),
    });
    heartbeatTimer = setInterval(() => void heartbeatOnce(), 12_000);
    result = await adapter.fetchComments(session, {
      jobId: job.id,
      platform: job.platform,
      platformWorkId: job.platform_work_id,
      workUrl: job.work_url,
      pageLimit: job.page_limit,
      cursor: job.cursor,
      onProgress: async (progress) => {
        emit(options, {
          event: "comment_sync.progress",
          commentSyncJobId: job.id,
          phase: progress.phase,
          message: progress.message,
        });
      },
    });
  } catch (error) {
    if (error instanceof WorkerError) {
      errorCode = error.code;
      errorMessage = error.message;
    } else {
      errorCode = "UNEXPECTED_COMMENT_SYNC_ERROR";
      errorMessage = error instanceof Error ? error.message : String(error);
    }
  } finally {
    if (heartbeatTimer) clearInterval(heartbeatTimer);
    await disconnectChrome(session);
  }

  const payload: Record<string, unknown> = result
    ? {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
        outcome: result.outcome,
        items: result.items,
        has_more: result.has_more,
        ...(result.cursor ? { cursor: result.cursor } : {}),
      }
    : {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
        outcome: "FAILED",
        error_code: errorCode,
        error_message: errorMessage,
      };

  try {
    const completed = await client.completeCommentSync(token, job.id, payload);
    emit(options, {
      event: "comment_sync.completed",
      commentSyncJobId: job.id,
      state: typeof completed.state === "string" ? completed.state : undefined,
    });
    return {
      claimed: true,
      commentSyncJobId: job.id,
      outcome: result ? "SUCCEEDED" : "FAILED",
      ...(typeof completed.state === "string" ? { state: completed.state } : {}),
    };
  } catch (error) {
    if (error instanceof AgentApiError && error.status === 409) {
      emit(options, { event: "comment_sync.lease_lost", commentSyncJobId: job.id });
      return { claimed: true, commentSyncJobId: job.id, leaseLost: true };
    }
    throw error;
  }
}

async function executeAuthorSyncJob(
  job: ClaimedAuthorSyncJob,
  token: string,
  client: AgentClient,
  options: WorkerRunOptions,
): Promise<WorkerRunResult> {
  emit(options, {
    event: "author_sync.claimed",
    authorSyncJobId: job.id,
    platform: job.platform,
  });
  let session: DedicatedChromeSession | null = null;
  let heartbeatTimer: NodeJS.Timeout | null = null;
  let result: AuthorSyncResult | null = null;
  let errorCode: string | undefined;
  let errorMessage: string | undefined;

  const heartbeatOnce = async (): Promise<void> => {
    try {
      await client.heartbeatAuthorSync(token, job.id, {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
      });
    } catch (error) {
      if (!(error instanceof AgentApiError && error.status === 409)) {
        emit(options, {
          event: "author_sync.heartbeat_error",
          authorSyncJobId: job.id,
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
  };

  try {
    const adapter = authorSyncAdapterFor(job.platform);
    if (adapter === null) {
      throw new WorkerError(
        "AUTHOR_SYNC_ADAPTER_NOT_FOUND",
        `没有对应的作者同步 Adapter：${job.platform}`,
      );
    }
    session = await ensureDedicatedChrome({
      profileKey: job.account.profile_key,
      ...(options.profilesRoot !== undefined ? { profilesRoot: options.profilesRoot } : {}),
      ...(options.chromePath !== undefined ? { chromePath: options.chromePath } : {}),
    });
    heartbeatTimer = setInterval(() => void heartbeatOnce(), 12_000);
    result = await adapter.sync(session, {
      jobId: job.id,
      platformAuthorId: job.platform_author_id,
      authorUrl: job.author_url,
      authorNickname: job.author_nickname ?? null,
      pageLimit: job.page_limit,
      cursor: job.cursor,
      onProgress: async (progress) => {
        emit(options, {
          event: "author_sync.progress",
          authorSyncJobId: job.id,
          phase: progress.phase,
          message: progress.message,
        });
      },
    });
  } catch (error) {
    if (error instanceof WorkerError) {
      errorCode = error.code;
      errorMessage = error.message;
    } else {
      errorCode = "UNEXPECTED_AUTHOR_SYNC_ERROR";
      errorMessage = error instanceof Error ? error.message : String(error);
    }
  } finally {
    if (heartbeatTimer) clearInterval(heartbeatTimer);
    await disconnectChrome(session);
  }

  const payload: Record<string, unknown> = result
    ? {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
        outcome: result.outcome,
        items: result.items,
        has_more: result.has_more,
        ...(result.profile ? { profile: result.profile } : {}),
        ...(result.resolved_author_id
          ? { resolved_author_id: result.resolved_author_id }
          : {}),
        ...(result.cursor ? { cursor: result.cursor } : {}),
      }
    : {
        lease_id: job.lease_id,
        fencing_token: job.fencing_token,
        outcome: "FAILED",
        error_code: errorCode,
        error_message: errorMessage,
      };

  try {
    const completed = await client.completeAuthorSync(token, job.id, payload);
    emit(options, {
      event: "author_sync.completed",
      authorSyncJobId: job.id,
      state: typeof completed.state === "string" ? completed.state : undefined,
    });
    return {
      claimed: true,
      authorSyncJobId: job.id,
      outcome: result ? "SUCCEEDED" : "FAILED",
      ...(typeof completed.state === "string" ? { state: completed.state } : {}),
    };
  } catch (error) {
    if (error instanceof AgentApiError && error.status === 409) {
      emit(options, { event: "author_sync.lease_lost", authorSyncJobId: job.id });
      return { claimed: true, authorSyncJobId: job.id, leaseLost: true };
    }
    throw error;
  }
}

export async function runWorkerOnce(options: WorkerRunOptions = {}): Promise<WorkerRunResult> {
  const paired = await loadPairedDevice(options.profilesRoot);
  if (!paired) {
    throw new WorkerError("DEVICE_NOT_PAIRED", "本机尚未配对，请先在 XING 中生成配对码并执行 pair。");
  }
  const client = new AgentClient(paired.apiBase);
  await client.heartbeatDevice(paired.token, {
    agent_version: AGENT_VERSION,
    os: process.platform,
    capabilities: AGENT_CAPABILITIES,
  });
  const job = await client.claimJob(paired.token);
  if (job) {
    return executeClaimedJob(job, paired.token, client, options);
  }
  const collection = await client.claimCollection(paired.token);
  if (collection) {
    return executeCollectionJob(collection, paired.token, client, options);
  }
  const authorSync = await client.claimAuthorSync(paired.token);
  if (authorSync) {
    return executeAuthorSyncJob(authorSync, paired.token, client, options);
  }
  const commentSync = await client.claimCommentSync(paired.token);
  if (commentSync) {
    return executeCommentSyncJob(commentSync, paired.token, client, options);
  }
  return { claimed: false };
}

export async function runWorkerLoop(options: WorkerRunOptions = {}): Promise<void> {
  const paired = await loadPairedDevice(options.profilesRoot);
  if (!paired) {
    throw new WorkerError("DEVICE_NOT_PAIRED", "本机尚未配对，请先在 XING 中生成配对码并执行 pair。");
  }
  const client = new AgentClient(paired.apiBase);
  const pollMs = Math.max(500, options.pollMs ?? 2_000);
  const heartbeatMs = Math.max(5_000, options.deviceHeartbeatMs ?? 15_000);
  let lastDeviceHeartbeat = 0;
  let lastErrorLog = 0;
  emit(options, { event: "worker.started", deviceId: paired.deviceId, apiBase: paired.apiBase });

  while (!options.signal?.aborted) {
    try {
      const now = Date.now();
      if (now - lastDeviceHeartbeat >= heartbeatMs) {
        await client.heartbeatDevice(paired.token, {
          agent_version: AGENT_VERSION,
          os: process.platform,
          capabilities: AGENT_CAPABILITIES,
        });
        lastDeviceHeartbeat = now;
      }
      const job = await client.claimJob(paired.token);
      if (job) {
        await executeClaimedJob(job, paired.token, client, options);
        continue;
      }
      const collection = await client.claimCollection(paired.token);
      if (collection) {
        await executeCollectionJob(collection, paired.token, client, options);
        continue;
      }
      const authorSync = await client.claimAuthorSync(paired.token);
      if (authorSync) {
        await executeAuthorSyncJob(authorSync, paired.token, client, options);
        continue;
      }
      const commentSync = await client.claimCommentSync(paired.token);
      if (commentSync) {
        await executeCommentSyncJob(commentSync, paired.token, client, options);
        continue;
      }
    } catch (error) {
      if (error instanceof AgentApiError && error.status === 401) {
        throw error;
      }
      if (Date.now() - lastErrorLog > 15_000) {
        lastErrorLog = Date.now();
        emit(options, {
          event: "worker.loop_error",
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
    await new Promise((resolve) => setTimeout(resolve, pollMs));
  }
}