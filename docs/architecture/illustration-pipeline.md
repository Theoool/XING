# 成稿配图技术方案 v2

> 状态：P0/P1 已落地（后端 + 视觉复核 + 配图抽屉 + ZIP 导出）；P2 未完成  
> 日期：2026-12-13  
> 修订：v1 把「AI 生图」当主力；v2 改为 **网络图片为主、用户素材库优先复用、AI 生图兜底**，全流程由 LLM Agent 决策。  
> 范围：为 `contents` 成稿增加配图能力：策划、搜图、判断、下载、入库、选图、定位、导出。  
> 不包含：公众号自动发布、图片版权交易、复杂图像编辑（局部重绘/扩图）。

---

## 本轮已落地（2026-12-13）

- 迁移 `0071_media_illustrations`：`media_assets` / `illustration_slots` / `illustration_candidates` + RLS。
- Pexels provider：`src/xing/media/pexels.py`，已用真实 key 验证。
- Tavily 图片补充源：`src/xing/media/tavily.py`，与 Pexels 并行搜索、按 provider 轮询复核；Tavily 结果统一 `UNKNOWN`，由视觉复核过滤。
- 本地素材库：`media_service`（检索、Pexels 入库、手动上传、软删）。
- 配图 Agent：`agents/illustrator.py`（拆槽位 + 单槽决策），来源顺序 `素材库 → Pexels → AI`。
- AI 兜底：`media/generate.py`（Qwen-Image），实跑验证可生成并入库。
- API：`/media`、`/contents/{id}/illustrations`、`/illustration-slots`、`/illustration-candidates`、`/illustrations/export`。
- 前端：Workbench 成稿区「配图」抽屉，支持自动策划、候选选择、单槽重跑、ZIP 导出。
- 视觉复核：`media/vision.py`，用 `qwen3.8-max` 的 `image_url`（base64 data URL）真的看图，输出匹配度/场景/文字/水印/安全；结果写 `media_assets.vision` 与候选的 `vision_score/vision_reason`。
- 测试：`tests/test_vision.py` + `tests/test_illustrations.py` 共 7 项通过；真实烟测 3 张 Pexels + 1 张 AI 兜底，均写入本地 MinIO；真实视觉复核能识别「碗不对、没热气」并降分。

待做：版本漂移重定位、公众号 HTML 插入、素材库独立管理页、CC/署名强制校验。

## 0. 结论先行

配图的主链路不是「生成」，而是：

```text
读文章
  → LLM 拆出配图槽位
  → 每个槽位先搜用户素材库
  → 没有再搜网络图片
  → 网络也没有合适/可用的，才 AI 生图
  → 无论来源，统一入素材库
  → LLM 选一张，挂到锚点
  → 导出时按锚点插入
```

四条硬规则：

1. **AI 生图不是主力**。默认来源顺序是 `素材库 → 网络 → AI`。AI 只在「库里没有、网上也找不到合适且可用的图」时触发。
2. **所有图片都进用户素材库**。网络下载、AI 生成、手动上传，统一落本地 MinIO，统一元数据、统一授权字段、统一可检索。
3. **LLM 负责决策，不负责搬字节**。LLM 决定搜什么、看哪张、选哪张、为什么；下载、校验、入库、裁剪由确定性工具完成。
4. **图片不写进正文**。配图按 `content_version_id + segment_index + segment_hash` 锚定，正文改版后自动 `STALE`，不静默错位。
5. **素材库只存本地**。Pexels/Tavily 只负责「发现」，图片字节一律下载到本地 MinIO；前端预览、导出、备份都只读本地文件，不依赖外部图床。

---

## 1. 需求拆解

| 需求 | 设计含义 |
|---|---|
| 接入 AI 生图，但不是主力 | AI provider 必须存在，但默认不触发；只有素材库/网络都失败时兜底 |
| 要在网络上找相关图片 | 需要图片搜索 provider + 下载/校验/入库链路 |
| 建立用户素材库（本地存储） | 新增 `media_assets`，图片字节落 MinIO，支持上传、搜索、复用 |
| 也可在素材库上找 | LLM 先查库；库里命中就不花搜索/生成成本 |
| 都要由 LLM 完成 | LLM 生成查询词、判断相关性、决定来源、写图注/alt、决定是否兜底生图 |

**「都由 LLM 完成」的边界**：

- LLM 做：拆槽位、写搜索词、读候选摘要、判断相关性/版权/安全、决定 `USE_LIBRARY / USE_WEB / GENERATE / SKIP`、写 caption/alt/attribution。
- 代码做：调搜索 API、下载、SSRF 校验、图片解码、去 EXIF、存 MinIO、写 DB、算 hash、生成缩略图。
- 不让 LLM 直接碰 URL 下载和文件写入，避免 SSRF、超大文件、格式炸弹。

---

## 2. 现有可复用能力

| 能力 | 位置 | 用途 |
|---|---|---|
| 内容/版本 | `contents` / `content_versions` | 配图绑定版本 |
| 段落切分 | `src/xing/content/segments.py` | `index + hash` 锚点 |
| 对象存储 | `src/xing/storage/minio.py` | 图片字节落 MinIO |
| 预签名上传 | `knowledge_service.presign/commit` | 手动上传素材 |
| Pexels API | 已实测可用（key 已写入本地 `.env`） | 网络图主来源，授权字段完整 |
| 本地 MinIO | `src/xing/storage/minio.py` | 素材库唯一存储，不接外部图床 |
| 后台任务 | `tasks` + `xing-worker` | 搜索/下载/生成异步执行 |
| 工具审计 | `tools` / `tool_calls` | 每次搜图、下载、生成都可审计 |
| LLM 运行 | `agents/runtime.py` | 结构化输出、预算、重放 |
| 公众号导出 | `export_service.render_wechat_html()` | 渲染期插入图片 |
| 向量检索 | pgvector + `content_chunks` 先例 | 素材库语义搜索 |

