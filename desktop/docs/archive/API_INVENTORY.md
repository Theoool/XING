> **已归档**：阶段性计划/盘点文档（2026-12），内容已过期，仅作历史记录，不再维护。现行设计规范见根目录 `design.md`，现状见 `docs/architecture/as-built.md`。
>
# XING 后端 API 全量清单

> 生成日期：2026-12-12  
> 来源：`src/xing/api/v1/*.py` 的 FastAPI 路由声明（源码派生，不是手工维护）。  
> 说明：路径均带 `/api/v1` 前缀；`/workspaces/{workspace_id}` 为工作区作用域。

## 总览

- 端点总数：**242**
- 业务模块：**33**
- SSE 端点：
  - `POST /api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages/stream`
  - `GET /api/v1/workspaces/{workspace_id}/works/{work_id}/events`（阶段级）
- 其余异步能力仍以 `202 + task_id + 轮询 GET /tasks/{id}` 为主。

## 模块计数

| 模块 | 中文名 | 端点数 |
|---|---|---:|
| `auth` | 认证与成员会话 | 15 |
| `activity` | 活动流 | 2 |
| `agent` | 助手 Agent | 6 |
| `analytics` | 质量与成本 | 2 |
| `article_briefs` | 文章简报（旧） | 1 |
| `article_drafts` | 初稿生成（旧） | 1 |
| `workspaces` | 工作区 | 4 |
| `strategies` | 战略 | 8 |
| `ip_profiles` | IP 画像 | 14 |
| `events` | 外部事件 | 5 |
| `hot_topics` | 热点线索 | 1 |
| `leads` | 线索推荐 | 4 |
| `recommendations` | 发现页混合推荐 | 1 |
| `topics` | 选题 | 9 |
| `decisions` | 决策记录 | 5 |
| `contents` | 内容与版本 | 12 |
| `editorial` | 编辑流程（作品） | 4 |
| `works` | 作品聚合与事件流 | 5 |
| `assets` | 资产库 | 32 |
| `ask` | 资产问答 ASK | 5 |
| `collections` | 集合 | 10 |
| `taxonomy` | 标签体系 | 4 |
| `conversations` | 对话修订 | 9 |
| `creative` | 创意链（旧/角度实验） | 20 |
| `digests` | 摘要 | 3 |
| `knowledge` | 知识文件 | 9 |
| `members` | 工作区成员 | 8 |
| `memories` | 记忆 | 7 |
| `rss` | RSS 采集 | 14 |
| `skills` | Skill / Tool | 5 |
| `tasks` | 任务队列 | 8 |
| `voice` | 文风档案 | 7 |
| `dev` | 开发工具 | 2 |

## 认证与成员会话（`auth`，15）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/auth/register` | 注册（自动建首个工作区并登录） | `register` |
| 2 | `POST` | `/api/v1/auth/login` | 登录 | `login` |
| 3 | `POST` | `/api/v1/auth/logout` | 退出登录 | `logout` |
| 4 | `GET` | `/api/v1/auth/me` | 当前用户与工作区 | `me` |
| 5 | `PATCH` | `/api/v1/auth/me` | 修改个人资料 | `update_me` |
| 6 | `POST` | `/api/v1/auth/password` | 修改密码（踢掉其他设备） | `change_password` |
| 7 | `GET` | `/api/v1/auth/sessions` | 我的登录设备 | `list_sessions` |
| 8 | `DELETE` | `/api/v1/auth/sessions/{session_id}` | 踢掉某个设备 | `revoke_session` |
| 9 | `POST` | `/api/v1/auth/verify-email` | 验证邮箱 | `verify_email` |
| 10 | `POST` | `/api/v1/auth/resend-verification` | 重发验证邮件 | `resend_verification` |
| 11 | `POST` | `/api/v1/auth/forgot-password` | 发送重置邮件（永远成功） | `forgot_password` |
| 12 | `POST` | `/api/v1/auth/reset-password` | 用邮件令牌设置新密码 | `reset_password` |
| 13 | `GET` | `/api/v1/auth/providers` | 可用的登录方式 | `providers` |
| 14 | `GET` | `/api/v1/auth/oauth/github/start` | 跳转 GitHub 授权 | `github_start` |
| 15 | `GET` | `/api/v1/auth/oauth/github/callback` | GitHub 回调 | `github_callback` |

## 活动流（`activity`，2）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/activity` | 活动时间线 | `list_activity` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/activity/today` | 今日活动聚合 | `today_activity` |

