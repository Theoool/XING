/**
 * 评论采集（comment sync）契约 —— 与 Python 侧 `xing.schemas.comment` 对齐。
 *
 * 和 author-sync 同构：设备令牌鉴权 → claim（lease + fencing）→ heartbeat → complete。
 * adapter 只回传**归一化后**的 CommentItem：抖音的 `digg_count` → `like_count`、
 * `cid` → `comment_id`；`author_key` 是匿名指纹（sha256 前 32 位），不是昵称。
 */

import type { ClaimedAuthorSyncJob } from "../author-sync/contract.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";

export type CommentSyncOutcome = "SUCCEEDED" | "FAILED";
/** AUTH_REQUIRED=登录失效 / LAYOUT_CHANGED=页面或接口变了 / RISK_BLOCKED=验证码风控 / TIMEOUT */
export type CommentSyncErrorCode = "AUTH_REQUIRED" | "LAYOUT_CHANGED" | "RISK_BLOCKED" | "TIMEOUT";

/** 一条评论（归一化）。缺的字段不填，不要用 0 冒充。 */
export interface CommentItem {
  comment_id: string;
  parent_comment_id?: string | null;
  text: string;
  like_count?: number | null;
  reply_count?: number | null;
  /** ISO 8601（带时区） */
  published_at?: string | null;
  /** 评论者匿名指纹（sha256 前 32 位）——不是昵称。 */
  author_key?: string | null;
}

/** `POST /api/v1/browser-agent/comment-sync/claim` 的响应（对齐 ClaimedCommentSyncJobOut）。 */
export interface ClaimedCommentSyncJob {
  id: string;
  workspace_id: string;
  work_id: string;
  author_id: string;
  platform: string;
  platform_work_id: string;
  work_url: string;
  page_limit: number;
  cursor: string | null;
  lease_id: string;
  fencing_token: number;
  lease_expires_at: string;
  account: ClaimedAuthorSyncJob["account"];
}

/** adapter 的产出（runner 再补 lease_id / fencing_token 提交）。 */
export interface CommentSyncResult {
  outcome: CommentSyncOutcome;
  items: CommentItem[];
  has_more: boolean;
  cursor?: string | null;
  error_code?: CommentSyncErrorCode | null;
  error_message?: string | null;
}

export interface CommentSyncProgress {
  phase: string;
  message: string;
}

export interface CommentSyncAdapterContext {
  jobId: string;
  platform: string;
  platformWorkId: string;
  workUrl: string;
  pageLimit: number;
  cursor: string | null;
  onProgress?: (progress: CommentSyncProgress) => Promise<void>;
}

export interface CommentSyncAdapter {
  readonly platform: string;
  readonly version: string;
  fetchComments(
    session: DedicatedChromeSession,
    context: CommentSyncAdapterContext,
  ): Promise<CommentSyncResult>;
}

/** 本机已实现的 comment-sync 平台（心跳 capabilities 上报 `comment_sync` 用）。 */
export const COMMENT_SYNC_PLATFORMS: readonly string[] = ["douyin"];
