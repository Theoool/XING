import { readFile, unlink } from "node:fs/promises";
import { join } from "node:path";
import { get } from "node:http";
import { WorkerError } from "../errors.js";

export interface CdpVersion {
  browser: string;
  protocolVersion: string;
  webSocketDebuggerUrl?: string;
}

export function parseDevToolsActivePort(raw: string): { port: number; browserPath: string } {
  const lines = raw.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const port = Number(lines[0]);
  if (!Number.isInteger(port) || port < 1 || port > 65535 || !lines[1]) {
    throw new WorkerError("INVALID_DEVTOOLS_PORT_FILE", "DevToolsActivePort 文件格式无效。");
  }
  return { port, browserPath: lines[1] };
}

export function devToolsActivePortPath(profileDir: string): string {
  return join(profileDir, "DevToolsActivePort");
}

export async function removeStaleDevToolsPortFile(profileDir: string): Promise<void> {
  try {
    await unlink(devToolsActivePortPath(profileDir));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") {
      throw error;
    }
  }
}

export function fetchCdpVersion(port: number, timeoutMs = 1500): Promise<CdpVersion> {
  return new Promise((resolve, reject) => {
    const request = get(
      {
        host: "127.0.0.1",
        port,
        path: "/json/version",
        timeout: timeoutMs,
      },
      (response) => {
        if (response.statusCode !== 200) {
          response.resume();
          reject(new WorkerError("CDP_NOT_READY", `CDP 返回 HTTP ${response.statusCode ?? "unknown"}。`));
          return;
        }
        let body = "";
        response.setEncoding("utf8");
        response.on("data", (chunk: string) => {
          body += chunk;
        });
        response.on("end", () => {
          try {
            const parsed = JSON.parse(body) as Record<string, unknown>;
            if (typeof parsed.Browser !== "string") {
              reject(new WorkerError("INVALID_CDP_RESPONSE", "CDP version 响应缺少 Browser 字段。"));
              return;
            }
            const result: CdpVersion = {
              browser: parsed.Browser,
              protocolVersion: String(parsed["Protocol-Version"] ?? ""),
            };
            if (typeof parsed.webSocketDebuggerUrl === "string") {
              result.webSocketDebuggerUrl = parsed.webSocketDebuggerUrl;
            }
            resolve(result);
          } catch (error) {
            reject(new WorkerError("INVALID_CDP_RESPONSE", "CDP version 响应不是有效 JSON。", { cause: error }));
          }
        });
      },
    );
    request.on("timeout", () => {
      request.destroy(new WorkerError("CDP_TIMEOUT", "连接 CDP 超时。"));
    });
    request.on("error", reject);
  });
}

export async function waitForCdp(
  profileDir: string,
  timeoutMs: number,
): Promise<{ port: number; version: CdpVersion }> {
  const deadline = Date.now() + timeoutMs;
  let lastError: unknown;
  while (Date.now() < deadline) {
    try {
      const raw = await readFile(devToolsActivePortPath(profileDir), "utf8");
      const { port } = parseDevToolsActivePort(raw);
      const version = await fetchCdpVersion(port);
      return { port, version };
    } catch (error) {
      lastError = error;
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
  }
  throw new WorkerError(
    "CDP_START_TIMEOUT",
    `等待专用 Chrome 的 CDP 端口超时（${timeoutMs}ms）。该 profile 可能正被非 XING 启动的 Chrome 占用。`,
    { cause: lastError },
  );
}