## 助手 Agent（`agent`，6）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/agent/conversations` | Agent 对话列表 | `list_conversations` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}` | Agent 对话详情 | `get_conversation` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/agent/conversations` | 创建 Agent 对话 | `create_conversation` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages` | 发送消息并执行 Agent 循环 | `send_message` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages/stream` | 发送消息并以 SSE 返回执行进度 | `stream_message` |
| 6 | `GET` | `/api/v1/workspaces/{workspace_id}/agent/runs/{run_id}` | 查看执行详情 | `get_run` |

## 质量与成本（`analytics`，2）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/analytics/quality` | 质量看板 | `quality` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/analytics/cost` | 成本看板 | `cost` |

## 文章简报（旧）（`article_briefs`，1）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/article-briefs` | 生成文章简报 | `create_article_brief` |

## 初稿生成（旧）（`article_drafts`，1）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/article-drafts` | 从简报生成初稿 | `create_article_draft` |

## 工作区（`workspaces`，4）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces` | 我参与的工作区 | `list_workspaces` |
| 2 | `POST` | `/api/v1/workspaces` | 创建工作区 | `create_workspace` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}` | 工作区详情 | `get_workspace` |
| 4 | `PATCH` | `/api/v1/workspaces/{workspace_id}` | 更新工作区 | `update_workspace` |

## 战略（`strategies`，8）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/strategies` | 战略列表 | `list_strategies` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/strategies` | 创建战略 | `create_strategy` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/strategy` | 当前生效战略 | `get_active_strategy` |
| 4 | `GET` | `/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}` | 战略详情 | `get_strategy` |
| 5 | `PATCH` | `/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}` | 重命名战略 | `rename_strategy` |
| 6 | `GET` | `/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/versions` | 战略版本历史 | `list_strategy_versions` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/versions` | 新增战略版本 | `add_strategy_version` |
| 8 | `POST` | `/api/v1/workspaces/{workspace_id}/strategies/{strategy_id}/activate` | 激活战略 | `activate_strategy` |

## IP 画像（`ip_profiles`，14）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/ip-profiles` | 建立 IP 档案 | `create_profile` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/ip-profiles/current` | 当前 IP 档案（含在用支柱） | `get_current_profile` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/ip-profiles/style-profile` | 生成写作风格档案 | `style_profile` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/ip-profiles/derive-evidence` | 从资产反推带字段证据的画像 | `derive_profile_evidence` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/ip-profiles/opinion-analysis` | 生成观点聚类与变化分析 | `analyze_opinion_map` |
| 6 | `GET` | `/api/v1/workspaces/{workspace_id}/ip-profiles/opinion-analysis` | 最新观点聚类与变化分析 | `latest_opinion_analysis` |
| 7 | `GET` | `/api/v1/workspaces/{workspace_id}/ip-profiles/opinion-map` | 观点地图 | `opinion_map` |
| 8 | `PATCH` | `/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}` | 增量修改（生成新版本） | `patch_profile` |
| 9 | `GET` | `/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/versions` | 档案版本历史 | `list_profile_versions` |
| 10 | `POST` | `/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/versions` | 新增档案版本（整体替换） | `add_profile_version` |
| 11 | `GET` | `/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars` | 内容支柱列表 | `list_pillars` |
| 12 | `POST` | `/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars` | 新增内容支柱 | `add_pillar` |
| 13 | `PATCH` | `/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars/{pillar_id}` | 修改内容支柱 | `update_pillar` |
| 14 | `DELETE` | `/api/v1/workspaces/{workspace_id}/ip-profiles/{profile_id}/pillars/{pillar_id}` | 归档内容支柱（不删行） | `archive_pillar` |

## 外部事件（`events`，5）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/events/ingest` | 采集事件（幂等） | `ingest_event` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/events` | 事件列表（键集分页） | `list_events` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/events/{event_id}` | 事件详情 | `get_event` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/events/{event_id}/fetch` | 按需抓取正文（lazy fetch） | `fetch_event` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/events/{event_id}/clues` | 按需生成线索（单条事件，返回 0–3 条，带 `clue_index`） | `generate_event_clues` |

## 热点线索（`hot_topics`，1）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/hot-topics` | 与资产匹配的热点 | `list_hot_topics` |