需要补的：

- `media_assets` 素材库表。
- `illustration_slots` / `illustration_candidates` 配图表。
- `ImageSearchProvider`（Tavily / Openverse / Bing）。
- `VisionProvider`（图片理解/打标/安全判断）。
- `ImageProvider`（Qwen-Image 兜底）。
- `IllustrationAgent`（LLM 工具循环）。
- 素材库页面 + 配图抽屉。

---

## 3. 总体架构

```text
┌─────────────────────────────────────────────────────────────┐
│                       Illustration Agent                    │
│  LLM: 拆槽位 → 写查询 → 读候选 → 判断 → 选图 → 写图注        │
└───────────────┬───────────────────────────────┬─────────────┘
                │ tool calls                    │
                ▼                               ▼
┌───────────────────────────┐       ┌───────────────────────────┐
│      用户素材库            │       │        网络图片            │
│  media_assets (MinIO)     │       │  Tavily / Openverse / Bing │
│  caption + tags + vector  │       │  license + source metadata │
└─────────────┬─────────────┘       └─────────────┬─────────────┘
              │ 命中                              │ 下载/校验
              │                                   ▼
              │                         ┌───────────────────────────┐
              │                         │ 统一入库 media_assets      │
              │                         │ 去重 / 缩略图 / 授权字段    │
              │                         └─────────────┬─────────────┘
              │                                       │
              └──────────────┬────────────────────────┘
                             ▼
                  ┌───────────────────────┐
                  │ 无合适图 → AI 生图兜底 │
                  │ Qwen-Image / Wan      │
                  └───────────┬───────────┘
                              ▼
                  ┌───────────────────────┐
                  │ illustration_candidates│
                  │ 选中 → 挂到 slot 锚点  │
                  └───────────┬───────────┘
                              ▼
                  ┌───────────────────────┐
                  │ 导出：Markdown / 公众号 │
                  │ 按段落锚点插入 <figure> │
                  └───────────────────────┘
```

---

## 4. 用户素材库：`media_assets`

### 4.1 定位

素材库不是「上传文件列表」，而是**可被 LLM 检索的图片来源池**。每张图必须有：

- 文件：MinIO key、缩略图、宽高、mime、sha256、pHash。
- 语义：caption、tags、caption embedding。
- 来源：上传 / 网络 / AI / 导入，原始 URL、站点、作者。
- 授权：license 类型、license URL、署名文本。
- 安全：AI 生成标记、安全状态、是否含文字/水印。

### 4.2 表结构

```sql
CREATE TABLE media_assets (
    id                  uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id        uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,

    kind                text NOT NULL DEFAULT 'IMAGE',
    storage_key         text NOT NULL,
    thumb_key           text,
    mime                text NOT NULL,
    width               integer NOT NULL,
    height              integer NOT NULL,
    bytes               bigint NOT NULL,
    sha256              text NOT NULL,
    phash               text,                    -- 感知哈希，近重复检测

    source_type         text NOT NULL,           -- UPLOAD / WEB / AI / IMPORT
    provider            text NOT NULL DEFAULT 'upload',  -- pexels / tavily / upload / ai
    external_id         text,                    -- Pexels photo id 等，用于去重
    source_url          text,                    -- 原图直链（仅溯源，不用于展示）
    source_page_url     text,                    -- 原网页
    source_domain       text,
    source_title        text,
    author              text,
    license_type        text NOT NULL DEFAULT 'UNKNOWN',
    -- OWNED / PUBLIC_DOMAIN / CC0 / CC_BY / CC_BY_SA / LICENSE_FREE /
    -- EDITORIAL_USE / UNKNOWN / ALL_RIGHTS_RESERVED
    license_url         text,
    attribution_text    text,

    caption             text,
    caption_tokens      text,                    -- 应用侧 jieba 分词，空格连接
    alt_text            text,
    tags                text[] NOT NULL DEFAULT '{}',
    caption_embedding   vector(1024),

    ai_generated        boolean NOT NULL DEFAULT false,
    safety_status       text NOT NULL DEFAULT 'UNKNOWN',
    -- UNKNOWN / PASS / REVIEW / BLOCK
    text_in_image       boolean NOT NULL DEFAULT false,
    watermark           boolean NOT NULL DEFAULT false,

    created_by          uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at          timestamptz NOT NULL DEFAULT now(),
    deleted_at          timestamptz,

    CONSTRAINT media_assets_kind_check
        CHECK (kind IN ('IMAGE')),
    CONSTRAINT media_assets_source_check
        CHECK (source_type IN ('UPLOAD','WEB','AI','IMPORT')),
    CONSTRAINT media_assets_license_check
        CHECK (license_type IN (
            'OWNED','PUBLIC_DOMAIN','CC0','CC_BY','CC_BY_SA','LICENSE_FREE',
            'EDITORIAL_USE','UNKNOWN','ALL_RIGHTS_RESERVED'
        )),
    CONSTRAINT media_assets_safety_check
        CHECK (safety_status IN ('UNKNOWN','PASS','REVIEW','BLOCK'))
);

CREATE UNIQUE INDEX media_assets_sha
    ON media_assets(workspace_id, sha256)
    WHERE deleted_at IS NULL;

CREATE INDEX media_assets_tags
    ON media_assets USING gin(tags);

CREATE INDEX media_assets_caption_tsv
    ON media_assets USING gin(to_tsvector('simple', coalesce(caption_tokens, caption, '')));

CREATE INDEX media_assets_embedding
    ON media_assets USING hnsw (caption_embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
```

### 4.3 入库时自动生成语义信息

图片进库后，异步执行 `media.describe`：

1. 视觉模型看原图，输出：
   - `caption`：一句话描述（中文）。
   - `tags`：主体/场景/情绪/颜色/构图，5~12 个。
   - `text_in_image`、`watermark`、`people_count`、`safety`。
