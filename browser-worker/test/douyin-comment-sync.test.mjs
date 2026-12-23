import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import {
  hashAuthor,
  isCommentListResponse,
  normalizeComment,
  normalizeCommentPage,
} from "../dist/adapters/douyin/DouyinCommentNormalize.js";

test("comment list response url predicate", () => {
  assert.equal(
    isCommentListResponse(
      "https://www.douyin.com/aweme/v1/web/comment/list/?aweme_id=1&cursor=0&count=20",
    ),
    true,
  );
  assert.equal(
    isCommentListResponse("https://www.douyin.com/aweme/v1/web/aweme/post/?sec_user_id=x"),
    false,
  );
});

test("douyin comment page normalizes to canonical CommentItem", () => {
  const page = normalizeCommentPage({
    comments: [
      {
        cid: "7300000000000000001",
        text: "这个到底怎么落地？",
        digg_count: 12,
        reply_comment_total: 3,
        create_time: 1765553415,
        reply_id: "0",
        user: { uid: "MS4wLjABAAAA_user_1", nickname: "不该被存进库" },
      },
      {
        cid: "7300000000000000002",
        text: "同问",
        digg_count: 1,
        reply_id: "7300000000000000001",
        user: { uid: "MS4wLjABAAAA_user_2" },
      },
    ],
    cursor: 20,
    has_more: 1,
  });
  assert.ok(page);
  assert.equal(page.hasMore, true);
  assert.equal(page.cursor, "20");
  assert.equal(page.items.length, 2);

  const first = page.items[0];
  assert.equal(first.comment_id, "7300000000000000001");
  assert.equal(first.text, "这个到底怎么落地？");
  assert.equal(first.like_count, 12);
  assert.equal(first.reply_count, 3);
  assert.equal(first.published_at, new Date(1765553415 * 1000).toISOString());
  assert.equal(first.parent_comment_id, undefined); // reply_id "0" = 顶层
  // 匿名指纹：只存 sha256(uid) 前 32 位，不存昵称
  assert.equal(
    first.author_key,
    createHash("sha256").update("MS4wLjABAAAA_user_1").digest("hex").slice(0, 32),
  );
  assert.equal(JSON.stringify(first).includes("不该被存进库"), false);

  const second = page.items[1];
  assert.equal(second.parent_comment_id, "7300000000000000001");
  assert.equal(second.reply_count, undefined); // 缺失不填 0
});

test("comment normalization tolerates missing fields", () => {
  assert.equal(normalizeComment({ text: "没有 cid" }), null);
  assert.equal(normalizeComment({ cid: "1", text: "   " }), null);
  const bare = normalizeComment({ cid: "c1", text: "只有正文" });
  assert.deepEqual(bare, { comment_id: "c1", text: "只有正文" });
  assert.equal(normalizeCommentPage({ nope: [] }), null);
});

test("hashAuthor is deterministic and never returns the raw uid", () => {
  const key = hashAuthor("MS4wLjABAAAA_user_1");
  assert.equal(key.length, 32);
  assert.equal(key, hashAuthor("MS4wLjABAAAA_user_1"));
  assert.notEqual(key, hashAuthor("MS4wLjABAAAA_user_2"));
  assert.equal(key.includes("user_1"), false);
});