## 线索推荐（`leads`，4）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/leads` | 线索列表 | `list_leads` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/leads/brief` | 当前判据 | `get_brief` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/leads/judge` | 重新判定 | `judge` |
| 4 | `PATCH` | `/api/v1/workspaces/{workspace_id}/leads/verdicts/{verdict_id}/status` | 更新线索状态 | `update_verdict_status` |

## 发现页混合推荐（`recommendations`，1）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/recommendations` | 发现页混合推荐（资产派生 / 匹配 / 热点） | `recommendations` |

## 选题（`topics`，9）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/topics/recommend` | 推荐选题 | `recommend_topics` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/topics` | 选题列表 | `list_topics` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/topics/{topic_id}` | 选题详情 | `get_topic` |
| 4 | `GET` | `/api/v1/workspaces/{workspace_id}/topics/{topic_id}/readiness` | 能不能选定、还差什么 | `get_readiness` |
| 5 | `GET` | `/api/v1/workspaces/{workspace_id}/topics/{topic_id}/chain` | 链路状态（七环） | `get_chain` |
| 6 | `POST` | `/api/v1/workspaces/{workspace_id}/topics/{topic_id}/chain/retry` | 重跑失败环节 | `retry_chain_step` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/topics/{topic_id}/select` | 选定选题 | `select_topic` |
| 8 | `POST` | `/api/v1/workspaces/{workspace_id}/topics/{topic_id}/reject` | 拒绝选题 | `reject_topic` |
| 9 | `DELETE` | `/api/v1/workspaces/{workspace_id}/topics/{topic_id}` | 删除选题 | `delete_topic` |

## 决策记录（`decisions`，5）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/decisions` | 记录决策 | `create_decision` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/decisions` | 决策列表 | `list_decisions` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/decisions/{decision_id}` | 决策详情（含证据） | `get_decision` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/decisions/{decision_id}/approve` | 批准决策 | `approve_decision` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/decisions/{decision_id}/reject` | 否决决策 | `reject_decision` |

## 内容与版本（`contents`，12）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/contents` | 创建内容 | `create_content` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/contents` | 内容列表 | `list_contents` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}` | 内容详情（含当前版本） | `get_content` |
| 4 | `GET` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/titles` | 标题候选 | `get_title_candidates` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/titles/select` | 选择标题 | `select_title` |
| 6 | `GET` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/versions` | 版本历史 | `list_versions` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/versions` | 新增版本 | `add_version` |
| 8 | `POST` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/revise` | 整篇改写 | `revise_content` |
| 9 | `POST` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/atoms/extract` | 提取原子 | `extract_atoms` |
| 10 | `POST` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/approve` | 审核通过 | `approve_content` |
| 11 | `POST` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/reject` | 审核驳回 | `reject_content` |
| 12 | `GET` | `/api/v1/workspaces/{workspace_id}/contents/{content_id}/approvals` | 审批历史 | `list_approvals` |

## 编辑流程（作品）（`editorial`，4）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/editorial/runs` | 开一条流程 | `create_run` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/editorial/runs` | 流程列表 | `list_runs` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/editorial/runs/{run_id}` | 流程详情 | `get_run` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/editorial/runs/{run_id}/advance` | 执行下一步建议 | `advance` |

## 作品聚合与事件流（`works`，5）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/works` | 作品列表（聚合） | `list_works` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/works/{work_id}` | 作品详情（聚合） | `get_work` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/works/{work_id}/cancel` | 中断作品 | `cancel_work` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/works/{work_id}/restart` | 重新开始作品 | `restart_work` |
| 5 | `GET` | `/api/v1/workspaces/{workspace_id}/works/{work_id}/events` | 作品事件流（SSE） | `stream_work` |

