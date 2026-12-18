import assert from "node:assert/strict";
import test from "node:test";
import { resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { assertProfileKey, resolveProfileDir } from "../dist/config.js";
import { parseDevToolsActivePort } from "../dist/chrome/DevToolsPort.js";
import { normalizeMultilineText } from "../dist/adapters/wechat/WechatDraft.js";

test("parseDevToolsActivePort accepts Chrome's two-line file", () => {
  assert.deepEqual(parseDevToolsActivePort("54321\n/devtools/browser/abc-123\n"), {
    port: 54321,
    browserPath: "/devtools/browser/abc-123",
  });
});

test("parseDevToolsActivePort rejects malformed ports", () => {
  assert.throws(() => parseDevToolsActivePort("0\n/devtools/browser/x"), {
    code: "INVALID_DEVTOOLS_PORT_FILE",
  });
});

test("profile keys cannot escape the profiles root", () => {
  assert.throws(() => assertProfileKey("../default"), { code: "INVALID_PROFILE_KEY" });
  assert.throws(() => resolveProfileDir("a/b", "D:/profiles"), {
    code: "INVALID_PROFILE_KEY",
  });
});

test("profile directories stay below the configured root", () => {
  const root = resolve("D:/profiles");
  assert.equal(resolveProfileDir("wechat-main", root), resolve(root, "wechat-main"));
});

test("CLI open accepts positional args left by npm flag stripping", () => {
  const result = spawnSync(
    process.execPath,
    ["dist/cli.js", "open", "test-profile", "http://example.com"],
    { encoding: "utf8" },
  );
  assert.equal(result.status, 1);
  assert.equal(JSON.parse(result.stderr).code, "UNSAFE_URL");
});

test("WeChat paragraph readback normalizes ProseMirror triple newlines", () => {
  const input = "第一段\n\n第二段\r\n\r\n第三段";
  const readback = "第一段\n\n\n第二段\n\n\n第三段";
  assert.equal(normalizeMultilineText(input), normalizeMultilineText(readback));
});
