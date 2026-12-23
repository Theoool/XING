# 一键追爆款（chase_viral）实验设计

> 状态：实验（分支 `codex/chase-viral`）
> 范围：先把**后端闭环**跑通——提交线索 → 拆解 → 出角度 → 出成稿；链接抓取、
> 自动发布、效果回流留到后续迭代。

## 1. 用户旅程

```text
粘贴爆款（标题 + 正文/摘要 + 指标，可选链接）
        │  POST /viral-reports           ← 用户只点一次
        ▼
[analyze_viral]  确定性算分 + viral.deconstruct → 基因卡
        │  report.status: QUEUED → ANALYZING
        ▼
[viral_angles]   viral.angle → 3 个差异化角度（depends_on analyze）
        │  report.status: ANALYZING → ANGLING → ANGLES_READY
        │  auto_generate 时按推荐角度自动排 generate_viral_draft（depends_on angles）
        ▼
[generate_viral_draft]  viral.draft
        │  report.status: GENERATING → DRAFT_READY
        ▼
contents(DRAFT) + content_versions(v1)   ← 进入现有资产库 / 编辑流 / 审核 / 发布
```

三个任务、三个 Recipe：一个任务只跑一个 Recipe（`agent_runs(task_id, attempt)` 唯一约束），
每段可独立重试、独立计成本。

用户可以接受推荐角度直接拿成稿，也可以 `POST /viral-reports/{id}/generate`
指定另一个角度重出一篇（每篇成稿都是独立资产，由 `report.content_id` 指向最新一篇）。

## 2. 与已有积木的关系

| 已有 | 复用方式 |
| --- | --- |
| `tasks` + `depends_on` 触发器 | 两段式任务链，租约/重试/幂等全部走既有队列，不新建调度器 |
| `recipes` / `recipe_versions` / `run_recipe` | 新增 `viral.deconstruct`、`viral.angle`、`viral.draft` 三个内置配方，审计与成本走 `recipe_runs` |
| `contents` / `content_versions` | 成稿直接落成 `ARTICLE` 草稿，后续编辑、去 AI 味、多变体、审核、发布无需额外适配 |
| 资产事件 | 写入 `asset_events(event_type=VIRAL_DRAFT_CREATED)` |
| RLS / worker scoped 角色 | 新表按 `workspace_id` 建同款策略与授权 |

**本次不做（非目标）**：封面图、评论抓取、自动发布、发布后数据回流学习、需要登录态
的页面抓取（抖音/小红书登录墙后的内容、公众号阅读量等）。链接抓取见 §2.1：抓不到时
退回手工粘贴（失败信息明确提示原因）。

## 2.1 真实爆款链接抓取（`xing/viral/fetcher.py`）

`POST /viral-reports/fetch-link` 与「只给 `source_url` 的 `POST /viral-reports`」都走
`fetch_viral_link(url)`：**SSRF 安全抓取 → HTML 解码 → 平台适配/通用抽取 → 归一化**。

| 环节 | 做法 |
| --- | --- |
| URL 校验 | 只允许 http/https、无 userinfo、长度 ≤ 2000；无协议时自动补 `https://` |
| SSRF 防护 | 复用 RSS 抓取器同款 pinned-IP：DNS 解析后逐个地址校验 `is_global`，任一私网/回环/链路本地/保留地址即拒绝（`VIRAL_URL_UNSAFE`）；请求固定到已校验 IP 并保留 `Host` + TLS `sni_hostname`；重定向最多 5 跳且**逐跳重新校验** |
| 抓取限制 | 超时 12s、流式读取上限 10MB、只接受 html/text 类型；401/403/429 归为 `VIRAL_FETCH_BLOCKED`（需登录/拒绝抓取） |
| 平台适配 | 小红书 `window.__INITIAL_STATE__`（noteDetailMap → title/desc/作者/点赞/收藏/评论/分享/时间）；B 站 `__INITIAL_STATE__.videoData`（标题/简介/UP 主/播放/点赞/投币外的评论/分享/收藏/发布时间）；公众号 `#js_content` + `#activity-name` + `#js_name` + `ct` 时间戳 |
| 通用抽取 | trafilatura 正文 + 元数据，兜底 og/twitter meta、`<title>`、`h1`、`author`、`article:published_time` |
| 归一化 | 互动数字支持 `1.2万 / 10万+ / 3.4k`；`published_at` 可算时写 `metrics.age_hours`；`confidence`：HIGH=有指标且正文≥50 字，MEDIUM=有其一，LOW=信息少；`warnings` 列出缺失项（无指标/无发布时间/未取到标题/适配未命中） |

