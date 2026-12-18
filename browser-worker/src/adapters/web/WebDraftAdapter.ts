import type { Locator, Page } from "playwright-core";
import { WorkerError } from "../../errors.js";
import { acquireTaskPage } from "../../browser/TaskPageLease.js";
import type { DedicatedChromeSession } from "../../chrome/ChromeSupervisor.js";
import type {
  PublishAdapter,
  PublishAdapterContext,
  PublishAdapterResult,
} from "../contract.js";

export interface WebDraftSpec {
  kind: string;
  version: string;
  platform: string;
  startUrl: string;
  loginUrlPart: string;
  titleSelectors: string[];
  bodySelectors: string[];
  saveButtonNames: string[];
  savedTextPattern: RegExp;
}

export const xiaohongshuDraftSpec: WebDraftSpec = {
  kind: "XIAOHONGSHU_DRAFT",
  version: "p2.0.0",
  platform: "XIAOHONGSHU",
  startUrl: "https://creator.xiaohongshu.com/publish/publish?source=official",
  loginUrlPart: "login",
  titleSelectors: ['input[placeholder*="标题"]', 'input[placeholder*="填写标题"]'],
  bodySelectors: [
    '.ql-editor[contenteditable="true"]',
    '.ProseMirror[contenteditable="true"]',
    'div[contenteditable="true"][data-placeholder*="正文"]',
    'textarea[placeholder*="正文"]',
  ],
  saveButtonNames: ["暂存离开", "保存草稿"],
  savedTextPattern: /暂存成功|保存成功|已保存|草稿已保存/,
};

async function findUniqueVisible(page: Page, selectors: string[]): Promise<Locator | null> {
  for (const selector of selectors) {
    const matches = page.locator(selector).filter({ visible: true });
    if ((await matches.count()) === 1) {
      return matches.first();
    }
  }
  return null;
}

async function readDraft(page: Page, spec: WebDraftSpec): Promise<{ title: string; body: string }> {
  const title = await findUniqueVisible(page, spec.titleSelectors);
  const body = await findUniqueVisible(page, spec.bodySelectors);
  if (!title || !body) {
    throw new WorkerError(
      `${spec.platform}_LAYOUT_CHANGED`,
      `${spec.platform} 草稿编辑器标题或正文控件不唯一/不可见。`,
    );
  }
  const read = async (locator: Locator): Promise<string> => {
    const tag = await locator.evaluate((element) => element.tagName.toLowerCase());
    return tag === "input" || tag === "textarea"
      ? (await locator.inputValue()).trim()
      : (await locator.innerText()).trim();
  };
  return { title: await read(title), body: await read(body) };
}

