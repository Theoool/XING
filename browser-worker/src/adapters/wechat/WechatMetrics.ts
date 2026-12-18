import type { Page } from "playwright-core";
import { WorkerError } from "../../errors.js";
import { acquireTaskPage } from "../../browser/TaskPageLease.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";

export interface CollectedMetrics {
  views: number;
  likes: number;
  comments: number;
  shares: number;
  saves: number;
  followers_gained: number;
  watch_time_ms: number;
  raw_metrics: Record<string, number>;
}

interface CardData {
  title: string;
  href: string;
  metrics: Record<string, number>;
}

function isHomePage(page: Page): boolean {
  try {
    const url = new URL(page.url());
    return url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/home";
  } catch {
    return false;
  }
}

async function ensureHomePage(
  session: DedicatedChromeSession,
  jobId: string,
): Promise<Page> {
  const existing = session.context.pages().find(isHomePage);
  if (existing) return existing;

  const lease = await acquireTaskPage(
    session.context,
    session.profileDir,
    `collect-${jobId}`,
    true,
  );
  await lease.page.goto("https://mp.weixin.qq.com/", { waitUntil: "domcontentloaded", timeout: 30_000 });
  await lease.page.bringToFront();
  await lease.page
    .waitForURL(
      (url) => url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/home",
      { timeout: 20_000 },
    )
    .catch(() => undefined);
  if (!isHomePage(lease.page)) {
    throw new WorkerError(
      "WECHAT_AUTH_REQUIRED",
      "公众号需要重新登录：根页面没有进入创作者首页。",
    );
  }
  return lease.page;
}

function metricsFromCards(cards: CardData[], title: string, url: string | null): CardData | null {
  const normalizedTitle = title.trim();
  const normalizedUrl = url?.replace(/^http:\/\//, "https://").replace(/\/+$/, "");
  const byUrl = normalizedUrl
    ? cards.find((card) => card.href.replace(/^http:\/\//, "https://").replace(/\/+$/, "") === normalizedUrl)
    : undefined;
  return byUrl ?? cards.find((card) => card.title === normalizedTitle) ?? null;
}

export async function collectWechatPostMetrics(
  session: DedicatedChromeSession,
  input: { jobId: string; title: string; publishUrl: string | null },
): Promise<CollectedMetrics> {
  const home = await ensureHomePage(session, input.jobId);
  await home.bringToFront();
  await home.reload({ waitUntil: "domcontentloaded" });
  await home.locator(".weui-desktop-mass-appmsg").first().waitFor({ state: "attached", timeout: 20_000 });

  const cards = (await home.evaluate(() => {
    const clean = (value: string | null | undefined): string =>
      (value || "").replace(/\s+/g, " ").trim();
    return [...document.querySelectorAll(".weui-desktop-mass-appmsg")].map((card) => {
      const titleElement = card.querySelector(".weui-desktop-mass-appmsg__title");
      const href = titleElement instanceof HTMLAnchorElement ? titleElement.href : "";
      const metrics: Record<string, number> = {};
      for (const node of card.querySelectorAll(".weui-desktop-mass-media__data-list .weui-desktop-tooltip__wrp")) {
        const text = clean(node.textContent);
        const match = text.match(/^([\d,.]+)\s*(万?)\s*(.+)$/);
        const numberText = match?.[1];
        const unit = match?.[2] ?? "";
        const label = match?.[3]?.trim();
        if (numberText && label) {
          metrics[label] = Number(numberText.replace(/,/g, "")) * (unit === "万" ? 10_000 : 1);
        }
      }
      return { title: clean(titleElement?.textContent), href, metrics };
    });
  })) as CardData[];

  const card = metricsFromCards(cards, input.title, input.publishUrl);
  if (!card) {
    throw new WorkerError(
      "WECHAT_METRICS_NOT_FOUND",
      "近期发表列表中没有找到目标文章，可能已超出首页展示范围。",
    );
  }
  const metric = (label: string): number => card.metrics[label] ?? 0;
  const raw = {
    阅读人数: metric("阅读人数"),
    点赞人数: metric("点赞人数"),
    分享人数: metric("分享人数"),
    推荐人数: metric("推荐人数"),
    留言条数: metric("留言条数"),
    划线人数: metric("划线人数"),
    投票人数: metric("投票人数"),
    被转载次数: metric("被转载次数"),
  };
  return {
    views: raw["阅读人数"],
    likes: raw["点赞人数"],
    comments: raw["留言条数"],
    shares: raw["分享人数"],
    saves: metric("收藏人数"),
    followers_gained: 0,
    watch_time_ms: 0,
    raw_metrics: raw,
  };
}