失败码：`VIRAL_URL_INVALID`（格式/协议/域名）、`VIRAL_URL_UNSAFE`（内网/回环）、
`VIRAL_FETCH_BLOCKED`（登录/风控/拒绝）、`VIRAL_FETCH_EMPTY`（正文抽取为空，提示手动粘贴）、
`VIRAL_FETCH_FAILED`（超时/网络/过大/非网页）。API 统一转成 422 problem+json。

已知边界：小红书/抖音等强反爬页面在无 Cookie 时经常只返回登录页或验证码，此时
`VIRAL_FETCH_EMPTY` → 前端保留「手动粘贴正文」的路径；公众号阅读量、作者粉丝数不在
静态 HTML 里（指标缺省 → 爆款分 `UNSCORED`，仍可正常拆解与出稿）。

## 2.2 视频第一步：本地上传 + 字幕提取 + 视频结构卡（`xing/viral/transcribe.py`）

本地视频不依赖平台抓取：上传 mp4/mov/webm（或 mp3/m4a/wav）→ 字幕 → 结构卡 → 汇入原有链。

```text
POST /viral-reports/videos (multipart file + title?/platform?/instruction?)
  → MinIO 存原文件（viral-video/{ws}/{uuid}.{ext}）
  → [transcribe_viral_video]  PyAV 解 16k mono → faster-whisper → transcript + video_stats
  → [viral_video_structure]   viral.video_deconstruct → 视频结构卡（beats 带时间）
  → [analyze_viral]           viral.deconstruct v2（带 transcript + video_structure）→ …
```

- **字幕**：`xing/viral/transcribe.py` 用 PyAV 解码（不依赖系统 ffmpeg；绕开 faster-whisper
  内置 `decode_audio` 与 PyAV 19 的参数不兼容），`faster-whisper` 本地推理，进程内按
  (model, device, compute_type) 缓存模型；`settings.viral_asr_provider=stub` 给无模型环境
  固定字幕。默认 `viral_asr_model=small`、`viral_asr_device=cpu`、`viral_asr_compute_type=int8`、
  `viral_asr_language=auto`；国内可设 `VIRAL_ASR_HF_ENDPOINT=https://hf-mirror.com`。
  ASR 失败码：`VIRAL_ASR_UNAVAILABLE` / `VIRAL_ASR_NO_AUDIO` / `VIRAL_ASR_EMPTY` / `VIRAL_ASR_FAILED`。
- **统计**：`compute_video_stats` 给时长、段数、字数、语速（字/秒）、最长停顿、首句——确定性、免费。
- **结构卡**：新内置配方 `viral.video_deconstruct`，输入逐行转写稿 `[0.0-2.5s] 台词` + stats，
  输出 `thesis / hook{type,first_sentence,why_it_works} / beats[3..10]{start_s,end_s,role,summary,quote} /
  pacing_note / emotion_arc / retention_devices / transferable_templates / cta /
  non_replicable_factors / risks`。
- **接回主链**：`viral.deconstruct` 升到 v2（input schema 增加可选 `transcript` 与 `video_structure`），
  `analyze_viral` 对 VIDEO 报告自动带上它们；后续 angles/draft 不变。
- **限制**：上传上限 `viral_video_max_mb=200`；转写最长 `viral_video_max_seconds=900`（截断）；
  转写成功后删除 MinIO 原文件（保留 `media_key` 记录但对象不再存在；重跑靠 `transcript` 已存在短路）。