## 资产库（`assets`，32）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/assets` | 创建资产 | `create_asset` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/assets` | 资产列表 | `list_assets` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/import` | 导入文本并建立索引 | `import_asset` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/import-url` | 从网页导入资产 | `import_url` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/import-file` | 上传文件并建立索引 | `import_file` |
| 6 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/trash` | 回收站列表 | `list_trash` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/trash/empty` | 清空回收站 | `empty_trash` |
| 8 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/export` | 整库导出 ZIP | `export_workspace` |
| 9 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/reindex` | 只重索当前资产 | `reindex_asset` |
| 10 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}` | 资产详情 | `get_asset` |
| 11 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/export` | 单篇导出 Markdown | `export_asset` |
| 12 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/export/wechat` | 单篇导出公众号 HTML | `export_wechat_asset` |
| 13 | `DELETE` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}` | 移入回收站 | `trash_asset` |
| 14 | `DELETE` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/purge` | 彻底删除（不可恢复） | `purge_asset` |
| 15 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/trash/restore` | 从回收站恢复 | `restore_from_trash` |
| 16 | `PATCH` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}` | 更新资产元数据 | `update_asset` |
| 17 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions` | 资产版本历史 | `list_versions` |
| 18 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions` | 新增资产版本 | `add_version` |
| 19 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants` | 从母资产生成变体 | `create_variant` |
| 20 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants` | 资产变体列表 | `list_variants` |
| 21 | `PUT` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/brief` | 更新 Brief 资产（新增版本） | `update_brief` |
| 22 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants/generate` | 用 Skill 生成变体 | `generate_variant` |
| 23 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/detach` | 变体脱钩 | `detach_variant` |
| 24 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variant-group` | 查看变体组 | `get_variant_group` |
| 25 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/fact-check` | 当前版本事实检查结果 | `get_fact_check` |
| 26 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags` | 资产标签 | `list_asset_tags` |
| 27 | `PUT` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags` | 设置资产标签 | `set_asset_tags` |
| 28 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/ready` | 标记 READY（署名） | `mark_ready` |
| 29 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/restore` | 恢复归档资产 | `restore_asset` |
| 30 | `POST` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/archive` | 归档资产 | `archive_asset` |
| 31 | `GET` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/permissions` | 资产权限 | `get_asset_permissions` |
| 32 | `PUT` | `/api/v1/workspaces/{workspace_id}/assets/{asset_id}/permissions` | 替换资产权限 | `set_asset_permissions` |

## 资产问答 ASK（`ask`，5）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/ask/conversations` | 创建 ASK 对话 | `create_conversation` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/ask/conversations` | ASK 对话列表 | `list_conversations` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}` | ASK 对话详情 | `get_conversation` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages` | 发消息并得到带引用的回答 | `send_message` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages/{message_id}/save-as-asset` | 把助手回答保存为资产 | `save_answer_as_asset` |

## 集合（`collections`，10）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/collections` | 集合列表 | `list_collections` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/collections` | 创建集合 | `create_collection` |
| 3 | `PATCH` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}` | 更新集合 | `update_collection` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}/archive` | 归档集合 | `archive_collection` |
| 5 | `GET` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}/permissions` | 集合权限 | `get_permissions` |
| 6 | `PUT` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}/permissions` | 替换集合权限 | `set_permissions` |
| 7 | `GET` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}/assets` | 集合内资产 | `list_collection_assets` |
| 8 | `POST` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}` | 加入集合 | `add_collection_item` |
| 9 | `DELETE` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}` | 移出集合 | `remove_collection_item` |
| 10 | `DELETE` | `/api/v1/workspaces/{workspace_id}/collections/{collection_id}` | 删除集合 | `delete_collection` |

## 标签体系（`taxonomy`，4）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/taxonomy/tags` | 标签列表 | `list_tags` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/taxonomy/tags` | 创建标签 | `create_tag` |
| 3 | `PATCH` | `/api/v1/workspaces/{workspace_id}/taxonomy/tags/{tag_id}` | 更新标签 | `update_tag` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/taxonomy/tags/{tag_id}/archive` | 归档标签 | `archive_tag` |

