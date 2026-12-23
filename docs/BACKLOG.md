# 未作事项

> 本文件只记录尚未实现的事项摘要，不展开完整方案。  
> 更新时间：2026-12-24

## P1

### RSS 数据保留与时间窗口

- **现状**：`external_events` 目前全量保留，约 2,000 条/天；当前 18,787 行，表 34 MB、索引 105 MB，其中 `idx_external_events_search` 约 76 MB，且现有事件查询未使用 `search_vector`。
- **提案**：热库只保留最近 7 天；7 天以上归档到 MinIO / Parquet，主库只留每日统计与故事摘要。
- **不能裸删**：`lead_verdicts`、`topic_events`、`opinion_stances`、`claim_evidence`、`evidence_spans` 等外键是 `CASCADE`，直接删事件会丢选题证据。
- **保护范围**：被选题、调研、观点、证据链引用的事件，以及 `SAVED / RESEARCHING / TOPIC` 的线索，必须保留或转入 `pinned_events`。
- **下一步**：先归档 → 分批清理 → 数据量上来后按周分区并 `DETACH PARTITION`。
- **状态**：未实现，仅有方案。

---

## 2026-12-24 · 选题账本 / 评论采集 / 作者正文 的余项

> 主线已落地（见 `TOPIC_DECISION_SYSTEM.md`、`COMMENT_COLLECTION.md`、`AUTHOR_CONTENT_ACQUISITION.md`）；
> 下面是明说「还没做」的部分，按优先级排列。

### 1. 存量作品正文 backfill（P1）

- **现状**：新同步的公众号文章会自动排 `fetch_author_body`；抖音视频要作者开了 `collect_transcripts` 才会自动排 `transcribe_author_work`。**存量**作品（如 dev 库已有 42 条）不会自动补，只能手动点「抓正文 / 转写口播稿」或再点一次「立即同步」。
- **提案**：`scripts/db/backfill_author_bodies.py`（按平台/时间窗批量入队，带 `--dry-run`）。

### 2. 转写配额（P1）

- **现状**：只有「每次作者同步 ≤2 条新视频」（`MAX_TRANSCRIBE_PER_SYNC`）。
- **提案**：按作者 / 按周的硬配额 + 失败退避，避免一个高频作者把 CPU 打满。

### 3. 选题素材直达（P2）

- **现状**：作者正文 → 知识库（`body/to-knowledge`）→ 在选题证据清单里挂到选题（`topic_knowledge`）→ 可检索、可引用。
- **提案**：作者作品卡 / 正文面板上直接「据此建选题卡」（预填 `origin=TRIGGER` + `question_id`），以及「缺口 → 建卡」的快捷入口。

### 4. 系列（series）对象（P2）

- **现状**：一个系列 = 内容支柱（`ip_content_pillars`）+ 一组常青 `audience_questions` + `ASSET` 母题卡 的近似；没有独立 `series` 实体；新建选题卡弹窗里也没有「栏目（pillar）」下拉（`pillar_id` API 支持）。
- **提案**：`series` 表 + 卡/问题的 series 归属 + 排期日历；新建卡加 pillar 选择器。

### 5. 叙事决策层 / IP 叙事卡 / 评分（v3–v4，原 TOPIC_DECISION_SYSTEM 规划）

- `topics.brief.narrative` 的 2–3 个叙事骨架 + 多样性配额（`plan_narrative` 任务）；`GroundedCandidate` 补 `counter / boundary / stakes`。
- `ip_narrative_versions`（当前 `ip_profiles` + `creator_voice` 只有身份与文风）；`topic_cards.score` 仍是 NULL（v2 才打分）。
- `ranking_eval` 的标签口径还没从 `lead_verdicts` 扩到 `topic_cards`。

### 6. 评论回流的自动化（P2）

- **现状**：「我的号」的评论要手动点「采集评论」→「从评论抽受众问题」；没有自动周期。
- **提案**：作者同步成功后，若 `collect_comments=true` 自动给新作品排评论采集（和正文/转写同款）。
