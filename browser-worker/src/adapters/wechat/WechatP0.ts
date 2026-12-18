import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { BrowserContext, Page } from "playwright-core";
import { WorkerError } from "../../errors.js";
import {
  acquireTaskPage,
  adoptTaskPage,
  closeOwnedTaskPage,
  type TaskPageLease,
} from "../../browser/TaskPageLease.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";

export const WECHAT_P0_TASK_ID = "wechat-p0-draft";
export const WECHAT_P0_TITLE = "XING P0 草稿验证（可删除）";
export const WECHAT_P0_BODY =
  "这是 XING Browser Worker P0 自动填写的测试草稿，仅验证标题、正文和草稿保存链路，不会发布。";
const WECHAT_P0_IMAGE_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAFAAAABQCAIAAAABc2X6AAAAvElEQVR4nO3bwQ2DUAwE0fmjNAI9QZEpKq0kLeTwIRHDK2Dl40q2x7K9KZEYiZEYiZEYiZEYiZEYiZEYiZGYx9y415MjrPu0KImRGImRGImRGImRGIkZ328eDurJJ/dtiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZGYMfeN5z5M+zsSIzESIzESIzESIzESIzHjfom/OImRGImRGImRGImRGImRGH89wNk+x6oMc4WoJ9EAAAAASUVORK5CYII=";

export type WechatP0Step = "preflight" | "prepare" | "verify" | "cleanup";

export interface WechatP0Observation {
  title: string;
  body: string;
  imageCount: number;
  draftVisibleOnHome: boolean;
  draftCountOnHome: number;
}

export interface WechatP0Result {
  step: WechatP0Step;
  profileKey: string;
  profileDir: string;
  loggedIn: boolean;
  homeOpen: boolean;
  editorOpen: boolean;
  reusedEditorPage: boolean;
  savedDraft: boolean;
  observation?: WechatP0Observation;
  closedOwnedPage?: boolean;
  note?: string;
}


function isWechatHost(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && parsed.hostname === "mp.weixin.qq.com";
  } catch {
    return false;
  }
}

function findHomePage(context: BrowserContext): Page | undefined {
  return context.pages().find((page) => {
    if (!isWechatHost(page.url())) {
      return false;
    }
    return new URL(page.url()).pathname === "/cgi-bin/home";
  });
}

function findEditorPages(context: BrowserContext): Page[] {
  return context.pages().filter((page) => {
    if (!isWechatHost(page.url())) {
      return false;
    }
    return new URL(page.url()).pathname === "/cgi-bin/appmsg";
  });
}