2. `caption` 用 jieba 分词写 `caption_tokens`，再走文本 embedding 写 `caption_embedding`。
3. 生成 480px 缩略图。
4. 算 `sha256` + `pHash`，近重复的图提示「库中已有相似图」。

这样 LLM 搜库时不需要真的「看」全库图片，先用 caption/tags/vector 召回，再对 top N 做视觉复核。

### 4.4 素材库 UI

入口放在资产库的「图片素材」tab：

```text
搜索框：[夜晚 便利店 关东煮]   来源：全部/上传/网络/AI   授权：全部/可商用/需署名/未知
┌────────┬────────┬────────┬────────┐
│ 缩略图  │ 缩略图  │ 缩略图  │ 缩略图  │
│ 来源标记│ 来源标记│ 来源标记│ 来源标记│
└────────┴────────┴────────┴────────┘
```

但配图主流程不依赖用户手动翻库：Agent 会自动检索；UI 只用于管理、纠错、手动换图。

---

## 5. 配图槽位与候选

### 5.1 `illustration_slots`

一个槽位 = 「这里需要一张什么图」。

```sql
CREATE TABLE illustration_slots (
    id                    uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id          uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    content_id            uuid NOT NULL REFERENCES contents(id) ON DELETE CASCADE,
    content_version_id    uuid NOT NULL REFERENCES content_versions(id) ON DELETE CASCADE,
    plan_id               uuid NOT NULL,

    slot_key              text NOT NULL,          -- cover / inline_01
    role                  text NOT NULL,          -- COVER / INLINE
    anchor_segment_index  integer,
    anchor_segment_hash   text,
    sort_order            integer NOT NULL DEFAULT 0,

    purpose               text NOT NULL,
    visual_brief          text NOT NULL,
    search_queries        jsonb NOT NULL DEFAULT '[]',   -- LLM 生成的查询词
    source_preference     text NOT NULL DEFAULT 'AUTO',
    -- AUTO / LIBRARY_ONLY / WEB_ONLY / NO_AI / AI_ONLY
    style_key             text NOT NULL DEFAULT 'editorial_film',
    aspect_ratio          text NOT NULL DEFAULT '16:9',

    status                text NOT NULL DEFAULT 'PLANNED',
    -- PLANNED / RUNNING / CANDIDATES_READY / SELECTED / STALE / SKIPPED / FAILED
    selected_candidate_id uuid,

    created_by            uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT illustration_slots_role_check
        CHECK (role IN ('COVER','INLINE')),
    CONSTRAINT illustration_slots_status_check
        CHECK (status IN ('PLANNED','RUNNING','CANDIDATES_READY','SELECTED','STALE','SKIPPED','FAILED')),
    CONSTRAINT illustration_slots_anchor_check
        CHECK (
            (role = 'COVER' AND anchor_segment_index IS NULL AND anchor_segment_hash IS NULL)
            OR
            (role = 'INLINE' AND anchor_segment_index IS NOT NULL AND anchor_segment_hash IS NOT NULL)
        )
);

CREATE UNIQUE INDEX illustration_slots_plan_key
    ON illustration_slots(content_id, content_version_id, plan_id, slot_key);

CREATE INDEX illustration_slots_content_status
    ON illustration_slots(content_id, status);
```

### 5.2 `illustration_candidates`

候选不存字节，只引用素材库：

```sql
CREATE TABLE illustration_candidates (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    slot_id         uuid NOT NULL REFERENCES illustration_slots(id) ON DELETE CASCADE,
    media_asset_id  uuid NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,

    source_type     text NOT NULL,              -- LIBRARY / WEB / AI
    score           numeric(5,4) NOT NULL DEFAULT 0,
    reason          text NOT NULL,
    rank            integer NOT NULL DEFAULT 0,
    status          text NOT NULL DEFAULT 'CANDIDATE',
    -- CANDIDATE / SELECTED / REJECTED / FAILED
    agent_step      integer,
    created_at      timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT illustration_candidates_source_check
        CHECK (source_type IN ('LIBRARY','WEB','AI')),
    CONSTRAINT illustration_candidates_status_check
        CHECK (status IN ('CANDIDATE','SELECTED','REJECTED','FAILED'))
);

CREATE UNIQUE INDEX illustration_candidates_slot_asset
    ON illustration_candidates(slot_id, media_asset_id);

CREATE INDEX illustration_candidates_slot_rank
    ON illustration_candidates(slot_id, status, rank);
```

### 5.3 三张表的关系

```text
contents
  └─ content_versions
       └─ illustration_slots        # 放哪、要什么
            └─ illustration_candidates  # 这张图作为候选
                 └─ media_assets        # 图本身（可复用）

media_assets 不依赖 content，可以被多篇文章引用。
```

---

## 6. LLM Agent 设计

### 6.1 任务拆分

```text
task illustrate_content         # 读文章，产出槽位
  → task illustrate_slot         # 每个槽位独立跑：搜库/搜网/生图/选图
  → task finalize_illustrations  # 统一检查风格、图注、授权、去重
```

为什么拆：

- `illustrate_content` 只调 1 次 LLM，快。
- `illustrate_slot` 可能 30~90s，独立任务可重试、可取消、可并行。
- `finalize_illustrations` 可以做全篇一致性检查，不影响单槽重跑。

### 6.2 第一步：拆槽位

`illustrate_content` 调用 `call_structured`，输出：

```python
class SlotPlan(BaseModel):
    role: Literal["COVER", "INLINE"]
    anchor_segment_index: int | None
    anchor_segment_hash: str | None
    purpose: str
    visual_brief: str
    search_queries: list[str]      # 2~3 条，中英文都可
    aspect_ratio: Literal["2.35:1","16:9","4:3","1:1"]
    caption_hint: str | None
    alt_hint: str

class IllustrationPlan(BaseModel):
    slots: list[SlotPlan]
    why_cover: str
    style_notes: str
```

硬校验：

