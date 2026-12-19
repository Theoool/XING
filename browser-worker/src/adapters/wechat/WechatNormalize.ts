/**
 * 公众号作者同步的归一化（纯函数）。
 *
 * 数据来自 mp 后台（mp.weixin.qq.com）的两个 cgi-bin 接口：
 *   - ``/cgi-bin/appmsg?action=list_ex`` → ``app_msg_list[]``（历史文章列表）
 *   - ``/cgi-bin/searchbiz`` → ``list[]``（按名称搜公众号，本轮暂不调用）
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

/** ``searchbiz`` 响应里第一条 → 资料快照（本轮暂未接入，留作 T2.x 扩展）。 */
export function normalizeSearchBiz(payload: unknown): AuthorProfileSnapshot | null {
  const rec = asRecord(payload);
  const listRaw = rec?.list;
  if (!Array.isArray(listRaw) || listRaw.length === 0) return null;
  const first = asRecord(listRaw[0]);
  if (!first) return null;
  const profile: AuthorProfileSnapshot = {};
  const nickname = text(first.nickname);
  if (nickname) profile.nickname = nickname;
  const avatar = text(first.round_head_img);
  if (avatar) profile.avatar_url = avatar;
  const signature = text(first.signature);
  if (signature) profile.signature = signature;
  return Object.keys(profile).length > 0 ? profile : null;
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