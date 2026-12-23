import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  extractTokenFromUrl,
  extractWechatArticleIdentity,
  normalizeAppmsgList,
  normalizeSearchBiz,
  normalizeSearchBizMatches,
  pickSearchBizMatch,
  wechatApiError,
} from "../dist/adapters/wechat/WechatNormalize.js";

function fixture(name) {
  const path = fileURLToPath(new URL(`./fixtures/${name}`, import.meta.url));
  return JSON.parse(readFileSync(path, "utf8"));
}

test("wechat appmsg list normalizes to article AuthorWorkItems", () => {
  const page = normalizeAppmsgList(fixture("wechat-appmsg-list.json"));
  assert.equal(page.total, 120);
  assert.equal(page.items.length, 2);

  const first = page.items[0];
  assert.equal(first.work_id, "2247483647");
  assert.equal(first.title, "公众号爆款标题一");
  assert.equal(first.description, "这里是一段摘要。");
  assert.equal(first.media_kind, "article");
  assert.equal(first.cover_url, "https://mmbiz.qpic.cn/cover1.jpg");
  assert.equal(
    first.url,
    "https://mp.weixin.qq.com/s?__biz=MzA3NDk1NjY4NQ==&mid=2247483647&idx=1&sn=abc123",
  );
  assert.equal(first.published_at, new Date(1765553415 * 1000).toISOString());
  assert.deepEqual(first.stats, {}); // 公众号没有公开阅读/点赞数据：留空，不拿 0 冒充

  const second = page.items[1];
  assert.equal(second.cover_url, undefined);
});

test("wechat token extraction and base_resp errors", () => {
  assert.equal(
    extractTokenFromUrl("https://mp.weixin.qq.com/cgi-bin/home?t=home/index&lang=zh_CN&token=123456789"),
    "123456789",
  );
  assert.equal(extractTokenFromUrl("https://mp.weixin.qq.com/"), null);
  assert.equal(wechatApiError({ base_resp: { ret: 0 } }), null);
  const err = wechatApiError({ base_resp: { ret: -3, err_msg: "login required" } });
  assert.equal(err.ret, -3);
  assert.match(err.message, /login/);
});

test("wechat searchbiz profile normalization", () => {
  const profile = normalizeSearchBiz({
    list: [
      {
        fakeid: "MzA3NDk1NjY4NQ==",
        nickname: "某公众号",
        signature: "每天一篇",
        round_head_img: "https://mmbiz.qpic.cn/avatar.jpg",
      },
    ],
  });
  assert.equal(profile.nickname, "某公众号");
  assert.equal(profile.avatar_url, "https://mmbiz.qpic.cn/avatar.jpg");
  assert.equal(profile.signature, "每天一篇");
  assert.equal(normalizeSearchBiz({ list: [] }), null);
});

test("wechat searchbiz picks exact fakeid or name", () => {
  const payload = {
    list: [
      {
        fakeid: "MzA-other==",
        nickname: "别的号",
        signature: "s1",
        round_head_img: "https://mmbiz.qpic.cn/1.jpg",
      },
      {
        fakeid: "MzA-target==",
        nickname: "目标号",
        signature: "s2",
        round_head_img: "https://mmbiz.qpic.cn/2.jpg",
      },
    ],
  };
  assert.equal(normalizeSearchBizMatches(payload).length, 2);
  assert.deepEqual(normalizeSearchBizMatches({ list: [{ nickname: "缺 fakeid" }] }), []);

  const byId = pickSearchBizMatch(payload, { fakeid: "MzA-target==" });
  assert.equal(byId.fakeid, "MzA-target==");
  assert.equal(byId.profile.nickname, "目标号");

  const byName = pickSearchBizMatch(payload, { query: "别的号" });
  assert.equal(byName.fakeid, "MzA-other==");

  const fallback = pickSearchBizMatch(payload, { query: "不存在" });
  assert.equal(fallback.fakeid, "MzA-other==");
  assert.equal(pickSearchBizMatch({ list: [] }), null);
});

test("wechat article html exposes biz and nickname", () => {
  const html = `
    <html><head><meta property="og:site_name" content="某公众号"></head>
    <body><script>
      var biz = "MzA3NDk1NjY4NQ%3D%3D";
      var nickname = htmlDecode("某&amp;公众号");
    </script></body></html>`;
  const identity = extractWechatArticleIdentity(html);
  assert.equal(identity.biz, "MzA3NDk1NjY4NQ==");
  assert.equal(identity.nickname, "某&公众号");

  const fromUrl = extractWechatArticleIdentity(
    '<meta property="og:url" content="https://mp.weixin.qq.com/s?__biz=MzA3NDk1NjY4NQ==&mid=1">',
  );
  assert.equal(fromUrl.biz, "MzA3NDk1NjY4NQ==");

  const fromDom = extractWechatArticleIdentity('<div id="js_name">页面昵称</div>');
  assert.equal(fromDom.nickname, "页面昵称");
  assert.deepEqual(extractWechatArticleIdentity("<html></html>"), {
    biz: null,
    nickname: null,
  });
});