export async function fillAndSaveDraftPage(
  page: Page,
  spec: WebDraftSpec,
  input: { title: string; body: string },
): Promise<{ title: string; body: string; saveSignal: string }> {
  if (page.url().toLowerCase().includes(spec.loginUrlPart.toLowerCase())) {
    throw new WorkerError(`${spec.platform}_AUTH_REQUIRED`, `${spec.platform} 需要重新登录。`);
  }
  const title = await findUniqueVisible(page, spec.titleSelectors);
  const body = await findUniqueVisible(page, spec.bodySelectors);
  if (!title || !body) {
    throw new WorkerError(
      `${spec.platform}_LAYOUT_CHANGED`,
      `${spec.platform} 草稿编辑器页面结构与 Adapter 不匹配。`,
    );
  }
  const before = await readDraft(page, spec);
  const matches =
    (before.title === "" || before.title === input.title) &&
    (before.body === "" || before.body === input.body);
  if (!matches) {
    throw new WorkerError(
      `${spec.platform}_EDITOR_CONTENT_MISMATCH`,
      "受管编辑页包含其他内容，拒绝覆盖。",
    );
  }
  if (before.title !== input.title) {
    await title.fill(input.title);
  }
  if (before.body !== input.body) {
    await body.fill(input.body);
  }
  const readback = await readDraft(page, spec);
  if (readback.title !== input.title || readback.body !== input.body) {
    throw new WorkerError(`${spec.platform}_FILL_READBACK_FAILED`, "草稿字段回读不一致。");
  }

  let saveButton: Locator | null = null;
  for (const name of spec.saveButtonNames) {
    const candidate = page.getByRole("button", { name, exact: true });
    if ((await candidate.count()) === 1 && (await candidate.isVisible())) {
      saveButton = candidate;
      break;
    }
  }
  if (!saveButton) {
    throw new WorkerError(
      `${spec.platform}_LAYOUT_CHANGED`,
      `没有找到唯一的草稿保存按钮（允许名称：${spec.saveButtonNames.join("、")}）。`,
    );
  }
  const label = (await saveButton.innerText()).trim();
  if (!spec.saveButtonNames.includes(label) || /发表|发布/.test(label)) {
    throw new WorkerError(`${spec.platform}_LAYOUT_CHANGED`, "保存按钮安全校验失败。");
  }

  const responses: Array<{ ok: boolean; url: string }> = [];
  const onResponse = (response: import("playwright-core").Response) => {
    if (response.request().method() !== "POST") return;
    try {
      responses.push({ ok: response.ok(), url: new URL(response.url()).pathname });
    } catch {
      // Ignore non-URL responses.
    }
  };
  page.on("response", onResponse);
  await saveButton.click();
  let saveSignal = "";
  try {
    await page.waitForFunction(
      ({ source, flags }) => new RegExp(source, flags).test(document.body.innerText || ""),
      { source: spec.savedTextPattern.source, flags: spec.savedTextPattern.flags },
      { timeout: 15_000 },
    );
    saveSignal = "ui";
  } catch {
    if (responses.some((response) => response.ok)) {
      saveSignal = "network";
    } else {
      throw new WorkerError(
        `${spec.platform}_SAVE_UNCONFIRMED`,
        "点击保存后既没有成功响应，也没有出现保存成功提示。",
      );
    }
  } finally {
    page.off("response", onResponse);
  }
  return { ...readback, saveSignal };
}

class WebDraftAdapter implements PublishAdapter {
  constructor(private readonly spec: WebDraftSpec) {}

  get kind(): string {
    return this.spec.kind;
  }

  get version(): string {
    return this.spec.version;
  }

  async prepare(
    session: DedicatedChromeSession,
    context: PublishAdapterContext,
  ): Promise<PublishAdapterResult> {
    const input = {
      title: typeof context.payload.title === "string" ? context.payload.title.trim() : "",
      body: typeof context.payload.body === "string" ? context.payload.body.trim() : "",
    };
    if (!input.title || !input.body) {
      throw new WorkerError(`${this.spec.platform}_PAYLOAD_INVALID`, "任务缺少标题或正文。");
    }
    const lease = await acquireTaskPage(
      session.context,
      session.profileDir,
      `publish-${context.jobId}`,
      true,
    );
    if (lease.page.url() !== this.spec.startUrl) {
      await lease.page.goto(this.spec.startUrl, { waitUntil: "domcontentloaded", timeout: 30_000 });
    }
    await lease.page.bringToFront();
    await context.onProgress({ phase: "PREFLIGHT", message: `正在检查 ${this.spec.platform} 登录态` });
    const currentUrl = lease.page.url().toLowerCase();
    if (currentUrl.includes(this.spec.loginUrlPart.toLowerCase())) {
      throw new WorkerError(`${this.spec.platform}_AUTH_REQUIRED`, "平台登录态已失效。");
    }
    await context.onProgress({ phase: "FILLING", message: "正在填写草稿" });
    const saved = await fillAndSaveDraftPage(lease.page, this.spec, input);
    return {
      outcome: "PREPARED",
      adapterVersion: this.version,
      result: {
        draft_saved: true,
        save_signal: saved.saveSignal,
        title_length: input.title.length,
        body_length: input.body.length,
      },
    };
  }
}

export const xiaohongshuDraftAdapter = new WebDraftAdapter(xiaohongshuDraftSpec);