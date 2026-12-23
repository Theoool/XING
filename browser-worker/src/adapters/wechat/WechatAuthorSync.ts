/**
 * 公众号作者同步 adapter（Phase 2，browser-worker）。
 *
 * 走**已登录的公众号后台**（mp.weixin.qq.com，WECHAT profile）：
 * 取页面 URL 里的 token → 在页面上下文里 fetch `/cgi-bin/appmsg?action=list_ex`
 * 拉该公众号的历史文章列表。
 *
 * fakeid 来源：显式 fakeid；或 ``pending:`` 占位时由 adapter 解析——
 * 有短文章链接先打开文章页取 ``__biz``，否则用 ``author_nickname`` 调
 * ``/cgi-bin/searchbiz?action=search_biz`` 搜索（同时回传 profile 快照）。
 * 解析结果经 ``resolved_author_id`` 回写作者记录；我没有公开的阅读/点赞接口 →
 * ``stats`` 留空。列表接口有频控：页与页之间歇 0.6–1.2s。
 */

import type { Page } from "playwright-core";
import { acquireTaskPage } from "../../browser/TaskPageLease.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";
import { WorkerError } from "../../errors.js";
import type {
  AuthorProfileSnapshot,
  AuthorSyncAdapter,
  AuthorSyncAdapterContext,
  AuthorSyncResult,
  AuthorWorkItem,
} from "../author-sync/contract.js";
import {
  extractTokenFromUrl,
  extractWechatArticleIdentity,
  normalizeAppmsgList,
  pickSearchBizMatch,
  wechatApiError,
} from "./WechatNormalize.js";

const WECHAT_PAGE_SIZE = 5;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isMpHome(page: Page): boolean {
  try {
    const url = new URL(page.url());
    return url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/home";
  } catch {
    return false;
  }
}

async function ensureMpHome(session: DedicatedChromeSession, jobId: string): Promise<Page> {
  const existing = session.context.pages().find(isMpHome);
  if (existing) return existing;

  const lease = await acquireTaskPage(
    session.context,
    session.profileDir,
    `author-sync-${jobId}`,
    true,
  );
  await lease.page.goto("https://mp.weixin.qq.com/", {
    waitUntil: "domcontentloaded",
    timeout: 30_000,
  });
  await lease.page.bringToFront();
  await lease.page
    .waitForURL(
      (url) => url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/home",
      { timeout: 20_000 },
    )
    .catch(() => undefined);
  if (!isMpHome(lease.page)) {
    throw new WorkerError(
      "WECHAT_AUTH_REQUIRED",
      "公众号需要重新登录：根页面没有进入 mp 后台首页。",
    );
  }
  return lease.page;
}

async function fetchJson(page: Page, url: string): Promise<unknown> {
  return page.evaluate(async (target: string) => {
    const response = await fetch(target, {
      credentials: "include",
      headers: { Accept: "application/json" },
    });
    return (await response.json()) as unknown;
  }, url);
}

function searchBizUrl(token: string, query: string): string {
  return (
    "https://mp.weixin.qq.com/cgi-bin/searchbiz?action=search_biz" +
    "&begin=0&count=5" +
    `&query=${encodeURIComponent(query)}&lang=zh_CN&f=json&ajax=1` +
    `&token=${encodeURIComponent(token)}`
  );
}

function wechatSyncError(
  apiError: { ret: number; message: string },
  label: string,
): WorkerError {
  if (apiError.ret === -3 || /login|登录/i.test(apiError.message)) {
    return new WorkerError(
      "WECHAT_AUTH_REQUIRED",
      `公众号后台登录态失效（${label}）：${apiError.message}`,
    );
  }
  return new WorkerError(
    "WECHAT_LAYOUT_CHANGED",
    `mp 后台接口报错（${label}）：${apiError.message}`,
  );
}

async function fetchSearchBiz(page: Page, token: string, query: string): Promise<unknown> {
  const payload = await fetchJson(page, searchBizUrl(token, query));
  const apiError = wechatApiError(payload);
  if (apiError) throw wechatSyncError(apiError, "searchbiz");
  return payload;
}

/** 打开短文章链接（无 __biz），从页面 HTML 里提取 biz 与公众号昵称；失败返回空。 */
async function readArticleIdentity(
  session: DedicatedChromeSession,
  url: string,
): Promise<{ biz: string | null; nickname: string | null }> {
  if (!/^https?:\/\/mp\.weixin\.qq\.com\//i.test(url)) {
    return { biz: null, nickname: null };
  }
  let page: Page | null = null;
  try {
    page = await session.context.newPage();
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 25_000 });
    return extractWechatArticleIdentity(await page.content());
  } catch {
    return { biz: null, nickname: null };
  } finally {
    if (page) await page.close().catch(() => undefined);
  }
}

/**
 * 解析公众号 author id：
 * - 已有真实 fakeid：直接用；
 * - 占位 ``pending:url:``：打开文章页取 ``__biz``（短链 / 不带 __biz 的链接）；
 * - 占位 ``pending:wechat:``：用 author_nickname 调 mp 后台 ``searchbiz`` 搜索。
 * 返回 fakeid、解析结果（回写用）与资料快照；可能发 searchbiz 补 profile。
 */