- 1 个封面；2~4 个内文槽位。
- `anchor_segment_index` 在范围内，`anchor_segment_hash` 必须匹配。
- 内文槽位不能同段、不能相邻。
- `search_queries` 不得是空字符串，不得只写「相关图片」这种无信息词；必须是可拍摄的具体场景（如 `empty gym at night`、`unread book on desk`），不能是抽象主题（如「长期主义」）。
- 画面描述不得要求「真实新闻照片」「现场拍摄」。

### 6.3 第二步：单槽 Agent 循环

`illustrate_slot` 的循环（最多 8 步）：

```text
1. LLM 看 slot + 文章上下文 → 生成/修订查询词
2. tool: media.search_library(query) → 库内候选
3. 如果库内 top1 分数 ≥ 0.78 且授权安全 → 直接进入 7
4. tool: media.search_web(query) → 网络候选（Tavily 主，Openverse 补授权元数据）
5. tool: media.inspect(候选 top K) → 视觉描述/相关性/安全/文字/水印
6. LLM 决策：USE_LIBRARY / USE_WEB / GENERATE / SKIP
   - USE_LIBRARY：选中库内 asset
   - USE_WEB：下载 → 入库 → 选中
   - GENERATE：AI 生图 → 入库 → 选中
   - SKIP：写清缺什么
7. 校验授权、尺寸、安全；不合格回到 6
8. 写 candidate + reason + score，挂到 slot
```

关键：**第 6 步是 LLM 决策，不是 if/else 写死**。代码只提供工具结果和约束。

### 6.4 决策 schema

```python
class SlotDecision(BaseModel):
    action: Literal["USE_LIBRARY","USE_WEB","GENERATE","SKIP"]
    asset_id: UUID | None = None
    web_result_id: str | None = None
    generation_prompt: str | None = None
    score: float = 0.0
    reason: str
    license_ok: bool
    attribution_text: str | None = None
```

校验：

- `USE_LIBRARY` 必须给库内 asset_id；
- `USE_WEB` 必须给本轮搜索结果里的 result_id；
- `GENERATE` 必须给 prompt，且本轮生成次数 < 2；
- `SKIP` 必须说明「缺什么」，不能只写「没有合适的」；
- `license_ok=false` 时不能自动选中，只能作为 `REVIEW_REQUIRED` 候选展示。

### 6.5 第三步：全篇收口

`finalize_illustrations`：

- 检查 4 张图是否风格冲突（暖色/冷色、写实/插画混用）。
- 检查是否重复使用同一张图。
- 检查封面是否适合裁 2.35:1。
- 统一写 caption / alt / attribution。
- 输出 `why_this_set`：这套图为什么成立。
- 如果发现冲突，回退对应 slot 重跑（最多 1 轮）。

### 6.6 Agent 的可解释性

每个候选都存：

```json
{
  "source_type": "WEB",
  "score": 0.86,
  "reason": "画面是夜晚便利店外景，有热食蒸汽，和末段‘关东煮还热着’直接对应；构图右侧留白可放正文",
  "license_type": "CC_BY",
  "attribution_text": "Photo by ... / CC BY 4.0"
}
```

前端点「为什么选这张」能看到完整理由和来源。

---

## 7. 工具清单

所有工具通过现有 `tools` / `tool_calls` 注册与审计。`call_tool` 需要把 `recipe_run_id` 改成可选（FK 已允许 NULL），illustration run 只关联 `agent_runs`。

### 7.1 `media.search_library`

```json
{
  "query": "夜晚 便利店 关东煮 蒸汽",
  "limit": 8,
  "tags": ["夜景", "便利店"],
  "orientation": "landscape",
  "min_width": 1200,
  "license_safe_only": false
}
```

返回：

```json
{
  "results": [
    {
      "asset_id": "...",
      "caption": "夜晚便利店门口，手里捧着冒热气的关东煮",
      "tags": ["夜景", "便利店", "热食"],
      "thumb_url": "https://...",
      "width": 1664,
      "height": 928,
      "source_type": "WEB",
      "license_type": "CC_BY",
      "score": 0.84
    }
  ]
}
```

实现：应用侧 jieba 分词写 `caption_tokens`，`tsvector` 关键词召回 + `caption_embedding` 向量召回，RRF 融合；`license_safe_only` 是可选过滤（默认 false，按 workspace 策略处理 UNKNOWN）。中文不能直接依赖 Postgres 默认分词。

### 7.2 `media.search_web`

```json
{
  "query": "night convenience store oden steam",
  "count": 12,
  "orientation": "landscape",
  "min_width": 1200,
  "providers": ["tavily","openverse"]
}
```

返回：

```json
{
  "results": [
    {
      "result_id": "tavily:abc123",
      "image_url": "https://...",
      "thumb_url": "https://...",
      "title": "Convenience store at night",
      "source_domain": "commons.wikimedia.org",
      "source_page_url": "https://...",
      "author": "...",
      "license_type": "CC_BY",
      "license_url": "https://creativecommons.org/licenses/by/4.0/",
      "width": 1920,
      "height": 1080
    }
  ]
}
```

Provider 优先级（按本环境已验证情况）：

1. **Pexels API（已配置 key，已实测可用）**：返回明确 license、作者、原图尺寸、Pexels 页面 URL，最适合自动选中。作为网络图主来源。
2. **Tavily Images（已实测可用）**：现有 `SEARCH_API_KEY` 直接支持 `include_images=true`，返回 `images[]`（`url / title / description`）。作为通用搜索，覆盖广，但多数没有 license 元数据。
3. **Openverse / Wikimedia Commons（授权元数据更完整，但本机网络不可达）**：Openverse 请求超时、Wikimedia API 连接被重置；部署侧需验证网络/代理后再启用。
4. **Bing / SerpAPI**：可选，按需接，解决中文站点覆盖；需要新 key。

Pexels 接入细节：

```text
GET https://api.pexels.com/v1/search
Authorization: {PEXELS_API_KEY}
params: query / per_page / page / orientation / size / locale
```

