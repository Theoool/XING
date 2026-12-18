import { rm } from "node:fs/promises";
import { join } from "node:path";
import { readJsonFile, writeJsonAtomic } from "../files.js";

const STATE_FILE = ".xing-browser-state.json";

export interface ChromeState {
  version: 1;
  profileKey: string;
  pid: number;
  port: number;
  browserVersion: string;
  chromePath: string;
  launchedAt: string;
}

export function chromeStatePath(profileDir: string): string {
  return join(profileDir, STATE_FILE);
}

export async function readChromeState(profileDir: string): Promise<ChromeState | null> {
  const state = await readJsonFile<ChromeState>(chromeStatePath(profileDir));
  if (!state || state.version !== 1) {
    return null;
  }
  return state;
}

export async function writeChromeState(profileDir: string, state: ChromeState): Promise<void> {
  await writeJsonAtomic(chromeStatePath(profileDir), state);
}

export async function removeChromeState(profileDir: string): Promise<void> {
  await rm(chromeStatePath(profileDir), { force: true });
}