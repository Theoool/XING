# 作者同步：文案获取与正文获取（重点需求）

> 状态：**P0 + P1 + P2 已落地**（2026-12-24）。目标是把作者同步从
> 「作品线索表」升级成「可读的素材库」：不只知道作者发了什么（标题/链接/指标），
> 还拿得到**发布文案**和**正文**。
>
> 相关：`architecture/AUTHOR_TRACKING_PLAN.md`（作者追踪）、`COMMENT_COLLECTION.md`
> （评论）、`architecture/CHASE_VIRAL.md`（视频转写）、迁移 `0106_author_tracking`。

---

## 0. 一句话

| 概念 | 定义 | 例 |
|---|---|---|
| **文案** | 平台发布时作者写的文字：标题、描述、话题标签 | 抖音 `desc`（含 `#话题#`）、公众号 `title + digest` |
| **正文** | 读者真正读到的内容 | 公众号文章 HTML 正文；抖音视频的口播稿（转写）；抖音图文 = `desc` |

**现状一句话：文案基本有（公众号只剩摘要），正文完全没有。**

---

## 1. 现状（代码实测）

| 平台 | 文案 | 正文 | 封面 |
|---|---|---|---|
| 抖音（视频） | ✅ `desc` → `title`(≤300) + `description`(≤30000) + `tags`（`text_extra` 的 hashtag） | ❌ 口播稿没转写 | ✅（本轮已修：`cover_key` → MinIO） |
| 抖音（图文） | ✅ 同上（`desc` 即正文） | ⚠️ 同 `desc` | ✅ |
| 公众号 | ⚠️ `title` + `digest`（摘要，常为空/一句话） | ❌ 没有抓文章 HTML 正文 | ✅ |

- `author_works` 只有 `title / description / tags` 三列文字（`description` 对抖音=desc、对公众号=digest）
- `viral_service.create_report_from_author_work` 用 `work.description` 当正文 → **公众号「追爆款」现在拿到的只是摘要**，不是全文
- 已有可复用能力：`viral.fetcher.fetch_viral_link`（SSRF 安全的链接抓取 + 公众号 `#js_content` 解析）、
  `viral.transcribe.transcribe_video_file`（faster-whisper 本地转写）、
  `viral.handler.download_author_work_video`（从 `media_urls` 下视频）

---

## 2. 目标与验收

| # | 目标 | 验收 |
|---|---|---|
| G1 | **文案完整** | 所有平台的 `author_works` 都能读出完整文案：抖音 `desc` 不截断、话题拆进 `tags`；公众号 `title + digest`（digest 空时用正文首 200 字兜底） |
| G2 | **公众号正文** | `media_kind=article` 的公众号作品有正文（`#js_content` 提取的纯文本，≥ 200 字才算成功）；UI 作品卡能看正文 |
| G3 | **抖音口播稿** | 开启「转写」的作者：新作品的视频被下载 → faster-whisper → 口播稿（带时间轴 segments）落库；单条失败不阻断同步 |
| G4 | **可回溯** | 每条正文带 `body_source / body_fetched_at`，失败带 `body_error`；重跑幂等（已抓过不重抓） |
| G5 | **成本可控** | 文案 0 元；公众号正文 0 元（纯 HTTP）；抖音口播稿 0 元 API（本地 CPU），有配额/上限 |

---

## 3. 数据模型（迁移草案）

`author_works` 新增（全部可空，滚动升级安全）：

| 列 | 类型 | 说明 |
|---|---|---|
| `body_text` | text | 正文纯文本（公众号文章正文 / 抖音口播稿 / 图文 desc） |
| `body_kind` | text | `ARTICLE` / `TRANSCRIPT` / `CAPTION` |
| `body_source` | text | `WECHAT_HTML` / `WHISPER` / `DESC` |
| `body_chars` | int | `char_length(body_text)`，列表排序/统计用 |
| `body_fetched_at` | timestamptz | 抓到的时间 |
| `body_error` | text | 最近一次失败原因（`FETCH_FAILED` / `TOO_LONG` / `NO_VIDEO` …） |

> 可选：`author_work_transcript_segments`（jsonb：`[{start_ms,end_ms,text}]`）供时间轴用；
> 不要动现有的 `description`（它是摘要，被 `viral` 当摘要/兜底用）。

