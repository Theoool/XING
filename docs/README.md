# 文档索引

> 先读 [代码地图](PROJECT_MAP.md)；目录规则见 [工程目录规范](PROJECT_LAYOUT.md)。
> `API.md` 由脚本生成，**不要手改**。生成与校验固定在**宿主机**执行（`make apidoc` / `make apidoc-check`；或 `.venv/Scripts/python scripts/dev/generate_api_doc.py [--check]`）——`api` 容器没挂 `docs/`，在容器里跑写不到宿主机。

## 入门

| 文档 | 内容 |
|---|---|
| [PROJECT_MAP.md](PROJECT_MAP.md) | 代码地图：请求链路、目录职责、常见任务改哪里 |
| [PROJECT_LAYOUT.md](PROJECT_LAYOUT.md) | 目录与分层规则、新文件放哪、禁止事项 |
| [PRD.md](PRD.md) | 产品需求：为谁解决什么问题 |
| [design.md](../design.md) | 桌面端现行设计规范 v5「信号印刷 / Signal Print」（根目录；交互原型 [design-preview.html](../design-preview.html)） |

## 架构与设计

| 文档 | 内容 |
|---|---|
| [architecture/as-built.md](architecture/as-built.md) | 现状架构（实际长什么样） |
| [architecture/MVP_BOUNDARIES.md](architecture/MVP_BOUNDARIES.md) | MVP 边界、依赖方向与文件体量 ratchet |
| [SECURITY_MODEL.md](SECURITY_MODEL.md) | 数据库角色与 RLS 的真实边界和非保证 |
| [architecture/TDD-v2.0.md](architecture/TDD-v2.0.md) | 技术设计 v2.0（最全的一份） |
| [architecture/spec-1.0.md](architecture/spec-1.0.md) | 1.0 工程规格（8 周） |
| [architecture/layers-v3.md](architecture/layers-v3.md) | 分层架构 v3 |
| [AGENT_DESIGN.md](AGENT_DESIGN.md) | Agent 层设计（冻结稿） |
| [architecture/LANGGRAPH_AGENT_SPEC.md](architecture/LANGGRAPH_AGENT_SPEC.md) | Agent 层开发规范（LangGraph + LangSmith，重构期） |
| [architecture/LANGGRAPH_REFACTOR_PLAN.md](architecture/LANGGRAPH_REFACTOR_PLAN.md) | LangGraph + LangSmith 重构计划与工作分发 |
| [RECIPES.md](RECIPES.md) | 配方（Recipe）层：表、运行时、API、新增一版 |
| [TOPIC_PIPELINE.md](TOPIC_PIPELINE.md) | 选题管线 |
| [AUTH_DESIGN.md](AUTH_DESIGN.md) | 认证与权限 |
| [MEMORY_AGENT_ARCHITECTURE.md](MEMORY_AGENT_ARCHITECTURE.md) | 记忆与 Agent 架构 |
| [QUERY_LAYER_DESIGN.md](QUERY_LAYER_DESIGN.md) | 查询层 |
| [RESEARCH_DESIGN.md](RESEARCH_DESIGN.md) | 检索垂直切片 |
| [CREATOR_VOICE_ENGINE.md](CREATOR_VOICE_ENGINE.md) | 文风引擎 |
| [INSIGHTS_ACL_ANALYTICS.md](INSIGHTS_ACL_ANALYTICS.md) | 洞察、ACL、分析 |
| [RSS_COLLECTOR.md](RSS_COLLECTOR.md) | RSS 采集 |
| [architecture/knowledge-os-v1.md](architecture/knowledge-os-v1.md) | 知识库重设计 v1 |
| [architecture/knowledge-os-v2.md](architecture/knowledge-os-v2.md) | 知识库 Agent 化 v2 |
| [architecture/model-connections.md](architecture/model-connections.md) | BYOK 模型连接 |
| [architecture/illustration-pipeline.md](architecture/illustration-pipeline.md) | 配图链路 |
| [architecture/resource-library.md](architecture/resource-library.md) | 资源库与选题线索 |
| [architecture/CHASE_VIRAL.md](architecture/CHASE_VIRAL.md) | 一键追爆款（chase_viral）实验设计 |
| [architecture/SOURCE_ADAPTER.md](architecture/SOURCE_ADAPTER.md) | 爆款源适配（source adapter）ADR |
| [architecture/AUTHOR_TRACKING_PLAN.md](architecture/AUTHOR_TRACKING_PLAN.md) | 作者追踪 / 爆款源适配开发计划（T0.1–T1.9 已落地） |
| [architecture/BROWSER_PUBLISHING_P1.md](architecture/BROWSER_PUBLISHING_P1.md) | 浏览器发布 P1：设备配对与租约 |
| [architecture/BROWSER_PUBLISHING_P2.md](architecture/BROWSER_PUBLISHING_P2.md) | 浏览器发布 P2：审批、安全重试与失败分类 |

## 计划与审计（有日期，读前先看结论）

| 文档 | 内容 |
|---|---|
| [TODO.md](TODO.md) | 开发待办与验收方式 |
| [BACKLOG.md](BACKLOG.md) | 未作事项摘要 |
| [architecture/gap-audit.md](architecture/gap-audit.md) | 架构差距审计 |
| [architecture/agent-refactor-plan.md](architecture/agent-refactor-plan.md) | ASK → 主 Agent 改造方案 |
| [architecture/semantic-fidelity.md](architecture/semantic-fidelity.md) | 语义保真实测 |
| [analysis/](analysis/) | Lazy fetch 可行性报告 |

## 归档

已过期或已被取代的文档统一移入 [`archive/`](archive/README.md)（桌面端阶段性计划在 [`../desktop/docs/archive/`](../desktop/docs/archive/README.md)），不再维护。

## 生成物

| 文件 | 来源 |
|---|---|
| [API.md](API.md) | `scripts/dev/generate_api_doc.py`（宿主机运行；`make apidoc-check` 校验不过期） |
| [reports/](reports/) | 一次性分析页（HTML） |
| [strategy/caobianwangshi.json](strategy/caobianwangshi.json) | 策略样例数据 |