- **不在本步**：平台链接下载（yt-dlp / browser-worker）、画面字幕 OCR、关键帧 VLM、说话人分离。

## 3. 状态机

`viral_reports.status` 的持久值（handler 推进）：

| 值 | 含义 | 谁写入 |
| --- | --- | --- |
| `QUEUED` | 已创建，等待首个任务（文本=analyze；视频=transcribe） | 创建/上传接口 |
| `TRANSCRIBING` | `transcribe_viral_video` 正在跑；完成后结构任务在排队 | transcribe handler |
| `STRUCTURING` | `viral_video_structure` 正在跑；完成后 analyze 任务在排队 | structure handler |
| `ANALYZING` | `analyze_viral` 正在跑（算分 + `viral.deconstruct`）；拆解完成后角度任务在排队 | analyze handler |
| `ANGLING` | `viral_angles` 正在跑（`viral.angle`） | angles handler 开始 |
| `ANGLES_READY` | 基因卡与 3 个角度已就绪；auto_generate 时草稿任务已排队 | angles handler 成功 |
| `GENERATING` | `generate_viral_draft` 正在跑 | draft handler 开始 |
| `DRAFT_READY` | 成稿已写入 `contents` | draft handler 成功 |
| `FAILED` | 读模型派生：关联任务终态为 FAILED/CANCELLED | 不落库，读取时由任务态推导 |

读模型 `_effective_status()` 按阶段检查关联任务（`video_task_id` / `structure_task_id` /
`analyze_task_id` / `angles_task_id` / `draft_task_id`）：任一当前阶段任务为 FAILED/CANCELLED →
对外返回 `FAILED`，`error` 取任务错误并标注 `stage=transcribe|structure|analyze|angles|draft`。
重试通过 `POST .../generate` 或既有 `POST /tasks/{id}/retry` 进行。

## 4. 数据表 `viral_reports`

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | uuid PK | `uuidv7()` |
| `workspace_id` / `created_by` | uuid | 租户与发起人 |
| `status` | text | 见上表，CHECK 约束 |
| `platform` | text | 平台标识（xiaohongshu / douyin / wechat / generic …，自由文本） |
| `source_url` | text? | 原爆款链接（仅溯源） |
| `title` / `body` / `author` | text | 爆款内容快照 |
| `metrics` | jsonb | `{likes, comments, shares, saves, views, followers, age_hours}` |
| `viral_score` | double? | 0–100 确定性爆款分 |
| `score_breakdown` | jsonb | 各分项、缺失项、置信度、tier、`signals`（标题/正文启发式信号） |
| `gene_card` | jsonb? | `viral.deconstruct` 输出（爆款基因卡） |
| `angles` | jsonb? | `viral.angle` 输出：恰好 3 个候选角度 |
| `recommended_angle_id` / `selected_angle_id` | text? | 推荐 / 当前选定角度 |
| `auto_generate` | bool | 创建时默认 true：分析完自动出稿（"一键"） |
| `instruction` / `target_chars` | text? / int? | 透传给生成配方 |
| `content_id` | uuid? | 最新成稿（FK contents, SET NULL） |
| `analyze_task_id` / `angles_task_id` / `draft_task_id` | uuid? | 三段关联任务（FK tasks, SET NULL） |
| `video_task_id` / `structure_task_id` | uuid? | 视频前两段任务（FK tasks, SET NULL） |
| `media_kind` | text | `TEXT`（默认）/ `VIDEO` |
| `media_key` / `media_mime` / `media_size` / `media_duration_ms` | text? / text? / bigint? / int? | 上传原文件与时长（转写成功后对象被删除） |
| `transcript` | jsonb? | `{language, provider, duration_ms, text, segments:[{start_ms,end_ms,text}]}` |
| `video_stats` | jsonb? | 时长/段数/字数/语速/最长停顿/首句等确定性统计 |
| `video_structure` | jsonb? | `viral.video_deconstruct` 的视频结构卡 |
| `error` | jsonb? | handler 级错误（可选） |
| `created_at` / `updated_at` | timestamptz | `set_updated_at` 触发器维护 |

