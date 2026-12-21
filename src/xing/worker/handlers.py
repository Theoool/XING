"""task_type → handler 的注册表。

handler 是**代码**，不是数据。工具声明做成数据库行会失去版本控制，
而这里的映射恰好需要跟着代码走：改了行为就要改文件、跑测试、发版。

两个基础设施 handler 与六个业务 Agent：

- ``echo``：不碰 LLM，用来单独验证「领取 → 执行 → 续租 → 完成 → 依赖推进」。
  先接 LLM 再接队列，出问题时分不清是模型还是并发。
- ``plan_content``：Orchestrator，一条 goal 展开成三个任务（``graphs.planner``）。
- ``expand_topics`` / ``check_opinion`` / ``score_topics``：选题管线的三段。
  展开先采舆论（检索 → 立场池 → 引用立场的候选，``agents.expander``），
  检测独立成一道闸门（``agents.opinion``），最后才打分排序（``agents.scorer``）。
  顺序不能换：没有立场的候选不该进入打分，否则分数会替「凭空想的角度」背书。
- ``deepen_topic``：选定之后的那一步 —— 检索真实材料、抽证据、写完整 brief
  （``agents.deepener``）。整条链只有这里**必须**联网。
- ``research_topic`` / ``write_content`` / ``review_content``：三个执行 Agent。

handler 拿到的是 :class:`~xing.worker.context.TaskContext`（纯值对象），
不是 ORM 对象，也没有 session —— 这样它既改不了 ``tasks.status``，
也不会把 30 秒的模型调用拖进一个长事务。
"""

import asyncio
import functools
from collections.abc import Awaitable, Callable
from typing import Any

from xing.db.worker import bind_worker_tenant
from xing.worker.context import TaskContext

Handler = Callable[[TaskContext], Awaitable[dict[str, Any]]]

_REGISTRY: dict[str, Handler] = {}
#: 迁移期双轨注册表：同一 task_type 的 LangGraph handler 单独存放，不覆盖 legacy。
#: get_handler() 每次按 settings.agent_backend 选择，测试可以在运行中切流。
_GRAPH_REGISTRY: dict[str, Handler] = {}


def handler(task_type: str) -> Callable[[Handler], Handler]:
    """注册 handler，并把执行事务锁进任务所属租户。"""

    def register(fn: Handler) -> Handler:
        if task_type in _REGISTRY:
            raise RuntimeError(f"task_type 已注册: {task_type}")

        @functools.wraps(fn)
        async def scoped(task: TaskContext) -> dict[str, Any]:
            with bind_worker_tenant(
                workspace_id=task.workspace_id,
                user_id=task.created_by,
            ):
                return await fn(task)

        _REGISTRY[task_type] = scoped
        return scoped

    return register


def graph_handler(task_type: str) -> Callable[[Handler], Handler]:
    """注册 LangGraph handler；与 legacy 的 handler() 分开存放。"""

    def register(fn: Handler) -> Handler:
        if task_type in _GRAPH_REGISTRY:
            raise RuntimeError(f"graph_handler 已注册: {task_type}")

        @functools.wraps(fn)
        async def scoped(task: TaskContext) -> dict[str, Any]:
            with bind_worker_tenant(
                workspace_id=task.workspace_id,
                user_id=task.created_by,
            ):
                return await fn(task)

        _GRAPH_REGISTRY[task_type] = scoped
        return scoped

    return register


def get_handler(task_type: str) -> Handler | None:
    """按 agent_backend 选流：langgraph 且已注册时走图，否则回退 legacy。

    旧 handler 已经删掉的 task_type（G1 逐个删）没有 legacy 可回退，直接走图 ——
    此时 ``agent_backend`` 里的 legacy 值不再有意义。
    """
    from xing.core.config import settings

    if settings.agent_backend_for(task_type) == "langgraph":
        graph_fn = _GRAPH_REGISTRY.get(task_type)
        if graph_fn is not None:
            return graph_fn
    legacy = _REGISTRY.get(task_type)
    if legacy is not None:
        return legacy
    return _GRAPH_REGISTRY.get(task_type)


def registered_types() -> list[str]:
    return sorted(set(_REGISTRY) | set(_GRAPH_REGISTRY))


@handler("echo")
async def echo_handler(task: TaskContext) -> dict[str, Any]:
    """回声 handler：睡一会，把 input 原样返回。

    ``fail_with`` 用来在测试里制造失败，验证重试与终态两条路径。
    """
    await asyncio.sleep(float(task.input.get("sleep", 0.2)))

    if code := task.input.get("fail_with"):
        raise RuntimeError(str(code))

    return {"echo": task.input, "task_id": str(task.id)}