---

## 4. 方案

### 4.1 公众号正文（P0，最便宜）

```
作者同步 → author_works(article, url)
   → 排 fetch_author_body 任务（每个 work 一条，dedup_key=author-body:{work_id}）
   → 复用 fetch_viral_link(url)（已有 SSRF 防护 + 公众号 #js_content 解析）
   → 正文 → body_text（body_kind=ARTICLE / body_source=WECHAT_HTML）
```

- **限速**：每次作者同步只抓最近 N 篇（默认 3），其余下一轮慢慢补；
- **失败**：记 `body_error` + 指数退避；不阻断同步；
- **成本**：纯 HTTP，**0 元**（不调 LLM）。

### 4.2 抖音口播稿（P1，重）

- 开关：`tracked_authors.collect_transcripts boolean default false`（和 `collect_comments` 同款）
- 作者同步时 → 新作品（`media_kind=video`）的 `media_urls.video_url`（**签名短时效**）→
  立刻下载（复用 `download_author_work_video`）→ MinIO → 排 `transcribe_author_work` 任务 →
  faster-whisper（复用 `transcribe_video_file`，默认 small/cpu/int8）→ `body_text` + segments
- **上限**：单条 ≤ 900s / 200MB（沿用 viral 的配置）；每作者每周 ≤ N 条转写配额
- **成本**：0 元 API；本机 CPU（1–3 分钟视频粗估 30–90s）

### 4.3 文案完整化（P0，小）

- 抖音：`desc` 完整落 `description`（已有 30000 上限）；`#话题#` 已是 `tags`；确认没有截断
- 公众号：`title + digest`；`digest` 为空 → 正文抓回后用正文前 200 字补
- 抖音图文：`body_kind=CAPTION`，`body_text=desc`（回填一条 SQL 即可）

---

## 5. 成本与限制

| 项 | 成本 | 限制 |
|---|---|---|
| 文案（desc / title+digest） | 0 元（随作者同步响应拿到） | 无 |
| 公众号正文 | 0 元（HTTP） | 需限速（防被封）；文章被删时失败记 error |
| 抖音口播稿 | 0 元 API + 本机 CPU | 视频 URL 短时效 → 必须同步时立刻下；单条时长/大小上限；配额 |

---

## 6. 分期

| 阶段 | 内容 |
|---|---|
| **P0** | `author_works` 正文列 + 公众号正文抓取（任务 + 限速 + 幂等 + 测试）+ 文案完整化（图文 CAPTION）+ 作者详情页展示正文 |
| **P1** | 抖音口播稿转写（`collect_transcripts` 开关 + 下载/转写任务 + 配额 + UI） |
| **P2** | 正文进入下游：当作选题素材 / 让「追爆款」用上全文 / 纳入知识库检索 |

---

## 7. 为什么列为重点需求

1. **公众号「追爆款」现在只拿到摘要**（`work.description=digest`）→ 拆解/出稿的输入是残缺的；
2. 作者库的玩法（看谁写得多、哪类题写了多少、哪句判断是 TA 的立场）全靠「文案 + 正文」；
3. 评论抽题、内容缺口已经能跑，**但没有正文就没法判断"这条作品到底说了什么"** → 缺口只能停在"这道题问得好"，落不到"我该从哪儿写"；
4. 成本可控：文案/公众号正文都是 0 元，只有抖音口播稿要 CPU。

---

## 8. P0 落地记录（2026-12-24）