RLS：`viral_reports_workspace_policy`（成员可读写当前工作区）+ 
`viral_reports_worker_scoped_access`（`xing_worker_scoped` 仅当前工作区）。
授权：`xing_app` / `xing_worker` / `xing_worker_scoped` 均 SELECT/INSERT/UPDATE/DELETE。

## 5. 爆款判定（确定性，纯函数 `xing.viral.scoring`）

```
engagement = likes + 2*comments + 3*shares + 2*saves
             （四项全缺但给了 views 时：engagement = views * 0.02）

reach    = 100 * log10(1 + engagement) / 6            # 100 万加权互动 = 100
velocity = 100 * log10(1 + engagement / age_hours) / 5 # 10 万/小时 = 100
anomaly  = 100 * (engagement / followers) / 5          # 互动达粉丝 5 倍 = 100

score = 100 * Σ(wᵢ·componentᵢ) / Σwᵢ   w = (0.45, 0.35, 0.20)，只对可用项重新归一化
```

- 没有任何互动指标 → `score=0, tier=UNSCORED, confidence=NONE`（不假装算过）；
- tier：`S ≥ 80`、`A ≥ 60`、`B ≥ 40`、`C < 40`；
- confidence：三个分项全有=HIGH，两个=MEDIUM，一个=LOW；
- `signals`：标题字数/是否数字/是否问句、正文段数、平均段长、问句数、是否含 emoji。
  这些只做展示与后续评测特征，不参与打分。

## 6. 配方（全局内置，recipes/recipe_versions）

| key | 输入 | 输出（JSON schema 强校验） | 预算 |
| --- | --- | --- | --- |
| `viral.deconstruct` | platform, title, body, author?, metrics?, instruction? | 基因卡：`thesis`、`hook{type,pattern,why_it_works}`、`structure[3..8]`、`emotion_triggers`、`stance`、`audience_tension`、`evidence_types`、`transferable_patterns`、`non_replicable_factors`、`risks` | 1 步模型，max_cost 0.6，max_output_tokens 4000 |
| `viral.angle` | platform, source_title, gene_card, goal?, instruction? | `angles[3]{id,title,angle,hook,why_it_fits,differentiation,evidence_needed,risk_level,similarity_risk,score,recommended}` + `recommended_angle_id` | 1 步模型，max_cost 0.6，max_output_tokens 4000 |
| `viral.draft` | platform, gene_card, angle, source_title, source_excerpt?, target_chars?, instruction? | `title`、`hook`、`body`、`structure[]`、`originality_check{rewritten_not_copied,new_angle_added,no_fabricated_facts}` | 1 步模型，max_cost 0.9，max_output_tokens 6000 |

stub provider 直接按 `output_schema` 合成响应，保证 `LLM_PROVIDER=stub` 下整条链也能通过 schema 校验。
`viral.angle` 的 3 个角度由 `xing.viral.angles.normalize_angles()` 再做一次确定性整理：
id 去重、`recommended` 与 `recommended_angle_id` 对齐、缺失推荐时回退到最高分。

## 7. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/workspaces/{ws}/viral-reports/fetch-link` | 读取爆款链接（不落库）：返回可编辑的标题/正文/作者/指标/置信度/warnings |
| `POST` | `/api/v1/workspaces/{ws}/viral-reports/videos` | 上传本地视频（multipart：`file` + 可选 `title`/`platform`/`instruction`）→ 201 `ViralReportOut`；排 `transcribe_viral_video` |
| `POST` | `/api/v1/workspaces/{ws}/viral-reports` | 一键追爆款：`title+body` 或 `source_url` 至少给一组（只给链接时先抓取）；创建报告 + 排 `analyze_viral` → 201 `ViralReportOut` |
| `GET` | `/api/v1/workspaces/{ws}/viral-reports` | 最近 50 条摘要（`ViralReportSummary[]`） |
| `GET` | `/api/v1/workspaces/{ws}/viral-reports/{id}` | 详情：状态、算分、基因卡、3 个角度、成稿 id、任务 id |
| `POST` | `/api/v1/workspaces/{ws}/viral-reports/{id}/generate` | 指定/重申角度排草稿任务（幂等；失败任务可重新排队）→ 202 |

