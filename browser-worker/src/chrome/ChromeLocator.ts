import { access } from "node:fs/promises";
import { constants } from "node:fs";
import { homedir } from "node:os";
import { delimiter, join } from "node:path";
import { WorkerError } from "../errors.js";

async function isExecutable(path: string): Promise<boolean> {
  try {
    await access(path, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

function candidatePaths(env: NodeJS.ProcessEnv): string[] {
  if (process.platform === "win32") {
    return [
      env.XING_CHROME_PATH,
      env.PROGRAMFILES ? join(env.PROGRAMFILES, "Google", "Chrome", "Application", "chrome.exe") : undefined,
      env["PROGRAMFILES(X86)"]
        ? join(env["PROGRAMFILES(X86)"], "Google", "Chrome", "Application", "chrome.exe")
        : undefined,
      join(env.LOCALAPPDATA ?? join(homedir(), "AppData", "Local"), "Google", "Chrome", "Application", "chrome.exe"),
    ].filter((value): value is string => Boolean(value));
  }

  if (process.platform === "darwin") {
    return [
      env.XING_CHROME_PATH,
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
      join(homedir(), "Applications", "Google Chrome.app", "Contents", "MacOS", "Google Chrome"),
    ].filter((value): value is string => Boolean(value));
  }

  const names = ["google-chrome", "google-chrome-stable"];
  const fromPath = (env.PATH ?? "").split(delimiter).flatMap((directory) =>
    names.map((name) => join(directory, name)),
  );
  return [env.XING_CHROME_PATH, ...fromPath].filter((value): value is string => Boolean(value));
}

export async function locateChrome(env: NodeJS.ProcessEnv = process.env): Promise<string> {
  const candidates = [...new Set(candidatePaths(env))];
  for (const candidate of candidates) {
    if (await isExecutable(candidate)) {
      return candidate;
    }
  }
  throw new WorkerError(
    "CHROME_NOT_FOUND",
    "未找到 Google Chrome。请安装正式版 Chrome，或通过 XING_CHROME_PATH 指定 chrome 可执行文件。",
  );
}