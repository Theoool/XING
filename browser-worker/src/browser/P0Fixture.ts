import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import type { BrowserContext, Page } from "playwright-core";
import { WorkerError } from "../errors.js";
import { acquireTaskPage, closeOwnedTaskPage } from "./TaskPageLease.js";
import type { DedicatedChromeSession } from "../chrome/ChromeSupervisor.js";

export const P0_TASK_ID = "p0-fixture";
export const P0_TITLE = "XING Browser Worker P0 验证";
export const P0_BODY = "仅验证本地草稿填写与图片上传，不会调用任何真实平台发布。";

export interface FixtureObservation {
  url: string;
  title: string;
  body: string;
  uploadState: string;
  fileName: string;
  fileSize: string;
  draftStatus: string;
  pageCount: number;
}

export interface FixtureStepResult {
  step: "prepare" | "verify" | "cleanup";
  profileKey: string;
  profileDir: string;
  browserVersion: string;
  chromePid: number;
  cdpPort: number;
  launchedChrome: boolean;
  reusedTaskPage: boolean;
  observation?: FixtureObservation;
  closedOwnedPage?: boolean;
}

function fixturePagePath(): string {
  return fileURLToPath(new URL("../../test/fixtures/form.html", import.meta.url));
}

function fixturePageUrl(): string {
  return pathToFileURL(fixturePagePath()).href;
}

async function fixtureAssetPath(profileDir: string): Promise<string> {
  const directory = join(profileDir, "p0-assets");
  const path = join(directory, "p0-fixture.svg");
  await mkdir(directory, { recursive: true });
  await writeFile(
    path,
    '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48"><rect width="48" height="48" rx="10" fill="#2155ff"/><path d="M12 24h24M24 12v24" stroke="white" stroke-width="4" stroke-linecap="round"/></svg>\n',
    "utf8",
  );
  return path;
}

async function assertFixturePage(page: Page): Promise<void> {
  if (page.url() !== fixturePageUrl()) {
    throw new WorkerError(
      "UNEXPECTED_PAGE",
      `P0 流程只允许操作本地夹具页，当前页面为 ${page.url()}。`,
    );
  }
}

async function fillDraft(page: Page, assetPath: string): Promise<void> {
  await page.getByLabel("标题").fill(P0_TITLE);
  await page.getByLabel("正文").fill(P0_BODY);
  await page.getByLabel("封面图").setInputFiles(assetPath);
  await page.waitForFunction(() => {
    const element = document.querySelector("#upload-state");
    return element?.getAttribute("data-state") === "ready";
  });
  await page.getByRole("button", { name: "保存本地草稿（不会发布）" }).click();
  await page.waitForFunction(() => {
    const element = document.querySelector("#status");
    return element?.getAttribute("data-state") === "saved";
  });
}

async function observeDraft(page: Page): Promise<FixtureObservation> {
  await assertFixturePage(page);
  return {
    url: page.url(),
    title: await page.getByLabel("标题").inputValue(),
    body: await page.getByLabel("正文").inputValue(),
    uploadState: (await page.locator("#upload-state").getAttribute("data-state")) ?? "",
    fileName: (await page.locator("#upload-state").getAttribute("data-file-name")) ?? "",
    fileSize: (await page.locator("#upload-state").getAttribute("data-file-size")) ?? "",
    draftStatus: await page.locator("#status").innerText(),
    pageCount: page.context().pages().length,
  };
}

function assertPrepared(observation: FixtureObservation): void {
  if (
    observation.title !== P0_TITLE ||
    observation.body !== P0_BODY ||
    observation.uploadState !== "ready" ||
    observation.fileName !== "p0-fixture.svg" ||
    observation.draftStatus !== "LOCAL_DRAFT_SAVED"
  ) {
    throw new WorkerError(
      "P0_FIXTURE_STATE_MISMATCH",
      `本地夹具页的回读结果不符合预期：${JSON.stringify(observation)}`,
    );
  }
}

function baseResult(
  session: DedicatedChromeSession,
  step: FixtureStepResult["step"],
  reusedTaskPage: boolean,
): FixtureStepResult {
  return {
    step,
    profileKey: session.profileKey,
    profileDir: session.profileDir,
    browserVersion: session.state.browserVersion,
    chromePid: session.state.pid,
    cdpPort: session.state.port,
    launchedChrome: session.launched,
    reusedTaskPage,
  };
}

export async function prepareP0Fixture(session: DedicatedChromeSession): Promise<FixtureStepResult> {
  const lease = await acquireTaskPage(session.context, session.profileDir, P0_TASK_ID, true);
  const url = fixturePageUrl();
  if (lease.page.url() !== url) {
    await lease.page.goto(url, { waitUntil: "load" });
  }
  const assetPath = await fixtureAssetPath(session.profileDir);
  await fillDraft(lease.page, assetPath);
  const observation = await observeDraft(lease.page);
  assertPrepared(observation);
  return { ...baseResult(session, "prepare", !lease.created), observation };
}

export async function verifyP0Fixture(session: DedicatedChromeSession): Promise<FixtureStepResult> {
  const lease = await acquireTaskPage(session.context, session.profileDir, P0_TASK_ID, false);
  const observation = await observeDraft(lease.page);
  assertPrepared(observation);
  const expectedPageCount = lease.record.otherPageCount + 1;
  if (observation.pageCount !== expectedPageCount) {
    throw new WorkerError(
      "UNEXPECTED_TASK_PAGES",
      `专用 Profile 中预期有 ${expectedPageCount} 个标签页（含初始空白页），实际为 ${observation.pageCount} 个。`,
    );
  }
  return { ...baseResult(session, "verify", true), observation };
}

export async function cleanupP0Fixture(session: DedicatedChromeSession): Promise<FixtureStepResult> {
  const result = await closeOwnedTaskPage(session.context, session.profileDir, P0_TASK_ID);
  return { ...baseResult(session, "cleanup", false), closedOwnedPage: result.closed };
}