响应映射：

| Pexels 字段 | media_assets |
|---|---|
| `photos[].id` | `external_id` |
| `photos[].src.large2x` | 下载源（不直接作为展示 URL） |
| `photos[].width/height` | 下载后测量，写入 `width/height` |
| `photos[].url` | `source_page_url` |
| `photos[].photographer` | `author` |
| `photos[].alt` | `caption` 初值 |
| 固定值 | `provider='pexels'`、`license_type='LICENSE_FREE'`、`license_url='https://www.pexels.com/license/'`、`attribution_text='Photo by {photographer} / Pexels'` |

约束：

- Pexels license 允许免费使用，不要求署名，但保留 `attribution_text` 更稳妥；不得转售未修改的原图，不得暗示 Pexels/摄影师背书。
- 下载 `large2x` 或 `original` 后统一重编码、去 EXIF、缩略图，写本地 MinIO。
- 按响应头 `X-Ratelimit-*` 做限流；429 时退避，不重试风暴。
- API key 只放服务端 `.env`，不进前端包、不进文档、不进 Git。

Tavily 实测注意：

- `include_domains` 对 `images[]` 不可靠：即使传了 `unsplash / pexels / pixabay`，仍会返回 `st-note`、`instagram` 等域。必须在服务端对 `images[].url` 做域名过滤。
- Tavily 不返回图片宽高和 license；宽高在下载后测量，license 先按域名映射，再让视觉/LLM 复核。
- 默认屏蔽：`instagram.com`、`lookaside.instagram.com`、`pinterest.*`、`facebook.*`、`xiaohongshu.com`、`weibo.com`、`zhihu.com`、`baidu.com`、`st-note.com` 及图片代理域。
- 通用网页的 `og:image` 可作为补充：Tavily 文本结果 → 抓页面 → 取 `og:image`；授权仍按 `UNKNOWN` 处理。

### 7.3 `media.fetch_remote`

```json
{"url": "https://...", "max_bytes": 10485760}
```

安全要求：

- 只允许 http/https。
- 解析 DNS 后拒绝私网/环回/链路本地/云元数据地址。
- 最多 3 次重定向，每次重新校验。
- `Content-Type` 必须是 `image/jpeg|png|webp`；拒绝 SVG/GIF。
- 最大 10MB；解码失败直接拒绝。
- 去 EXIF；重编码为 JPEG/PNG；生成缩略图。

### 7.4 `media.inspect`

```json
{"asset_id": "..."}  // 或 {"url": "..."}，url 仅内部临时对象
```

返回：

```json
{
  "caption": "夜晚的便利店门口，一只手拿着冒热气的纸杯",
  "tags": ["夜景","便利店","关东煮","蒸汽"],
  "people_count": 0,
  "text_in_image": false,
  "watermark": false,
  "safety": "PASS",
  "orientation": "landscape",
  "suggested_crop": {"x":0.1,"y":0.0,"w":0.8,"h":0.9}
}
```

用视觉模型（已实测 `qwen3.8-max` 支持 `image_url` 输入，返回 `content`；`reasoning_content` 只用于调试，不入库）。建议 `VISION_MODEL=qwen3.8-max`，并限制 `max_tokens` 控制推理成本。视觉模型不可用时降级为 `metadata_only`，只用标题/来源/尺寸排序，并标记「未做视觉复核」。

### 7.5 `media.save`

把已下载/已生成的字节写入 MinIO + `media_assets`：

```json
{
  "temp_key": "...",
  "source_type": "WEB",
  "source_url": "...",
  "source_page_url": "...",
  "license_type": "CC_BY",
  "attribution_text": "..."
}
```

返回 `asset_id`。

### 7.6 `media.generate`

AI 兜底：

```json
{
  "prompt": "cinematic editorial photo, ...",
  "negative_prompt": "...",
  "aspect_ratio": "16:9",
  "seed": null
}
```

返回 `asset_id`。内部流程：调 Qwen-Image → 下载临时图 → 校验 → 入库（`source_type=AI`, `ai_generated=true`）。

### 7.7 `illustration.attach`

```json
{"slot_id": "...", "asset_id": "...", "score": 0.86, "reason": "..."}
```

写 `illustration_candidates`，必要时更新 `selected_candidate_id`。

---

## 8. 图片搜索与版权策略

### 8.1 授权分级

| 等级 | license_type | 能否自动选中 | 处理 |
|---|---|---|---|
| 安全 | `OWNED` / `PUBLIC_DOMAIN` / `CC0` | 是 | 直接用 |
| 安全但需署名 | `CC_BY` / `CC_BY_SA` | 是 | 必须写 attribution |
| 站点免费授权 | `LICENSE_FREE`（Unsplash/Pexels/Pixabay） | 是 | 记录站点 license URL；按站点条款使用 |
| 需人工确认 | `EDITORIAL_USE` | 否 | 展示「编辑用途，需确认」 |
| 未知但允许 | `UNKNOWN` | 是（`ILLUSTRATION_ALLOW_UNKNOWN_LICENSE=true`） | 记录来源域名/页面；导出保留「来源：xxx」 |
| 明确保留权利 | `ALL_RIGHTS_RESERVED` | 否 | 不入候选，除非用户手动上传并确认 |

域名映射（Tavily 结果没有 license 字段，先按域名初判）：

| 域名 | license_type | 自动选中 |
|---|---|---|
| `unsplash.com` / `images.unsplash.com` | `LICENSE_FREE` | 是 |
| `pexels.com` / `images.pexels.com` | `LICENSE_FREE` | 是 |
| `pixabay.com` / `cdn.pixabay.com` | `LICENSE_FREE` | 是 |
| `commons.wikimedia.org` / `upload.wikimedia.org` | 按文件 `extmetadata` 判定；查不到则 `UNKNOWN` | 查到 CC/PD 直接用；UNKNOWN 按开关 |
| 其他域名 | `UNKNOWN` | 是（按配置），但必须记录来源 |