## 对话修订（`conversations`，9）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/conversations` | 建会话 | `create_conversation` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/conversations` | 会话列表 | `list_conversations` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}` | 会话详情 | `get_conversation` |
| 4 | `PATCH` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}` | 改标题 / 归档 | `update_conversation` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/messages` | 发一条消息 | `add_message` |
| 6 | `POST` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/briefs` | 生成简报 | `enqueue_brief` |
| 7 | `PATCH` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/brief` | 改简报 | `edit_brief` |
| 8 | `POST` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/drafts` | 按简报写正文 | `enqueue_draft` |
| 9 | `POST` | `/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}/segments/{index}/rewrite` | 重写第 N 段 | `rewrite_segment` |

## 创意链（旧/角度实验）（`creative`，20）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 0 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/asset-pipeline` | 资产派生链路体检（资产/原子/信号/创意） | `asset_pipeline` |
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/scope/preview` | 预览资产范围 | `preview_scope` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/sessions` | 创建创作会话 | `create_session` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/sessions` | 会话列表 | `list_sessions` |
| 4 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}` | 会话详情 | `get_session` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/mine` | 挖掘信号 | `mine` |
| 6 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/signals` | 信号列表 | `list_signals` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas/generate` | 生成创意 | `generate_ideas` |
| 8 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas` | 创意列表 | `list_ideas` |
| 9 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}` | 创意详情 | `get_idea` |
| 10 | `PATCH` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}` | 编辑创意 | `update_idea` |
| 11 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/select` | 采纳创意 | `select_idea` |
| 12 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/reject` | 拒绝创意 | `reject_idea` |
| 13 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief` | 从创意生成简报并排初稿 | `create_brief` |
| 14 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief` | 创意简报 | `get_brief` |
| 15 | `PATCH` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief` | 修改简报（留一个新版本） | `update_brief` |
| 16 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/feedback` | 创意评价历史 | `list_feedback` |
| 17 | `GET` | `/api/v1/workspaces/{workspace_id}/creative/asset-candidates` | 资产派生候选 | `list_asset_candidates` |
| 18 | `POST` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/promote-to-topic` | 创意提升为选题 | `promote_idea_to_topic` |
| 19 | `DELETE` | `/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}` | 删除创作会话 | `delete_session` |
| 20 | `DELETE` | `/api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}` | 删除创意 | `delete_idea` |

## 摘要（`digests`，3）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/digests` | 摘要列表 | `list_digests` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/digests/{day}` | 单日摘要 | `get_digest` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/digests/rebuild` | 重建摘要 | `rebuild_digest` |

## 知识文件（`knowledge`，9）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/workspaces/{workspace_id}/knowledge/assets/presign` | 申请上传位 | `presign_asset` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/knowledge/assets/{asset_id}/commit` | 提交上传 | `commit_asset` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/knowledge/assets` | 文件列表 | `list_assets` |
| 4 | `DELETE` | `/api/v1/workspaces/{workspace_id}/knowledge/assets/{asset_id}` | 删除文件 | `delete_asset` |
| 5 | `POST` | `/api/v1/workspaces/{workspace_id}/knowledge/url` | 从网页导入 | `import_url` |
| 6 | `GET` | `/api/v1/workspaces/{workspace_id}/knowledge/search` | 检索知识库 | `search_knowledge` |
| 7 | `GET` | `/api/v1/workspaces/{workspace_id}/knowledge/items` | 知识条目列表 | `list_items` |
| 8 | `GET` | `/api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}` | 知识条目详情 | `get_item` |
| 9 | `PATCH` | `/api/v1/workspaces/{workspace_id}/knowledge/items/{item_id}` | 校订知识条目 | `update_item` |

## 工作区成员（`members`，8）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/members` | 成员列表 | `list_members` |
| 2 | `PATCH` | `/api/v1/workspaces/{workspace_id}/members/{user_id}` | 改成员角色 | `update_member_role` |
| 3 | `DELETE` | `/api/v1/workspaces/{workspace_id}/members/{user_id}` | 移除成员 | `remove_member` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/members/{user_id}/transfer-ownership` | 转让所有权 | `transfer_ownership` |
| 5 | `GET` | `/api/v1/workspaces/{workspace_id}/invites` | 待接受的邀请 | `list_invites` |
| 6 | `POST` | `/api/v1/workspaces/{workspace_id}/invites` | 创建邀请链接 | `create_invite` |
| 7 | `DELETE` | `/api/v1/workspaces/{workspace_id}/invites/{invite_id}` | 撤销邀请 | `revoke_invite` |
| 8 | `POST` | `/api/v1/invites/{token}/accept` | 接受邀请 | `accept_invite` |

## 记忆（`memories`，7）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/memories` | 记忆列表 | `list_memories` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/memories` | 记住一条事实 | `create_memory` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/memories/graph` | 记忆图谱（节点/边） | `memory_graph` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/memories/search` | 记忆混合检索 | `search_memories` |
| 5 | `PATCH` | `/api/v1/workspaces/{workspace_id}/memories/{memory_id}` | 修改记忆（产生新版本） | `update_memory` |
| 6 | `DELETE` | `/api/v1/workspaces/{workspace_id}/memories/{memory_id}` | 删除记忆（软删除） | `delete_memory` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/memories/{memory_id}/feedback` | 记忆反馈 | `memory_feedback` |

