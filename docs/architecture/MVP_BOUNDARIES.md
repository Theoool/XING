# MVP 边界与模块约束

## 结论

XING 继续采用**模块化单体**，不拆微服务，但不再把所有能力无边界地塞进同一层：

- **MVP 核心链路**必须保持单仓库、单数据库、单队列可运行；
- 新能力必须先标明所属 bounded context、数据归属和入口，再决定是否进入核心；
- 依赖方向由测试约束，文件规模按 ratchet 管理；
- 大型 service/view/API 通过包化拆分保留兼容入口，不在一轮中重写业务语义。

## Bounded Contexts

| 领域 | 主要目录 | 拥有的数据/职责 | MVP |
| --- | --- | --- | --- |
| Identity & Workspace | `api/v1/identity`、`workspace_service.py`、`auth_service.py`、`member_service.py` | 用户、会话、工作区、成员、角色、邀请 | 是 |
| Asset Library & Knowledge | `asset_service.py`、`content_service.py`、`import_service.py`、`knowledge/`、`retrieval/`、`search/` | 内容资产、版本、导入、知识条目、检索 | 是 |
| Discovery | `rss/`、`hotlist/`、`services/lead*`、`brief_service.py`、`api/v1/discovery` | RSS、热榜、事件、线索、判据、匹配 | 是 |
| Creation | `creative/`、`recipes/`、`agents/`、`style/`、`voice_service.py` | 创作会话、创意、Recipe、Agent、文风、写作 | 是 |
| Editorial & Workflow | `editorial/`、`services/editorial*`、`workflow/`、`topic*`、`production`、`publication*` | 选题、编辑流、工作流聚合、审批、作品、发布 | 是 |
| Operations Platform | `worker/`、`services/task_service.py`、`storage/`、`cache/`、`api/v1/platform` | 队列、任务、对象存储、缓存、健康检查、配置 | 是（基础设施） |
| Extensions / Experiments | `illustrations`、`insights`、`memory`、`digest`、社媒变体、高级分析 | 以独立模块接入，不反向侵入核心实体 | 否 |

公共的 `models/` 只描述持久化形状，`schemas/` 只描述边界 payload，`core/` 只放配置/错误/权限/通用门禁。
业务编排留在 `services/`；路由只做参数绑定、鉴权和调用 service。

## 允许的依赖方向

```text
api ──► services ──► models / schemas / core
 │                         ▲
 └──────────► schemas ─────┘
worker ──► services ──► models / schemas / core
```

硬规则（由 `tests/test_architecture_boundaries.py` 扫描）：

1. `services/` 不导入 `xing.api`、`xing.main`；不反向依赖路由。
2. `schemas/` 不导入 `services` / `api` / `worker`；不与 ORM 循环依赖。
3. `models/` 不导入 `api` / `services` / `worker`。
4. `worker/` 不导入 `api`；队列层只调用 service 和领域模块。
5. 新路由必须经 service/schema，不在路由里写跨表业务逻辑。
6. 跨领域协作优先调用对方公开函数；禁止为了省一层把另一个领域的 ORM 写操作复制进来。

## 文件体量 ratchet

当前已处理的重点文件：

| 文件 | 修复前 | 现在 | 说明 |
| --- | ---: | ---: | --- |
| `services/creative_service.py` | 1899 | 113 | 兼容门面，实现拆到 `services/creative/`（最大模块 552 行） |
| `services/workflow_service.py` | 1892 | 111 | 兼容门面，实现拆到 `services/workflow/`（最大模块 703 行） |
| `views/LibraryView.vue` | 3025 | 452 | 控制器、弹窗、样式分别拆出 |
| `views/DiscoverView.vue` | 2097 | 497 | 控制器与样式拆出 |
| `api/index.ts` | 1807 | 15 | 仅作 facade，领域 API 在 `api/index/` |

架构测试对这些文件使用严格预算，对其他超大存量文件记录当前上限作为 ratchet：
**只能下降，不能增长**。新增 Python/TS 模块目标不超过 800 行；新增 Vue 文件目标不超过 600 行。

## 新功能准入门槛

1. 先写清所属领域和是否属于 MVP；不属于的放 Extensions，默认 feature flag/独立路由。
2. 新数据表：迁移 + ORM + RLS/权限策略 + RLS 集成测试 + 清理/保留策略。
3. 新 API：schema + service + 契约测试 + 前端 API 领域模块 + 类型检查。
4. 新长耗时动作：只创建 task，由 worker 执行；请求线程不直接跑模型。
5. 新发布质量能力必须接入离线 `eval-gate`；影响真实模型效果的变更还要提供付费评测报告。
6. 跨领域共享逻辑抽到 `services/` 或 `core/`；不要从另一条路由/巨型 view 直接复制。

## 已知剩余债务

`views/library/useLibraryController.ts` 仍承担 Library 页的多组动作（约 1200 行），已设 ratchet
防止继续膨胀；下一步按导入队列、资产详情动作和只读筛选拆成三个 composable。当前拆出一轮
保持交互和 API 行为不变，避免在未补浏览器回归前做过大状态重构。