实测补充：Tavily 的 `images[]` 会混入 Instagram、博客、图片代理等域名，即使传了 `include_domains` 也不保证过滤。**域名过滤必须在服务端做，不能交给搜索 API。**

### 8.2 自动选图的三个条件

```text
score >= 0.72
safety_status == PASS
且满足以下任一：
  - license_type in SAFE_AUTO
  - license_type == UNKNOWN 且 ILLUSTRATION_ALLOW_UNKNOWN_LICENSE=true
```

`ALL_RIGHTS_RESERVED` 永远不自动选中。  
未达阈值时槽位保持 `CANDIDATES_READY`，等人确认。

### 8.3 署名

`CC_BY` / `CC_BY_SA` 必须写：

```text
图：{author} / {source_domain} / {license}
```

导出时：

- 公众号：写进 `<figcaption>`，或在文末统一「图片来源」。
- Markdown：写进 `![caption](...)` 后的斜体行，或 `manifest.json`。

### 8.4 网络图源分层

| 层级 | 来源 | 授权 | 自动选中 |
|---|---|---|---|
| A | Pexels、Unsplash / Pixabay API、Wikimedia、Openverse | 明确 | 是 |
| B | Tavily 通用图片搜索 | 多为 `UNKNOWN` | 是（`ILLUSTRATION_ALLOW_UNKNOWN_LICENSE=true` 时自动；必须记录来源） |
| C | Instagram / Pinterest / 微博 / 小红书 / 图片代理 | 不可用 | 否 |

Agent 搜网顺序：**A → B**。A 没有结果才用 B。  
按当前配置，B 的 `UNKNOWN` 图也可以自动挂，但会记录 `source_domain/source_page_url`，导出时保留「来源：xxx」。`ALL_RIGHTS_RESERVED` 仍然不自动挂。

### 8.5 不允许的图

- 社交媒体截图、带明显水印的图。
- 新闻社图片（除非有明确授权）。
- 含可识别人脸的人物特写（除非是公开人物且有编辑用途授权）。
- 含品牌 logo、政治符号、暴力血腥、未成年人。
- 图中带大段文字（公众号会显得脏，且可能是错误信息）。

---

### 8.6 本地存储策略

- 素材库唯一存储：本部署的 MinIO（`S3_BUCKET`），不接外部图床/云相册。
- Pexels/Tavily 的 `source_url` 只作溯源字段，前端不直接加载，导出也不引用。
- 前端预览用 `presign_get` 生成的本地对象 URL。
- 导出 ZIP 从 MinIO 读字节，写入 `images/`；公众号上传也从本地文件走。
- `MEDIA_LOCAL_ONLY=true` 作为硬开关：为 true 时，任何 provider 返回的远程 URL 都必须先下载入库，禁止把远程 URL 直接写进 `illustration_candidates`。
- 对象 key 采用内容寻址，天然去重：

```text
media/{workspace_id}/{sha256[:2]}/{sha256}.jpg
media/{workspace_id}/thumbs/{sha256[:2]}/{sha256}.jpg
```

- 备份就是 MinIO 数据目录/桶的备份；不引入云同步、不引入第三方图床。

## 9. AI 生图兜底

### 9.1 触发条件

满足任一：

- 素材库无 `score >= 0.78` 的候选。
- 网络搜索无 `score >= 0.72` 且授权安全的候选。
- 槽位需要「不存在的具体画面」（如「冷掉的五花肉被倒进垃圾桶」）。
- 需要统一风格，但网络图风格差异过大。

### 9.2 不触发的情况

- 素材库已有高度匹配图。
- 网络有 CC0/CC_BY 且构图合适。
- 槽位是数据图（走确定性模板，不走 AI）。
- 用户设置 `source_preference=NO_AI`。

### 9.3 生图约束

- 默认 `qwen-image-3.0-pro`，1664×928。
- 每槽最多 2 次生成；失败不无限重试。
- prompt 由「风格模板 + visual_brief」拼装，不直接把正文塞进去。
- 生成图 `ai_generated=true`，导出可标注「AI 生成插图」。
- 生成后同样走 `media.inspect` 复核；不合格不入候选。

### 9.4 为什么 AI 不是主力

- 成本：每张都是一次付费调用；网络图和库内图边际成本接近 0。
- 真实性：文章是生活观察，真实照片比生成图更有说服力。
- 风险：生成图容易「太完美」，和文章里的疲惫感相反。
- 一致性：AI 图需要额外调风格；网络图选得好，反而更自然。

---

## 10. 视觉理解与排序

### 10.1 为什么要视觉模型

只看标题/alt 文本会选错：

- 标题写「健身房」，图却是瑜伽馆。
- 标题写「夜晚便利店」，图却是白天。
- 图里有一大段英文文字/水印，文本元数据看不出来。

### 10.2 排序信号

| 信号 | 权重 | 来源 |
|---|---:|---|
| 与槽位 brief 的语义相关 | 0.35 | 视觉 caption + LLM 判断 |
| 构图/比例适配 | 0.20 | 宽高、主体位置、留白 |
| 授权安全 | 0.20 | license 字段 |
| 画质/分辨率 | 0.10 | 宽高、模糊检测 |
| 风格一致 | 0.10 | 色调/写实度 |
| 来源可信 | 0.05 | 站点/作者 |

最终由 LLM 给 `score` 和 `reason`，不是纯公式。

### 10.3 视觉模型不可用时的降级

- 用 caption/tags/标题/来源做文本排序。
- 标记 `inspection=metadata_only`。
- 自动选中阈值提高到 0.85，减少误选。
- 前端提示「未做视觉复核，建议人工确认」。

---

## 11. API 设计

### 11.1 一键配图

```http
POST /contents/{content_id}/illustrations/run
```

```json
{
  "version_number": 3,
  "max_inline": 3,
  "style_key": "editorial_film",
  "source_preference": "AUTO",
  "auto_attach": true
}
```