async function resolveWechatAuthor(
  session: DedicatedChromeSession,
  page: Page,
  token: string,
  context: AuthorSyncAdapterContext,
): Promise<{
  fakeid: string;
  resolvedAuthorId: string | null;
  profile: AuthorProfileSnapshot | null;
}> {
  const requestedId = context.platformAuthorId.trim();
  const needsResolve = !requestedId || requestedId.startsWith("pending:");
  const authorUrl = (context.authorUrl ?? "").trim();
  const lookupName = (context.authorNickname ?? "").trim();
  let fakeid = needsResolve ? "" : requestedId;
  let resolvedAuthorId: string | null = null;
  let profile: AuthorProfileSnapshot | null = null;
  let searchedByName = false;

  if (needsResolve) {
    if (authorUrl) {
      const article = await readArticleIdentity(session, authorUrl);
      if (article.biz) {
        fakeid = article.biz;
        resolvedAuthorId = article.biz;
      }
      if (article.nickname) profile = { ...(profile ?? {}), nickname: article.nickname };
    }
    if (!fakeid) {
      // 链接页里没有 biz 时，用用户填写的名称或从文章页拿到的昵称去 searchbiz。
      const searchName = lookupName || (profile?.nickname ?? "").trim();
      if (!searchName) {
        throw new WorkerError(
          "WECHAT_AUTHOR_ID_MISSING",
          "缺少公众号 fakeid（__biz），也没有可用于搜索的公众号名称",
        );
      }
      const payload = await fetchSearchBiz(page, token, searchName);
      searchedByName = true;
      const match = pickSearchBizMatch(payload, { query: searchName });
      if (!match) {
        throw new WorkerError(
          "WECHAT_AUTHOR_NOT_FOUND",
          `没有搜到匹配的公众号：${searchName}`,
        );
      }
      fakeid = match.fakeid;
      resolvedAuthorId = match.fakeid;
      profile = { ...(profile ?? {}), ...match.profile };
    }
  } else if (!lookupName && authorUrl) {
    // 已有 fakeid 但还没有昵称（旧数据只存了文章链接）：从文章页补昵称。
    const article = await readArticleIdentity(session, authorUrl);
    if (article.nickname && (!article.biz || article.biz === fakeid)) {
      profile = { ...(profile ?? {}), nickname: article.nickname };
    }
  }

  if (!fakeid) {
    throw new WorkerError("WECHAT_AUTHOR_ID_MISSING", "缺少公众号 fakeid（__biz）");
  }

  // 已有 fakeid / 从文章页拿到 biz 时，用昵称补一次资料快照；失败不阻断作品同步。
  const enrichName = lookupName || (profile?.nickname ?? "").trim();
  if (!searchedByName && enrichName) {
    try {
      const payload = await fetchSearchBiz(page, token, enrichName);
      const match = pickSearchBizMatch(payload, { fakeid, query: enrichName });
      if (match && match.fakeid === fakeid) {
        profile = { ...(profile ?? {}), ...match.profile };
      }
    } catch {
      // 资料补全失败不影响拉历史文章。
    }
  }

  return { fakeid, resolvedAuthorId, profile };
}

export async function syncWechatAuthor(
  session: DedicatedChromeSession,
  context: AuthorSyncAdapterContext,
): Promise<AuthorSyncResult> {
  const page = await ensureMpHome(session, context.jobId);
  const token = extractTokenFromUrl(page.url());
  if (!token) {
    throw new WorkerError("WECHAT_AUTH_REQUIRED", "mp 后台 URL 里没有 token，请重新登录");
  }

  const { fakeid, resolvedAuthorId, profile } = await resolveWechatAuthor(
    session,
    page,
    token,
    context,
  );

  let begin = Number.parseInt(context.cursor ?? "0", 10);
  if (!Number.isFinite(begin) || begin < 0) begin = 0;
  const pageLimit = Math.max(1, context.pageLimit);
  const items: AuthorWorkItem[] = [];
  const seen = new Set<string>();
  let hasMore = false;

  for (let pageIndex = 0; pageIndex < pageLimit; pageIndex += 1) {
    const url =
      "https://mp.weixin.qq.com/cgi-bin/appmsg?action=list_ex" +
      `&begin=${begin}&count=${WECHAT_PAGE_SIZE}` +
      `&fakeid=${encodeURIComponent(fakeid)}&type=9&query=&lang=zh_CN&f=json&ajax=1` +
      `&token=${encodeURIComponent(token)}`;
    const payload = await fetchJson(page, url);
    const apiError = wechatApiError(payload);
    if (apiError) {
      throw wechatSyncError(apiError, "appmsg list_ex");
    }
    const parsed = normalizeAppmsgList(payload);
    if (!parsed) {
      throw new WorkerError("WECHAT_LAYOUT_CHANGED", "appmsg list_ex 响应缺少 app_msg_list");
    }
    for (const item of parsed.items) {
      if (seen.has(item.work_id)) continue;
      seen.add(item.work_id);
      items.push(item);
    }
    if (parsed.items.length === 0) {
      hasMore = false;
      break;
    }
    begin += parsed.items.length;
    hasMore = parsed.total !== null ? begin < parsed.total : parsed.items.length === WECHAT_PAGE_SIZE;
    if (!hasMore) break;
    await sleep(600 + Math.floor(Math.random() * 600));
  }

  const result: AuthorSyncResult = { outcome: "SUCCEEDED", items, has_more: hasMore };
  if (resolvedAuthorId) result.resolved_author_id = resolvedAuthorId;
  if (profile && Object.keys(profile).length > 0) result.profile = profile;
  if (hasMore) result.cursor = String(begin);
  return result;
}

export const wechatAuthorSync: AuthorSyncAdapter = {
  platform: "wechat_mp",
  version: "1.0.0",
  sync: syncWechatAuthor,
};