## RSS 采集（`rss`，14）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/rss/sources` | RSS 源列表 | `list_sources` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/rss/sources` | 添加 RSS 源 | `create_source` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}` | RSS 源详情 | `get_source` |
| 4 | `PATCH` | `/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}` | 更新 RSS 源 | `update_source` |
| 5 | `DELETE` | `/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}` | 删除 RSS 源 | `delete_source` |
| 6 | `POST` | `/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}/collect` | 立即采集一个源（入队） | `collect_source` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/rss/collect-due` | 把到期的源排入采集队列（外部 cron 也可调用） | `collect_due` |
| 8 | `GET` | `/api/v1/workspaces/{workspace_id}/rss/items` | 已采集的内容 | `list_items` |
| 9 | `POST` | `/api/v1/workspaces/{workspace_id}/rss/items/{item_id}/import` | 把采集内容导入资产库 | `import_item` |
| 10 | `GET` | `/api/v1/workspaces/{workspace_id}/rss/runs` | 采集运行记录 | `list_runs` |
| 11 | `GET` | `/api/v1/workspaces/{workspace_id}/rss/sources/{source_id}/runs` | 单个源的采集运行记录 | `list_source_runs` |
| 12 | `GET` | `/api/v1/workspaces/{workspace_id}/rss/stats` | 新闻源监控摘要 | `stats` |
| 13 | `GET` | `/api/v1/workspaces/{workspace_id}/rss/hot-sources` | 知乎 / 微博热榜源健康检查 | `hot_source_health` |
| 14 | `POST` | `/api/v1/workspaces/{workspace_id}/rss/hot-sources/provision` | 一键创建知乎 / 微博热榜源 | `provision_hot_sources` |

## Skill / Tool（`skills`，5）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/skills` | 可用 Skill 列表 | `list_skills` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/skills/{key}` | Skill 详情 | `get_skill` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/skills/{key}/runs` | 执行 Skill | `run_skill` |
| 4 | `GET` | `/api/v1/workspaces/{workspace_id}/tools` | 可用 Tool 列表 | `list_tools` |
| 5 | `GET` | `/api/v1/workspaces/{workspace_id}/skill-runs/{skill_run_id}` | Skill 执行详情 | `get_skill_run` |

## 任务队列（`tasks`，8）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/queue/status` | 队列状态（谁在消费、堆了多少） | `queue_status` |
| 2 | `POST` | `/api/v1/workspaces/{workspace_id}/tasks` | 创建任务 | `create_task` |
| 3 | `GET` | `/api/v1/workspaces/{workspace_id}/tasks` | 任务列表 | `list_tasks` |
| 4 | `GET` | `/api/v1/workspaces/{workspace_id}/tasks/{task_id}` | 任务详情（轮询用） | `get_task` |
| 5 | `GET` | `/api/v1/workspaces/{workspace_id}/tasks/{task_id}/trail` | 取证轨迹（检索/思考/立场） | `task_trail` |
| 6 | `POST` | `/api/v1/workspaces/{workspace_id}/tasks/{task_id}/cancel` | 取消任务 | `cancel_task` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/tasks/{task_id}/retry` | 原地重试任务 | `retry_task` |
| 8 | `GET` | `/api/v1/workspaces/{workspace_id}/tasks/{task_id}/retries` | 任务重试历史 | `list_task_retries` |

## 文风档案（`voice`，7）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `GET` | `/api/v1/workspaces/{workspace_id}/voice` | 风格档案 | `get_voice` |
| 2 | `GET` | `/api/v1/workspaces/{workspace_id}/voice/preview` | 渲染后的风格提示词 | `preview_voice` |
| 3 | `POST` | `/api/v1/workspaces/{workspace_id}/voice/rebuild` | 重算风格档案 | `rebuild_voice` |
| 4 | `POST` | `/api/v1/workspaces/{workspace_id}/voice/evaluate` | 自包络评测 | `evaluate_voice` |
| 5 | `GET` | `/api/v1/workspaces/{workspace_id}/voice/feedback` | 反馈事件列表 | `list_feedback` |
| 6 | `POST` | `/api/v1/workspaces/{workspace_id}/voice/feedback/{event_id}/resolve` | 确认或忽略一条反馈 | `resolve_feedback` |
| 7 | `POST` | `/api/v1/workspaces/{workspace_id}/voice/feedback` | 显式反馈 | `submit_feedback` |

## 开发工具（`dev`，2）

| # | 方法 | 路径 | 摘要 | 处理函数 |
|---:|---|---|---|---|
| 1 | `POST` | `/api/v1/dev/users` | 创建测试用户（仅开发） | `create_dev_user` |
| 2 | `GET` | `/api/v1/dev/mailbox` | 查看开发期发出的邮件 | `list_mailbox` |
