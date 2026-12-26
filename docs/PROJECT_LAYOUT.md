# 工程目录规范

> 目标只有一个：**新人打开仓库，能在 30 秒内判断「新文件该放哪」**。
> 本文是目录的唯一约定；改目录先改本文。

## 1. 分层与依赖方向

```
api  ──▶  schemas
 │
 ├──▶  services  ──▶  models / db
 │        │
 │        └──▶  <domain>/     纯领域逻辑（content / editorial / knowledge ...）
 │
 ├──▶  worker   ──▶  services
 └──▶  agents   ──▶  services / <domain>
```

依赖只能**向下**，不允许回指：

- `models/` 不 import `services/`、`api/`；
- `<domain>/` 不 import `services/`、`api/`，也不直接开数据库会话；
- `services/` 是唯一可以「事务 + ORM + 领域包」一起用的层；
- `services/` ↔ `graphs/` 是允许的**双向编排关系**：`services/` 负责「事务 + ORM + 事务性编排」，并作为入口驱动 LangGraph 图（`agent_service` / `ask_service` / `conversation_service` / `lead_service`）；
  `graphs/` 是纯 LangGraph 编排层，不开数据库会话，节点需要读写数据时回调 `services/`。两者都不得 import `api/`、`worker/`；`services/` 仍不得直接 import `xing.llm` 与 `langchain*`。
- `api/` 只做参数校验、鉴权、调 service、序列化，不写业务分支；
- `api/v1/` 按业务域分包（identity / discovery / creation / production / knowledge / platform），
  每个子包只有一个 `router.py` 做聚合，域内模块平铺、不嵌套第三层。

依赖方向由 `make architecture-check`（`scripts/dev/check_architecture.py`）在 CI 中强制；
新增越层依赖直接失败，历史债务登记在 `scripts/dev/architecture_baseline.json`，只减不增。

## 1.1 事务与租户会话

- `async with SessionLocal()` / `async with WorkerSession()` 是事务边界：session context 正常退出 commit，异常 rollback。
- service 正常写库只 `flush()`，不裸 `commit()`；确实要在外部 I/O 前结束事务的少量入口使用 `commit_phase()`，并由架构检查维护白名单。
- 业务 `WorkerSession` 必须处于 `bind_worker_tenant` / `set_worker_tenant` 上下文，默认使用 `xing_worker_scoped`（含无 actor 的系统任务）。
- 只有队列领取、调度、维护等跨租户运维操作可以显式使用 `privileged_worker_session()`（`xing_worker` / BYPASSRLS）。

## 2. 新文件放哪（决策表）

| 你要写的东西 | 放哪 | 命名 |
|---|---|---|
| HTTP 端点 | `src/xing/api/v1/<context>/` | 先在 6 个业务域里选一个，再按资源建 `<resource>.py` |
| 请求 / 响应模型 | `src/xing/schemas/` | `<domain>.py` |
| 数据表映射 | `src/xing/models/` | `<domain>.py` |
| 跨表编排、事务、权限 | `src/xing/services/` | `<domain>_service.py` |
| 可脱离数据库单测的算法 | `src/xing/<domain>/` | 按职责命名，如 `content/segments.py` |
| 后台任务处理器 | `src/xing/worker/` 或 `<domain>/handler.py` | 与任务名一致 |
| 模型网关（工厂/账本/结构化输出） | `src/xing/llm/` | 见 LANGGRAPH_AGENT_SPEC.md §3；`agents/` 已清空，不要再建 |
| Agent 图（LangGraph） | `src/xing/graphs/` | `<agent_name>.py`，见 LANGGRAPH_AGENT_SPEC.md §3 |
| 提示词模板与提示词块 | `src/xing/prompts/` | `<agent>.py` 或 `blocks.py`，纯模板不碰 IO |
| 一次性回填、修复 | `scripts/db/` | 动词开头：`backfill_*`、`repair_*` |
| 离线评测、实验 | `scripts/eval/` | `eval_*`、`audit_*` |
| 本地联调、冒烟、文档生成 | `scripts/dev/` | `check_*`、`smoke_*`、`generate_*` |
| 设计、架构、决策记录 | `docs/` | 大写下划线，如 `AUTH_DESIGN.md` |
| 官方网站 / 产品落地页 | `website/` | 独立静态站：`index.html` + `styles.css` + `main.js`，不 import 后端或桌面端代码 |

**仓库根目录不放任何 `.py`**（`pyproject.toml` 除外）。临时脚本一律进 `.workbuddy/tmp/`（已 gitignore），
验证完要么合并进 `scripts/` 对应子目录，要么删除，不允许留在源码树里。

## 3. 领域包与应用服务的边界

同名领域同时出现在 `services/x_service.py` 和 `x/` 时，按下面切：

- `x/`：无 IO 的纯逻辑，输入输出都是普通对象，可以单测到 100%；
- `services/x_service.py`：编排——取数据、开事务、调 `x/`、写回、发事件。

例如 `knowledge/` 负责解析与切块，`services/knowledge_service.py` 负责落库、权限与重排索引。
不要把 ORM 查询写进领域包，也不要把文本算法写进 service。

## 4. 脚本的生命周期

1. 临时验证：`.workbuddy/tmp/`；
2. 需要复用：按上表进 `scripts/{db,eval,dev}/`，并写清 `--help` 与默认 dry-run；
3. 成为固定流程：接进 `Makefile` / `dev.sh`，再从脚本目录删除入口重复项；
4. 一次性脚本跑完即删，历史留在 git，不留尸体。

`scripts/` 根目录只放 `*.sql` 角色脚本、`backup.sh`（全量备份入口，用法见 `scripts/README.md`）与 `README.md`，不再平铺 `.py`。

## 5. 测试目录

`tests/` 与 `src/xing/` 镜像：一个源模块对应一个 `test_<module>.py`；
跨层链路用 `test_<flow>.py`（如 `test_api_flow.py`、`test_editorial_api.py`）。
SQL 级回归放 `tests/sql/`。

## 6. 禁止事项

- 在 `src/xing/` 下新建「临时」「new」「v2」「old」这类目录或文件；
- 同一个功能同时保留两套实现（旧实现要么删，要么在文件头标 `DEPRECATED` 并给出替代路径）；
- 空包：没有 `.py` 源码的目录直接删除，不靠 `__pycache__` 占位；
- 把数据库 dump、截图、openapi 快照放进仓库（`backups/`、`.workbuddy/` 均已 gitignore）。
