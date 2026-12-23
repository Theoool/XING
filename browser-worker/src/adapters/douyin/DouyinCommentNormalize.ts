/**
 * 抖音评论归一化（纯函数）。
 *
 * 响应来自站点自己的 `/aweme/v1/web/comment/list/`：`{ comments: [...], cursor, has_more }`。
 * 一条评论：`cid / text / digg_count / reply_comment_total / create_time / reply_id / user.uid`。
 * 字段缺失一律容忍：拿不到就不填，绝不用 0 冒充。
 * `author_key` 只存 uid 的 sha256 前 32 位 —— 不存昵称、头像、主页。
 */

import { createHash } from "node:crypto";
import type { CommentItem } from "../comment-sync/contract.js";

export interface CommentPage {
  items: CommentItem[];
  hasMore: boolean;
  cursor: string | null;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : null;
}

function num(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

/** `/aweme/v1/web/comment/list/`（评论列表）的响应 URL？ */
export function isCommentListResponse(url: string): boolean {
  return url.includes("/aweme/v1/web/comment/list");
}

/** 评论者匿名指纹：sha256(uid) 前 32 位。 */
export function hashAuthor(uid: string): string {
  return createHash("sha256").update(uid).digest("hex").slice(0, 32);
}

/** 一条原始评论 → 统一 `CommentItem`；缺 cid 或正文时返回 null。 */
export function normalizeComment(raw: unknown): CommentItem | null {
  const rec = asRecord(raw);
  if (!rec) return null;
  const cidRaw = rec.cid;
  const commentId =
    typeof cidRaw === "string" ? cidRaw : typeof cidRaw === "number" ? String(cidRaw) : null;
  const body = text(rec.text);
  if (!commentId || !body) return null;

  const item: CommentItem = { comment_id: commentId, text: body.slice(0, 2000) };

  const parent = text(rec.reply_id);
  if (parent && parent !== "0") item.parent_comment_id = parent;

  const likes = num(rec.digg_count);
  if (likes !== null) item.like_count = likes;
  const replies = num(rec.reply_comment_total);
  if (replies !== null) item.reply_count = replies;

  const created = num(rec.create_time);
  if (created !== null && created > 0) item.published_at = new Date(created * 1000).toISOString();

  const uid = text(asRecord(rec.user)?.uid);
  if (uid) item.author_key = hashAuthor(uid);

  return item;
}

/** 一页评论响应 → `CommentPage`；不是评论列表（没有 comments 数组）时返回 null。 */
export function normalizeCommentPage(payload: unknown): CommentPage | null {
  const rec = asRecord(payload);
  if (!rec) return null;
  const list = rec.comments;
  if (!Array.isArray(list)) return null;
  const items: CommentItem[] = [];
  for (const entry of list) {
    const item = normalizeComment(entry);
    if (item) items.push(item);
  }
  const hasMore = num(rec.has_more) === 1;
  const cursorRaw = rec.cursor;
  const cursor =
    cursorRaw === null || cursorRaw === undefined || cursorRaw === "" ? null : String(cursorRaw);
  return { items, hasMore, cursor };
}
