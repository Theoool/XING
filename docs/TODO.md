# XING 开发待办

> 生成日期：2026-12-03
> 需求基线：`docs/PRD.md` v2.2
> 技术设计：`docs/QUERY_LAYER_DESIGN.md`（查询层）、`docs/DESIGN.md`（前端）、`docs/AUTH_DESIGN.md`（认证）
> 用法：按 §1 → §2 → §3 顺序推进。每条都写了验收方式，**做不了的验收就不是需求**。

---

## 0. 已完成（不要重做）

| 项 | 内容 | 证据 |
|---|---|---|
| S1 资产引擎 | 导入（粘贴/文件/URL）、解析分块、混合检索（向量+全文+RRF）、ASK 带引用、版本/标签/集合 | 46 表 / 148 端点 / 382 passed |
| 用户与权限 | 邮箱密码 + GitHub OAuth + 邮箱验证 + 找回密码 + 邀请链接；四角色真正生效；全表 RLS | `docs/AUTH_DESIGN.md` |
| P-1 | 一次提问只 embedding 一次（workspace 范围从 2 次降到 1 次） | `tests/test_api_ask.py::test_ask_workspace_embeds_once` |
| 测试入口 | `./dev.sh test`（容器内）、`./dev.sh test-local`（宿主机，带协议级自检） | `dev.sh`、`README.md` |
| `0022_status_three` | `contents.status` 7 值 → 3 值（`DRAFT`/`READY`/`ARCHIVED`），两个触发器重写 | `alembic/versions/0022_status_three.py`、`tests/test_content_status.py`（9 用例） |
| H1 第一轮 | 10 篇旧文 → 24 原子 / 17 信号 / 6 创意；31 条 quote 全部机检命中原文 | 原 `docs/H1_VALIDATION.md`（已归档，见 git 历史） |
| `0023_query_records` | 查询台账（5 约束 + 4 索引 + RLS + 列级授权只允许改 `outcome`），双向可迁移，`alembic check` 无 diff | `alembic/versions/0023_query_records.py`、`src/xing/models/query_record.py` |
| 查询埋点 | 三处：ASK `_retrieve`、`GET /knowledge/search`、`save_answer_as_asset` 回填结局；**只写不读** | `src/xing/services/query_record_service.py`、`tests/test_query_records.py`（29 用例） |
| 待审可见 | `ContentOut.pending_approval`，列表批量查、详情单查；前端写作台标「待审」 | `src/xing/services/content_service.py`、`WritingView.vue` |
| `0024_atoms_source_asset` | 原子来源二选一（资料 / 自己写的内容）+ `evidence_quote` + 版本号；`knowledge_chunks.asset_id` 同步可空，检索改 `LEFT JOIN` | `alembic/versions/0024_atoms_source_asset.py`、`tests/test_atoms_source.py`（5 用例） |
| 原子提取（2.3/2.4） | `extract_atoms` worker + `POST /contents/{id}/atoms/extract`；quote 去空白后机检、逐条丢弃计数、按内容整体替换保证幂等；`force=true` 可重抽同版本 | `src/xing/knowledge/extractor.py`、`src/xing/services/atom_service.py`、`tests/test_atoms_extract.py`（11 用例） |
| 创作会话与信号（2.5/2.6） | `0025_creative_session`（状态机含 `SIGNALS_READY`、`evidences` 数组、范围冻结）+ 6 个接口 + `mine_signals` worker（引文锚到原子、类型门槛、相似度合并、重挖替换） | `src/xing/creative/signals.py`、`src/xing/services/creative_service.py`、`tests/test_creative_signals.py`（16 用例） |
| W4 创意生成（2.6a–2.9） | `0026_creative_ideas` + `generate_ideas` worker；TENSION > GAP > EVOLUTION/POSITION > THEME；13 字段机检、引文对齐信号、`why_you` 必引原文、同源/跨会话去重 | `src/xing/creative/ideas.py`、`tests/test_creative_ideas.py` |
| W6 托付能力（2.12–2.14） | 单篇 Markdown（YAML front matter：标签/来源/版本/关系）；整库 ZIP（`assets/*.md` + `manifest.json` + `relations.json`）；回收站软删除、恢复、30 天物理清理（worker 每小时 + 打开回收站时兜底）；导出动作写 `asset_events`，为导出使用率留数 | `alembic/versions/0029_content_trash.py`、`src/xing/services/export_service.py`、`src/xing/services/trash_service.py`、`tests/test_export_trash.py`（3 用例） |
| W5 闭环（2.10/2.11） | 采纳/拒绝/编辑三动作留痕（含 `created_by`）+ 评价历史接口；采纳 → 简报 → `conversations.kind=DRAFT` 排初稿；初稿落库回填 `creative_briefs.content_id` | `alembic/versions/0028_creative_brief_conversation.py`、`tests/test_creative_ideas.py::test_idea_feedback_and_brief_flow` |
| MinIO 14 用例 | 不是外部依赖问题：预签名 host 用了 `S3_PUBLIC_ENDPOINT=localhost:9000`，容器内指向自己。测试进程置空回退到 `s3_endpoint` | `tests/conftest.py` |

