/**
 * 公众号作者同步 adapter（Phase 2，browser-worker）。
 *
 * 走**已登录的公众号后台**（mp.weixin.qq.com，WECHAT profile）：
 * 取页面 URL 里的 token → 在页面上下文里 fetch `/cgi-bin/appmsg?action=list_ex`
 * 拉该公众号（fakeid = 文章链接里的 ``__biz``）的历史文章列表。
 *
 * 我没有公开的阅读/点赞接口 → ``stats`` 留空。列表接口有频控：页与页之间歇 0.6–1.2s。
 */

import type { Page } from "playwright-core";
import { acquireTaskPage } from "../../browser/TaskPageLease.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";
import { WorkerError } from "../../errors.js";
import type {
  AuthorSyncAdapter,
  AuthorSyncAdapterContext,
  AuthorSyncResult,
  AuthorWorkItem,
} from "../author-sync/contract.js";
import { extractTokenFromUrl, normalizeAppmsgList, wechatApiError } from "./WechatNormalize.js";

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

export async function syncWechatAuthor(
  session: DedicatedChromeSession,
  context: AuthorSyncAdapterContext,
): Promise<AuthorSyncResult> {
  const fakeid = context.platformAuthorId.trim();
  if (!fakeid) {
    throw new WorkerError("WECHAT_AUTHOR_ID_MISSING", "缺少公众号 fakeid（__biz）");
  }
  const page = await ensureMpHome(session, context.jobId);
  const token = extractTokenFromUrl(page.url());
  if (!token) {
    throw new WorkerError("WECHAT_AUTH_REQUIRED", "mp 后台 URL 里没有 token，请重新登录");
  }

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
      if (apiError.ret === -3 || /login|登录/i.test(apiError.message)) {
        throw new WorkerError(
          "WECHAT_AUTH_REQUIRED",
          `公众号后台登录态失效：${apiError.message}`,
        );
      }
      throw new WorkerError("WECHAT_LAYOUT_CHANGED", `mp 后台接口报错：${apiError.message}`);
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
  if (hasMore) result.cursor = String(begin);
  return result;
}

export const wechatAuthorSync: AuthorSyncAdapter = {
  platform: "wechat_mp",
  version: "1.0.0",
  sync: syncWechatAuthor,
};