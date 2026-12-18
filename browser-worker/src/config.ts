import { homedir } from "node:os";
import { join, resolve, sep } from "node:path";
import { WorkerError } from "./errors.js";

const PROFILE_KEY = /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/;
const TASK_ID = /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$/;

export function assertProfileKey(profileKey: string): string {
  if (!PROFILE_KEY.test(profileKey)) {
    throw new WorkerError(
      "INVALID_PROFILE_KEY",
      "profile 只能包含字母、数字、下划线和连字符，且长度不超过 64。",
    );
  }
  return profileKey;
}

export function assertTaskId(taskId: string): string {
  if (!TASK_ID.test(taskId)) {
    throw new WorkerError(
      "INVALID_TASK_ID",
      "task id 只能包含字母、数字、下划线和连字符，且长度不超过 96。",
    );
  }
  return taskId;
}

export function defaultProfilesRoot(env: NodeJS.ProcessEnv = process.env): string {
  if (env.XING_BROWSER_PROFILES_DIR) {
    return resolve(env.XING_BROWSER_PROFILES_DIR);
  }
  if (process.platform === "win32") {
    const localAppData = env.LOCALAPPDATA ?? join(homedir(), "AppData", "Local");
    return join(localAppData, "XING", "browser-profiles");
  }
  if (process.platform === "darwin") {
    return join(homedir(), "Library", "Application Support", "XING", "browser-profiles");
  }
  const dataHome = env.XDG_DATA_HOME ?? join(homedir(), ".local", "share");
  return join(dataHome, "xing", "browser-profiles");
}

export function resolveProfileDir(profileKey: string, profilesRoot?: string): string {
  assertProfileKey(profileKey);
  const root = resolve(profilesRoot ?? defaultProfilesRoot());
  const profileDir = resolve(root, profileKey);
  if (!profileDir.startsWith(`${root}${sep}`)) {
    throw new WorkerError("INVALID_PROFILE_PATH", "profile 路径超出允许目录。");
  }
  return profileDir;
}