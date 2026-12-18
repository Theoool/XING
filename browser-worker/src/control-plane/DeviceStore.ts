import { chmod, mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { dirname, join, resolve } from "node:path";
import { defaultProfilesRoot } from "../config.js";

export interface PairedDeviceRecord {
  version: 1;
  apiBase: string;
  deviceId: string;
  workspaceId: string;
  token: string;
  tokenPrefix: string;
  deviceName: string;
  installationId?: string;
}

export function normalizeApiBase(apiBase: string): string {
  return apiBase.trim().replace(/\/+$/, "");
}

function storePath(profilesRoot?: string): string {
  return join(resolve(profilesRoot ?? defaultProfilesRoot()), ".device-auth.json");
}

function identityPath(profilesRoot?: string): string {
  return join(resolve(profilesRoot ?? defaultProfilesRoot()), ".device-identity.json");
}

export async function getOrCreateInstallationId(profilesRoot?: string): Promise<string> {
  const path = identityPath(profilesRoot);
  try {
    const raw = await readFile(path, "utf8");
    const value = JSON.parse(raw) as { installationId?: string };
    if (value.installationId) return value.installationId;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
  }
  const installationId = randomUUID();
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, `${JSON.stringify({ version: 1, installationId }, null, 2)}\n`, "utf8");
  return installationId;
}

export async function loadPairedDevice(profilesRoot?: string): Promise<PairedDeviceRecord | null> {
  try {
    const raw = await readFile(storePath(profilesRoot), "utf8");
    const value = JSON.parse(raw) as PairedDeviceRecord;
    if (value.version !== 1 || !value.token || !value.deviceId || !value.apiBase) {
      return null;
    }
    return value;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") {
      return null;
    }
    throw error;
  }
}

export async function savePairedDevice(
  record: PairedDeviceRecord,
  profilesRoot?: string,
): Promise<void> {
  const path = storePath(profilesRoot);
  await mkdir(dirname(path), { recursive: true });
  const normalized: PairedDeviceRecord = {
    ...record,
    version: 1,
    apiBase: normalizeApiBase(record.apiBase),
  };
  const temporary = join(dirname(path), `.device-auth-${randomUUID()}.tmp`);
  await writeFile(temporary, `${JSON.stringify(normalized, null, 2)}\n`, {
    encoding: "utf8",
    mode: 0o600,
  });
  await chmod(temporary, 0o600).catch(() => undefined);
  await rename(temporary, path);
}