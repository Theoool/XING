import { rm } from "node:fs/promises";
import { join } from "node:path";
import type { BrowserContext, Page } from "playwright-core";
import { assertTaskId } from "../config.js";
import { WorkerError } from "../errors.js";
import { readJsonFile, writeJsonAtomic } from "../files.js";

export interface TaskPageRecord {
  version: 1;
  taskId: string;
  targetId: string;
  otherPageCount: number;
  createdAt: string;
}

export interface TaskPageLease {
  page: Page;
  record: TaskPageRecord;
  created: boolean;
}

export function taskPageRecordPath(profileDir: string, taskId: string): string {
  return join(profileDir, `task-${assertTaskId(taskId)}.json`);
}

export async function pageTargetId(page: Page): Promise<string | null> {
  if (page.isClosed()) {
    return null;
  }
  const session = await page.context().newCDPSession(page);
  try {
    const result = (await session.send("Target.getTargetInfo")) as {
      targetInfo?: { targetId?: string };
    };
    return result.targetInfo?.targetId ?? null;
  } catch {
    return null;
  } finally {
    await session.detach();
  }
}

export async function acquireTaskPage(
  context: BrowserContext,
  profileDir: string,
  taskId: string,
  createIfMissing: boolean,
): Promise<TaskPageLease> {
  assertTaskId(taskId);
  const recordPath = taskPageRecordPath(profileDir, taskId);
  const existing = await readJsonFile<TaskPageRecord>(recordPath);

  if (existing?.version === 1) {
    for (const page of context.pages()) {
      if ((await pageTargetId(page)) === existing.targetId) {
        return { page, record: existing, created: false };
      }
    }
    if (!createIfMissing) {
      throw new WorkerError(
        "TASK_PAGE_MISSING",
        "任务记录存在，但对应标签页已经不存在。为避免重复创建草稿，系统没有自动新建标签页。",
      );
    }
  } else if (!createIfMissing) {
    throw new WorkerError("TASK_PAGE_NOT_TRACKED", "没有找到该任务的受管标签页记录。");
  }

  const otherPageCount = context.pages().length;
  const page = await context.newPage();
  const targetId = await pageTargetId(page);
  if (!targetId) {
    await page.close();
    throw new WorkerError("TASK_PAGE_TARGET_MISSING", "无法获取新标签页的 CDP targetId。");
  }
  const record: TaskPageRecord = {
    version: 1,
    taskId,
    targetId,
    otherPageCount,
    createdAt: existing?.createdAt ?? new Date().toISOString(),
  };
  await writeJsonAtomic(recordPath, record);
  return { page, record, created: true };
}

export async function adoptTaskPage(
  context: BrowserContext,
  profileDir: string,
  taskId: string,
  page: Page,
): Promise<TaskPageLease> {
  assertTaskId(taskId);
  if (page.isClosed()) {
    throw new WorkerError("TASK_PAGE_CLOSED", "不能登记已经关闭的标签页。");
  }
  const targetId = await pageTargetId(page);
  if (!targetId) {
    throw new WorkerError("TASK_PAGE_TARGET_MISSING", "无法获取目标标签页的 CDP targetId。");
  }
  const recordPath = taskPageRecordPath(profileDir, taskId);
  const existing = await readJsonFile<TaskPageRecord>(recordPath);
  if (existing?.version === 1 && existing.targetId !== targetId) {
    throw new WorkerError(
      "TASK_PAGE_CONFLICT",
      "该任务已经登记了另一个标签页；拒绝悄悄改绑，避免操作错误的草稿。",
    );
  }
  const record: TaskPageRecord = {
    version: 1,
    taskId,
    targetId,
    otherPageCount: existing?.otherPageCount ?? Math.max(0, context.pages().length - 1),
    createdAt: existing?.createdAt ?? new Date().toISOString(),
  };
  await writeJsonAtomic(recordPath, record);
  return { page, record, created: false };
}

export async function closeOwnedTaskPage(
  context: BrowserContext,
  profileDir: string,
  taskId: string,
): Promise<{ closed: boolean; targetId?: string }> {
  const recordPath = taskPageRecordPath(profileDir, taskId);
  const existing = await readJsonFile<TaskPageRecord>(recordPath);
  if (!existing || existing.version !== 1) {
    return { closed: false };
  }

  for (const page of context.pages()) {
    if ((await pageTargetId(page)) === existing.targetId) {
      await page.close();
      await rm(recordPath, { force: true });
      return { closed: true, targetId: existing.targetId };
    }
  }

  await rm(recordPath, { force: true });
  return { closed: false, targetId: existing.targetId };
}