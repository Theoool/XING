/**
 * 作者同步（author sync）契约 —— 与 Python 侧 `xing.schemas.browser_author_sync` 对齐。
 *
 * browser-worker 只回传**归一化后**的结构：平台指标（如抖音的 digg_count）
 * 在 adapter 里映射成通用键 likes/comments/shares/saves/views；缺的用
 * null / 不填，不要用 0 冒充。字段一旦冻结（T0），改动须与 Python schema 同 PR。
 */

import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";

export type AuthorWorkMediaKind = "video" | "images" | "article";
export type AuthorSyncOutcome = "SUCCEEDED" | "FAILED";
/** AUTH_REQUIRED=登录失效 / LAYOUT_CHANGED=页面或接口变了 / RISK_BLOCKED=验证码风控 / TIMEOUT */
export type AuthorSyncErrorCode = "AUTH_REQUIRED" | "LAYOUT_CHANGED" | "RISK_BLOCKED" | "TIMEOUT";

/** 通用互动指标键；缺的用 null / 不填，不要用 0 冒充。 */
export interface AuthorWorkStats {
  likes?: number | null;
  comments?: number | null;
  shares?: number | null;
  saves?: number | null;
  views?: number | null;
}

/** 短时效签名 URL（服务端会尽快下载 / 落库，不承诺长期有效）。 */
export interface AuthorWorkMedia {
  video_url?: string | null;
  video_urls?: string[];
}

/** 一条作品（adapter 归一化后回传的统一结构）。 */
export interface AuthorWorkItem {
  work_id: string;
  url: string;
  title?: string;
  description?: string;
  cover_url?: string | null;
  duration_ms?: number | null;
  /** ISO 8601（带时区） */
  published_at?: string | null;
  media_kind?: AuthorWorkMediaKind;
  is_pinned?: boolean;
  tags?: string[];
  stats?: AuthorWorkStats;
  media?: AuthorWorkMedia | null;
}

/** 作者资料快照（一次同步回传一份，覆盖 tracked_authors 上的同名列）。 */
export interface AuthorProfileSnapshot {
  nickname?: string | null;
  avatar_url?: string | null;
  signature?: string | null;
  follower_count?: number | null;
  following_count?: number | null;
  total_likes?: number | null;
  work_count?: number | null;
}

/** `POST /api/v1/browser-agent/author-sync/claim` 的响应（对齐 ClaimedAuthorSyncJobOut）。 */
export interface ClaimedAuthorSyncJob {
  id: string;
  workspace_id: string;
  author_id: string;
  platform: string;
  platform_author_id: string;
  author_url: string | null;
  /** 公众号按名称添加时的搜索词（searchbiz 的 query）；其他情况可为 null。 */
  author_nickname?: string | null;
  page_limit: number;
  cursor: string | null;
  lease_id: string;
  fencing_token: number;
  lease_expires_at: string;
  account: {
    id: string;
    workspace_id: string;
    device_id: string;
    platform: string;
    profile_key: string;
    display_name: string;
    status: string;
    last_checked_at?: string | null;
    created_at: string;
  };
}

/** adapter 的产出（runner 再补 lease_id / fencing_token 提交）。 */
export interface AuthorSyncResult {
  outcome: AuthorSyncOutcome;
  profile?: AuthorProfileSnapshot | null;
  /** 解析出的真实 platform_author_id（公众号按名称 / 短链添加时回写）。 */
  resolved_author_id?: string | null;
  items: AuthorWorkItem[];
  has_more: boolean;
  cursor?: string | null;
  error_code?: AuthorSyncErrorCode | null;
  error_message?: string | null;
}

/** `POST .../author-sync/{id}/complete` 的请求体（对齐 AuthorSyncCompleteIn）。 */
export interface AuthorSyncCompletePayload {
  lease_id: string;
  fencing_token: number;
  outcome: AuthorSyncOutcome;
  profile?: AuthorProfileSnapshot | null;
  resolved_author_id?: string | null;
  items: AuthorWorkItem[];
  has_more: boolean;
  cursor?: string | null;
  error_code?: string | null;
  error_message?: string | null;
}

export interface AuthorSyncProgress {
  phase: string;
  message: string;
}

export interface AuthorSyncAdapterContext {
  jobId: string;
  platformAuthorId: string;
  authorUrl: string | null;
  /** 公众号按名称添加时的搜索词；其他平台 / 场景可为 null。 */
  authorNickname: string | null;
  pageLimit: number;
  cursor: string | null;
  onProgress?: (progress: AuthorSyncProgress) => Promise<void>;
}

export interface AuthorSyncAdapter {
  readonly platform: string;
  readonly version: string;
  sync(
    session: DedicatedChromeSession,
    context: AuthorSyncAdapterContext,
  ): Promise<AuthorSyncResult>;
}

/**
 * 本机已实现的 author-sync 平台（心跳 capabilities 上报 `author_sync` 用）；
 * 与 Python registry `SOURCE_CAPABILITIES` 里的 platform 名一致。
 */
export const AUTHOR_SYNC_PLATFORMS: readonly string[] = ["douyin", "wechat_mp"];