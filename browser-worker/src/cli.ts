#!/usr/bin/env node
import { hostname } from "node:os";
import { chromium } from "playwright-core";
import { resolveProfileDir } from "./config.js";
import { WorkerError } from "./errors.js";
import { isProcessAlive } from "./files.js";
import { fetchCdpVersion } from "./chrome/DevToolsPort.js";
import { ensureDedicatedChrome, stopManagedChrome } from "./chrome/ChromeSupervisor.js";
import type { EnsureChromeOptions } from "./chrome/ChromeSupervisor.js";
import { AgentClient } from "./control-plane/AgentClient.js";
import {
  AGENT_CAPABILITIES,
  AGENT_VERSION,
  runWorkerLoop,
  runWorkerOnce,
} from "./control-plane/WorkerRunner.js";
import {
  getOrCreateInstallationId,
  normalizeApiBase,
  savePairedDevice,
} from "./control-plane/DeviceStore.js";
import { readChromeState } from "./chrome/ProfileState.js";
import { acquireTaskPage } from "./browser/TaskPageLease.js";
import {
  cleanupWechatP0,
  preflightWechatP0,
  prepareWechatP0,
  verifyWechatP0,
} from "./adapters/wechat/WechatP0.js";
import {
  cleanupP0Fixture,
  prepareP0Fixture,
  verifyP0Fixture,
} from "./browser/P0Fixture.js";

interface ParsedArgs {
  command: string | undefined;
  positional: string[];
  flags: Map<string, string | boolean>;
}

function parseArgs(argv: string[]): ParsedArgs {
  const positional: string[] = [];
  const flags = new Map<string, string | boolean>();
  for (let index = 0; index < argv.length; index += 1) {
    const token = argv[index]!;
    if (!token.startsWith("--")) {
      positional.push(token);
      continue;
    }
    const key = token.slice(2);
    const next = argv[index + 1];
    if (next && !next.startsWith("--")) {
      flags.set(key, next);
      index += 1;
    } else {
      flags.set(key, true);
    }
  }
  return { command: positional.shift(), positional, flags };
}