| 件 | 落点 |
|---|---|
| 迁移 `0114_author_work_body` | `author_works` 加 `body_text / body_kind / body_source / body_chars / body_fetched_at / body_error` + 两条 CHECK |
| 模型 | `AuthorWorkBodyKind`（ARTICLE / TRANSCRIPT / CAPTION）、`AuthorWorkBodySource`（WECHAT_HTML / WHISPER / DESC） |
| 服务 | `services/author_body_service.py`：`fill_caption_body`（抖音图文 → CAPTION）、`enqueue_body_fetch`（`dedup_key=author-body:{work_id}`，`retry_aware_key` 允许失败后重试）、`fetch_article_body`（复用 `fetch_viral_link`）、`enqueue_recent_article_bodies` |
| worker | `worker/author_body.py` 注册 `fetch_author_body`；失败先落 `body_error` 再抛 → 按退避重试，耗尽后 `FAILED` |
| 作者同步挂钩 | `complete_author_sync`：`_upsert_works` 里 `fill_caption_body`；sync 成功后对新的公众号文章（最多 3 篇/次）排队（独立 `WorkerSession`，同 `_auto_chase_new_works`） |
| API | `GET /workspaces/{ws}/authors/{id}/works/{work_id}/body`、`POST .../body/fetch`；`AuthorWorkOut` 带 `body_kind / body_chars / body_fetched_at / body_error` |
| 桌面端 | 作者详情页作品卡「正文」按钮 → `AuthorWorkBodyPanel.vue`（读正文 / 抓正文 / 显示字数·来源·失败原因） |
| 测试 | `tests/test_author_body.py`（CAPTION 规则、公众号正文抓取全链路、失败记错、作者同步自动排队 + 幂等） |

---

## 9. P1 落地记录（2026-12-24）· 抖音口播稿

| 件 | 落点 |
|---|---|
| 迁移 `0115_author_transcripts` | `tracked_authors.collect_transcripts boolean NOT NULL DEFAULT false`（开关，默认关：转写烧本机 CPU） |
| 模型 / schema | `TrackedAuthor.collect_transcripts`；`AuthorCreateIn` / `AuthorUpdateIn` / `AuthorOut` 都带 |
| 服务 | `author_body_service`：`video_urls`（从 `media_urls` 取直链）、`enqueue_transcript`（`dedup_key=author-transcript:{work_id}` + retry_aware_key）、`enqueue_recent_transcripts`（每次同步 ≤2 条）、`transcribe_video_urls`（复用 `download_author_work_video` + `transcribe_video_file`，失败返回错误码不抛）、`apply_transcript`、`enqueue_work_body`（按类型派发：公众号 article → 抓正文；抖音 video → 转写口播稿） |
| worker | `worker/author_body.py` 新增 `@handler("transcribe_author_work")`：先短会话读 work → 会话外转写（不占 DB 连接）→ 新会话写回；失败先落 `body_error` 再抛 → 退避重试 |
| 作者同步挂钩 | `_auto_enqueue_author_bodies`：`collect_transcripts=true` 且是抖音作者 → 对新视频排转写（独立 `WorkerSession`） |
| API | `POST .../works/{work_id}/body/fetch` 现在按类型派发（文章→正文；视频→口播稿）；`GET .../body` 返回 `body_kind=TRANSCRIPT / body_source=WHISPER` |
| 桌面端 | 作者详情页「口播稿：开/关」按钮（仅抖音作者显示）；作品卡「正文」按钮对视频也显示；无正文时按钮变「转写口播稿」 |
| 测试 | `tests/test_author_transcript.py`（3 条：转写任务全链路、下载失败记 `VIDEO_DOWNLOAD_FAILED`、`collect_transcripts` 开关前后自动排队差异） |

---

## 10. P2 落地记录（2026-12-24）· 正文进下游

| 件 | 落点 |
|---|---|
| 追爆款用全文 | `viral_service.create_report_from_author_work`：`body` 优先取 `work.body_text`（公众号正文 / 口播稿 / 图文 desc）→ 再退回 `description` → 最后才走链接解析；有 `body_text` 时**不再重复抓链接** |
| 正文存知识库 | `knowledge_service.import_text(workspace_id, filename, text)`：text/markdown → sha256 去重 → 写对象 → `KnowledgeAsset(PENDING)` → 排 `parse_knowledge`（与上传/URL 导入同一条解析链路）；解析后进入知识库可被检索、可挂到选题 |
| API | `POST /workspaces/{ws}/authors/{author_id}/works/{work_id}/body/to-knowledge`（`KnowledgeWrite`）→ 返回 `AssetOut`；正文为空 → 422 `AUTHOR_WORK_BODY_EMPTY` |
| 桌面端 | 正文面板新增「**存进知识库**」按钮（有正文时才出现），成功提示「已存入知识库（xxx.md，等待解析）」 |
| 测试 | `tests/test_author_body_downstream.py`（3 条：追爆款用 `body_text` 而不是摘要；正文存知识库 + sha256 去重 + 列表可见；空正文 422） |