---

## 1. 现在（本周，1–3 天）

§1 的开发项已全部落地（见上表）。**只剩 1.1a 需要作者打分**，以及两条这轮暴露出来的债：

| # | 事项 | 验收 | 依赖 |
|---|---|---|---|
| 1.1a | **待作者填 §6 打分表**（原 `docs/H1_VALIDATION.md`，已归档） | A（该写但没想到）≥2 → S2 按原方案推进；≤1 → 换自己的 10 篇旧文重跑 | 无 |
| 1.6 | **人工创建的内容没有「提交待审」入口**：`reviewer._request_approval` 会给流水线产出的内容建 PENDING，手写内容只能直接 approve / reject | 手写内容的 `pending_approval` 恒为 false。要么补提交动作，要么在 §4.12 里明确「待审只属于机器产出」。**此前记为「库里不存在 PENDING」是错的**，已更正 | 与 4.12 同一个决定 |
| 1.7 | 埋点跑满两周后统计 `intent_hash` 重复率（V1） | 得出一个数字；<10% 则 L1/L2 不做，只留台账与导出 | 已有数据积累 |

> 1.1a 是唯一的外部依赖（需要你本人判断），其余都是可自行推进的。


---

## 2. S2 洞察接资产（6 周）

### W1 收尾（承接 §1）

| # | 事项 | 验收 |
|---|---|---|
| 2.2 | 埋点跑满两周后统计：`intent_hash` 重复率 | 得出一个数字，用于决定 L1/L2 做不做（<10% 直接放弃）。**与 §1.7 是同一件事，别开两份** |

### W4 创意生成

> W3、W4 已落地（见 §0），保留条目作为验收索引。

| # | 事项 | 验收 |
|---|---|---|
| 2.6a | 出题权重 `TENSION > GAP > THEME`（H1 结论：THEME 单独成题会退化成标题复述） | THEME 必须落到「哪两篇在同一主题上说了不同的话」才允许成题；抽检 10 个创意，复述标题的比例 = 0 |
| 2.7 | 创意下注：7 类型 + 13 字段 + 三维打分 | 单次会话产出 ≤10 条，字段无空缺 |
| 2.8 | 创意去重：向量距离 + 同源检测（两个创意引用同一批原子即一条） | 重复率 <10% |
| 2.9 | 新颖度**用与旧作的向量距离算，不让模型打分**（模型没有时间感知） | 打分可复现：同一输入两次跑，分数差异 <0.02 |

### W5 闭环

| # | 事项 | 验收 |
|---|---|---|
| 2.10 ✅ | 采纳 / 拒绝 / 修改 + 反馈落库 | 三个动作都有记录，能算采纳率 |
| 2.11 ✅ | 采纳 → 简报（brief）→ 初稿，走现有 `conversations.kind=DRAFT` | 从创意点到初稿 ≤3 步，不跳页 |

### W6 托付能力（F6，别拖到最后一天）

| # | 事项 | 验收 |
|---|---|---|
| 2.12 ✅ | 单篇导出：Markdown + front matter（标题/标签/来源/时间） | 导出的文件脱离本平台能读懂 |
| 2.13 ✅ | 整库导出：ZIP（正文 + manifest + 引用关系） | 导 50 篇在本地打开，正文、标签、引用齐全 |
| 2.14 ✅ | 回收站：删除进回收站，30 天可恢复 | 删→恢复→内容与版本完整 |
| 2.15 ✅ | 全量回归 + 文档 | 382 passed、0 failed（MinIO 已修） |

---

## 3. S3–S5

### S3 多形态与创作能力层（3–4 周）

> 设计见 `docs/S3_PLAN.md`（已归档，见 git 历史）。顺序不能反：**先能力层，再变体**。不要把四种形态写成四个硬编码 handler。