响应 `202`：`{"task_id": "...", "run_id": "..."}`

### 11.2 读取配图

```http
GET /contents/{content_id}/illustrations?version_number=3
```

响应含：

- slots（锚点、brief、查询词、状态）。
- candidates（asset、source_type、score、reason、license、thumb_url）。
- `agent_trace`：每一步 tool call 的摘要（可选）。

### 11.3 单槽重跑

```http
POST /illustration-slots/{slot_id}/rerun
```

```json
{"instruction": "不要太像图库，找更生活化、略暗的图", "source_preference": "NO_AI"}
```

### 11.4 选中/拒绝

```http
POST /illustration-candidates/{candidate_id}/select
POST /illustration-candidates/{candidate_id}/reject
```

### 11.5 修改槽位

```http
PATCH /illustration-slots/{slot_id}
```

可改：锚点、brief、查询词、比例、`source_preference`、`status=SKIPPED`。

### 11.6 素材库

```http
GET  /media?query=&source_type=&license_type=&tags=&limit=
POST /media/upload/presign
POST /media/upload/commit
POST /media/{id}/reindex
DELETE /media/{id}
```

### 11.7 导出

```http
GET /contents/{content_id}/export?format=markdown&with_images=1
GET /contents/{content_id}/export?format=wechat&with_images=1
```

ZIP 内容：

```text
article.md / article.html
images/
  cover.jpg
  inline-01.jpg
manifest.json   # 每张图的来源、授权、署名、锚点
```

---

## 12. 前端方案

### 12.1 入口

1. **Workbench 成稿区**：`PASSED/READY` 后出现「配图」按钮。
2. **资产库详情**：增加「配图」tab。
3. **资产库 → 图片素材**：素材库管理页。

### 12.2 配图抽屉

```text
┌──────────────────────────────────────────────────────────────┐
│ 配图   [一键自动配图] [只看未配] [导出]                       │
├──────────────────────────────┬───────────────────────────────┤
│ 正文段落                      │ 封面                           │
│ ① 周末去超市…                │ [库] [网] [AI]  缩略图 缩略图   │
│ ② 但我最近很少做饭…           │ 授权：CC BY · 来源：Wikimedia  │
│   ┌──────────────────────┐   │ [换一张] [为什么选这张]         │
│   │ 已选图 · 来自素材库    │   │                               │
│   └──────────────────────┘   │ 内文 1（第 2 段后）            │
│ ③ 数据不会撒谎…               │ 候选：库 3 / 网 5 / AI 0       │
│                              │ [生成/搜索] [换一批]           │
└──────────────────────────────┴───────────────────────────────┘
```

### 12.3 来源标记

| 标记 | 含义 | 颜色 |
|---|---|---|
| 库 | 用户素材库 | 绿色 |
| 网 | 网络图片 | 蓝色 |
| AI | 生成图 | 紫色 |
| 需确认 | 授权不明/编辑用途 | 黄色 |

### 12.4 Agent 过程可见

每个槽位可展开：

```text
1. 搜索素材库「夜晚 便利店 关东煮」→ 3 条
2. 搜索网络「night convenience store oden」→ 12 条
3. 视觉复核 6 条 → 2 条合适
4. 选择 Wikimedia CC BY 图 → 0.86
5. 未触发 AI 生图
```

这不是给用户看技术细节，而是让「为什么选这张」可解释、可追责。

---

## 13. 导出与署名

### 13.1 渲染期插入

`export_service.py`：

- `ExportAsset` 增加 `illustrations`。
- 按 `content/segments.split(body)` 得到段落，渲染后在锚点段后插入 `<figure>`。
- 无配图时输出与旧版逐字节一致。

### 13.2 图注与署名

```html
<figure style="margin:22px 0;text-align:center;">
  <img src="images/inline-01.jpg" alt="..." style="max-width:100%;height:auto;border-radius:4px;">
  <figcaption style="margin-top:8px;font-size:13px;color:#888;">
    夜晚便利店门口，手里的关东煮还热着。<br>
    图：Jane Doe / Wikimedia Commons / CC BY 4.0
  </figcaption>
</figure>
```

### 13.3 公众号

首期：导出 ZIP，用户在公众号编辑器按位置上传图片。  
P2：接微信 `uploadimg` / `add_material`，拿到微信 CDN URL 后替换 HTML。  
不做长期外链，微信会屏蔽/失效。

---

## 14. 安全与合规

### 14.1 SSRF

`media.fetch_remote` 必须：

- 只允许 http/https。
- DNS 解析后拒绝 `127.0.0.0/8`、`10/8`、`172.16/12`、`192.168/16`、`169.254/16`、`::1`、fc00::/7。
- 重定向每次重新校验。
- 禁止 `file://`、`gopher://`、`data:`。

### 14.2 文件安全

- 只接受 JPEG/PNG/WebP。
- 拒绝 SVG（XSS）、GIF（动图/炸弹）。
- 最大 10MB，最大 8000×8000。
- 解码失败/像素炸弹直接拒绝。
- 去 EXIF（GPS/设备信息）。
- 重编码，不保留原始字节。

### 14.3 内容安全

- 视觉模型检查：人脸、未成年人、暴力、血腥、政治符号、品牌 logo。
- 水印/文字检测：大段文字、明显水印不自动选。
- AI 图标注：`ai_generated=true`，导出可选角标。
- 版权不明图：只能作为候选，不能自动选中。

### 14.4 审计

`asset_events` 增加：

```text
ILLUSTRATION_PLANNED
MEDIA_SEARCHED
MEDIA_DOWNLOADED
MEDIA_SAVED
ILLUSTRATION_GENERATED
ILLUSTRATION_SELECTED
ILLUSTRATION_STALE
ILLUSTRATION_EXPORTED
```

`tool_calls` 记录每次搜索/下载/生成/检查的输入、输出、耗时、费用。

---

