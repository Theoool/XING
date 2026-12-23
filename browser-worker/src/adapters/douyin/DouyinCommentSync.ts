/**
 * 抖音评论采集 adapter（browser-worker）。
 *
 * 在**已登录抖音的专用 Chrome** 里打开作品页，滚动评论区，截站点自己发出的
 * `/aweme/v1/web/comment/list/` 响应（签名由页面 JS 生成，我们不碰算法）。
 * 只取默认排序（热度）的前 `pageLimit` 页；到 `has_more=false` 或预算用完就停。
 *
 * 与 `DouyinAuthorSync` 同一套做法：同样的登录墙 / 验证码判断、同样的滚动节奏。
 */

import type { Page, Response } from "playwright-core";
import { acquireTaskPage } from "../../browser/TaskPageLease.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";
import { WorkerError } from "../../errors.js";
import type {
  CommentItem,
  CommentSyncAdapter,
  CommentSyncAdapterContext,
  CommentSyncResult,
} from "../comment-sync/contract.js";
import {
  isCommentListResponse,
  normalizeCommentPage,
  type CommentPage,
} from "./DouyinCommentNormalize.js";
import {
  isLoginWall,
  looksLikeCaptcha,
  scrollToBottom,
  sleep,
  waitFor,
} from "./DouyinAuthorSync.js";

const PAGE_SETTLE_MS = 1_500;
const FIRST_RESPONSE_TIMEOUT_MS = 20_000;
const NEXT_PAGE_TIMEOUT_MS = 12_000;

function dedupe(pages: CommentPage[]): CommentItem[] {
  const seen = new Set<string>();
  const items: CommentItem[] = [];
  for (const page of pages) {
    for (const item of page.items) {
      if (seen.has(item.comment_id)) continue;
      seen.add(item.comment_id);
      items.push(item);
    }
  }
  return items;
}

export async function syncDouyinComments(
  session: DedicatedChromeSession,
  context: CommentSyncAdapterContext,
): Promise<CommentSyncResult> {
  const workUrl = context.workUrl || `https://www.douyin.com/video/${context.platformWorkId}`;

  const lease = await acquireTaskPage(
    session.context,
    session.profileDir,
    `comment-sync-${context.jobId}`,
    true,
  );
  const page: Page = lease.page;
  const pages: CommentPage[] = [];

  const onResponse = (response: Response): void => {
    if (!isCommentListResponse(response.url())) return;
    void response
      .json()
      .then((json: unknown) => {
        const parsed = normalizeCommentPage(json);
        if (parsed) pages.push(parsed);
      })
      .catch(() => undefined);
  };

  page.on("response", onResponse);
  try {
    await page.bringToFront();
    await page.goto(workUrl, { waitUntil: "domcontentloaded", timeout: 30_000 });
    await sleep(PAGE_SETTLE_MS);

    if (isLoginWall(page)) {
      throw new WorkerError("DOUYIN_AUTH_REQUIRED", "抖音需要登录：页面跳到了登录页");
    }
    if (await looksLikeCaptcha(page)) {
      throw new WorkerError("DOUYIN_RISK_BLOCKED", "抖音要求验证（验证码 / 风控）");
    }

    // 评论区在页面下方：先滚到底把评论列表触出来。
    await scrollToBottom(page);

    const gotFirstPage = await waitFor(() => pages.length > 0, FIRST_RESPONSE_TIMEOUT_MS);
    if (!gotFirstPage) {
      if (isLoginWall(page)) {
        throw new WorkerError("DOUYIN_AUTH_REQUIRED", "抖音需要登录：没有拿到评论响应");
      }
      throw new WorkerError(
        "DOUYIN_LAYOUT_CHANGED",
        "没有观察到 /aweme/v1/web/comment/list/ 响应：抖音页面可能已改版",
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

  const items = dedupe(pages);
  const last = pages[pages.length - 1];
  const result: CommentSyncResult = {
    outcome: "SUCCEEDED",
    items,
    has_more: last?.hasMore ?? false,
  };
  if (last?.cursor) result.cursor = last.cursor;
  return result;
}

export const douyinCommentSync: CommentSyncAdapter = {
  platform: "douyin",
  version: "1.0.0",
  fetchComments: syncDouyinComments,
};