| # | 事项 | 验收 |
|---|---|---|
| 3.0 ✅ | `0030_capability_registry`：`recipes` / `recipe_versions` / `tools` / `tool_versions` + 内置种子；`tests/test_recipes.py` 覆盖注册表读取与执行 | 新增形态只插数据，不改执行器 |
| 3.0b ✅ | `0031_recipe_execution`：`recipe_runs` / `tool_calls` + Recipe Runtime / Tool Gateway；支持 `run_recipe` task 与 202 接口 | 一次执行可查到 recipe 版本、tool 输入输出、耗时、成本 |
| 3.0c ✅ | `0032_voice_profile_recipe`：`style.measure` Tool + `voice.profile` Recipe（确定性、无 LLM） | 2 篇资产可产出可复现的声音画像；少样本标低置信度 |
| 3.1 ✅ | `0033_variant_group`：`contents.variant_group_id` / `detached_at`；旧复制接口补组号；新增脱钩与组详情 | 同源多版能归组，脱钩后母文不变 |
| 3.2 ✅ | `0034_variant_post_recipe`：`variant.post` + `write_variant` worker；`content.read` 工具；变体引文必须回指母文 | 生成链路走 Recipe 注册表；不能凭模型自评放过伪造引文 |
| 3.3 ✅ | `0036_variant_formats`：`variant.note` / `variant.script` / `variant.summary` 三条 Recipe；`variant.post` v2 增加 body 硬上限 320 | 新增形态只插 Recipe 数据；各形态有独立 output_schema |
| 3.3b ✅ | 递归扫描输出中所有 `quote` 字段，要求先属于 `facts_used`，再回指母文正文 | 伪造的清单条目/脚本引用不能落库 |
| 3.3c ✅ | `0036b_variant_evidence`：`content.evidence` Tool；`variant.post` v3 在原子覆盖足够时只给账本，否则回退正文 | 旧 `recipe_runs` 仍指向 v1/v2；v3 才能使用 evidence |
| 3.2b ✅ | `0035_retrieval_tool`：`retrieval.search` 工具，复用现有混合检索 | Brief / 事实核查可直接调用，不新写检索 |
| 3.4 ✅ | `0037_fact_check`：`fact.check` Tool + `write_variant` 系统 guard；数字/日期/专名冲突、new_facts、unchecked 写入 `content_versions.metadata.fact_check` | 技术失败不阻断落库但标未校验；语义等价和来源真实性显式列为 unchecked |
| 3.4b ✅ | `0038_article_brief`：`content.evidence_multi` + `article.brief`；多资产 evidence → BriefDoc → `BRIEF` 资产；`POST /article-briefs` | 简报是内容资产，不是一次性 recipe_run；来源资产和简报 metadata 可追溯 |
| 3.4c ✅ | `0039_article_draft`：`brief.evidence` + `article.draft`；BRIEF 资产 → 多来源 evidence → ARTICLE 初稿资产；`POST /article-drafts` | 初稿引文必须回指简报来源；核心创作链路资产→Brief→Draft 闭环 |
| 3.5 | F7 短路 L1/L2（默认关，按工作区灰度；可后置） | 30 个人工用例全部不复用过期结果，才允许开 |

### S4 热点追踪（3–4 周）

| # | 事项 | 验收 |
|---|---|---|
| 4.1 ✅ | 复用 `external_events`；`raw_payload` 进入前剥离 body/content/text 等正文字段 | 法务可审：热库不全文镜像 |
| 4.2 ✅ | `hot_topic_service` 按 `exp(-age_days/7)` 计算 freshness | 同一事件 7 天后分数显著下降 |
| 4.3 ✅ | 标题/摘要/标签词交集计算 asset_match；`0.6*asset + 0.25*freshness` 排序 | 无交集热点 `suitable=false`，标「你不适合写」 |
| 4.4 ✅ | `reindex_content` worker + `POST /assets/{id}/reindex`，只重算目标资产当前版本分块 | 改 1 篇不扫全库 |

### S5 想法梳理（2–3 周）

| # | 事项 | 验收 |
|---|---|---|
| 5.1 ✅ | `POST /ip-profiles/derive-evidence`：异步 Recipe 从最近 1–20 篇资产生成带字段证据的 Profile 草稿 | 每个字段附 ≥2 条可回指原文的引文；缺口写入 evidence_gaps |
| 5.2 ✅ | `GET /ip-profiles/opinion-map`：按内容时间返回 OPINION 原子与原文引文 | 可看出立场随时间的迁移 |
| 5.3 ✅ | `POST /ip-profiles/style-profile`；`voice` 写入 Profile 当前版本 | 生成引擎可引用同一份风格档案 |

---

## 4. 穿插项（不阻塞主线，但迟早要做）

### 前端