async function assertLoggedIn(home: Page): Promise<void> {
  await home.bringToFront();
  const createHeading = home.getByText("新的创作", { exact: true });
  const draftsHeading = home.getByText("近期草稿", { exact: true });
  const count = (await createHeading.count()) + (await draftsHeading.count());
  if (count < 2 || !(await createHeading.first().isVisible().catch(() => false))) {
    throw new WorkerError(
      "WECHAT_AUTH_REQUIRED",
      "公众号首页已打开，但没有看到创作者后台入口。请确认该专用 profile 仍处于登录状态。",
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

async function waitForEditorReady(page: Page): Promise<void> {
  await page.bringToFront();
  await page.waitForURL(
    (url) => url.protocol === "https:" && url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/appmsg",
    { timeout: 20_000 },
  );
  const locators = editorLocators(page);
  const titleCount = await locators.title.count();
  const bodyCount = await locators.body.count();
  if (titleCount !== 1 || bodyCount !== 1) {
    throw new WorkerError(
      "WECHAT_EDITOR_LAYOUT_CHANGED",
      `公众号编辑器结构与 P0 预期不一致：标题编辑区 ${titleCount} 个，正文编辑区 ${bodyCount} 个。`,
    );
  }
  await locators.title.waitFor({ state: "visible", timeout: 20_000 });
  await locators.body.waitFor({ state: "visible", timeout: 20_000 });
}

function normalizeMultilineText(value: string): string {
  return value
    .replace(/\r\n?/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function normalizedEditorText(value: string, placeholder: string): string {
  const trimmed = value.trim();
  return trimmed === placeholder ? "" : trimmed;
}

async function readEditor(page: Page): Promise<{ title: string; body: string; imageCount: number }> {
  const locators = editorLocators(page);
  return {
    title: normalizedEditorText(await locators.title.innerText(), "请在这里输入标题"),
    body: normalizeMultilineText(
      normalizedEditorText(await locators.body.innerText(), "从这里开始写正文"),
    ),
    imageCount: await locators.body.locator("img:not(.ProseMirror-separator)").count(),
  };
}

async function p0ImagePath(profileDir: string): Promise<string> {
  const directory = join(profileDir, "wechat-p0-assets");
  const path = join(directory, "p0-upload.png");
  await mkdir(directory, { recursive: true });
  await writeFile(path, Buffer.from(WECHAT_P0_IMAGE_BASE64, "base64"));
  return path;
}

async function waitForP0ImageReady(page: Page): Promise<void> {
  await page.waitForFunction(() => {
    const image = document.querySelector(
      '#js_editor .ProseMirror[contenteditable="true"]:not([data-placeholder]) img:not(.ProseMirror-separator)',
    );
    return image instanceof HTMLImageElement && image.naturalWidth > 0 && image.naturalHeight > 0;
  });
}

async function ensureSingleP0Image(page: Page, profileDir: string): Promise<number> {
  const body = editorLocators(page).body;
  const images = body.locator("img:not(.ProseMirror-separator)");
  const existing = await images.count();
  if (existing > 1) {
    throw new WorkerError(
      "WECHAT_IMAGE_DUPLICATED",
      `正文中发现 ${existing} 张图片，P0 草稿不会继续插入或覆盖。`,
    );
  }
  if (existing === 1) {
    await images.first().waitFor({ state: "attached", timeout: 15_000 });
    await waitForP0ImageReady(page);
    return 1;
  }

  const visibleFileInput = page.locator('input[type="file"][accept*="image/png"]').filter({ visible: true }).first();
  if ((await visibleFileInput.count()) === 0) {
    const imageControl = page.locator("#js_editor_insertimage");
    if ((await imageControl.count()) !== 1 || !(await imageControl.isVisible())) {
      throw new WorkerError(
        "WECHAT_IMAGE_CONTROL_MISSING",
        "正文工具栏没有唯一可见的图片入口。",
      );
    }
    await imageControl.click();
  }

  const fileInput = page.locator('input[type="file"][accept*="image/png"]').filter({ visible: true }).first();
  await fileInput.waitFor({ state: "visible", timeout: 10_000 });
  await fileInput.setInputFiles(await p0ImagePath(profileDir));
  await images.first().waitFor({ state: "attached", timeout: 20_000 });
  await waitForP0ImageReady(page);
  return images.count();
}

function belongsToP0(editor: { title: string; body: string }): boolean {
  return (
    (editor.title === "" || editor.title === WECHAT_P0_TITLE) &&
    (editor.body === "" || editor.body === WECHAT_P0_BODY)
  );
}

async function draftVisibleOnHome(home: Page): Promise<boolean> {
  const draft = home.getByText(WECHAT_P0_TITLE, { exact: true });
  if ((await draft.count()) > 0 && (await draft.first().isVisible().catch(() => false))) {
    return true;
  }
  return false;
}

async function refreshHomeUntilDraftVisible(home: Page, timeoutMs: number): Promise<number> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await home.reload({ waitUntil: "domcontentloaded" });
    const remaining = Math.max(250, deadline - Date.now());
    const draft = home.getByText(WECHAT_P0_TITLE, { exact: true });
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

async function tryTrackedEditor(session: DedicatedChromeSession): Promise<TaskPageLease | null> {
  try {
    return await acquireTaskPage(session.context, session.profileDir, WECHAT_P0_TASK_ID, false);
  } catch (error) {
    if (error instanceof WorkerError && error.code === "TASK_PAGE_NOT_TRACKED") {
      return null;
    }
    throw error;
  }
}

async function adoptMatchingUntrackedEditor(
  session: DedicatedChromeSession,
): Promise<TaskPageLease | null> {
  const pages = findEditorPages(session.context);
  if (pages.length === 0) {
    return null;
  }
  if (pages.length > 1) {
    throw new WorkerError(
      "WECHAT_EDITOR_AMBIGUOUS",
      "当前专用 profile 同时打开了多个公众号编辑页，拒绝猜测应该操作哪一个。",
    );
  }
  const page = pages[0]!;
  await waitForEditorReady(page);
  const current = await readEditor(page);
  if (!belongsToP0(current)) {
    throw new WorkerError(
      "WECHAT_UNTRACKED_EDITOR",
      "检测到未登记的公众号编辑页，但内容不属于 P0 草稿。为避免覆盖已有文章，已停止。",
    );
  }
  return adoptTaskPage(session.context, session.profileDir, WECHAT_P0_TASK_ID, page);
}

async function ensureP0Editor(session: DedicatedChromeSession, home: Page): Promise<{ lease: TaskPageLease; reused: boolean }> {
  const tracked = await tryTrackedEditor(session);
  if (tracked) {
    await waitForEditorReady(tracked.page);
    return { lease: tracked, reused: true };
  }

  const adopted = await adoptMatchingUntrackedEditor(session);
  if (adopted) {
    return { lease: adopted, reused: true };
  }

  if ((await refreshHomeUntilDraftVisible(home, 3_000)) > 0) {
    throw new WorkerError(
      "WECHAT_DRAFT_ALREADY_EXISTS",
      "公众号已有同标题 P0 草稿，但没有受管编辑页。为避免重复建稿，已停止；请先到草稿箱打开或删除该测试草稿。",
    );
  }

  await assertLoggedIn(home);
  const articleEntries = home.getByText("文章", { exact: true });
  if ((await articleEntries.count()) !== 1 || !(await articleEntries.first().isVisible())) {
    throw new WorkerError(
      "WECHAT_CREATE_ENTRY_CHANGED",
      "公众号首页的“新的创作 → 文章”入口结构发生变化。",
    );
  }

  const popupPromise = session.context.waitForEvent("page", { timeout: 15_000 });
  await articleEntries.first().click();
  const popup = await popupPromise;
  await popup.waitForURL(
    (url) => url.protocol === "https:" && url.hostname === "mp.weixin.qq.com" && url.pathname === "/cgi-bin/appmsg",
    { timeout: 20_000 },
  );
  const lease = await adoptTaskPage(session.context, session.profileDir, WECHAT_P0_TASK_ID, popup);
  await waitForEditorReady(popup);
  return { lease, reused: false };
}

function baseResult(
  session: DedicatedChromeSession,
  step: WechatP0Step,
  values: Partial<WechatP0Result>,
): WechatP0Result {
  return {
    step,
    profileKey: session.profileKey,
    profileDir: session.profileDir,
    loggedIn: true,
    homeOpen: true,
    editorOpen: false,
    reusedEditorPage: false,
    savedDraft: false,
    ...values,
  };
}

export async function preflightWechatP0(session: DedicatedChromeSession): Promise<WechatP0Result> {
  const home = findHomePage(session.context);
  if (!home) {
    throw new WorkerError(
      "WECHAT_HOME_NOT_FOUND",
      "专用 profile 中没有公众号首页。请先用 open 命令打开 https://mp.weixin.qq.com/ 并完成登录。",
    );
  }
  await assertLoggedIn(home);
  const tracked = await tryTrackedEditor(session);
  return baseResult(session, "preflight", {
    editorOpen: Boolean(tracked) || findEditorPages(session.context).length > 0,
    reusedEditorPage: Boolean(tracked),
  });
}

export async function prepareWechatP0(session: DedicatedChromeSession): Promise<WechatP0Result> {
  const home = findHomePage(session.context);
  if (!home) {
    throw new WorkerError(
      "WECHAT_HOME_NOT_FOUND",
      "专用 profile 中没有公众号首页。请先用 open 命令打开 https://mp.weixin.qq.com/ 并完成登录。",
    );
  }
  await assertLoggedIn(home);
  const ensured = await ensureP0Editor(session, home);
  const lease = ensured.lease;
  await waitForEditorReady(lease.page);

  const before = await readEditor(lease.page);
  if (!belongsToP0(before)) {
    throw new WorkerError(
      "WECHAT_EDITOR_CONTENT_MISMATCH",
      "受管编辑页中已经存在非 P0 内容，拒绝覆盖。",
    );
  }

  const locators = editorLocators(lease.page);
  if (before.title !== WECHAT_P0_TITLE) {
    await locators.title.fill(WECHAT_P0_TITLE);
  }
  if (before.body !== WECHAT_P0_BODY) {
    await locators.body.fill(WECHAT_P0_BODY);
  }
  const imageCount = await ensureSingleP0Image(lease.page, session.profileDir);
  const after = await readEditor(lease.page);
  if (
    after.title !== WECHAT_P0_TITLE ||
    after.body !== WECHAT_P0_BODY ||
    after.imageCount !== 1 ||
    imageCount !== 1
  ) {
    throw new WorkerError(
      "WECHAT_FILL_READBACK_FAILED",
      "公众号编辑器填写后的回读结果与输入不一致。",
    );
  }

  if ((await locators.saveDraft.count()) !== 1 || !(await locators.saveDraft.isVisible())) {
    throw new WorkerError(
      "WECHAT_SAVE_DRAFT_MISSING",
      "没有唯一可见的“保存为草稿”按钮；不会尝试任何其他提交按钮。",
    );
  }
  if ((await locators.saveDraft.innerText()).trim() !== "保存为草稿") {
    throw new WorkerError("WECHAT_SAVE_GUARD_FAILED", "保存按钮文案校验失败，已停止。");
  }

  const saveResponse = lease.page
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
  const response = await saveResponse;
  if (response && response.status() >= 400) {
    throw new WorkerError(
      "WECHAT_SAVE_REQUEST_FAILED",
      `保存草稿请求返回 HTTP ${response.status()}。`,
    );
  }

  const draftCountOnHome = await refreshHomeUntilDraftVisible(home, 15_000);
  if (draftCountOnHome === 0) {
    throw new WorkerError(
      "WECHAT_DRAFT_VERIFY_FAILED",
      "编辑器显示已执行保存，但公众号首页的近期草稿中未读到该标题。",
    );
  }
  if (draftCountOnHome > 1) {
    throw new WorkerError(
      "WECHAT_DRAFT_DUPLICATED",
      `公众号首页检测到 ${draftCountOnHome} 条同标题 P0 草稿，请人工检查，系统不会继续创建。`,
    );
  }

  return baseResult(session, "prepare", {
    editorOpen: true,
    reusedEditorPage: ensured.reused,
    savedDraft: true,
    observation: {
      title: after.title,
      body: after.body,
      imageCount: after.imageCount,
      draftVisibleOnHome: draftCountOnHome === 1,
      draftCountOnHome,
    },
  });
}

export async function verifyWechatP0(session: DedicatedChromeSession): Promise<WechatP0Result> {
  const home = findHomePage(session.context);
  if (!home) {
    throw new WorkerError("WECHAT_HOME_NOT_FOUND", "专用 profile 中没有公众号首页。");
  }
  await assertLoggedIn(home);
  let lease = await tryTrackedEditor(session);
  if (!lease) {
    lease = await adoptMatchingUntrackedEditor(session);
  }
  if (!lease) {
    throw new WorkerError(
      "WECHAT_EDITOR_NOT_OPEN",
      "没有找到受管的 P0 草稿编辑页。为避免重复建稿，verify 不会新建编辑页。",
    );
  }
  await waitForEditorReady(lease.page);
  const observation = await readEditor(lease.page);
  if (
    observation.title !== WECHAT_P0_TITLE ||
    observation.body !== WECHAT_P0_BODY ||
    observation.imageCount !== 1
  ) {
    throw new WorkerError(
      "WECHAT_EDITOR_CONTENT_MISMATCH",
      "当前受管编辑页内容与 P0 草稿不一致（标题、正文或图片数量）。",
    );
  }
  const draftCountOnHome = await refreshHomeUntilDraftVisible(home, 10_000);
  if (draftCountOnHome !== 1) {
    throw new WorkerError(
      "WECHAT_DRAFT_VERIFY_FAILED",
      `公众号近期草稿中预期恰有 1 条 P0 测试草稿，实际读到 ${draftCountOnHome} 条。`,
    );
  }
  return baseResult(session, "verify", {
    editorOpen: true,
    reusedEditorPage: true,
    savedDraft: true,
    observation: { ...observation, draftVisibleOnHome: true, draftCountOnHome },
  });
}

export async function cleanupWechatP0(session: DedicatedChromeSession): Promise<WechatP0Result> {
  const closed = await closeOwnedTaskPage(session.context, session.profileDir, WECHAT_P0_TASK_ID);
  return baseResult(session, "cleanup", {
    editorOpen: false,
    reusedEditorPage: false,
    closedOwnedPage: closed.closed,
    note: `只关闭受管编辑页，不删除公众号草稿箱中的测试草稿。${closed.targetId ? ` targetId=${closed.targetId}` : ""}`,
  });
}
