/**
 * 抖音作者同步 adapter（browser-worker，T1.4）。
 *
 * 在**已登录抖音的专用 Chrome** 里打开作者主页，截站点自己发出的
 * `/aweme/v1/web/aweme/post/` 响应 —— 请求签名（a_bogus 等）由页面 JS 生成，
 * 我们不碰签名算法。滚动到底触发下一页，直到 `pageLimit` 页或 `has_more=false`。
 */

import type { Page, Response } from "playwright-core";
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
  isAwemePostResponse,
  isProfileResponse,
  normalizeAuthorProfile,
  normalizeAwemePostPayload,
  type AwemePostPage,
} from "./DouyinNormalize.js";

const PAGE_SETTLE_MS = 1_500;
const FIRST_RESPONSE_TIMEOUT_MS = 25_000;
const NEXT_PAGE_TIMEOUT_MS = 15_000;
const SCROLL_STEPS = 3;
const SCROLL_STEP_MS = 900;

export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function waitFor(predicate: () => boolean, timeoutMs: number): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await sleep(250);
  }
  return predicate();
}

export function isDouyinAuthorUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.hostname.endsWith("douyin.com") && parsed.pathname.startsWith("/user/");
  } catch {
    return false;
  }
}

export function isLoginWall(page: Page): boolean {
  try {
    const parsed = new URL(page.url());
    return parsed.pathname.startsWith("/login") || parsed.hostname.includes("passport");
  } catch {
    return false;
  }
}

export async function looksLikeCaptcha(page: Page): Promise<boolean> {
  try {
    return await page.evaluate(() => {
      const bodyText = document.body?.innerText ?? "";
      if (bodyText.includes("请完成下列验证") || bodyText.includes("拖动滑块")) return true;
      return document.querySelector("#captcha_container, .captcha_verify_container") !== null;
    });
  } catch {
    return false;
  }
}

export async function scrollToBottom(page: Page): Promise<void> {
  for (let step = 0; step < SCROLL_STEPS; step += 1) {
    await page.evaluate(() => {
      window.scrollTo(0, document.body.scrollHeight);
    });
    await sleep(SCROLL_STEP_MS);
  }
}

function assemble(
  pages: AwemePostPage[],
  profile: AuthorProfileSnapshot | null,
): AuthorSyncResult {
  const seen = new Set<string>();
  const items: AuthorWorkItem[] = [];
  for (const page of pages) {
    for (const item of page.items) {
      if (seen.has(item.work_id)) continue;
      seen.add(item.work_id);
      items.push(item);
    }
  }
  const last = pages[pages.length - 1];
  const result: AuthorSyncResult = {
    outcome: "SUCCEEDED",
    items,
    has_more: last?.hasMore ?? false,
  };
  if (profile) result.profile = profile;
  const cursor = last?.cursor ?? null;
  if (cursor) result.cursor = cursor;
  return result;
}

export async function syncDouyinAuthor(
  session: DedicatedChromeSession,
  context: AuthorSyncAdapterContext,
): Promise<AuthorSyncResult> {
  const authorUrl =
    context.authorUrl ?? `https://www.douyin.com/user/${context.platformAuthorId}`;
  if (!isDouyinAuthorUrl(authorUrl)) {
    throw new WorkerError("DOUYIN_AUTHOR_URL_INVALID", `不是抖音作者主页链接：${authorUrl}`);
  }

  const lease = await acquireTaskPage(
    session.context,
    session.profileDir,
    `author-sync-${context.jobId}`,
    true,
  );
  const page = lease.page;
  const pages: AwemePostPage[] = [];
  let profile: AuthorProfileSnapshot | null = null;

  const onResponse = (response: Response): void => {
    const url = response.url();
    if (isAwemePostResponse(url)) {
      void response
        .json()
        .then((json: unknown) => {
          const parsed = normalizeAwemePostPayload(json);
          if (parsed) pages.push(parsed);
        })
        .catch(() => undefined);
      return;
    }
    if (isProfileResponse(url)) {
      void response
        .json()
        .then((json: unknown) => {
          const parsed = normalizeAuthorProfile(json);
          if (parsed) profile = parsed;
        })
        .catch(() => undefined);
    }
  };

  page.on("response", onResponse);
  try {
    await page.bringToFront();
    await page.goto(authorUrl, { waitUntil: "domcontentloaded", timeout: 30_000 });
    await sleep(PAGE_SETTLE_MS);

    if (isLoginWall(page)) {
      throw new WorkerError("DOUYIN_AUTH_REQUIRED", "抖音需要登录：页面跳到了登录页");
    }
    if (await looksLikeCaptcha(page)) {
      throw new WorkerError("DOUYIN_RISK_BLOCKED", "抖音要求验证（验证码 / 风控）");
    }

    const gotFirstPage = await waitFor(() => pages.length > 0, FIRST_RESPONSE_TIMEOUT_MS);
    if (!gotFirstPage) {
      if (isLoginWall(page)) {
        throw new WorkerError("DOUYIN_AUTH_REQUIRED", "抖音需要登录：没有拿到作者作品响应");
      }
      throw new WorkerError(
        "DOUYIN_LAYOUT_CHANGED",
        "没有观察到 /aweme/v1/web/aweme/post/ 响应：抖音页面可能已改版",
      );
    }

    const pageLimit = Math.max(1, context.pageLimit);
    let guard = 0;
    while (pages.length < pageLimit && guard < pageLimit * 2) {
      const latest = pages[pages.length - 1];
      if (!latest || !latest.hasMore) break;
      const before = pages.length;
      await scrollToBottom(page);
      const arrived = await waitFor(() => pages.length > before, NEXT_PAGE_TIMEOUT_MS);
      if (!arrived) break;
      await sleep(600);
      guard += 1;
    }
  } finally {
    page.off("response", onResponse);
  }

  return assemble(pages, profile);
}

export const douyinAuthorSync: AuthorSyncAdapter = {
  platform: "douyin",
  version: "1.0.0",
  sync: syncDouyinAuthor,
};