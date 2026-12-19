import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  isAwemePostResponse,
  isProfileResponse,
  normalizeAuthorProfile,
  normalizeAweme,
  normalizeAwemePostPayload,
} from "../dist/adapters/douyin/DouyinNormalize.js";
import { isDouyinAuthorUrl } from "../dist/adapters/douyin/DouyinAuthorSync.js";

function fixture(name) {
  const path = fileURLToPath(new URL(`./fixtures/${name}`, import.meta.url));
  return JSON.parse(readFileSync(path, "utf8"));
}

test("douyin aweme post payload normalizes to canonical AuthorWorkItem", () => {
  const page = normalizeAwemePostPayload(fixture("douyin-author-posts.json"));
  assert.equal(page.hasMore, true);
  assert.equal(page.cursor, "1787133604000");
  assert.equal(page.items.length, 2);

  const first = page.items[0];
  assert.equal(first.work_id, "7718419648505398651");
  assert.equal(first.url, "https://www.douyin.com/video/7718419648505398651");
  assert.equal(first.title, "双休我来了");
  assert.equal(first.media_kind, "video");
  assert.equal(first.duration_ms, 9078);
  assert.equal(first.is_pinned, false);
  assert.deepEqual(first.tags, ["双休", "打工人"]);
  assert.deepEqual(first.stats, { likes: 3230, comments: 35, shares: 107, saves: 183 });
  assert.equal(first.stats.views, undefined); // play_count=0 不当成真实播放量
  assert.equal(first.cover_url, "https://p3.douyinpic.example/cover.jpeg");
  assert.equal(first.media.video_url, "https://v9-dy.example/video.mp4");
  assert.equal(first.media.video_urls.length, 2);
  assert.equal(first.published_at, new Date(1765553415 * 1000).toISOString());

  const second = page.items[1];
  assert.equal(second.media_kind, "images");
  assert.equal(second.is_pinned, true);
  assert.equal(second.cover_url, "https://p3.douyinpic.example/img1.jpeg");
  assert.equal(second.media, undefined);
});

test("douyin profile payload normalizes into a snapshot", () => {
  const profile = normalizeAuthorProfile(fixture("douyin-author-profile.json"));
  assert.equal(profile.nickname, "一零.");
  assert.equal(profile.follower_count, 241072);
  assert.equal(profile.following_count, 264);
  assert.equal(profile.total_likes, 6782589);
  assert.equal(profile.work_count, 937);
  assert.equal(profile.avatar_url, "https://p3.douyinpic.example/avatar.jpeg");
});

test("response url predicates and author url validation", () => {
  assert.equal(
    isAwemePostResponse("https://www.douyin.com/aweme/v1/web/aweme/post/?sec_user_id=x&max_cursor=0"),
    true,
  );
  assert.equal(
    isAwemePostResponse("https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=1"),
    false,
  );
  assert.equal(
    isProfileResponse("https://www.douyin.com/aweme/v1/web/user/profile/other/?sec_user_id=x"),
    true,
  );
  assert.equal(isDouyinAuthorUrl("https://www.douyin.com/user/MS4wLjABAAAA_x"), true);
  assert.equal(isDouyinAuthorUrl("https://www.douyin.com/video/123"), false);
});

test("missing fields are tolerated (no fabricated zeros)", () => {
  const item = normalizeAweme({ aweme_id: 1, desc: "", statistics: {} });
  assert.equal(item.work_id, "1");
  assert.deepEqual(item.stats, {});
  assert.equal(item.cover_url, undefined);
  assert.equal(item.media, undefined);
});