import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { access, mkdir, rm } from "node:fs/promises";
import { join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const packageRoot = resolve(fileURLToPath(new URL("..", import.meta.url)));
const cliPath = join(packageRoot, "dist", "cli.js");
const profilesRoot = join(packageRoot, ".runtime", "p0-profiles");
const profileKey = `p0-smoke-${Date.now()}-${randomUUID().slice(0, 8)}`;
const profileDir = resolve(profilesRoot, profileKey);

if (!profileDir.startsWith(`${resolve(profilesRoot)}${sep}`)) {
  throw new Error("Refusing to use a smoke profile outside .runtime/p0-profiles");
}

function run(args) {
  const result = spawnSync(process.execPath, [cliPath, ...args], {
    cwd: packageRoot,
    encoding: "utf8",
    timeout: 60_000,
  });
  if (result.error) {
    throw result.error;
  }
  if (result.status !== 0) {
    throw new Error(
      `Command failed (${result.status}): ${args.join(" ")}\nSTDOUT:\n${result.stdout}\nSTDERR:\n${result.stderr}`,
    );
  }
  return JSON.parse(result.stdout);
}

function runExpectFailure(args, expectedCode) {
  const result = spawnSync(process.execPath, [cliPath, ...args], {
    cwd: packageRoot,
    encoding: "utf8",
    timeout: 60_000,
  });
  if (result.error) {
    throw result.error;
  }
  if (result.status === 0) {
    throw new Error(`Command unexpectedly succeeded: ${args.join(" ")}`);
  }
  const payload = JSON.parse(result.stderr);
  assert.equal(payload.code, expectedCode, `Expected ${expectedCode}, got ${payload.code}`);
  return payload;
}

function processAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error?.code === "EPERM";
  }
}

async function exists(path) {
  try {
    await access(path);
    return true;
  } catch {
    return false;
  }
}

const checks = [];
let startedPid = null;

function check(name, condition, detail) {
  assert.ok(condition, detail ? `${name}: ${detail}` : name);
  checks.push(name);
}

try {
  await mkdir(profilesRoot, { recursive: true });

  const prepared = run([
    "p0",
    "prepare",
    "--profile",
    profileKey,
    "--profiles-dir",
    profilesRoot,
  ]);
  startedPid = prepared.chromePid;
  check("fresh worker launched dedicated Chrome", prepared.launchedChrome === true);
  check("Playwright filled the title and body", prepared.observation?.title === "XING Browser Worker P0 验证");
  check("Playwright attached a local image", prepared.observation?.fileName === "p0-fixture.svg");
  check("fixture stayed local and only saved a local draft", prepared.observation?.draftStatus === "LOCAL_DRAFT_SAVED");
  check("dedicated Chrome stays alive after worker exits", processAlive(startedPid));
  const firstPageCount = prepared.observation?.pageCount;

  const status = run([
    "status",
    "--profile",
    profileKey,
    "--profiles-dir",
    profilesRoot,
  ]);
  check("a new process sees the managed Chrome as running", status.running === true);
  check("CDP version endpoint is reachable", typeof status.connectedVersion === "string" && status.connectedVersion.includes("Chrome/"));

  const verified = run([
    "p0",
    "verify",
    "--profile",
    profileKey,
    "--profiles-dir",
    profilesRoot,
  ]);
  check("a restarted worker reconnected instead of launching Chrome again", verified.launchedChrome === false);
  check("reconnect reused the exact managed tab", verified.reusedTaskPage === true);
  check("form and file state survived the worker restart", verified.observation?.draftStatus === "LOCAL_DRAFT_SAVED");
  check("Chrome PID is stable across reconnect", verified.chromePid === startedPid);
  check("reconnect did not create another task tab", verified.observation?.pageCount === firstPageCount);

  const verifiedAgain = run([
    "p0",
    "verify",
    "--profile",
    profileKey,
    "--profiles-dir",
    profilesRoot,
  ]);
  check("repeated verification is idempotent", verifiedAgain.observation?.pageCount === firstPageCount);

  const cleaned = run([
    "p0",
    "cleanup",
    "--profile",
    profileKey,
    "--profiles-dir",
    profilesRoot,
  ]);
  check("cleanup closed only the task tab", cleaned.closedOwnedPage === true);
  check("Chrome remained alive after task-tab cleanup", processAlive(startedPid));

  const missingPage = runExpectFailure(
    ["p0", "verify", "--profile", profileKey, "--profiles-dir", profilesRoot],
    "TASK_PAGE_NOT_TRACKED",
  );
  check("closed task cannot be recreated automatically", missingPage.code === "TASK_PAGE_NOT_TRACKED");

  const stopped = run([
    "stop",
    "--profile",
    profileKey,
    "--profiles-dir",
    profilesRoot,
  ]);
  check("explicit stop closed the managed browser", stopped.stopped === true);
  check("managed Chrome process is gone after stop", !processAlive(startedPid));

  process.stdout.write(
    `${JSON.stringify(
      {
        ok: true,
        profileKey,
        checks,
        preparedObservation: prepared.observation,
        reconnect: {
          launchedChrome: verified.launchedChrome,
          reusedTaskPage: verified.reusedTaskPage,
          samePid: verified.chromePid === startedPid,
          samePageCount: verified.observation?.pageCount === firstPageCount,
        },
      },
      null,
      2,
    )}\n`,
  );
} finally {
  if (startedPid && processAlive(startedPid)) {
    try {
      run(["stop", "--profile", profileKey, "--profiles-dir", profilesRoot]);
    } catch {
      // Leave diagnostics intact if explicit stop cannot complete.
    }
  }
  if (await exists(profileDir)) {
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 750));
    try {
      await rm(profileDir, { recursive: true, force: true, maxRetries: 8, retryDelay: 250 });
    } catch (error) {
      const code = error && typeof error === "object" && "code" in error ? String(error.code) : "unknown";
      process.stderr.write(`Smoke profile cleanup deferred (${code}); it remains under ignored .runtime/.\n`);
    }
  }
}