| # | 事项 | 验收 | 参考 |
|---|---|---|---|
| 4.1 | `main.css` token 修正：`--color-muted` 3.37:1 → 4.52:1、warn 对比度 | 20 组对比度实测全达标 | DESIGN.md D-01、D-02、D-13 |
| 4.2 | 字号迁移 477 处 → 两套刻度（界面 6 级 + 读数 6 级） | 视觉无回归（需前后截图对比） | DESIGN.md 附录 A |
| 4.3 | 行长压到 42em | 正文每行 ≤42 个汉字 | DESIGN.md D-05 |
| 4.4 | 纸纹（2.5% 分形噪点） | 打印/截图不失真 | DESIGN.md §5、D-12 |
| 4.5 | 动效 7：按压反馈（`active:scale-[0.985]` + 120ms） | 不改变布局，键盘操作不受影响 | 规范第 7 条 |
| 4.6 | 动效 8 剩余：`useReducedMotion()` composable、Toast FLIP + `aria-live` | 减弱动态效果下无位移动画 | 规范第 8 条 |
| 4.7 | 选题台改创意板（**换数据源和卡片，不新建页面**） | 不出现两套「让人挑候选」的界面 | PRD §5.3 |
| 4.8 | GitHub 绑定/解绑 | 已绑定显示用户名，可解绑且不影响密码登录 | AUTH_DESIGN §5 |
| 4.9 | 「退出其他所有设备」按钮（`revoke_all` 接口已有） | 一键踢掉其余会话 | AUTH_DESIGN |

### 技术债

| # | 事项 | 验收 |
|---|---|---|
| 4.10 | ~~14 个 MinIO 用例~~ | **已修**：预签名 host 在容器内指向自己，测试进程把 `S3_PUBLIC_ENDPOINT` 置空回退到 `s3_endpoint`（`tests/conftest.py`）。340 → 无 failed |
| 4.11 | 宿主机 6379 被 `wslrelay` 占用，`test-local` 跑不了全量 | 换机器或停占用者后可用；README 已写明诊断路径 |
| 4.12 | `approvals` 的 PRODUCTION / PUBLICATION 两阶段与 3 值模型的关系未梳理 | 明确是保留（驱动 productions/publications）还是清掉 |
| 4.13 | `retrieval/content.py` 与 `service.py` 的 embedding 入口重复 | 收成一个，避免以后又出现「两处各算一次」 |
| 4.14 ✅ | `0040_content_collection_items`：补齐集合成员关系；资产列表/集合列表兼容旧的 `contents.collection_id`；创作范围支持按集合取并集 | 一个资产可加入多个集合；旧数据仍然可见 |
| 4.15 | **`docs/API.md` 停在 39 个端点**（实际 134，缺 assets / knowledge / ask / collections / creative 五组） | 要么按 OpenAPI 重新生成，要么在开头注明「仅覆盖前 9 组」并停止维护全文 |

---

## 5. 必须先验的假设（做错了要重来的）

| # | 假设 | 怎么验 | 验不过怎么办 |
|---|---|---|---|
| H1 | 10 篇旧文足以产出「只有你能写」的选题 | 人工扮演洞察引擎，出 6 个给作者看 | S2 的 6 周重估，或先补资产导入量 |
| H2 | 用户愿意先导入再创作（而不是先写再存） | 看导入发生在首次创作之前还是之后 | 改成「边写边存」，冷启动路径重设计 |
| H3 | 查询重复率 ≥25%，短路值得做 | 埋点跑两周看 `intent_hash` 分布 | <10% 放弃 L1/L2，只留记录与导出 |
| H4 | 多形态是「同源派生」而非各自独立创作 | 问 5 个目标用户：改一处要不要全同步 | 改平行资产，`variant_group_id` 设计作废 |
| H5 | 热点作为约束（不是入口）用户能接受 | 灰度观察：用户会不会绕过它直接写 | 退化为手动录入热点 |

---

## 6. 不要做的事（写下来防止反复讨论）

| 不做 | 原因 |
|---|---|
| 物理合并 `knowledge_*` 与 `content_*` 两套存储 | 要动 4 张核心表和全部 RLS，风险远大于收益 |
| 把 `query_records` 当记忆用（存结论、摘要、衰减） | 它记查询，不记结论；混在一起就会长出「复杂记忆系统」 |
| 把「复用率」写进 OKR | 一旦考核复用得多，团队就不再优化复用得对 |
| `contents.status` 加回 `REVIEW` | 「待审」是 approvals 的事；两个地方记同一件事就是这次收敛要解决的问题 |
| 热点做独立首页 | 会退化成通用热点工具，没有护城河 |
