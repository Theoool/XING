import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromium } from "playwright-core";
import { locateChrome } from "../dist/chrome/ChromeLocator.js";
import {
  fillAndSaveDraftPage,
  xiaohongshuDraftSpec,
} from "../dist/adapters/web/WebDraftAdapter.js";

async function exerciseFixture(spec, fixtureName, input) {
  const executablePath = await locateChrome();
  const browser = await chromium.launch({ executablePath, headless: true });
  try {
    const page = await browser.newPage();
    const fixture = fileURLToPath(new URL(`./fixtures/${fixtureName}`, import.meta.url));
    await page.goto(pathToFileURL(fixture).href);
    const result = await fillAndSaveDraftPage(page, spec, input);
    assert.equal(result.title, input.title);
    assert.equal(result.body, input.body);
    assert.equal(result.saveSignal, "ui");
    assert.equal(await page.evaluate(() => Boolean(window.published)), false);
    return result;
  } finally {
    await browser.close();
  }
}

test("Xiaohongshu adapter fills and saves a draft without clicking publish", async () => {
  await exerciseFixture(xiaohongshuDraftSpec, "xiaohongshu-publish.html", {
    title: "小红书夹具标题",
    body: "小红书正文只暂存离开，不点击发布。",
  });
});