# 真实 Agent 的注册。放在文件末尾：它们会反过来导入上面的 ``handler``，
# 若在这里之前导入，装饰器还没定义。依赖方向仍是单向的 worker → agents。
#
# 注册即「这个 task_type 有执行者」。注册表里没有的类型，任务会一直留在
# READY 直到有人实现它 —— 这是可见的失败，比静默当成成功好。
from xing.agents import briefer as _briefer  # noqa: E402,F401
from xing.agents import deepener as _deepener  # noqa: E402,F401
from xing.agents import expander as _expander  # noqa: E402,F401
from xing.agents import fetcher as _fetcher  # noqa: E402,F401
from xing.agents import illustrator as _illustrator  # noqa: E402,F401
from xing.agents import opinion as _opinion  # noqa: E402,F401
from xing.agents import researcher as _researcher  # noqa: E402,F401
from xing.agents import reviewer as _reviewer  # noqa: E402,F401
from xing.agents import rewriter as _rewriter  # noqa: E402,F401
from xing.agents import scorer as _scorer  # noqa: E402,F401
from xing.agents import titles as _titles  # noqa: E402,F401
from xing.agents import voice as _voice  # noqa: E402,F401
from xing.agents import writer as _writer  # noqa: E402,F401

# 洞察引擎的两步：信号挖掘吃原子、产出 creative_signals；原子提取吃正文、
# 产出 knowledge_items。分开注册是因为输入、预算和失败原因都不是一回事。
# 出题（generate_ideas）吃信号、产出 creative_ideas —— 它按「条」计价，
# 与按「篇」计价的挖掘分开记，才知道「找题贵还是读材料贵」。
from xing.creative import ideas as _creative_ideas  # noqa: E402,F401
from xing.creative import signals as _creative_signals  # noqa: E402,F401

# Daily digest + memory extraction are deterministic worker tasks around LLM calls.
from xing.digest import handler as _digest_handler  # noqa: E402,F401

# LangGraph 平台的冒烟竖切（A5）：一张图 + 一次模型调用 + 一行账本。
# 放在最后与上面的真实 Agent 同理：这些都反过来 import 上面的 ``handler``。
# 新代码只写 ``graphs/``，这条 handler 是「handler 只做取输入 → invoke_graph
# → 落结果」的最小示范，业务 Agent 切流时照它接。
from xing.graphs.runtime import invoke_graph  # noqa: E402
from xing.graphs.smoke import AGENT_NAME as SMOKE_AGENT  # noqa: E402
from xing.graphs.smoke import MAX_STEPS as SMOKE_MAX_STEPS  # noqa: E402
from xing.graphs.smoke import SMOKE_GRAPH  # noqa: E402

# 批量导入：每个条目一个任务，按 URL / 文件 / RSS 源 / RSS 条目分派。
from xing.imports import handler as _import_handler  # noqa: E402,F401

# IP insights: profile evidence and opinion-map analysis. Both are Recipes with
# deterministic quote validation around them.
from xing.insights import handler as _insight_handler  # noqa: E402,F401

# 原子提取是 Agent（要调模型），但归在知识域：产物是 knowledge_items。
from xing.knowledge import extractor as _knowledge_extractor  # noqa: E402,F401

# 知识解析不是 Agent：它不调模型，只是把文件读成文本。放在 worker 侧注册
# 是因为它是「一次几秒到几十秒的 I/O + CPU」，不能压在请求里。
from xing.knowledge import handler as _knowledge_handler  # noqa: E402,F401
from xing.knowledge import reindex as _knowledge_reindex  # noqa: E402,F401
from xing.memory import handler as _memory_handler  # noqa: E402,F401
from xing.recipes import brief_handler as _brief_handler  # noqa: E402,F401
from xing.recipes import draft_handler as _draft_handler  # noqa: E402,F401
from xing.recipes import humanize_handler as _humanize_handler  # noqa: E402,F401

# S3 capability runtime: one task type runs a versioned Recipe. The task input
# names the Recipe; the registry supplies steps, schemas, allowlist and budget.
from xing.recipes import task_handler as _recipe_task_handler  # noqa: E402,F401
from xing.recipes import variant_handler as _variant_handler  # noqa: E402,F401
from xing.rss import handler as _rss_handler  # noqa: E402,F401

# 一键追爆款：analyze_viral（拆解+角度）→ generate_viral_draft（成稿）。
from xing.viral import handler as _viral_handler  # noqa: E402,F401


@handler("agent_smoke")
async def agent_smoke(task: TaskContext) -> dict[str, Any]:
    """冒烟：跑一次最小的 LangGraph 图，返回结构化回答。"""
    return await invoke_graph(
        SMOKE_GRAPH,
        task,
        agent_name=SMOKE_AGENT,
        input={"question": str(task.input.get("question") or "平台冒烟：回答一句话")},
        goal="冒烟：验证 LangGraph 竖切（agent_runs + llm_calls）",
        max_steps=SMOKE_MAX_STEPS,
    )


# B 泳道（产线/洞察/选题深挖）的 LangGraph handler 注册。
from xing.worker import graph_creative as _graph_creative  # noqa: E402,F401
from xing.worker import graph_illustrator as _graph_illustrator  # noqa: E402,F401
from xing.worker import graph_insights as _graph_insights  # noqa: E402,F401
from xing.worker import graph_planner as _graph_planner  # noqa: E402,F401
from xing.worker import graph_production as _graph_production  # noqa: E402,F401
from xing.worker import graph_recipe as _graph_recipe  # noqa: E402,F401
from xing.worker import graph_topics as _graph_topics  # noqa: E402,F401

# C 泳道（多步/助手）的 LangGraph handler 注册。
from xing.worker import graph_writer as _graph_writer  # noqa: E402,F401