function optionalFlag(parsed: ParsedArgs, name: string): string | undefined {
  const value = parsed.flags.get(name);
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function flagOrPositional(parsed: ParsedArgs, name: string, positionalIndex: number): string {
  const flagged = optionalFlag(parsed, name);
  if (flagged !== undefined) {
    return flagged;
  }
  const positional = parsed.positional[positionalIndex];
  if (typeof positional === "string" && positional.trim()) {
    return positional.trim();
  }
  throw new WorkerError("MISSING_FLAG", `缺少 --${name} 参数（也可以使用位置参数）。`);
}

function print(value: unknown): void {
  process.stdout.write(`${JSON.stringify(value, null, 2)}\n`);
}

function printHelp(): void {
  process.stdout.write(
    [
      "xing-browser-worker",
      "",
      "命令：",
      "  status --profile <key> [--profiles-dir <dir>]",
      "  open --profile <key> --url <https-url> [--task <id>] [--profiles-dir <dir>]",
      "  p0 prepare --profile <key> [--profiles-dir <dir>] [--chrome <path>]",
      "  p0 verify  --profile <key> [--profiles-dir <dir>] [--chrome <path>]",
      "  p0 cleanup --profile <key> [--profiles-dir <dir>] [--chrome <path>]",
      "  wechat preflight|prepare|verify|cleanup --profile <key>",
      "  stop --profile <key> [--profiles-dir <dir>]",
      "  pair <code> [--api-base <url>] [--device-name <name>] [--profiles-dir <dir>]",
      "  worker once|run [--profiles-dir <dir>] [--chrome <path>]",
      "",
      "说明：",
      "  - 每个 profile 使用独立 user-data-dir；不会连接日常 Chrome。",
      "  - p0/wechat 命令用于本地夹具与平台冒烟；worker 命令领取 XING 发布任务。",
      "  - WECHAT_DRAFT 只保存草稿，不点击最终发表。",
      "  - 普通任务结束不会关闭 Chrome；只有显式 stop 才关闭整个受管浏览器。",
      "",
    ].join("\n"),
  );
}

function ensureChromeOptions(parsed: ParsedArgs, profileKey: string): EnsureChromeOptions {
  const options: EnsureChromeOptions = { profileKey };
  const profilesRoot = optionalFlag(parsed, "profiles-dir");
  const chromePath = optionalFlag(parsed, "chrome");
  if (profilesRoot !== undefined) {
    options.profilesRoot = profilesRoot;
  }
  if (chromePath !== undefined) {
    options.chromePath = chromePath;
  }
  return options;
}

async function status(parsed: ParsedArgs): Promise<void> {
  const profileKey = flagOrPositional(parsed, "profile", 0);
  const profilesRoot = optionalFlag(parsed, "profiles-dir");
  const profileDir = resolveProfileDir(profileKey, profilesRoot);
  const state = await readChromeState(profileDir);
  if (!state) {
    print({ profileKey, profileDir, running: false, reason: "没有受管 Chrome 状态" });
    return;
  }
  const pidAlive = isProcessAlive(state.pid);
  if (!pidAlive) {
    print({ profileKey, profileDir, running: false, reason: "Chrome 进程已退出", state });
    return;
  }
  try {
    const version = await fetchCdpVersion(state.port);
    const browser = await chromium.connectOverCDP(`http://127.0.0.1:${state.port}`, {
      timeout: 10_000,
    });
    try {
      const pages = [];
      for (const context of browser.contexts()) {
        for (const page of context.pages()) {
          pages.push({ title: await page.title(), url: page.url() });
        }
      }
      print({
        profileKey,
        profileDir,
        running: true,
        state,
        connectedVersion: version.browser,
        contextCount: browser.contexts().length,
        pageCount: pages.length,
        pages,
      });
    } finally {
      await browser.close().catch(() => undefined);
    }
  } catch (error) {
    print({
      profileKey,
      profileDir,
      running: true,
      cdpReady: false,
      reason: error instanceof Error ? error.message : String(error),
      state,
    });
  }
}

async function openForManualUse(parsed: ParsedArgs): Promise<void> {
  const profileKey = flagOrPositional(parsed, "profile", 0);
  const urlText = flagOrPositional(parsed, "url", 1);
  const url = new URL(urlText);
  if (url.protocol !== "https:") {
    throw new WorkerError("UNSAFE_URL", "open 命令只允许 https 地址。");
  }
  const taskId = optionalFlag(parsed, "task") ?? "manual";
  const session = await ensureDedicatedChrome(ensureChromeOptions(parsed, profileKey));
  try {
    const lease = await acquireTaskPage(session.context, session.profileDir, taskId, true);
    if (lease.page.url() !== url.href) {
      await lease.page.goto(url.href, { waitUntil: "domcontentloaded" });
    }
    print({
      profileKey,
      profileDir: session.profileDir,
      browserVersion: session.state.browserVersion,
      chromePid: session.state.pid,
      cdpPort: session.state.port,
      taskId,
      url: lease.page.url(),
      note: "Chrome 保持运行；请由用户自己完成登录或人工操作。",
    });
  } finally {
    await session.browser.close().catch(() => undefined);
  }
}

async function runP0(parsed: ParsedArgs): Promise<void> {
  const step = parsed.positional[0];
  if (!step || !["prepare", "verify", "cleanup"].includes(step)) {
    throw new WorkerError("INVALID_P0_STEP", "p0 只支持 prepare、verify、cleanup。");
  }
  const profileKey = flagOrPositional(parsed, "profile", 1);
  const session = await ensureDedicatedChrome(ensureChromeOptions(parsed, profileKey));
  try {
    if (step === "prepare") {
      print(await prepareP0Fixture(session));
    } else if (step === "verify") {
      print(await verifyP0Fixture(session));
    } else {
      print(await cleanupP0Fixture(session));
    }
  } finally {
    await session.browser.close().catch(() => undefined);
  }
}

async function runWechat(parsed: ParsedArgs): Promise<void> {
  const step = parsed.positional[0];
  if (!step || !["preflight", "prepare", "verify", "cleanup"].includes(step)) {
    throw new WorkerError("INVALID_WECHAT_STEP", "wechat 只支持 preflight、prepare、verify、cleanup。");
  }
  const profileKey = flagOrPositional(parsed, "profile", 1);
  const session = await ensureDedicatedChrome(ensureChromeOptions(parsed, profileKey));
  try {
    if (step === "preflight") {
      print(await preflightWechatP0(session));
    } else if (step === "prepare") {
      print(await prepareWechatP0(session));
    } else if (step === "verify") {
      print(await verifyWechatP0(session));
    } else {
      print(await cleanupWechatP0(session));
    }
  } finally {
    await session.browser.close().catch(() => undefined);
  }
}

async function pairDevice(parsed: ParsedArgs): Promise<void> {
  const apiBase = normalizeApiBase(optionalFlag(parsed, "api-base") ?? "http://localhost:8000");
  const code = flagOrPositional(parsed, "code", 0);
  const deviceName = optionalFlag(parsed, "device-name") ?? hostname();
  const profilesRoot = optionalFlag(parsed, "profiles-dir");
  const client = new AgentClient(apiBase);
  const installationId = await getOrCreateInstallationId(profilesRoot);
  const paired = await client.pair({
    code,
    installation_id: installationId,
    device_name: deviceName,
    agent_version: AGENT_VERSION,
    os: process.platform,
    capabilities: AGENT_CAPABILITIES,
  });
  await savePairedDevice(
    {
      version: 1,
      apiBase,
      deviceId: paired.device_id,
      workspaceId: paired.workspace_id,
      token: paired.token,
      tokenPrefix: paired.token_prefix,
      deviceName,
      installationId,
    },
    profilesRoot,
  );
  print({
    paired: true,
    apiBase,
    deviceId: paired.device_id,
    workspaceId: paired.workspace_id,
    tokenPrefix: paired.token_prefix,
    deviceName,
  });
}

async function runWorkerCommand(parsed: ParsedArgs): Promise<void> {
  const mode = parsed.positional[0];
  if (mode !== "once" && mode !== "run") {
    throw new WorkerError("INVALID_WORKER_MODE", "worker 只支持 once 或 run。");
  }
  const options = {
    ...(optionalFlag(parsed, "profiles-dir") !== undefined
      ? { profilesRoot: optionalFlag(parsed, "profiles-dir")! }
      : {}),
    ...(optionalFlag(parsed, "chrome") !== undefined
      ? { chromePath: optionalFlag(parsed, "chrome")! }
      : {}),
    onEvent: (event: Record<string, unknown>) => {
      process.stdout.write(`${JSON.stringify(event)}\n`);
    },
  };
  if (mode === "once") {
    print(await runWorkerOnce(options));
    return;
  }
  const controller = new AbortController();
  const stop = () => controller.abort();
  process.once("SIGINT", stop);
  process.once("SIGTERM", stop);
  try {
    await runWorkerLoop({ ...options, signal: controller.signal });
  } finally {
    process.off("SIGINT", stop);
    process.off("SIGTERM", stop);
  }
}

async function main(): Promise<void> {
  const parsed = parseArgs(process.argv.slice(2));
  if (!parsed.command || parsed.command === "help" || parsed.flags.has("help")) {
    printHelp();
    return;
  }
  switch (parsed.command) {
    case "status":
      await status(parsed);
      return;
    case "open":
      await openForManualUse(parsed);
      return;
    case "p0":
      await runP0(parsed);
      return;
    case "wechat":
      await runWechat(parsed);
      return;
    case "pair":
      await pairDevice(parsed);
      return;
    case "worker":
      await runWorkerCommand(parsed);
      return;
    case "stop": {
      const profileKey = flagOrPositional(parsed, "profile", 0);
      print(await stopManagedChrome(profileKey, optionalFlag(parsed, "profiles-dir")));
      return;
    }
    default:
      throw new WorkerError("UNKNOWN_COMMAND", `未知命令：${parsed.command}`);
  }
}

main().catch((error: unknown) => {
  const payload =
    error instanceof WorkerError
      ? { ok: false, code: error.code, message: error.message }
      : { ok: false, code: "UNEXPECTED_ERROR", message: error instanceof Error ? error.message : String(error) };
  process.stderr.write(`${JSON.stringify(payload, null, 2)}\n`);
  process.exitCode = 1;
});