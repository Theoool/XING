import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import {
  getOrCreateInstallationId,
  loadPairedDevice,
  normalizeApiBase,
  savePairedDevice,
} from "../dist/control-plane/DeviceStore.js";

test("device auth store keeps the token in the local profiles root", async () => {
  const root = await mkdtemp(join(tmpdir(), "xing-worker-test-"));
  try {
    assert.equal(await loadPairedDevice(root), null);
    await savePairedDevice(
      {
        version: 1,
        apiBase: "http://localhost:8000/",
        deviceId: "device-1",
        workspaceId: "workspace-1",
        token: "secret-token",
        tokenPrefix: "secret",
        deviceName: "测试电脑",
      },
      root,
    );
    const loaded = await loadPairedDevice(root);
    assert.equal(loaded.deviceId, "device-1");
    assert.equal(loaded.apiBase, "http://localhost:8000");
    assert.equal(loaded.token, "secret-token");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("API base normalization trims trailing slashes", () => {
  assert.equal(normalizeApiBase(" http://localhost:8000/// "), "http://localhost:8000");
});

test("installation identity is stable across pair attempts", async () => {
  const root = await mkdtemp(join(tmpdir(), "xing-installation-test-"));
  try {
    const first = await getOrCreateInstallationId(root);
    const second = await getOrCreateInstallationId(root);
    assert.equal(first, second);
    assert.match(first, /^[A-Za-z0-9_-]{8,80}$/);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