## 15. 成本与性能

### 15.1 典型一篇

| 步骤 | 次数 | 成本 |
|---|---:|---|
| 拆槽位 LLM | 1 | 很低 |
| 库搜索 | 4 | 0 |
| 网络搜索 | 4 | 搜索 API 配额 |
| 视觉复核 | 12~20 张 | 视觉模型 token |
| 网络下载/入库 | 4~8 张 | 存储很小 |
| AI 生图 | 0~2 张 | 仅在兜底时 |

对比 v1「4 槽 × 2 张 = 8 张全 AI」，v2 的 AI 成本通常降到 0~2 张。

### 15.2 延迟

- 拆槽位：5~15s。
- 单槽：库搜索 <1s；网络搜索 2~5s；下载 1~3s；视觉复核 2~5s/张。
- 单槽总耗时：10~30s；4 槽并行 2 路：约 30~60s。
- AI 兜底：+40s/张。

### 15.3 并发

- `illustration_max_slots=5`。
- `media_max_concurrency=4`（搜索/下载）。
- `vision_max_concurrency=3`。
- `image_max_concurrency=2`（AI 兜底）。

---

## 16. 实施计划

### Phase 0：素材库 + 网络搜图（3 人日）

- 迁移 `0071_media_assets_and_illustrations`：三张表 + RLS。
- 上传（presign/commit）+ 缩略图 + sha256/pHash。
- `media.search_library`（关键词 + tags；向量可后置）。
- `media.search_web`（Pexels 主，Tavily 补充，Openverse 可选）。
- `media.fetch_remote` + 安全校验 + 本地 MinIO 入库。
- `illustrate_content` 拆槽位 + `illustrate_slot` 基础决策（LLM 选库/网）。
- 配图抽屉 + 来源标记 + 授权标记。
- 验收：不接 AI 生图，也能完成 4 张配图；每张都有来源和授权。

### Phase 1：视觉复核 + AI 兜底（2 人日）

- `media.inspect`（视觉模型）。
- 候选排序 + `score/reason`。
- `media.generate`（Qwen-Image）。
- `auto_attach` 阈值 + 人工确认。
- 验收：网络无合适图时，AI 兜底；自动选中只发生在授权安全且 score 达标时。

### Phase 2：版本漂移 + 导出（1~2 人日）

- `STALE` 检测 + remap。
- `render_wechat_html` 按锚点插入。
- Markdown/HTML ZIP + `manifest.json` + attribution。
- 验收：改版后内文图 stale；导出位置正确；署名完整。

### Phase 3：语义库 + 风格 + 微信（2 人日）

- caption embedding + 向量召回。
- 风格 preset（纪实/黑白/插画）。
- 微信素材库上传（可选）。
- 验收：库内搜「夜晚 热食 蒸汽」能召回语义相近图；同篇风格一致。

---

## 17. 测试与验收

### 17.1 后端

- 锚点校验：越界/hash 不符/同段重复 → 拒绝。
- 授权：`CC_BY` 缺 attribution → 拒绝；`ALL_RIGHTS_RESERVED` → 拒绝；`UNKNOWN` 在开关打开时可自动选中，但必须写 `source_domain/source_page_url`。
- 下载：私网 URL、SVG、超大文件、伪图片 → 拒绝。
- 去重：同 sha256 不重复入库；pHash 近似提示。
- AI 兜底：素材库/网络都失败才触发；最多 2 次。
- 导出：无图输出不变；有图插在正确段后；stale 跳过。

### 17.2 验收指标

| 指标 | 目标 |
|---|---:|
| 配图来源占比（库+网） | ≥ 70% |
| AI 生图占比 | ≤ 30% |
| 每张图有 source/license | 100% |
| 授权不明图记录来源 | 100% |
| 素材库远程 URL 直挂 | 0 |
| 锚点错位 | 0 |
| 单篇配图完成时间 p95 | ≤ 90s（不含 AI 兜底） |
| 导出含图成功率 | ≥ 99% |

---

## 18. 待决策

已确认：

1. **图片搜索 provider**：Pexels 已配置 key 并实测可用，作为网络图主来源；Tavily 作为通用补充；Openverse/Wikimedia 部署侧再验。
2. **授权策略**：允许 `UNKNOWN` 自动挂载（`ILLUSTRATION_ALLOW_UNKNOWN_LICENSE=true`）；`ALL_RIGHTS_RESERVED` 仍阻止。
3. **存储策略**：素材库只存本地 MinIO，`MEDIA_LOCAL_ONLY=true`。
4. **视觉模型**：`qwen3.8-max` 已确认可读图；`VISION_MODEL=qwen3.8-max`。

还需确认：

5. **自动挂图阈值**：建议 `score >= 0.72` + `safety=PASS`；未达阈值只给候选。
6. **公众号直发**：建议首期不做，导出 ZIP + 手动上传。

---

## 附：当前成稿的默认配图策略

《长期主义的陷阱：肌肉记忆下的表演》6 段，默认 1 封面 + 3 内文：

| 槽位 | 锚点 | 画面 | 首选来源 |
|---|---|---|---|
| `cover` | 无 | 夜里小厨房，旧锅五花肉冒热气，暖光暗部 | 网络（生活摄影/CC）→ AI 兜底 |
| `inline_01` | 第 1 段后 | 卷起的瑜伽垫、落灰哑铃、停在第一章的书 | 素材库 → 网络 → AI |
| `inline_02` | 第 2 段后 | 12.4% / 34% / 73% 数据卡 | 确定性模板（非图片搜索） |
| `inline_03` | 第 5 段后 | 深夜便利店，关东煮热气，冷蓝街面 | 网络（便利店/热食）→ AI 兜底 |

视觉线：

```text
真实的暖（锅里） → 表演的冷（房间） → 冷血的数据 → 微小的暖（关东煮）
```

这个例子里，AI 最多兜底 1 张（通常是封面或末段），其余应来自素材库/网络。



