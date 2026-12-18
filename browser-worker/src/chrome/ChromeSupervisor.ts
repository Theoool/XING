import { spawn } from "node:child_process";
import { mkdir } from "node:fs/promises";
import { chromium, type Browser, type BrowserContext } from "playwright-core";
import { resolveProfileDir } from "../config.js";
import { WorkerError } from "../errors.js";
import { isProcessAlive } from "../files.js";
import { locateChrome } from "./ChromeLocator.js";
import { fetchCdpVersion, removeStaleDevToolsPortFile, waitForCdp } from "./DevToolsPort.js";
import {
  acquireProfileLock,
  releaseProfileLock,
  updateProfileLockOwner,
  type ProfileLockRecord,
} from "./ProfileLock.js";
import {
  readChromeState,
  removeChromeState,
  writeChromeState,
  type ChromeState,
} from "./ProfileState.js";

export interface EnsureChromeOptions {
  profileKey: string;
  profilesRoot?: string;
  chromePath?: string;
  launchTimeoutMs?: number;
}

export interface DedicatedChromeSession {
  profileKey: string;
  profileDir: string;
  state: ChromeState;
  browser: Browser;
  context: BrowserContext;
  launched: boolean;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForOwnedChrome(
  profileDir: string,
  owner: ProfileLockRecord,
  timeoutMs: number,
): Promise<ChromeState> {
  const deadline = Date.now() + timeoutMs;
  let lastReason = "尚未写入 Chrome 状态";
  while (Date.now() < deadline) {
    const state = await readChromeState(profileDir);
    if (state && isProcessAlive(state.pid)) {
      try {
        await fetchCdpVersion(state.port);
        return state;
      } catch (error) {
        lastReason = error instanceof Error ? error.message : String(error);
      }
    }
    if (!isProcessAlive(owner.pid)) {
      throw new WorkerError(
        "PROFILE_OWNER_EXITED",
        "上一个专用 Chrome 启动器已经退出，且没有留下可连接的受管浏览器。请重试。",
      );
    }
    await sleep(150);
  }
  throw new WorkerError(
    "PROFILE_START_TIMEOUT",
    `等待另一个 Worker 启动专用 Chrome 超时：${lastReason}`,
  );
}

async function launchChrome(
  profileDir: string,
  chromePath: string,
  timeoutMs: number,
): Promise<{ pid: number; state: ChromeState }> {
  await removeStaleDevToolsPortFile(profileDir);
  await removeChromeState(profileDir);

  const args = [
    `--user-data-dir=${profileDir}`,
    "--remote-debugging-port=0",
    "--remote-debugging-address=127.0.0.1",
    "--no-first-run",
    "--no-default-browser-check",
    "--window-size=1280,900",
    "--new-window",
    "about:blank",
  ];

  const child = spawn(chromePath, args, {
    detached: true,
    stdio: "ignore",
    windowsHide: false,
  });

  await new Promise<void>((resolve, reject) => {
    child.once("spawn", resolve);
    child.once("error", reject);
  });
  child.unref();

  const pid = child.pid;
  if (!pid) {
    throw new WorkerError("CHROME_SPAWN_FAILED", "Chrome 进程没有返回 PID。");
  }

  let cdpReady: Awaited<ReturnType<typeof waitForCdp>>;
  try {
    cdpReady = await waitForCdp(profileDir, timeoutMs);
  } catch (error) {
    // 只清理本次 spawn 出来的受管子进程；如果它已经退出或转交给了别的进程，这里不会有副作用。
    if (isProcessAlive(pid)) {
      try {
        process.kill(pid, "SIGTERM");
      } catch {
        // 保留原始 CDP 启动错误。
      }
    }
    throw error;
  }
  const { port, version } = cdpReady;
  const state: ChromeState = {
    version: 1,
    profileKey: "",
    pid,
    port,
    browserVersion: version.browser,
    chromePath,
    launchedAt: new Date().toISOString(),
  };
  return { pid, state };
}

async function browserProcessId(browser: Browser, fallback: number): Promise<number> {
  try {
    const session = await browser.newBrowserCDPSession();
    try {
      const result = (await session.send("SystemInfo.getProcessInfo")) as {
        processInfo?: Array<{ type?: string; id?: number }>;
      };
      const process = result.processInfo?.find((item) => item.type === "browser");
      if (process && typeof process.id === "number" && process.id > 0) {
        return process.id;
      }
    } finally {
      await session.detach();
    }
  } catch {
    // Older Chrome builds may not expose SystemInfo; the spawned PID remains the fallback.
  }
  return fallback;
}

export async function ensureDedicatedChrome(
  options: EnsureChromeOptions,
): Promise<DedicatedChromeSession> {
  const launchTimeoutMs = options.launchTimeoutMs ?? 20_000;
  const profileDir = resolveProfileDir(options.profileKey, options.profilesRoot);
  await mkdir(profileDir, { recursive: true });

  const acquired = await acquireProfileLock(profileDir, options.profileKey);
  const nonce = acquired.record.nonce;
  let state: ChromeState;
  let launched = false;

  if (!acquired.acquired) {
    state = await waitForOwnedChrome(profileDir, acquired.record, launchTimeoutMs);
  } else {
    const previous = await readChromeState(profileDir);
    if (previous && isProcessAlive(previous.pid)) {
      try {
        await fetchCdpVersion(previous.port);
        state = previous;
        await updateProfileLockOwner(profileDir, nonce, previous.pid, "chrome");
      } catch (error) {
        await releaseProfileLock(profileDir, nonce);
        throw new WorkerError(
          "PROFILE_IN_USE_UNMANAGED",
          "专用 profile 对应进程仍在运行，但 CDP 不可用。请关闭该专用 Chrome 窗口后重试；XING 不会终止未知进程。",
          { cause: error },
        );
      }
    } else {
      const chromePath = options.chromePath ?? (await locateChrome());
      try {
        const started = await launchChrome(profileDir, chromePath, launchTimeoutMs);
        state = { ...started.state, profileKey: options.profileKey };
        await updateProfileLockOwner(profileDir, nonce, started.pid, "chrome");
        await writeChromeState(profileDir, state);
        launched = true;
      } catch (error) {
        await releaseProfileLock(profileDir, nonce);
        throw error;
      }
    }
  }

  let browser: Browser;
  try {
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${state.port}`, {
      timeout: 15_000,
    });
  } catch (error) {
    throw new WorkerError("CDP_CONNECT_FAILED", "Playwright 连接专用 Chrome 失败。", {
      cause: error,
    });
  }

  const context = browser.contexts()[0];
  if (!context) {
    await browser.close().catch(() => undefined);
    throw new WorkerError(
      "PERSISTENT_CONTEXT_MISSING",
      "专用 Chrome 没有持久默认 Profile；拒绝创建临时隔离 Profile。",
    );
  }

  const actualPid = await browserProcessId(browser, state.pid);
  if (actualPid !== state.pid) {
    state = { ...state, pid: actualPid };
    await writeChromeState(profileDir, state);
    await updateProfileLockOwner(profileDir, nonce, actualPid, "chrome");
  }

  return {
    profileKey: options.profileKey,
    profileDir,
    state,
    browser,
    context,
    launched,
  };
}

export async function stopManagedChrome(
  profileKey: string,
  profilesRoot?: string,
): Promise<{ stopped: boolean; profileDir: string; reason?: string }> {
  const profileDir = resolveProfileDir(profileKey, profilesRoot);
  const state = await readChromeState(profileDir);
  if (!state || !isProcessAlive(state.pid)) {
    return { stopped: false, profileDir, reason: "没有运行中的受管 Chrome" };
  }

  try {
    await fetchCdpVersion(state.port);
  } catch {
    return { stopped: false, profileDir, reason: "受管进程仍在，但 CDP 不可用；未终止未知进程" };
  }

  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${state.port}`, {
    timeout: 10_000,
  });
  try {
    // connectOverCDP 的 browser.close() 只断开连接；必须发送 CDP Browser.close 才能停止外部 Chrome。
    const cdp = await browser.newBrowserCDPSession();
    await cdp.send("Browser.close").catch(() => undefined);
  } finally {
    await browser.close().catch(() => undefined);
  }

  const deadline = Date.now() + 5_000;
  while (Date.now() < deadline && isProcessAlive(state.pid)) {
    await sleep(100);
  }
  return { stopped: !isProcessAlive(state.pid), profileDir };
}