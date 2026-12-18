import { randomUUID } from "node:crypto";
import { open, rename, rm } from "node:fs/promises";
import { join } from "node:path";
import { isProcessAlive, readJsonFile, writeJsonAtomic } from "../files.js";
import { WorkerError } from "../errors.js";

const LOCK_FILE = ".xing-browser.lock";

export interface ProfileLockRecord {
  version: 1;
  profileKey: string;
  pid: number;
  owner: "worker" | "chrome";
  acquiredAt: string;
  nonce: string;
}

export type AcquireResult =
  | { acquired: true; record: ProfileLockRecord }
  | { acquired: false; record: ProfileLockRecord };

function lockPath(profileDir: string): string {
  return join(profileDir, LOCK_FILE);
}

function isRecord(value: ProfileLockRecord | null): value is ProfileLockRecord {
  return Boolean(
    value &&
      value.version === 1 &&
      typeof value.pid === "number" &&
      typeof value.nonce === "string" &&
      typeof value.profileKey === "string",
  );
}

export async function acquireProfileLock(profileDir: string, profileKey: string): Promise<AcquireResult> {
  const path = lockPath(profileDir);

  for (let attempt = 0; attempt < 4; attempt += 1) {
    const record: ProfileLockRecord = {
      version: 1,
      profileKey,
      pid: process.pid,
      owner: "worker",
      acquiredAt: new Date().toISOString(),
      nonce: randomUUID(),
    };

    try {
      const handle = await open(path, "wx");
      try {
        await handle.writeFile(`${JSON.stringify(record, null, 2)}\n`, "utf8");
      } finally {
        await handle.close();
      }
      return { acquired: true, record };
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "EEXIST") {
        throw error;
      }
    }

    const existing = await readJsonFile<ProfileLockRecord>(path);
    if (isRecord(existing) && isProcessAlive(existing.pid)) {
      return { acquired: false, record: existing };
    }

    const stalePath = `${path}.stale-${randomUUID()}`;
    try {
      await rename(path, stalePath);
      await rm(stalePath, { force: true });
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") {
        throw error;
      }
    }
  }

  throw new WorkerError("PROFILE_LOCK_CONTENTION", "无法取得专用 Chrome profile 的独占锁。");
}

export async function updateProfileLockOwner(
  profileDir: string,
  nonce: string,
  pid: number,
  owner: "worker" | "chrome",
): Promise<void> {
  const path = lockPath(profileDir);
  const current = await readJsonFile<ProfileLockRecord>(path);
  if (!isRecord(current) || current.nonce !== nonce) {
    throw new WorkerError("PROFILE_LOCK_LOST", "专用 Chrome profile 的独占锁已经失效。");
  }
  await writeJsonAtomic(path, { ...current, pid, owner });
}

export async function releaseProfileLock(profileDir: string, nonce: string): Promise<void> {
  const path = lockPath(profileDir);
  const current = await readJsonFile<ProfileLockRecord>(path);
  if (isRecord(current) && current.nonce === nonce) {
    await rm(path, { force: true });
  }
}