import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "node:http";

import {
  countHtmlFormatting,
  countHtmlImages,
  fallbackWechatHtml,
  formattingSatisfied,
  htmlToComparableText,
  inlineRemoteImages,
  normalizeComparableText,
} from "../dist/adapters/wechat/richHtml.js";
import { prepareWechatDraftInput } from "../dist/adapters/wechat/WechatDraft.js";

test("htmlToComparableText mirrors ProseMirror innerText whitespace", () => {
  const html = `<section style="font-size:16px"><h2><span>小标题</span></h2><p><span>正文&nbsp;</span><strong>加粗</strong><span>&nbsp;与&nbsp;</span><em>斜体</em><span>。</span></p><figure><img src="data:image/png;base64,AA" alt="配图"><figcaption>图注</figcaption></figure><table><tbody><tr><td>指标</td><td>数值</td></tr><tr><td>阅读</td><td>100</td></tr></tbody></table><hr></section>`;
  const editorText = "小标题\n\n正文 加粗 与 斜体。\n\n图注\n\n指标\n\t\n数值\n阅读\t100";
  assert.equal(htmlToComparableText(html), normalizeComparableText(editorText));
});

test("rich HTML counters track formatting and images", () => {
  const html = '<section><h2>标题</h2><h3>小节</h3><p><strong>粗</strong><em>斜</em></p><table><tr><td>1</td></tr></table><hr><figure><img src="data:image/png;base64,AA"></figure></section>';
  assert.deepEqual(countHtmlFormatting(html), {
    headings: 2,
    strong: 1,
    em: 1,
    table: 1,
    rule: 1,
  });
  assert.equal(countHtmlImages(html), 1);
  assert.equal(
    formattingSatisfied(countHtmlFormatting(html), countHtmlFormatting(html)),
    true,
  );
  assert.equal(
    formattingSatisfied({ ...countHtmlFormatting(html), strong: 0 }, countHtmlFormatting(html)),
    false,
  );
});

test("prepareWechatDraftInput keeps rich snapshot and builds fallback for legacy payloads", async () => {
  const html = '<section style="font-size:16px"><h2>小标题</h2><p><strong>重点</strong></p></section>';
  const rich = await prepareWechatDraftInput({
    title: "保留排版",
    body: "## 小标题\n\n**重点**",
    html,
  });
  assert.equal(rich.html, html);
  assert.equal(rich.expectedText, "小标题 重点");
  assert.equal(rich.expectedImages, 0);

  const legacy = await prepareWechatDraftInput({
    title: "旧任务",
    body: "## 小标题\n\n正文有 **重点**\n\n- 列表一\n- 列表二",
  });
  assert.match(legacy.html, /<h2/);
  assert.match(legacy.html, /<strong/);
  assert.equal(legacy.expectedFormatting.headings, 1);
  assert.equal(legacy.expectedFormatting.strong, 1);
  assert.ok(legacy.expectedText.includes("小标题"));
  assert.ok(legacy.expectedText.includes("列表一"));
});

test("fallbackWechatHtml keeps paragraphs, headings, emphasis and images", () => {
  const html = fallbackWechatHtml(
    "## 小标题\n\n正文 **加粗**\n\n![插图](https://example.com/a.png)\n\n---",
  );
  assert.match(html, /<h2/);
  assert.match(html, /<strong/);
  assert.match(html, /<img[^>]+src="https:\/\/example.com\/a.png"/);
  assert.match(html, /<hr/);
});

test("inlineRemoteImages converts reachable http images to data URLs", async () => {
  const payload = Buffer.from([137, 80, 78, 71, 1, 2, 3]);
  const server = createServer((_request, response) => {
    response.writeHead(200, { "content-type": "image/png" });
    response.end(payload);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("unexpected address");
    const url = `http://127.0.0.1:${address.port}/a.png`;
    const html = `<section><figure><img src="${url}" alt="配图"></figure></section>`;
    const result = await inlineRemoteImages(html);
    assert.match(result, /src="data:image\/png;base64,/);
    assert.ok(!result.includes(url));
  } finally {
    await new Promise((resolve) => server.close(() => resolve(undefined)));
  }
});
