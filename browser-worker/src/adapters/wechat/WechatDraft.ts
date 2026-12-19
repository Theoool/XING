import type { BrowserContext, Page } from "playwright-core";
import { WorkerError } from "../../errors.js";
import {
  acquireTaskPage,
  adoptTaskPage,
  type TaskPageLease,
} from "../../browser/TaskPageLease.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";
import type {
  PublishAdapter,
  PublishAdapterContext,
  PublishAdapterResult,
} from "../contract.js";
import {
  countHtmlFormatting,
  countHtmlImages,
  fallbackWechatHtml,
  formattingSatisfied,
  htmlToComparableText,
  inlineRemoteImages,
  normalizeComparableText,
  type EditorFormatting,
} from "./richHtml.js";

export const WECHAT_DRAFT_ADAPTER_VERSION = "p1.1.0";

export interface WechatDraftInput {
  title: string;
  body: string;
  html: string;
  expectedText: string;
  expectedImages: number;
  expectedFormatting: EditorFormatting;
}

export interface EditorSnapshot {
  title: string;
  rawText: string;
  comparableText: string;
  imageCount: number;
  imagesReady: boolean;
  pendingImages: number;
  imageErrors: string[];
  formatting: EditorFormatting;
}

function isWechatUrl(page: Page): boolean {
  try {
    const url = new URL(page.url());
    return url.protocol === "https:" && url.hostname === "mp.weixin.qq.com";
  } catch {
    return false;
  }
}

function findHomePage(context: BrowserContext): Page | undefined {
  return context.pages().find(
    (page) => isWechatUrl(page) && new URL(page.url()).pathname === "/cgi-bin/home",
  );
}

function findEditorPages(context: BrowserContext): Page[] {
  return context.pages().filter(
    (page) => isWechatUrl(page) && new URL(page.url()).pathname === "/cgi-bin/appmsg",
  );
}

async function ensureHomePage(session: DedicatedChromeSession): Promise<Page> {
  const existing = findHomePage(session.context);
  if (existing) return existing;
  const lease = await acquireTaskPage(
    session.context,
    session.profileDir,
    "wechat-creator-home",
    true,
  );
  await lease.page.bringToFront();
  if (!isWechatUrl(lease.page) || new URL(lease.page.url()).pathname !== "/cgi-bin/home") {
    await lease.page.goto("https://mp.weixin.qq.com/", {
      waitUntil: "domcontentloaded",
      timeout: 30_000,
    });
    await lease.page
      .waitForURL(
        (url) =>
          url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/home",
        { timeout: 20_000 },
      )
      .catch(() => undefined);
  }
  if (!isWechatUrl(lease.page) || new URL(lease.page.url()).pathname !== "/cgi-bin/home") {
    throw new WorkerError(
      "WECHAT_AUTH_REQUIRED",
      "公众号登录态不可用：专用 profile 重新打开首页后仍未进入创作者后台。",
    );
  }
  return lease.page;
}

async function assertLoggedIn(home: Page): Promise<void> {
  await home.bringToFront();
  const createHeading = home.getByText("新的创作", { exact: true });
  const draftsHeading = home.getByText("近期草稿", { exact: true });
  if (
    (await createHeading.count()) === 0 ||
    (await draftsHeading.count()) === 0 ||
    !(await createHeading.first().isVisible().catch(() => false))
  ) {
    throw new WorkerError(
      "WECHAT_AUTH_REQUIRED",
      "专用 Chrome 的公众号登录态不可用，请人工重新登录。",
    );
  }
}

function editorLocators(page: Page) {
  return {
    title: page.locator('#js_title_main .ProseMirror[contenteditable="true"]'),
    body: page.locator('#js_editor .ProseMirror[contenteditable="true"]:not([data-placeholder])'),
    saveDraft: page.getByRole("button", { name: "保存为草稿", exact: true }),
  };
}

async function waitForEditor(page: Page): Promise<void> {
  await page.bringToFront();
  await page.waitForURL(
    (url) =>
      url.protocol === "https:" &&
      url.hostname === "mp.weixin.qq.com" &&
      url.pathname === "/cgi-bin/appmsg",
    { timeout: 20_000 },
  );
  const locators = editorLocators(page);
  if ((await locators.title.count()) !== 1 || (await locators.body.count()) !== 1) {
    throw new WorkerError(
      "WECHAT_EDITOR_LAYOUT_CHANGED",
      "公众号编辑器标题/正文结构发生变化。",
    );
  }
  await locators.title.waitFor({ state: "visible", timeout: 20_000 });
  await locators.body.waitFor({ state: "visible", timeout: 20_000 });
}

