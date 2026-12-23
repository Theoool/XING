/**
 * 公众号作者同步的归一化（纯函数）。
 *
 * 数据来自 mp 后台（mp.weixin.qq.com）的两个 cgi-bin 接口：
 *   - ``/cgi-bin/searchbiz`` → ``list[]``（按名称搜公众号 / 资料快照）
 *   - ``/cgi-bin/appmsg?action=list_ex`` → ``app_msg_list[]``（历史文章列表）
 *
 * 公众号没有公开的阅读/点赞接口：``stats`` 留空（缺的指标不填，不拿 0 冒充）。
 */

import type { AuthorProfileSnapshot, AuthorWorkItem } from "../author-sync/contract.js";

export interface WechatArticlePage {
  items: AuthorWorkItem[];
  total: number | null;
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

/** 一条 ``app_msg_list`` 项 → 统一 ``AuthorWorkItem``（media_kind = article）。 */
export function normalizeAppmsg(raw: unknown): AuthorWorkItem | null {
  const rec = asRecord(raw);
  if (!rec) return null;
  const link = text(rec.link);
  if (!link) return null;
  const idRaw = rec.appmsgid ?? rec.aid ?? link;
  const workId = typeof idRaw === "string" ? idRaw : typeof idRaw === "number" ? String(idRaw) : null;
  if (!workId) return null;

  const item: AuthorWorkItem = {
    work_id: workId,
    url: link,
    title: (text(rec.title) ?? "").slice(0, 300),
    description: (text(rec.digest) ?? "").slice(0, 30000),
    media_kind: "article",
    is_pinned: false,
    tags: [],
    stats: {},
  };
  const cover = text(rec.cover);
  if (cover) item.cover_url = cover;
  const updateTime = num(rec.update_time);
  if (updateTime !== null && updateTime > 0) {
    item.published_at = new Date(updateTime * 1000).toISOString();
  }
  return item;
}

/** ``appmsg?action=list_ex`` 的整个响应 → 一页文章。 */
export function normalizeAppmsgList(payload: unknown): WechatArticlePage | null {
  const rec = asRecord(payload);
  if (!rec) return null;
  const list = rec.app_msg_list;
  if (!Array.isArray(list)) return null;
  const items: AuthorWorkItem[] = [];
  for (const raw of list) {
    const item = normalizeAppmsg(raw);
    if (item) items.push(item);
  }
  return { items, total: num(rec.app_msg_cnt) };
}

/** `searchbiz` 的一个候选：fakeid + 资料快照。 */
export interface WechatBizMatch {
  fakeid: string;
  profile: AuthorProfileSnapshot;
}

/** `searchbiz` 响应 → 全部候选（只保留带 fakeid 的条目）。 */
export function normalizeSearchBizMatches(payload: unknown): WechatBizMatch[] {
  const rec = asRecord(payload);
  const listRaw = rec?.list;
  if (!Array.isArray(listRaw)) return [];
  const matches: WechatBizMatch[] = [];
  for (const raw of listRaw) {
    const item = asRecord(raw);
    if (!item) continue;
    const fakeid = text(item.fakeid);
    if (!fakeid) continue;
    const profile: AuthorProfileSnapshot = {};
    const nickname = text(item.nickname);
    if (nickname) profile.nickname = nickname;
    const avatar = text(item.round_head_img);
    if (avatar) profile.avatar_url = avatar;
    const signature = text(item.signature);
    if (signature) profile.signature = signature;
    matches.push({ fakeid, profile });
  }
  return matches;
}

/**
 * 从 `searchbiz` 候选里挑目标：优先匹配已知 fakeid，再按名称精确匹配，最后取第一条。
 */
export function pickSearchBizMatch(
  payload: unknown,
  options: { fakeid?: string | null; query?: string | null } = {},
): WechatBizMatch | null {
  const matches = normalizeSearchBizMatches(payload);
  if (matches.length === 0) return null;
  const wantedFakeid = options.fakeid?.trim();
  if (wantedFakeid) {
    const hit = matches.find((match) => match.fakeid === wantedFakeid);
    if (hit) return hit;
  }
  const query = options.query?.trim().toLowerCase();
  if (query) {
    const hit = matches.find(
      (match) => (match.profile.nickname ?? "").trim().toLowerCase() === query,
    );
    if (hit) return hit;
  }
  return matches[0] ?? null;
}

/** `searchbiz` 响应里第一条 → 资料快照（保留旧导出）。 */
export function normalizeSearchBiz(payload: unknown): AuthorProfileSnapshot | null {
  const first = normalizeSearchBizMatches(payload)[0];
  if (!first) return null;
  return Object.keys(first.profile).length > 0 ? first.profile : null;
}

/** 公众号文章页里能直接拿到的身份信息（用于短链 / 无 __biz 的链接）。 */
export interface WechatArticleIdentity {
  biz: string | null;
  nickname: string | null;
}

const HTML_ENTITIES: Record<string, string> = {
  amp: "&",
  quot: '"',
  apos: "'",
  lt: "<",
  gt: ">",
  nbsp: " ",
};

function decodeCodePoint(value: string, radix: number): string {
  const code = Number.parseInt(value, radix);
  return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : "";
}

function decodeHtmlText(value: string): string {
  return value
    .replace(/&#(\d+);/g, (_, code: string) => decodeCodePoint(code, 10))
    .replace(/&#x([0-9a-f]+);/gi, (_, code: string) => decodeCodePoint(code, 16))
    .replace(
      /&([a-z]+);/gi,
      (whole, name: string) => HTML_ENTITIES[name.toLowerCase()] ?? whole,
    )
    .trim();
}

function decodeMaybeUriComponent(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/** 从公众号文章页 HTML 提取 `__biz`（fakeid）和公众号昵称。 */
export function extractWechatArticleIdentity(html: string): WechatArticleIdentity {
  let biz: string | null = null;
  for (const pattern of [/var\s+biz\s*=\s*["']([^"']+)["']/i, /__biz=([A-Za-z0-9+/=%]+)/i]) {
    const match = html.match(pattern);
    const raw = match?.[1]?.trim();
    if (raw) {
      biz = decodeMaybeUriComponent(raw);
      if (biz) break;
    }
  }
  let nickname: string | null = null;
  for (const pattern of [
    /var\s+nickname\s*=\s*(?:htmlDecode\()?\s*["']([^"']+)["']/i,
    /<[^>]+id=["']js_name["'][^>]*>([^<]+)</i,
    /<meta[^>]+property=["']og:site_name["'][^>]+content=["']([^"']+)["']/i,
  ]) {
    const match = html.match(pattern);
    const raw = match?.[1]?.trim();
    if (raw) {
      nickname = decodeHtmlText(raw);
      if (nickname) break;
    }
  }
  return { biz: biz || null, nickname: nickname || null };
}

/** 从 mp 后台页面 URL 里取 ``token``（cgi-bin 接口都要带它）。 */
export function extractTokenFromUrl(url: string): string | null {
  try {
    const token = new URL(url).searchParams.get("token");
    return token && token.trim() ? token.trim() : null;
  } catch {
    return null;
  }
}

/** ``base_resp.ret``：0 = 成功；-3 通常是会话失效（需重新登录）。 */
export function wechatApiError(payload: unknown): { ret: number; message: string } | null {
  const rec = asRecord(payload);
  const base = asRecord(rec?.base_resp);
  if (!base) return null;
  const ret = num(base.ret) ?? 0;
  if (ret === 0) return null;
  return { ret, message: text(base.err_msg) ?? `base_resp.ret=${ret}` };
}