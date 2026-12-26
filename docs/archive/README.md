# 归档文档

> 本目录只放**已过期 / 已被取代**的设计与计划文档：不再维护，也不代表现状。
> 现行基线：桌面端设计规范见根目录 [`design.md`](../../design.md)；现状架构见 [`../architecture/as-built.md`](../architecture/as-built.md)；文档总索引见 [`../README.md`](../README.md)。

| 文档 | 来源 | 归档原因 |
|---|---|---|
| [design-v3.1-paper-edition.md](design-v3.1-paper-edition.md) | 2026-12-20 新增 | v3.1「纸本编辑部」设计提案；视觉方向已被 v5 Signal Print 取代，信息架构/迁移结论仍被 `desktop/docs/V3_1_SIGNAL_PRINT.md` 引用 |
| [DESIGN-web-v2.md](DESIGN-web-v2.md) | 原 `docs/DESIGN.md` | 适用对象 `web/` 已不存在；桌面端设计规范改为根目录 `design.md` |
| [style-directions-v5.html](style-directions-v5.html) | 原根目录 `style-directions.html` | v5 风格提案探索稿；最终原型为 `desktop/docs/design-preview.html` |
| [AGENT_DESIGN.md](AGENT_DESIGN.md) | 原 `docs/AGENT_DESIGN.md`（冻结稿 v1） | 描述已删除的自研 `agents/` runtime；现行 Agent 规范见 `../architecture/LANGGRAPH_AGENT_SPEC.md`，现状见 `../architecture/as-built.md` |
| [spec-1.0.md](spec-1.0.md) | 原 `docs/architecture/spec-1.0.md` | 2026-11-28 的 1.0 工程规格（8 周计划，基线 23 表 / 32 端点）；已被 `../architecture/as-built.md` / `../architecture/layers-v3.md` 取代 |
| [gap-audit.md](gap-audit.md) | 原 `docs/architecture/gap-audit.md` | 2026-11-28 架构差距审计（引用已不存在的 `web/src`）；结论已并入 `TDD-v2.0.md` / `layers-v3.md` |
| [TODO-2026-12-03.md](TODO-2026-12-03.md) | 原 `docs/TODO.md` | 2026-12-03 的开发待办快照（46 表 / 148 端点 / 382 passed）；未作事项以 `../BACKLOG.md` 为准 |
| [analysis/](analysis/) | 原 `docs/analysis/` | 2026-12-12 lazy fetch benchmark 输出 3 篇 + 2026-12-16 公众号排版调研 1 篇，一次性分析 |
| [LANGGRAPH_REFACTOR_PLAN.md](LANGGRAPH_REFACTOR_PLAN.md) | 原 `docs/architecture/LANGGRAPH_REFACTOR_PLAN.md` | 2026-12 LangGraph + LangSmith 重构计划（G1 已收口）；现行规范见 `../architecture/LANGGRAPH_AGENT_SPEC.md` |
| [AUTHOR_TRACKING_PLAN.md](AUTHOR_TRACKING_PLAN.md) | 原 `docs/architecture/AUTHOR_TRACKING_PLAN.md` | 作者追踪 / 爆款源适配开发计划（T0.1–T1.9 已落地，文件自述保留为任务拆分原始记录）；现行契约见 `../architecture/SOURCE_ADAPTER.md` |
| [CHASE_VIRAL.md](CHASE_VIRAL.md) | 原 `docs/architecture/CHASE_VIRAL.md` | 一键追爆款（chase_viral）实验设计；代码已合入 main |
| [reports/](reports/) | 原 `docs/reports/` 的两份 12-12 HTML | 2026-12-12 两份 lead 一次性分析页（线索匹配算法取证实录、系统重设计） |

桌面端阶段性计划（v3 重构方案、v4 改造、API 盘点、未实现清单、后端缺口）在 [`../../desktop/docs/archive/`](../../desktop/docs/archive/)。
