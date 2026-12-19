/**
 * 抖音作者同步的归一化（纯函数）。
 *
 * 把抖音 web 接口的原始响应（`/aweme/v1/web/aweme/post/` 的 `aweme_list`、
 * `/aweme/v1/web/user/profile/other/` 的 `user`）映射成 `AuthorWorkItem`
 * （通用指标键 likes/comments/shares/saves → 抖音 digg/comment/share/collect）。
 * 字段缺失一律容忍：拿不到就 null / 不填，绝不用 0 冒充。
 */

import type {
  AuthorProfileSnapshot,
  AuthorWorkItem,
  AuthorWorkMediaKind,
  AuthorWorkStats,
} from "../author-sync/contract.js";

export interface AwemePostPage {
  items: AuthorWorkItem[];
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

function urlList(value: unknown): string[] {
  const rec = asRecord(value);
  const list = rec?.url_list;
  if (!Array.isArray(list)) return [];
  return list.filter((entry): entry is string => typeof entry === "string" && entry !== "");
}

function firstUrl(value: unknown): string | null {
  const urls = urlList(value);
  return urls.length > 0 ? (urls[0] ?? null) : null;
}

function collectTags(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const out: string[] = [];
  for (const entry of value) {
    const rec = asRecord(entry);
    const name = text(rec?.hashtag_name);
    if (name && !out.includes(name)) out.push(name);
  }
  return out.slice(0, 30);
}

/** `/aweme/v1/web/aweme/post/`（作者作品列表）的响应 URL？ */
export function isAwemePostResponse(url: string): boolean {
  return url.includes("/aweme/v1/web/aweme/post");
}

/** `/aweme/v1/web/user/profile/other/`（作者资料）的响应 URL？ */
export function isProfileResponse(url: string): boolean {
  return url.includes("/aweme/v1/web/user/profile");
}

/** 一条原始 aweme → 统一 `AuthorWorkItem`；缺 aweme_id 时返回 null。 */
export function normalizeAweme(raw: unknown): AuthorWorkItem | null {
  const rec = asRecord(raw);
  if (!rec) return null;
  const idRaw = rec.aweme_id;
  const workId =
    typeof idRaw === "string" ? idRaw : typeof idRaw === "number" ? String(idRaw) : null;
  if (!workId) return null;

  const desc = text(rec.desc) ?? "";
  const video = asRecord(rec.video);
  const statsRaw = asRecord(rec.statistics) ?? {};
  const images = Array.isArray(rec.images) ? rec.images : null;
  const mediaKind: AuthorWorkMediaKind = images && images.length > 0 ? "images" : "video";

  const videoUrls = urlList(video?.play_addr ?? video?.playAddr);
  const coverUrl =
    firstUrl(video?.cover) ??
    firstUrl(video?.origin_cover) ??
    firstUrl(video?.dynamic_cover) ??
    (images ? firstUrl(images[0]) : null);

  const stats: AuthorWorkStats = {};
  const likes = num(statsRaw.digg_count);
  if (likes !== null) stats.likes = likes;
  const comments = num(statsRaw.comment_count);
  if (comments !== null) stats.comments = comments;
  const shares = num(statsRaw.share_count);
  if (shares !== null) stats.shares = shares;
  const saves = num(statsRaw.collect_count);
  if (saves !== null) stats.saves = saves;
  const views = num(statsRaw.play_count);
  // 抖音 web 接口的 play_count 常为 0（不公开），0 不当成真实播放量。
  if (views !== null && views > 0) stats.views = views;

  const item: AuthorWorkItem = {
    work_id: workId,
    url: `https://www.douyin.com/video/${workId}`,
    title: desc.slice(0, 300),
    description: desc.slice(0, 30000),
    media_kind: mediaKind,
    is_pinned: num(rec.is_top) === 1,
    tags: collectTags(rec.text_extra),
    stats,
  };
  if (coverUrl) item.cover_url = coverUrl;
  const duration = num(rec.duration) ?? num(video?.duration);
  if (duration !== null) item.duration_ms = duration;
  const createTime = num(rec.create_time);
  if (createTime !== null && createTime > 0) {
    item.published_at = new Date(createTime * 1000).toISOString();
  }
  const firstVideo = videoUrls[0];
  if (firstVideo) {
    item.media = { video_url: firstVideo, video_urls: videoUrls };
  }
  return item;
}

/** `/aweme/v1/web/aweme/post/` 的整个响应 → 一页作品。 */
export function normalizeAwemePostPayload(payload: unknown): AwemePostPage | null {
  const rec = asRecord(payload);
  if (!rec) return null;
  const list = rec.aweme_list;
  if (!Array.isArray(list)) return null;
  const items: AuthorWorkItem[] = [];
  for (const raw of list) {
    const item = normalizeAweme(raw);
    if (item) items.push(item);
  }
  const hasMoreRaw = rec.has_more;
  const hasMore = hasMoreRaw === 1 || hasMoreRaw === true || hasMoreRaw === "1";
  const cursorRaw = rec.max_cursor;
  const cursor =
    cursorRaw === null || cursorRaw === undefined || cursorRaw === "" ? null : String(cursorRaw);
  return { items, hasMore, cursor };
}

/** `/aweme/v1/web/user/profile/other/` 的响应 → 作者资料快照（可能为 null）。 */
export function normalizeAuthorProfile(payload: unknown): AuthorProfileSnapshot | null {
  const rec = asRecord(payload);
  if (!rec) return null;
  const user = asRecord(rec.user) ?? rec;
  const profile: AuthorProfileSnapshot = {};
  const nickname = text(user.nickname);
  if (nickname) profile.nickname = nickname;
  const avatarUrl =
    firstUrl(user.avatar_medium) ?? firstUrl(user.avatar_thumb) ?? firstUrl(user.avatar_larger);
  if (avatarUrl) profile.avatar_url = avatarUrl;
  const signature = text(user.signature);
  if (signature) profile.signature = signature;
  const follower = num(user.follower_count);
  if (follower !== null) profile.follower_count = follower;
  const following = num(user.following_count);
  if (following !== null) profile.following_count = following;
  const totalFavorited = num(user.total_favorited);
  if (totalFavorited !== null) profile.total_likes = totalFavorited;
  const awemeCount = num(user.aweme_count);
  if (awemeCount !== null) profile.work_count = awemeCount;
  return Object.keys(profile).length > 0 ? profile : null;
}