export function normalizeMultilineText(value: string): string {
  return value
    .replace(/\r\n?/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function normalizedEditorText(value: string, placeholder: string): string {
  const trimmed = value.trim();
  return trimmed === placeholder ? "" : trimmed;
}

export async function prepareWechatDraftInput(
  payload: Record<string, unknown>,
): Promise<WechatDraftInput> {
  const title = typeof payload.title === "string" ? payload.title.trim() : "";
  const body =
    typeof payload.body === "string" ? normalizeMultilineText(payload.body) : "";
  if (!title || !body) {
    throw new WorkerError("WECHAT_PAYLOAD_INVALID", "公众号任务缺少标题或正文。");
  }
  const providedHtml = typeof payload.html === "string" ? payload.html.trim() : "";
  if (providedHtml && /<\s*script\b/i.test(providedHtml)) {
    throw new WorkerError("WECHAT_HTML_UNSAFE", "公众号排版包含不支持的脚本。");
  }
  const sourceHtml = providedHtml || fallbackWechatHtml(body);
  const html = await inlineRemoteImages(sourceHtml);
  const expectedText = htmlToComparableText(html) || normalizeComparableText(body);
  return {
    title,
    body,
    html,
    expectedText,
    expectedImages: countHtmlImages(html),
    expectedFormatting: countHtmlFormatting(html),
  };
}

async function readEditor(page: Page): Promise<EditorSnapshot> {
  const locators = editorLocators(page);
  const title = normalizedEditorText(await locators.title.innerText(), "请在这里输入标题");
  const body = await locators.body.evaluate((element) => {
    const root = element as HTMLElement;
    const rawText = root.innerText || "";
    const images = Array.from(
      root.querySelectorAll('img:not(.ProseMirror-separator)'),
    ) as HTMLImageElement[];
    const imageErrors: string[] = [];
    let pendingImages = 0;
    for (const image of images) {
      const error = image.getAttribute("data-mp-transfer-error");
      if (error) {
        let reason = error;
        try {
          const parsed = JSON.parse(decodeURIComponent(error)) as {
            reason?: string;
            responseCode?: number;
          };
          reason = parsed.reason || (parsed.responseCode !== undefined ? `code ${parsed.responseCode}` : error);
        } catch {
          // 保留原始错误信息
        }
        imageErrors.push(reason);
        continue;
      }
      const src = image.getAttribute("src") || "";
      if (
        !src ||
        src.startsWith("data:") ||
        image.naturalWidth <= 0 ||
        image.naturalHeight <= 0
      ) {
        pendingImages += 1;
      }
    }
    return {
      rawText,
      imageCount: images.length,
      pendingImages,
      imageErrors,
      formatting: {
        headings: root.querySelectorAll("h1,h2,h3,h4,h5,h6").length,
        strong: root.querySelectorAll("strong,b").length,
        em: root.querySelectorAll("em,i").length,
        table: root.querySelectorAll("table").length,
        rule: root.querySelectorAll("hr").length,
      },
    };
  });
  const cleaned = normalizedEditorText(body.rawText, "从这里开始写正文");
  return {
    title,
    rawText: cleaned,
    comparableText: normalizeComparableText(cleaned),
    imageCount: body.imageCount,
    imagesReady: body.imageErrors.length === 0 && body.pendingImages === 0,
    pendingImages: body.pendingImages,
    imageErrors: body.imageErrors,
    formatting: body.formatting,
  };
}

function matchesInput(editor: EditorSnapshot, input: WechatDraftInput): boolean {
  const titleOk = editor.title === "" || editor.title === input.title;
  const bodyOk =
    editor.comparableText === "" ||
    editor.comparableText === input.expectedText ||
    editor.comparableText === normalizeComparableText(input.body);
  return titleOk && bodyOk;
}

function richContentComplete(editor: EditorSnapshot, input: WechatDraftInput): boolean {
  if (editor.comparableText !== input.expectedText) return false;
  if (editor.imageCount !== input.expectedImages) return false;
  if (input.expectedImages > 0 && (!editor.imagesReady || editor.imageErrors.length > 0)) {
    return false;
  }
  return formattingSatisfied(editor.formatting, input.expectedFormatting);
}

async function waitForRichBody(
  page: Page,
  input: WechatDraftInput,
  timeoutMs = 90_000,
): Promise<EditorSnapshot> {
  const deadline = Date.now() + timeoutMs;
  let latest: EditorSnapshot | null = null;
  let firstErrorAt: number | null = null;
  while (Date.now() < deadline) {
    latest = await readEditor(page);
    if (latest.imageErrors.length > 0) {
      firstErrorAt ??= Date.now();
      if (Date.now() - firstErrorAt >= 3_000) {
        throw new WorkerError(
          "WECHAT_IMAGE_UPLOAD_FAILED",
          `公众号图片上传失败：${latest.imageErrors[0]}`,
        );
      }
      await page.waitForTimeout(500);
      continue;
    }
    firstErrorAt = null;
    if (richContentComplete(latest, input)) return latest;
    await page.waitForTimeout(500);
  }
  const detail = latest
    ? `正文${latest.comparableText === input.expectedText ? "已写入" : "未写入"}，图片 ${latest.imageCount}/${input.expectedImages}，待上传 ${latest.pendingImages} 张`
    : "未读取到编辑区";
  throw new WorkerError(
    "WECHAT_FILL_READBACK_FAILED",
    `公众号排版内容未通过回读校验：${detail}。`,
  );
}

async function pasteRichBody(page: Page, input: WechatDraftInput): Promise<EditorSnapshot> {
  const locators = editorLocators(page);
  await locators.body.fill("");
  await page.waitForTimeout(150);
  const accepted = await locators.body.evaluate(
    (element, args) => {
      const root = element as HTMLElement;
      root.focus();
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(root);
      range.collapse(false);
      selection?.removeAllRanges();
      selection?.addRange(range);
      const clipboard = new DataTransfer();
      clipboard.setData("text/html", args.html);
      clipboard.setData("text/plain", args.plain);
      const event = new ClipboardEvent("paste", {
        bubbles: true,
        cancelable: true,
        clipboardData: clipboard,
      });
      root.dispatchEvent(event);
      return event.defaultPrevented;
    },
    { html: input.html, plain: input.expectedText || input.body },
  );
  if (!accepted) {
    throw new WorkerError(
      "WECHAT_RICH_PASTE_FAILED",
      "公众号编辑器未接受富文本粘贴事件。",
    );
  }
  return await waitForRichBody(page, input);
}

async function refreshHomeUntilTitleCount(
  home: Page,
  title: string,
  timeoutMs: number,
): Promise<number> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await home.reload({ waitUntil: "domcontentloaded" });
    const remaining = Math.max(250, deadline - Date.now());
    const draft = home.getByText(title, { exact: true });
    const appeared = await draft
      .first()
      .waitFor({ state: "visible", timeout: Math.min(2_000, remaining) })
      .then(() => true)
      .catch(() => false);
    if (appeared) {
      return draft.count();
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  return 0;
}

async function tryTrackedPage(session: DedicatedChromeSession, taskId: string): Promise<TaskPageLease | null> {
  try {
    return await acquireTaskPage(session.context, session.profileDir, taskId, false);
  } catch (error) {
    if (error instanceof WorkerError && error.code === "TASK_PAGE_NOT_TRACKED") {
      return null;
    }
    throw error;
  }
}

async function adoptMatchingEditor(
  session: DedicatedChromeSession,
  taskId: string,
  input: WechatDraftInput,
): Promise<TaskPageLease | null> {
  const matches: Page[] = [];
  for (const page of findEditorPages(session.context)) {
    try {
      await waitForEditor(page);
      if (matchesInput(await readEditor(page), input)) {
        matches.push(page);
      }
    } catch {
      // 无关或结构异常的旧编辑页不参与本任务，也不会被覆盖。
    }
  }
  if (matches.length === 0) return null;
  if (matches.length > 1) {
    throw new WorkerError(
      "WECHAT_EDITOR_AMBIGUOUS",
      "同时发现多个内容匹配的公众号编辑页，拒绝猜测目标任务。",
    );
  }
  return adoptTaskPage(session.context, session.profileDir, taskId, matches[0]!);
}

class WechatDraftAdapter implements PublishAdapter {
  readonly kind = "WECHAT_DRAFT";
  readonly version = WECHAT_DRAFT_ADAPTER_VERSION;

  async prepare(
    session: DedicatedChromeSession,
    context: PublishAdapterContext,
  ): Promise<PublishAdapterResult> {
    const input = await prepareWechatDraftInput(context.payload);
    const taskId = `publish-${context.jobId}`;
    const home = await ensureHomePage(session);
    await assertLoggedIn(home);

    await context.onProgress({ phase: "PREFLIGHT", message: "已确认公众号登录态" });
    let lease = await tryTrackedPage(session, taskId);
    if (lease) {
      await waitForEditor(lease.page);
    } else {
      lease = await adoptMatchingEditor(session, taskId, input);
    }

    if (!lease) {
      if ((await refreshHomeUntilTitleCount(home, input.title, 3_000)) > 0) {
        throw new WorkerError(
          "WECHAT_DRAFT_ALREADY_EXISTS",
          "公众号已经存在同标题草稿，为避免重复创建，任务需要人工检查。",
        );
      }
      const article = home.getByText("文章", { exact: true });
      if ((await article.count()) !== 1 || !(await article.first().isVisible())) {
        throw new WorkerError(
          "WECHAT_LAYOUT_CHANGED",
          "公众号首页的“新的创作 → 文章”入口发生变化。",
        );
      }
      await context.onProgress({ phase: "OPENING_EDITOR", message: "正在打开公众号编辑器" });
      const popupPromise = session.context.waitForEvent("page", { timeout: 15_000 });
      await article.first().click();
      const popup = await popupPromise;
      await popup.waitForURL(
        (url) =>
          url.protocol === "https:" &&
          url.hostname === "mp.weixin.qq.com" &&
          url.pathname === "/cgi-bin/appmsg",
        { timeout: 20_000 },
      );
      lease = await adoptTaskPage(session.context, session.profileDir, taskId, popup);
      await waitForEditor(popup);
    }

    const current = await readEditor(lease.page);
    if (!matchesInput(current, input)) {
      throw new WorkerError(
        "WECHAT_EDITOR_CONTENT_MISMATCH",
        "受管编辑页包含不属于当前任务的内容，拒绝覆盖。",
      );
    }
    const locators = editorLocators(lease.page);
    await context.onProgress({
      phase: "FILLING",
      message: input.expectedImages > 0 ? "正在写入公众号排版与配图" : "正在填写标题与排版正文",
    });
    if (current.title !== input.title) {
      await locators.title.fill(input.title);
    }
    if (!richContentComplete(current, input)) {
      await pasteRichBody(lease.page, input);
    }
    const readback = await readEditor(lease.page);
    if (readback.title !== input.title || !richContentComplete(readback, input)) {
      throw new WorkerError(
        "WECHAT_FILL_READBACK_FAILED",
        `公众号编辑器字段回读不一致：标题${readback.title === input.title ? "一致" : "不一致"}，正文${readback.comparableText === input.expectedText ? "一致" : "不一致"}，图片 ${readback.imageCount}/${input.expectedImages}。`,
      );
    }

    if ((await locators.saveDraft.count()) !== 1 || !(await locators.saveDraft.isVisible())) {
      throw new WorkerError(
        "WECHAT_LAYOUT_CHANGED",
        "没有唯一可见的“保存为草稿”按钮，拒绝尝试其他提交按钮。",
      );
    }
    if ((await locators.saveDraft.innerText()).trim() !== "保存为草稿") {
      throw new WorkerError("WECHAT_LAYOUT_CHANGED", "保存按钮安全校验失败。");
    }

    await context.onProgress({ phase: "SAVING_DRAFT", message: "正在保存公众号草稿" });
    const responsePromise = lease.page
      .waitForResponse(
        (response) => {
          if (response.request().method() !== "POST") {
            return false;
          }
          const url = new URL(response.url());
          return url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/operate_appmsg";
        },
        { timeout: 3_000 },
      )
      .catch(() => null);
    await locators.saveDraft.click();
    const response = await responsePromise;
    if (response && response.status() >= 400) {
      throw new WorkerError("WECHAT_SAVE_REQUEST_FAILED", `保存草稿请求返回 HTTP ${response.status()}。`);
    }

    await context.onProgress({ phase: "VERIFYING", message: "正在核对草稿列表" });
    const draftCount = await refreshHomeUntilTitleCount(home, input.title, 15_000);
    if (draftCount !== 1) {
      throw new WorkerError(
        draftCount === 0 ? "WECHAT_DRAFT_VERIFY_FAILED" : "WECHAT_DRAFT_DUPLICATED",
        `公众号草稿列表预期恰有 1 条匹配记录，实际为 ${draftCount} 条。`,
      );
    }
    return {
      outcome: "PREPARED",
      adapterVersion: this.version,
      result: {
        draft_saved: true,
        draft_count_on_home: draftCount,
        title_length: input.title.length,
        body_length: input.body.length,
        rich_content: true,
        image_count: readback.imageCount,
        heading_count: readback.formatting.headings,
        strong_count: readback.formatting.strong,
      },
    };
  }
}

export const wechatDraftAdapter = new WechatDraftAdapter();