权限：写接口要求 `Perm.CONTENT_WRITE`（EDITOR+），读接口要求工作区成员。

## 8. 前端入口（实验版）

- 路由 `/viral`（`desktop/src/views/ViralView.vue`），侧栏「追爆款」；
- `desktop/src/api/viral.ts`：`fetchViralLink` / `createViralReport` / `listViralReports` /
  `getViralReport` / `generateViralDraft`，演示模式返回内置样例；
- 页面左侧有两种输入方式：**链接 / 文本**（粘贴链接 →「读取链接」自动填充，或直接贴标题正文）
  与 **上传视频**（选择本地 mp4/mov/webm/音频 + 可选标题/平台 →「上传并追爆款」）；
- 视频报告在结果区多出两块（`components/viral/ViralVideoPanel.vue`）：**视频字幕时间轴**
  （每段起止时间 + 文本）与**视频结构卡**（钩子 / 节拍时间轴 / 节奏 / 留人手法 / 可迁移模板 / 风险）；
  右侧展示状态、爆款分与 tier、爆款基因卡、3 个角度（推荐角标 / 风险 / 同质 / 需要的材料）与
  「最近追过」；轮询 `GET /viral-reports/{id}`（1.8s 一次，6 分钟上限），
  `DRAFT_READY` 时给「打开成稿」跳 `/library/{content_id}`；
- 结果区拆成 `desktop/src/components/viral/ViralReportPanel.vue`，保证单文件不超过体量 ratchet。

## 9. 幂等、重试与失败

- 分析任务 `dedup_key = viral:{report_id}:analyze`；角度任务 `viral:{report_id}:angles`；
  草稿任务 `viral:{report_id}:draft:{angle_id}`；视频字幕 `viral:{report_id}:video`；
  视频结构 `viral:{report_id}:structure`；失败后重新排队追加 `:{旧任务id}` 避免撞旧键。
- 视频转写已完成（`transcript` 存在且有 `structure_task_id`）时重跑 `transcribe_viral_video` 直接复用，
  不再下载/转写（原对象此时已删除）。
- 草稿 handler 先按 `contents.source_task_id == task.id` 查已落库成稿，命中直接返回（租约回收重跑不会出两篇）。
- `content_versions.source_task_id` 唯一索引与 `contents_source_task` 唯一索引提供数据库级兜底。
- 模型输出不合 schema 时由 Recipe runtime 做一次 repair，仍失败则 RecipeOutputInvalid（NonRetryable）。

## 10. 验收指标（实验阶段）

- 功能：stub 与假模型两条链路都能从创建走到 `DRAFT_READY`，`contents` 出现对应 `ARTICLE` 草稿。
- 质量：`viral.deconstruct` 基因卡字段齐全；3 个角度与源文角度相似度人工抽检；成稿原文连续重合 ≤ 12 字。
- 效率：单次创建到成稿的模型调用 = 3 次（拆解 / 角度 / 成稿）；用户点击 = 1 次。
- 视频：上传 mp4 → `TRANSCRIBING` → `STRUCTURING` → `ANALYZING` → … → `DRAFT_READY`；
  transcript 至少 1 段、`video_stats.duration_s > 0`、video_structure 至少 3 个 beats（测试用假 ASR + 假模型覆盖）。
- 安全：跨租户读 `viral_reports` 返回空；非 EDITOR 写接口 403；上传仅接受音视频扩展名/MIME 且受
  `viral_video_max_mb` 限制。
