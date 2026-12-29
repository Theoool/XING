"""提示词评测台（prompt lab）：回放真实请求，比较提示词变体。

不为了测提示词去改生产代码，也不依赖上游重跑：样本来自 ``llm_calls.request``
里实际发给模型的两条消息，参数从 ``model_connections`` 解析（与线上同一连接）。

五个子命令，一条闭环：

    # 1) 采样：从一个 prompt_id 的真实调用里导出固定 case（去重、跨题目）
    python scripts/eval/prompt_lab.py collect --prompt-id xing/writer \\
        --days 7 --limit 8 --one-per-title

    # 2) 试跑：base = 原样；变体文件 .txt 只换 system，.json 可换 system/user/messages
    #    改完代码后的候选提示词可先导出成变体文件再对比：
    #    python scripts/eval/prompt_lab.py dump \\
    #        --target xing.prompts.articles:ARTICLE_SYSTEM \\
    #        --out .workbuddy/tmp/prompt_lab/variants/writer_v6.txt
    python scripts/eval/prompt_lab.py run --prompt-id xing/writer \\
        --variant base --variant cand=path/to/system.txt --runs 3

    # 3) 看报告：每次 run 结束自动写 report.md 与 report.html
    #    （html 子命令还可把全部 run 合成一页：--run all / latest）

    # 4) 盲评：把两个变体的同题稿匿名成 A/B，可人工看，也可 --live 让模型判
    python scripts/eval/prompt_lab.py judge --run latest --a base --b cand
    XING_ALLOW_PAID_EVALS=1 python scripts/eval/prompt_lab.py judge \\
        --run latest --a base --b cand --live

还有三个派生入口：

- ``collect --from-task <id> [--rebuild]``：把某次真实写稿任务变成 case；``--rebuild``
  用当前 system + ``_build_prompt`` 重拼 user（改了装配后的回归）。
- ``ablate``：按空行把 system/user 切块，逐块删掉（full + drop-NN），看删掉哪块
  让输出变化最大——定位根因用。
- ``serve``：本地交互调试台，浏览器里改 system/user → 试跑 → 与原版并排看，
  满意后保存为变体文件再回放/盲评。

纪律（与审计结论一致）：

- 每个变体默认重复 ``--runs 3``。同 prompt 单次 slop 波动约 ±5，一次不能说明问题。
- ``slop``、段落指标只作诊断，不拿来当「改 prompt 直到分数变绿」的目标。
- 结构化输出（``output_mode`` 为 json_schema / function_calling / json_mode）按
  ``schema_id + schema_hash`` 找回 pydantic 类后走线上同一个 ``structured()``
  降级链回放；``output_mode=text`` 走裸 /chat/completions，与生产请求体一致。
- 样本与运行产物都落在 ``.workbuddy/tmp/prompt_lab/``（已 gitignore，含证据原文）。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import importlib
import json
import os
import pkgutil
import random
import re
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / ".workbuddy" / "tmp" / "prompt_lab"
CASES = LIB / "cases"
RUNS = LIB / "runs"

#: 提示词脚手架标签不该出现在成稿里。命中说明模型把提示词抄进了正文。
LEAK_MARKERS = (
    "【事实纪律",
    "【优先级】",
    "【你的表达习惯】",
    "【硬约束】",
    "【作者的声音】",
    "【体裁：",
    "【输出】",
    "请直接输出正文",
    "写作简报（",
    "按节证据",
    "作者档案（",
    "这个号的写作纪律",
    "语感参照",
    "【案例素材",
)

RISK_MEDIUM_PLUS = {"MEDIUM", "HIGH"}


# ==============================================================
# 通用小工具
# ==============================================================


def slugify(prompt_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", prompt_id).strip("_").lower()


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def canonical(messages: Sequence[dict[str, Any]]) -> str:
    return json.dumps(list(messages), ensure_ascii=False, sort_keys=True)


def messages_hash(messages: Sequence[dict[str, Any]]) -> str:
    return hashlib.sha256(canonical(messages).encode("utf-8")).hexdigest()


def extract_title(messages: Sequence[dict[str, Any]]) -> str:
    user = user_text(messages)
    for pattern in (r"标题：([^\n]+)", r"写作目标：([^\n]+)"):
        found = re.search(pattern, user)
        if found:
            return found.group(1).strip()[:60]
    for line in user.splitlines():
        cleaned = line.strip().strip("#").strip()
        if cleaned:
            return cleaned[:60]
    return ""


def normalize_role(role: Any) -> str:
    """LangChain 落库的消息角色是 human / ai；Chat Completions 只认 user / assistant。"""
    text = str(role or "user")
    return {"human": "user", "ai": "assistant"}.get(text, text)


def normalize_messages(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"role": normalize_role(item.get("role")), "content": item.get("content", "")}
            for item in messages]


def user_text(messages: Sequence[dict[str, Any]]) -> str:
    parts: list[str] = []
    for item in messages:
        if normalize_role(item.get("role")) == "user":
            content = item.get("content")
            parts.append(content if isinstance(content, str) else str(content))
    return "\n".join(parts)


def system_text(messages: Sequence[dict[str, Any]]) -> str:
    for item in messages:
        if normalize_role(item.get("role")) == "system":
            content = item.get("content")
            return content if isinstance(content, str) else str(content)
    return ""


def require_paid(mode: str) -> None:
    if os.environ.get("XING_ALLOW_PAID_EVALS") != "1":
        raise SystemExit(
            f"{mode} 会真实调用模型并花钱。确认后设置 XING_ALLOW_PAID_EVALS=1 再运行。"
        )


# ==============================================================
# 1) collect：从 llm_calls 导出固定 case
# ==============================================================


async def _task_context_of(task_id: str) -> Any:
    """从 tasks 表构造 :class:`TaskContext`（不写库，供 rebuild 用）。"""
    from uuid import UUID

    from sqlalchemy import text

    from xing.db.worker import privileged_worker_session
    from xing.worker.context import TaskContext

    async with privileged_worker_session() as session:
        row = (
            await session.execute(
                text(
                    "select id, workspace_id, task_type, input, retry_count, max_retries, "
                    "error, depends_on, priority, created_by from tasks where id = :id"
                ),
                {"id": task_id},
            )
        ).first()
    if row is None:
        raise SystemExit(f"找不到 task：{task_id}")
    error = row.error if isinstance(row.error, dict) else {}
    return TaskContext(
        id=row.id,
        workspace_id=row.workspace_id,
        task_type=row.task_type,
        input=dict(row.input or {}),
        retry_count=int(row.retry_count or 0),
        max_retries=int(row.max_retries or 0),
        grace_attempts=int(error.get("grace_attempts") or 0),
        depends_on=tuple(UUID(str(item)) for item in (row.depends_on or [])),
        priority=int(row.priority or 0),
        created_by=row.created_by,
    )


async def _rebuild_writer_messages(task: Any) -> tuple[str, list[dict[str, str]]]:
    """用**当前**代码重走一遍写稿 prepare：system 取 articles，user 取 _build_prompt。"""
    from xing.prompts import compose
    from xing.worker import graph_writer_support as legacy

    payload = dict(task.input or {})
    brief = str(payload.get("brief") or "").strip()
    if not brief:
        raise SystemExit("任务 input 没有 brief，不能 --rebuild")
    title = str(payload.get("title") or legacy._fallback_title(brief)).strip()
    content_type = str(payload.get("content_type") or "ARTICLE")
    await legacy._resolve_actor(task)
    await legacy._assert_owned(task)
    research = await legacy._read_research(task)
    evidence = await legacy._load_evidence(task)
    brief_doc = legacy._read_brief_doc(task)
    context = await legacy._load_context(
        task,
        brief_doc=brief_doc,
        title=title,
        cited_event_ids=[item.event_id for item in evidence],
    )
    raw_lead = payload.get("source_lead")
    source_lead = raw_lead if isinstance(raw_lead, dict) and raw_lead else None
    narrative = await legacy._load_narrative(task)
    prompt = legacy._build_prompt(
        title=title,
        content_type=content_type,
        brief=brief,
        source_lead=source_lead,
        research=research,
        evidence=evidence,
        brief_doc=brief_doc,
        context=context,
        max_chars=legacy._max_chars(task),
        narrative=narrative,
    )
    messages = [
        {"role": "system", "content": compose.article_system()},
        {"role": "user", "content": prompt},
    ]
    return title, messages


async def _collect_from_task(args: argparse.Namespace) -> int:
    """把某次写稿任务变成固定 case：默认取当时真正发出的请求，--rebuild 按当前代码重拼。"""
    from sqlalchemy import text

    from xing.db.worker import privileged_worker_session

    task = await _task_context_of(args.from_task)
    payload = dict(task.input or {})
    title = str(payload.get("title") or "").strip()
    if args.rebuild:
        title, messages = await _rebuild_writer_messages(task)
        prompt_id = "xing/writer"
        meta = {
            "prompt_version": "rebuilt",
            "purpose": "generate",
            "output_mode": "text",
            "schema_id": None,
            "schema_hash": None,
            "model_name": None,
            "source_call_id": None,
            "created_at": datetime.now(UTC).isoformat(),
        }
    else:
        async with privileged_worker_session() as session:
            row = (
                await session.execute(
                    text(
                        "select c.id, c.prompt_id, c.prompt_version, c.purpose, c.output_mode, "
                        "c.schema_id, c.schema_hash, c.model_name, c.request, c.started_at "
                        "from llm_calls c join agent_runs r on r.id = c.run_id "
                        "where r.task_id = :tid and c.status = 'SUCCEEDED' "
                        "and c.request ? 'messages' and c.purpose <> 'embed' "
                        "and (:pid = '' or c.prompt_id = :pid) "
                        "order by c.started_at desc limit 1"
                    ),
                    {"tid": args.from_task, "pid": args.prompt_id or ""},
                )
            ).first()
        if row is None:
            raise SystemExit("该任务没有可回放的模型调用；加 --rebuild 用当前提示词重新拼装")
        request = row.request if isinstance(row.request, dict) else {}
        raw_messages = request.get("messages") if isinstance(request, dict) else None
        if not isinstance(raw_messages, list) or not raw_messages:
            raise SystemExit("call.request 里没有 messages；加 --rebuild 用当前提示词重新拼装")
        messages = normalize_messages(
            [dict(item) for item in raw_messages if isinstance(item, dict)]
        )
        title = title or extract_title(messages)
        prompt_id = str(row.prompt_id or args.prompt_id or "xing/writer")
        meta = {
            "prompt_version": row.prompt_version,
            "purpose": row.purpose,
            "output_mode": row.output_mode,
            "schema_id": row.schema_id,
            "schema_hash": row.schema_hash,
            "model_name": row.model_name,
            "source_call_id": str(row.id),
            "created_at": row.started_at.isoformat() if row.started_at else None,
        }

    out_dir = (
        Path(args.cases_dir).resolve()
        if args.cases_dir
        else CASES / slugify(prompt_id)
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    digest = messages_hash(messages)
    case = {
        "schema": "prompt-lab.case.v1",
        "case_id": digest[:12],
        "prompt_id": prompt_id,
        **meta,
        "workspace_id": str(task.workspace_id),
        "source_task_id": str(task.id),
        "rebuilt": bool(args.rebuild),
        "title": title,
        "messages": messages,
    }
    path = out_dir / f"{case['case_id']}.json"
    path.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mode = "rebuild" if args.rebuild else "replay"
    print(f"{mode}: {path} (title={title[:34]}...)")
    return 0


async def collect_cases(args: argparse.Namespace) -> int:
    from sqlalchemy import text

    from xing.db.worker import dispose, privileged_worker_session

    if getattr(args, "from_task", ""):
        return await _collect_from_task(args)
    if not args.prompt_id:
        raise SystemExit("collect 需要 --prompt-id（用 --from-task 时可省略）")

    out_dir = Path(args.cases_dir).resolve() if args.cases_dir else CASES / slugify(args.prompt_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    scan = args.scan or max(args.limit * 40, 200)
    query = text(
        "select id, prompt_version, purpose, output_mode, schema_id, schema_hash, model_name, "
        "workspace_id, request, started_at "
        "from llm_calls "
        "where prompt_id = :pid and status = 'SUCCEEDED' and request ? 'messages' "
        "and started_at > now() - make_interval(days => :days) "
        "and (:purpose = '' or purpose = :purpose) "
        "and (:om = '' or output_mode = :om) "
        "order by started_at desc limit :scan"
    )
    try:
        async with privileged_worker_session() as session:
            rows = (
                await session.execute(
                    query,
                    {
                        "pid": args.prompt_id,
                        "days": args.days,
                        "purpose": args.purpose or "",
                        "om": args.output_mode or "",
                        "scan": scan,
                    },
                )
            ).all()
    finally:
        await dispose()

    if args.list:
        existing = sorted(out_dir.glob("*.json"))
        print(f"{len(existing)} case(s) in {out_dir}")
        for path in existing:
            data = json.loads(path.read_text(encoding="utf-8"))
            print(
                f"  {data['case_id']}  {data.get('purpose') or '-':11s} "
                f"{(data.get('title') or '')[:48]}"
            )
        return 0

    seen_hashes: set[str] = set()
    seen_titles: set[str] = set()
    # 库里已有同 hash 的 case 不重复导出
    for path in out_dir.glob("*.json"):
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        seen_hashes.add(messages_hash(old.get("messages") or []))
        if old.get("title"):
            seen_titles.add(str(old["title"]))

    added = 0
    skipped = 0
    for row in rows:
        if added >= args.limit:
            break
        request = row.request or {}
        raw_messages = request.get("messages") if isinstance(request, dict) else None
        if not isinstance(raw_messages, list) or not raw_messages:
            skipped += 1
            continue
        messages = normalize_messages(
            [dict(item) for item in raw_messages if isinstance(item, dict)]
        )
        digest = messages_hash(messages)
        if digest in seen_hashes:
            skipped += 1
            continue
        title = extract_title(messages)
        if args.one_per_title and title and title in seen_titles:
            skipped += 1
            continue
        case = {
            "schema": "prompt-lab.case.v1",
            "case_id": digest[:12],
            "prompt_id": args.prompt_id,
            "prompt_version": row.prompt_version,
            "purpose": row.purpose,
            "output_mode": row.output_mode,
            "schema_id": row.schema_id,
            "schema_hash": row.schema_hash,
            "model_name": row.model_name,
            "workspace_id": str(row.workspace_id) if row.workspace_id else None,
            "source_call_id": str(row.id),
            "created_at": row.started_at.isoformat() if row.started_at else None,
            "title": title,
            "messages": messages,
        }
        (out_dir / f"{case['case_id']}.json").write_text(
            json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        seen_hashes.add(digest)
        if title:
            seen_titles.add(title)
        added += 1
    print(f"collected {added} new case(s), skipped {skipped} (dir={out_dir})")
    return 0


# ==============================================================
# 2) scoring：硬契约 + 诊断指标（不参与「调绿」决策）
# ==============================================================


def _paragraphs(text: str) -> list[str]:
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def score_text(text: str, *, with_slop: bool) -> dict[str, Any]:
    """一段模型输出 → 可聚合的指标。slop 只在明确是文章输出时才扫。"""
    paragraphs = _paragraphs(text)
    lengths = [len("".join(p.split())) for p in paragraphs]
    leaks = [marker for marker in LEAK_MARKERS if marker in text]
    result: dict[str, Any] = {
        "chars": len("".join(text.split())),
        "paragraphs": len(paragraphs),
        "mean_paragraph": round(sum(lengths) / len(lengths), 1) if lengths else 0.0,
        "leaks": leaks,
        "slop": None,
        "slop_risk": None,
        "slop_hits": [],
    }
    if with_slop and text.strip():
        from xing.style import slop

        scan = slop.scan(text)
        result["slop"] = int(scan.get("score") or 0)
        result["slop_risk"] = str(scan.get("risk") or "")
        result["slop_hits"] = [
            f"{hit.get('pattern')}x{hit.get('count')}" for hit in scan.get("hits") or []
        ]
    return result


# ==============================================================
# 3) variant：base 或覆盖 system / user / 整组 messages
# ==============================================================


@dataclass(frozen=True, slots=True)
class Variant:
    name: str
    path: Path | None = None

    def snapshot_text(self) -> str | None:
        if self.path is None:
            return None
        return self.path.read_text(encoding="utf-8")


def parse_variant(raw: str) -> Variant:
    if "=" not in raw:
        if raw != "base":
            raise SystemExit(f"--variant 需要 name=path 或 base（收到 {raw!r}）")
        return Variant(name="base")
    name, path = raw.split("=", 1)
    name = name.strip()
    if not name or name == "base":
        raise SystemExit("变体名不能为空，也不能叫 base")
    return Variant(name=name, path=Path(path).expanduser().resolve())


def apply_variant(case: dict[str, Any], variant: Variant) -> list[dict[str, Any]]:
    """把变体应用到 case 的 messages 上；返回新的消息列表，不改原 case。"""
    messages = normalize_messages([dict(item) for item in case.get("messages") or []])
    if variant.path is None:
        return messages
    suffix = variant.path.suffix.lower()
    if suffix == ".txt":
        override = variant.path.read_text(encoding="utf-8").strip()
        for item in messages:
            if item.get("role") == "system":
                item["content"] = override
                return messages
        return [{"role": "system", "content": override}, *messages]
    if suffix != ".json":
        raise SystemExit(f"变体文件只支持 .txt / .json：{variant.path}")
    data = json.loads(variant.path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("messages"), list):
        return [dict(item) for item in data["messages"]]
    if isinstance(data, dict):
        if "system" in data:
            replaced = False
            for item in messages:
                if item.get("role") == "system":
                    item["content"] = str(data["system"])
                    replaced = True
                    break
            if not replaced:
                messages.insert(0, {"role": "system", "content": str(data["system"])})
        if "user" in data:
            replaced = False
            for item in messages:
                if item.get("role") == "user":
                    item["content"] = str(data["user"])
                    replaced = True
                    break
            if not replaced:
                messages.append({"role": "user", "content": str(data["user"])})
        return messages
    raise SystemExit(f"变体 JSON 需为 {{messages}} 或 {{system, user}}：{variant.path}")


# ==============================================================
# 4) 调用模型：text 走裸 HTTP，structured 走线上同一个 structured()
# ==============================================================


def _schema_registry() -> list[type[Any]]:
    """扫描 ``xing.schemas`` 里的全部 BaseModel 子类（按名字 / 指纹匹配 schema_id）。"""
    from pydantic import BaseModel

    import xing.schemas as schema_pkg

    found: list[type[Any]] = []
    for info in pkgutil.iter_modules(schema_pkg.__path__):
        try:
            module = importlib.import_module(f"xing.schemas.{info.name}")
        except ImportError:
            continue
        for attr in vars(module).values():
            if (
                isinstance(attr, type)
                and issubclass(attr, BaseModel)
                and attr is not BaseModel
                and getattr(attr, "__module__", "") == module.__name__
            ):
                found.append(attr)
    return found


def _schema_hash(cls: type[Any]) -> str:
    body = json.dumps(cls.model_json_schema(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def find_schema(schema_id: str, schema_hash: str | None) -> type[Any]:
    candidates = [cls for cls in _schema_registry() if cls.__name__ == schema_id]
    if schema_hash:
        for cls in candidates:
            if _schema_hash(cls) == schema_hash:
                return cls
    if candidates:
        return candidates[0]
    raise SystemExit(f"找不到 schema 类 {schema_id!r}（case 来自旧版本？）")


async def _call_text(
    client: Any,
    spec: Any,
    *,
    messages: Sequence[dict[str, Any]],
    model: str,
    max_tokens: int,
    temperature: float | None,
    enable_thinking: bool | None,
    timeout: float,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": list(messages),
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if enable_thinking is not None:
        payload["enable_thinking"] = enable_thinking
    url = spec.base_url.rstrip("/") + "/chat/completions"
    started = time.perf_counter()
    last_error = ""
    for attempt in range(2):
        try:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {spec.api_key}"},
                json=payload,
                timeout=timeout,
            )
            response.raise_for_status()
            data = response.json()
            choice = (data.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            content = message.get("content") or ""
            if isinstance(content, list):
                content = "".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict)
                )
            usage = data.get("usage") or {}
            return {
                "status": "ok",
                "text": str(content).strip(),
                "input_tokens": usage.get("prompt_tokens"),
                "output_tokens": usage.get("completion_tokens"),
                "finish_reason": choice.get("finish_reason"),
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "parsed_ok": None,
            }
        except Exception as exc:  # noqa: BLE001 - 记录后重试，失败也进结果表
            last_error = f"{type(exc).__name__}: {str(exc)[:240]}"
            await asyncio.sleep(2 * (attempt + 1))
    return {
        "status": "error",
        "text": "",
        "error": last_error,
        "input_tokens": None,
        "output_tokens": None,
        "finish_reason": None,
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "parsed_ok": None,
    }


async def _call_structured(spec: Any, case: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    from pydantic import BaseModel

    from xing.llm.factory import chat_model
    from xing.llm.structured import structured

    schema = find_schema(str(case.get("schema_id")), case.get("schema_hash"))
    chat = chat_model(
        spec,
        purpose=str(case.get("purpose") or "generate"),
        temperature=kwargs.get("temperature"),
        max_output_tokens=kwargs["max_tokens"],
    )
    wrapper = structured(chat, schema, include_raw=True)
    lc_messages: list[Any] = []
    for item in kwargs["messages"]:
        role = normalize_role(item.get("role"))
        content = item.get("content")
        text = content if isinstance(content, str) else str(content)
        if role == "system":
            lc_messages.append(SystemMessage(content=text))
        elif role == "assistant":
            lc_messages.append(AIMessage(content=text))
        else:
            lc_messages.append(HumanMessage(content=text))
    started = time.perf_counter()
    try:
        result = await wrapper.ainvoke(lc_messages)
        parsed = result.get("parsed") if isinstance(result, dict) else result
        raw = result.get("raw") if isinstance(result, dict) else None
        if parsed is None:
            raise ValueError("structured parsed is None")
        text = (
            parsed.model_dump_json(indent=2)
            if isinstance(parsed, BaseModel)
            else json.dumps(parsed, ensure_ascii=False, indent=2)
        )
        raw_content = getattr(raw, "content", "") if raw is not None else ""
        usage = getattr(raw, "usage_metadata", None) if raw is not None else None
        return {
            "status": "ok",
            "text": text,
            "raw_text": str(raw_content or ""),
            "parsed_ok": True,
            "input_tokens": (usage or {}).get("input_tokens"),
            "output_tokens": (usage or {}).get("output_tokens"),
            "finish_reason": "stop",
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as exc:  # noqa: BLE001 - 解析失败也是一条观测
        return {
            "status": "error",
            "text": "",
            "parsed_ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            "input_tokens": None,
            "output_tokens": None,
            "finish_reason": None,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }


async def _invoke_once(
    spec: Any,
    case: dict[str, Any],
    messages: Sequence[dict[str, Any]],
    *,
    model: str,
    max_tokens: int,
    temperature: float | None,
    enable_thinking: bool | None,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """一次模型调用：结构化 case 走线上 structured()，其余走裸 /chat/completions。"""
    if case.get("schema_id"):
        return await _call_structured(
            spec,
            case,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    import httpx

    async with httpx.AsyncClient(trust_env=True) as client:
        return await _call_text(
            client,
            spec,
            messages=messages,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            enable_thinking=enable_thinking,
            timeout=timeout,
        )


# ==============================================================
# 5) run：并发回放 + 结果落盘 + 报告
# ==============================================================


def _load_cases(directory: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        cases.append(json.loads(path.read_text(encoding="utf-8")))
    if not cases:
        raise SystemExit(f"{directory} 下没有 case，先跑 collect")
    return cases


async def _resolve(args: argparse.Namespace, cases: Sequence[dict[str, Any]]) -> Any:
    from xing.db.worker import dispose, privileged_worker_session
    from xing.llm.factory import resolve_model

    workspace_raw = args.workspace or next(
        (case.get("workspace_id") for case in cases if case.get("workspace_id")), None
    )
    if not workspace_raw:
        raise SystemExit("case 里没有 workspace_id，请用 --workspace 指定")
    from uuid import UUID

    workspace_id = UUID(str(workspace_raw))
    user_id = UUID(str(args.user)) if args.user else None
    connection_id = UUID(str(args.connection_id)) if args.connection_id else None
    try:
        async with privileged_worker_session() as session:
            return await resolve_model(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                connection_id=connection_id,
            )
    finally:
        await dispose()


def _summaries(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    ok_rows = [row for row in rows if row.get("status") == "ok"]
    slops = [row["slop"] for row in ok_rows if row.get("slop") is not None]
    risks = [row for row in ok_rows if row.get("slop_risk") in RISK_MEDIUM_PLUS]
    chars = [row["chars"] for row in ok_rows if row.get("chars") is not None]
    latencies = [row["latency_ms"] for row in rows if row.get("latency_ms") is not None]
    leaks = sum(1 for row in ok_rows if row.get("leaks"))
    return {
        "n": len(rows),
        "ok": len(ok_rows),
        "ok_rate": round(len(ok_rows) / len(rows), 3) if rows else 0.0,
        "chars_avg": round(sum(chars) / len(chars), 1) if chars else None,
        "slop_avg": round(sum(slops) / len(slops), 2) if slops else None,
        "slop_min": min(slops) if slops else None,
        "slop_max": max(slops) if slops else None,
        "slop_medium_plus": len(risks) if slops else None,
        "leak_rows": leaks,
        "latency_avg": round(sum(latencies) / len(latencies)) if latencies else None,
    }


def write_report(run_dir: Path, manifest: dict[str, Any], rows: Sequence[dict[str, Any]]) -> Path:
    variants = manifest["variants"]
    lines: list[str] = []
    lines.append(f"# Prompt Lab · {manifest['prompt_id']} · {manifest['created_at']}")
    lines.append("")
    lines.append(
        f"- cases: {manifest['case_count']} | variants: {', '.join(variants)} | "
        f"runs/variant: {manifest['runs']}"
    )
    lines.append(
        f"- model: {manifest['model']} | provider: {manifest['provider']} | "
        f"base_url: {manifest['base_url']}"
    )
    lines.append(
        "- 口径：slop / 段落仅作诊断，不当优化目标；同一输入建议看 3 次以上的范围。"
    )
    lines.append("")
    lines.append("## 总体")
    lines.append("")
    lines.append(
        "| variant | calls | ok | chars | slop mean (min–max) | risk≥M | leak rows | "
        "latency ms |"
    )
    lines.append("|---|---:|---:|---:|---|---:|---:|---:|")
    for name in variants:
        rows_v = [row for row in rows if row.get("variant") == name]
        summary = _summaries(rows_v)
        slop_text = "—"
        if summary["slop_avg"] is not None:
            slop_text = f"{summary['slop_avg']:.1f} ({summary['slop_min']}–{summary['slop_max']})"
        chars_text = "—" if summary["chars_avg"] is None else f"{summary['chars_avg']:.0f}"
        lines.append(
            f"| {name} | {summary['n']} | {summary['ok']} | {chars_text} | {slop_text} | "
            f"{summary['slop_medium_plus'] if summary['slop_medium_plus'] is not None else '—'} | "
            f"{summary['leak_rows']} | {summary['latency_avg'] or '—'} |"
        )

    base = variants[0]
    if len(variants) > 1:
        lines.append("")
        lines.append(f"## 相对 {base} 的差值（均值）")
        lines.append("")
        lines.append("| variant | Δchars | Δslop | Δleak rows |")
        lines.append("|---|---:|---:|---:|")
        base_summary = _summaries([row for row in rows if row.get("variant") == base])
        for name in variants[1:]:
            summary = _summaries([row for row in rows if row.get("variant") == name])
            d_chars = _delta(summary["chars_avg"], base_summary["chars_avg"])
            d_slop = _delta(summary["slop_avg"], base_summary["slop_avg"])
            d_leak = summary["leak_rows"] - base_summary["leak_rows"]
            lines.append(f"| {name} | {d_chars} | {d_slop} | {d_leak:+d} |")

    lines.append("")
    lines.append("## 分 case（每个变体横跨所有 repeat 的均值）")
    lines.append("")
    lines.append("| case | title | " + " | ".join(variants) + " |")
    lines.append("|---|---|" + "|".join("---" for _ in variants) + "|")
    case_ids = list(dict.fromkeys(str(row["case_id"]) for row in rows))
    titles = {str(row["case_id"]): str(row.get("title") or "") for row in rows}
    for case_id in case_ids:
        cells: list[str] = []
        for name in variants:
            rows_vc = [
                row
                for row in rows
                if row.get("variant") == name and str(row.get("case_id")) == case_id
            ]
            summary = _summaries(rows_vc)
            if summary["ok"] == 0:
                cells.append("全部失败")
                continue
            slop_avg = summary["slop_avg"]
            slop_part = f"/slop {slop_avg:.1f}" if slop_avg is not None else ""
            cells.append(f"{summary['chars_avg']:.0f} 字{slop_part}")
        lines.append(f"| {case_id} | {titles.get(case_id, '')[:36]} | " + " | ".join(cells) + " |")

    # 噪声：base 同输入多次的范围（仅当 runs > 1）
    if manifest["runs"] > 1:
        lines.append("")
        lines.append(f"## {base} 自身的重复波动（同输入多次）")
        lines.append("")
        lines.append("| case | repeat slop | repeat chars |")
        lines.append("|---|---|---|")
        for case_id in case_ids:
            rows_vc = sorted(
                (
                    row
                    for row in rows
                    if row.get("variant") == base and str(row.get("case_id")) == case_id
                ),
                key=lambda row: int(row.get("repeat") or 0),
            )
            slop_vals = [
                str(row["slop"]) if row.get("slop") is not None else "—" for row in rows_vc
            ]
            chars_vals = [str(row.get("chars")) for row in rows_vc]
            lines.append(f"| {case_id} | {' / '.join(slop_vals)} | {' / '.join(chars_vals)} |")

    # 失败 / 泄漏明细
    problems = [
        row
        for row in rows
        if row.get("status") != "ok" or row.get("leaks") or row.get("parsed_ok") is False
    ]
    if problems:
        lines.append("")
        lines.append("## 需要看的行（失败 / 泄漏 / 结构不合）")
        lines.append("")
        lines.append("| variant | case | repeat | status | reason |")
        lines.append("|---|---|---:|---|---|")
        for row in problems[:60]:
            reason = (
                str(row.get("error") or "")[:80]
                or ("leaks: " + ",".join(row.get("leaks") or []))
                or "parsed_ok=false"
            )
            lines.append(
                f"| {row.get('variant')} | {row.get('case_id')} | {row.get('repeat')} | "
                f"{row.get('status')} | {reason} |"
            )

    path = run_dir / "report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ==============================================================
# 5) HTML 报告：单文件、零外部依赖，浏览器直接打开
# ==============================================================


HTML_STYLE = """
:root {
  --bg: #f4f2ec;
  --panel: #fffdf8;
  --panel-2: #f8f5ee;
  --ink: #1c1b18;
  --muted: #6e6a60;
  --line: #e2ddd0;
  --accent: #b4441c;
  --accent-soft: #f6e5db;
  --ok: #1f7a4d;
  --ok-soft: #e2f1e8;
  --warn: #946200;
  --warn-soft: #f8edd2;
  --bad: #a82a2a;
  --bad-soft: #f7e0e0;
  --radius: 10px;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #141413;
    --panel: #1c1b19;
    --panel-2: #23211e;
    --ink: #ece8df;
    --muted: #9c968a;
    --line: #34312b;
    --accent: #f0784a;
    --accent-soft: #3a241a;
    --ok: #6cc79a;
    --ok-soft: #1c3528;
    --warn: #e0b055;
    --warn-soft: #3a2f17;
    --bad: #ef8b8b;
    --bad-soft: #3b1e1e;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font: 15px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
    "Microsoft YaHei", sans-serif;
}
.wrap { max-width: 1180px; margin: 0 auto; padding: 0 24px 80px; }
.hero { padding: 40px 0 20px; border-bottom: 1px solid var(--line); }
.kicker {
  font-size: 11px; letter-spacing: .18em; text-transform: uppercase;
  color: var(--accent); font-weight: 700;
}
h1 {
  font-family: Georgia, "Songti SC", "Noto Serif SC", serif;
  font-size: 38px; margin: 6px 0 8px; letter-spacing: -.01em;
}
h2 { font-size: 22px; margin: 0; }
h3 {
  font-size: 13px; text-transform: uppercase; letter-spacing: .1em;
  color: var(--muted); margin: 34px 0 10px;
}
.lead { color: var(--muted); margin: 0; max-width: 760px; }
.toolbar { margin-top: 16px; display: flex; gap: 8px; flex-wrap: wrap; }
button {
  font: inherit; font-size: 13px; color: var(--ink); background: var(--panel);
  border: 1px solid var(--line); border-radius: 999px; padding: 5px 14px;
  cursor: pointer;
}
button:hover { border-color: var(--accent); color: var(--accent); }
nav.runs {
  position: sticky; top: 0; z-index: 5; display: flex; gap: 6px; flex-wrap: wrap;
  padding: 12px 0; background: color-mix(in srgb, var(--bg) 88%, transparent);
  backdrop-filter: blur(8px); border-bottom: 1px solid var(--line);
}
nav.runs a {
  color: var(--ink); text-decoration: none; font-size: 13px;
  border: 1px solid var(--line); background: var(--panel);
  border-radius: 999px; padding: 4px 12px;
}
nav.runs a:hover { border-color: var(--accent); color: var(--accent); }
.run { padding-top: 28px; }
.run-head {
  display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap;
  margin-bottom: 10px;
}
.run-head .when { color: var(--muted); font-size: 13px; }
.chips { display: flex; gap: 6px; flex-wrap: wrap; margin: 8px 0 4px; }
.chip, .tag {
  display: inline-block; font-size: 12px; line-height: 1.5; padding: 1px 9px;
  border-radius: 999px; background: var(--panel-2); color: var(--muted);
  border: 1px solid var(--line); white-space: nowrap;
}
.chip.ok, .tag.ok { background: var(--ok-soft); color: var(--ok); border-color: transparent; }
.chip.warn, .tag.warn {
  background: var(--warn-soft); color: var(--warn); border-color: transparent;
}
.chip.bad, .tag.bad { background: var(--bad-soft); color: var(--bad); border-color: transparent; }
.chip.accent, .tag.accent {
  background: var(--accent-soft); color: var(--accent); border-color: transparent;
}
table {
  width: 100%; border-collapse: collapse; background: var(--panel);
  border: 1px solid var(--line); border-radius: var(--radius);
  overflow: hidden; font-size: 13.5px;
}
th, td { padding: 9px 12px; text-align: left; border-bottom: 1px solid var(--line); }
th {
  font-size: 12px; color: var(--muted); font-weight: 600;
  background: var(--panel-2); white-space: nowrap;
}
tr:last-child td { border-bottom: none; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.table-wrap { overflow-x: auto; border-radius: var(--radius); }
.case-card {
  background: var(--panel); border: 1px solid var(--line);
  border-radius: var(--radius); padding: 18px 20px; margin: 14px 0;
}
.case-head { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
.case-head .cid, td.cid, .mono {
  font-family: ui-monospace, Consolas, monospace; font-size: 12px; color: var(--muted);
}
.case-head h4 { margin: 0; font-size: 17px; }
.outputs { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; }
@media (max-width: 720px) { .outputs { grid-template-columns: 1fr; } }
.output {
  border: 1px solid var(--line); border-radius: 8px; background: var(--panel-2);
  padding: 12px 14px; min-width: 0;
}
.output-head { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; margin-bottom: 8px; }
details { margin-top: 6px; }
summary { cursor: pointer; font-size: 13px; color: var(--muted); }
summary:hover { color: var(--accent); }
pre.doc, pre.msg {
  white-space: pre-wrap; word-break: break-word; margin: 8px 0 0;
  font: 14px/1.85 Georgia, "Songti SC", "Noto Serif SC", serif;
  background: var(--panel); border: 1px solid var(--line);
  border-radius: 8px; padding: 14px 16px;
}
pre.msg { font: 12.5px/1.6 ui-monospace, Consolas, monospace; }
.doc-meta { font-size: 12px; color: var(--muted); margin-top: 4px; }
.leak { color: var(--bad); font-size: 12px; margin-top: 4px; }
.error-box {
  color: var(--bad); background: var(--bad-soft); border-radius: 6px;
  padding: 8px 10px; font-size: 13px; margin-top: 6px;
}
.empty { color: var(--muted); font-size: 13px; margin: 8px 0; }
.inputs { margin-top: 12px; }
.msg-role {
  font-size: 11px; letter-spacing: .08em; text-transform: uppercase;
  color: var(--muted); margin-top: 10px;
}
.guide {
  margin-top: 48px; padding-top: 20px; border-top: 1px solid var(--line);
  color: var(--muted); font-size: 13.5px;
}
.guide h2 { color: var(--ink); font-size: 18px; }
.guide code, .guide pre {
  font-family: ui-monospace, Consolas, monospace; font-size: 12.5px;
}
.guide pre {
  background: var(--panel); border: 1px solid var(--line);
  border-radius: 8px; padding: 12px 14px; overflow-x: auto; color: var(--ink);
}
footer { color: var(--muted); font-size: 12px; padding-top: 28px; }
"""


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _chip(text: str, tone: str = "") -> str:
    cls = f"chip {tone}".strip()
    return f'<span class="{cls}">{_esc(text)}</span>'


def _risk_tone(risk: Any) -> str:
    return {"HIGH": "bad", "MEDIUM": "warn", "LOW": "ok"}.get(str(risk or ""), "")


def _num(value: Any, digits: int = 1, fallback: str = "—") -> str:
    if value is None:
        return fallback
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return fallback


def _read_rows(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "results.jsonl"
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _overview_html(variants: Sequence[str], rows: Sequence[dict[str, Any]]) -> str:
    body: list[str] = []
    for name in variants:
        rows_v = [row for row in rows if row.get("variant") == name]
        summary = _summaries(rows_v)
        slop_text = "—"
        if summary["slop_avg"] is not None:
            slop_text = f"{summary['slop_avg']:.1f}（{summary['slop_min']}–{summary['slop_max']}）"
        medium = summary["slop_medium_plus"]
        medium_cell = "—" if medium is None else str(medium)
        body.append(
            "<tr>"
            f'<td><span class="tag accent">{_esc(name)}</span></td>'
            f'<td class="num">{summary["n"]}</td>'
            f'<td class="num">{summary["ok"]}</td>'
            f'<td class="num">{_num(summary["chars_avg"], 0)}</td>'
            f'<td class="num">{_esc(slop_text)}</td>'
            f'<td class="num">{_esc(medium_cell)}</td>'
            f'<td class="num">{summary["leak_rows"]}</td>'
            f'<td class="num">{summary["latency_avg"] or "—"}</td>'
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table><thead><tr>'
        "<th>变体</th><th class=\"num\">调用</th><th class=\"num\">成功</th>"
        "<th class=\"num\">字数均值</th><th class=\"num\">slop 均值（范围）</th>"
        "<th class=\"num\">risk≥M</th><th class=\"num\">泄漏行</th>"
        "<th class=\"num\">耗时 ms</th>"
        "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div>"
    )


def _delta_html(variants: Sequence[str], rows: Sequence[dict[str, Any]]) -> str:
    if len(variants) < 2:
        return ""
    base = variants[0]
    base_summary = _summaries([row for row in rows if row.get("variant") == base])
    body: list[str] = []
    for name in variants[1:]:
        summary = _summaries([row for row in rows if row.get("variant") == name])
        body.append(
            "<tr>"
            f'<td><span class="tag accent">{_esc(name)}</span></td>'
            f'<td class="num">{_delta(summary["chars_avg"], base_summary["chars_avg"])}</td>'
            f'<td class="num">{_delta(summary["slop_avg"], base_summary["slop_avg"])}</td>'
            f'<td class="num">{summary["leak_rows"] - base_summary["leak_rows"]:+d}</td>'
            "</tr>"
        )
    return (
        f"<h3>相对 {_esc(base)} 的差值（均值）</h3>"
        '<div class="table-wrap"><table><thead><tr>'
        '<th>变体</th><th class="num">Δ 字数</th><th class="num">Δ slop</th>'
        '<th class="num">Δ 泄漏行</th>'
        "</tr></thead><tbody>" + "".join(body) + "</tbody></table></div>"
    )


def _case_html(
    case_id: str,
    title: str,
    variants: Sequence[str],
    rows: Sequence[dict[str, Any]],
    run_dir: Path,
    cases_dir: Path | None,
) -> str:
    blocks: list[str] = []
    for name in variants:
        rows_vc = sorted(
            (
                row
                for row in rows
                if row.get("variant") == name and str(row.get("case_id")) == case_id
            ),
            key=lambda row: int(row.get("repeat") or 0),
        )
        if not rows_vc:
            continue
        for row in rows_vc:
            status = str(row.get("status") or "")
            chips = [
                f'<span class="tag accent">{_esc(name)}</span>',
                f'<span class="tag">r{_esc(row.get("repeat"))}</span>',
                _chip(status, "ok" if status == "ok" else "bad"),
            ]
            if row.get("chars") is not None:
                chips.append(_chip(f'{row["chars"]} 字'))
            if row.get("mean_paragraph"):
                chips.append(_chip(f'均段 {row["mean_paragraph"]} 字'))
            if row.get("slop") is not None:
                risk_label = row.get("slop_risk") or ""
                chips.append(
                    _chip(f"slop {row['slop']} {risk_label}", _risk_tone(row.get("slop_risk")))
                )
            if row.get("parsed_ok") is not None:
                chips.append(_chip("解析成功" if row["parsed_ok"] else "解析失败",
                                   "ok" if row["parsed_ok"] else "bad"))
            if row.get("latency_ms") is not None:
                chips.append(_chip(f'{row["latency_ms"]} ms'))
            if row.get("input_tokens") is not None or row.get("output_tokens") is not None:
                tokens = f'in {row.get("input_tokens")} / out {row.get("output_tokens")}'
                chips.append(_chip(tokens))

            body_html = ""
            output_file = row.get("output_file")
            text = ""
            if output_file:
                path = run_dir / str(output_file)
                if path.exists():
                    text = path.read_text(encoding="utf-8").strip()
            if status == "ok" and text:
                body_html = (
                    f'<details class="doc-wrap"><summary>正文（{_esc(len(text))} 字符）</summary>'
                    f'<pre class="doc">{_esc(text)}</pre></details>'
                )
            elif status != "ok":
                body_html = f'<div class="error-box">{_esc(row.get("error") or "调用失败")}</div>'
            else:
                body_html = '<p class="empty">没有输出</p>'
            leaks = row.get("leaks") or []
            if leaks:
                body_html += f'<div class="leak">泄漏标签：{_esc("、".join(map(str, leaks)))}</div>'
            hits = row.get("slop_hits") or []
            if hits:
                hit_text = "；".join(map(str, hits))
                body_html += f'<div class="doc-meta">slop 命中：{_esc(hit_text)}</div>'
            blocks.append(
                '<article class="output"><div class="output-head">'
                + "".join(chips)
                + "</div>"
                + body_html
                + "</article>"
            )

    inputs_html = ""
    if cases_dir is not None:
        case_path = cases_dir / f"{case_id}.json"
        if case_path.exists():
            try:
                case = json.loads(case_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                case = None
            if case:
                msgs = []
                for item in case.get("messages") or []:
                    role = normalize_role(item.get("role"))
                    content = str(item.get("content") or "")
                    msgs.append(
                        f'<div class="msg-role">{_esc(role)} · {len(content)} 字符</div>'
                        f'<pre class="msg">{_esc(content)}</pre>'
                    )
                inputs_html = (
                    '<details class="inputs"><summary>查看输入（system + user 原文）</summary>'
                    + "".join(msgs)
                    + "</details>"
                )

    return (
        '<section class="case-card">'
        f'<div class="case-head"><span class="cid">{_esc(case_id)}</span>'
        f"<h4>{_esc(title or '(无标题)')}</h4></div>"
        f'<div class="outputs">{"".join(blocks) or "<p class=empty>无输出</p>"}</div>'
        f"{inputs_html}"
        "</section>"
    )


def _problems_html(rows: Sequence[dict[str, Any]]) -> str:
    problems = [
        row
        for row in rows
        if row.get("status") != "ok" or row.get("leaks") or row.get("parsed_ok") is False
    ]
    if not problems:
        return ""
    body: list[str] = []
    for row in problems[:60]:
        reason = (
            str(row.get("error") or "")[:120]
            or ("泄漏： " + "、".join(map(str, row.get("leaks") or [])))
            or "parsed_ok=false"
        )
        body.append(
            "<tr>"
            f'<td>{_esc(row.get("variant"))}</td>'
            f'<td class="cid">{_esc(row.get("case_id"))}</td>'
            f'<td class="num">{_esc(row.get("repeat"))}</td>'
            f'<td>{_esc(row.get("status"))}</td>'
            f'<td>{_esc(reason)}</td>'
            "</tr>"
        )
    return (
        "<h3>需要看的行（失败 / 泄漏 / 结构不合）</h3>"
        '<div class="table-wrap"><table><thead><tr>'
        "<th>变体</th><th>case</th><th class=\"num\">repeat</th>"
        "<th>status</th><th>原因</th></tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div>"
    )


def _judge_html(run_dir: Path) -> str:
    judge_dir = run_dir / "judge"
    if not judge_dir.is_dir():
        return ""
    results_path = judge_dir / "results.jsonl"
    if not results_path.exists():
        return (
            '<p class="empty">已有盲评卷（judge/pairs.md、key.json），'
            "尚未运行 --live 或填写结果。</p>"
        )
    entries = []
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    if not entries:
        return ""
    body: list[str] = []
    for entry in entries:
        winner = entry.get("winner", "failed")
        body.append(
            "<tr>"
            f'<td class="mono">{_esc(entry.get("pair_id"))}</td>'
            f'<td><span class="tag accent">{_esc(winner)}</span></td>'
            f'<td>{_esc(entry.get("reason") or entry.get("error") or "")}</td>'
            "</tr>"
        )
    return (
        "<h3>盲评结果</h3>"
        '<div class="table-wrap"><table><thead><tr>'
        "<th>case</th><th>winner</th><th>理由</th></tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div>"
    )


def _run_section(run_dir: Path, anchor: str) -> str:
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    rows = _read_rows(run_dir)
    variants = list(manifest.get("variants") or [])
    cases_dir = Path(manifest["cases_dir"]) if manifest.get("cases_dir") else None
    if cases_dir is None or not cases_dir.exists():
        cases_dir = CASES / slugify(str(manifest.get("prompt_id") or ""))
    case_ids = list(dict.fromkeys(str(row.get("case_id")) for row in rows)) or [
        str(item) for item in manifest.get("case_ids") or []
    ]
    titles = {str(row.get("case_id")): str(row.get("title") or "") for row in rows}

    chips = [
        _chip(f"cases {manifest.get('case_count', len(case_ids))}", "accent"),
        _chip(f"variants {', '.join(variants)}"),
        _chip(f"runs/variant {manifest.get('runs')}"),
        _chip(str(manifest.get("model") or "")),
        _chip(str(manifest.get("provider") or "")),
    ]
    if manifest.get("temperature") is not None:
        chips.append(_chip(f"temperature {manifest['temperature']}"))
    if manifest.get("enable_thinking") is not None:
        chips.append(_chip(f"thinking {manifest['enable_thinking']}"))
    chips.append(_chip(str(manifest.get("created_at") or "")))
    base_url = str(manifest.get("base_url") or "")
    url_html = (
        f'<p class="doc-meta" style="word-break:break-all">{_esc(base_url)}</p>' if base_url else ""
    )

    noise_html = ""
    if int(manifest.get("runs") or 1) > 1:
        base = variants[0] if variants else "base"
        noise_rows: list[str] = []
        for case_id in case_ids:
            rows_vc = sorted(
                (
                    row
                    for row in rows
                    if row.get("variant") == base and str(row.get("case_id")) == case_id
                ),
                key=lambda row: int(row.get("repeat") or 0),
            )
            slops = [
                "—" if row.get("slop") is None else str(row.get("slop")) for row in rows_vc
            ]
            chars = [str(row.get("chars")) for row in rows_vc]
            noise_rows.append(
                f'<tr><td class="cid">{_esc(case_id)}</td>'
                f'<td>{" / ".join(slops)}</td><td>{" / ".join(chars)}</td></tr>'
            )
        noise_html = (
            f"<h3>{_esc(base)} 自身的重复波动（同输入多次）</h3>"
            '<div class="table-wrap"><table><thead><tr>'
            '<th>case</th><th>repeat slop</th><th>repeat chars</th></tr></thead><tbody>'
            + "".join(noise_rows)
            + "</tbody></table></div>"
        )

    ablation_html = ""
    ablation = manifest.get("ablation")
    if isinstance(ablation, dict):
        ab_rows = "".join(
            f'<tr><td><span class="tag">{_esc(block.get("id"))}</span></td>'
            f'<td>{_esc(block.get("label"))}</td>'
            f'<td class="num">{_esc(block.get("chars"))}</td></tr>'
            for block in ablation.get("blocks") or []
        )
        ablation_html = (
            f"<h3>消融块（target: {_esc(ablation.get('target'))}）</h3>"
            '<div class="table-wrap"><table><thead><tr>'
            '<th>变体</th><th>删掉的块（首行）</th><th class="num">字数</th>'
            "</tr></thead><tbody>" + ab_rows + "</tbody></table></div>"
        )

    cases_html = "".join(
        _case_html(
            case_id,
            titles.get(case_id, ""),
            variants,
            rows,
            run_dir,
            cases_dir,
        )
        for case_id in case_ids
    )

    return (
        f'<section class="run" id="{anchor}">'
        '<div class="run-head">'
        f'<h2>{_esc(manifest.get("prompt_id"))}</h2>'
        f'<span class="when">{_esc(manifest.get("created_at"))}</span>'
        "</div>"
        f'<div class="chips">{"".join(chips)}</div>'
        f"{url_html}"
        f"{ablation_html}"
        "<h3>总体</h3>"
        f"{_overview_html(variants, rows)}"
        f"{_delta_html(variants, rows)}"
        f"{noise_html}"
        f"{_problems_html(rows)}"
        f"{_judge_html(run_dir)}"
        "<h3>分 case 与成稿</h3>"
        f"{cases_html or '<p class=empty>这次运行没有结果</p>'}"
        "</section>"
    )


GUIDE_HTML = """
<section class="guide">
  <h2>怎么用这个台子</h2>
  <p>脚本 <code>scripts/eval/prompt_lab.py</code>；样本与运行产物都在
  <code>.workbuddy/tmp/prompt_lab/</code>（已 gitignore，含证据原文，不要外发）。</p>
  <pre># 1) 从真实调用采样（固定输入，按 messages 哈希去重）
uv run python scripts/eval/prompt_lab.py collect \\
  --prompt-id xing/writer --days 7 --limit 8 --purpose generate --one-per-title

# 2) 导出改完的提示词为变体文件（只换 system 时用 .txt）
uv run python scripts/eval/prompt_lab.py dump \\
  --target xing.prompts.articles:ARTICLE_SYSTEM \\
  --out .workbuddy/tmp/prompt_lab/variants/writer_v6.txt

# 3) 回放：base + 候选，各 3 次（真实调用需显式付费开关）
XING_ALLOW_PAID_EVALS=1 uv run python scripts/eval/prompt_lab.py run \\
  --prompt-id xing/writer \\
  --variant base --variant cand=.workbuddy/tmp/prompt_lab/variants/writer_v6.txt --runs 3

# 4) 盲评：离线出卷，或 --live 让模型判
uv run python scripts/eval/prompt_lab.py judge --run latest --a base --b cand
XING_ALLOW_PAID_EVALS=1 uv run python scripts/eval/prompt_lab.py judge \\
  --run latest --a base --b cand --live

# 5) 重新生成本页
uv run python scripts/eval/prompt_lab.py html --run all</pre>
  <p><strong>口径：</strong>slop 与段落只作诊断，不当优化目标；同输入单次波动约 ±5，
  看 3 次以上的范围；差值没超过 base 自身波动就不算信号。</p>
</section>
"""


def render_html(run_dirs: Sequence[Path]) -> str:
    sections: list[str] = []
    nav: list[str] = []
    for index, run_dir in enumerate(run_dirs):
        anchor = f"run-{index + 1}"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        label = str(manifest.get("prompt_id") or run_dir.name)
        when = str(manifest.get("created_at") or "")[:16].replace("T", " ")
        nav.append(f'<a href="#{anchor}">{_esc(label)} · {_esc(when)}</a>')
        sections.append(_run_section(run_dir, anchor))
    nav_html = f'<nav class="runs">{"".join(nav)}</nav>' if len(run_dirs) > 1 else ""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Prompt Lab · 提示词评测台</title>"
        f"<style>{HTML_STYLE}</style></head><body><div class=\"wrap\">"
        '<header class="hero">'
        '<div class="kicker">Prompt Lab</div>'
        "<h1>提示词评测台</h1>"
        '<p class="lead">回放真实请求，比较提示词变体：同一批输入、同一模型，'
        "各跑多次，看硬指标、噪声区间与成稿本身。</p>"
        '<div class="toolbar">'
        '<button type="button" data-toggle="open">展开全部正文</button>'
        '<button type="button" data-toggle="close">收起全部正文</button>'
        '<button type="button" data-toggle="inputs">收起全部输入</button>'
        "</div></header>"
        f"{nav_html}"
        f"<main>{''.join(sections)}{GUIDE_HTML}</main>"
        f'<footer>generated by scripts/eval/prompt_lab.py · runs: {len(run_dirs)}</footer>'
        "</div><script>"
        "document.querySelectorAll('[data-toggle]').forEach(function(btn){"
        "btn.addEventListener('click',function(){"
        "var mode=btn.getAttribute('data-toggle');"
        "var sel=mode==='inputs'?'details.inputs':'details.doc-wrap';"
        "document.querySelectorAll(sel).forEach(function(d){"
        "d.open=mode==='open';});});});"
        "</script></body></html>\n"
    )


def _run_dirs_of(spec: str) -> list[Path]:
    if spec == "all":
        if not RUNS.exists():
            return []
        return sorted(
            (path for path in RUNS.iterdir() if (path / "manifest.json").exists()),
            key=lambda path: path.name,
        )
    if spec == "latest":
        latest = _latest_run()
        return [latest] if latest else []
    path = Path(spec).resolve()
    if (path / "manifest.json").exists():
        return [path]
    raise SystemExit(f"找不到 run：{spec}")


async def html_report(args: argparse.Namespace) -> int:
    run_dirs = _run_dirs_of(args.run)
    if not run_dirs:
        raise SystemExit("没有可渲染的 run，先跑 run 子命令")
    out = Path(args.out) if args.out else (
        LIB / "dashboard.html" if args.run == "all" else run_dirs[0] / "report.html"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(run_dirs), encoding="utf-8")
    print(f"html: {out} ({len(run_dirs)} run)")
    return 0


def write_report_html(run_dir: Path) -> Path:
    path = run_dir / "report.html"
    path.write_text(render_html([run_dir]), encoding="utf-8")
    return path


def _delta(a: float | None, b: float | None) -> str:
    if a is None or b is None:
        return "—"
    return f"{a - b:+.1f}"


async def run_lab(args: argparse.Namespace) -> int:
    cases_dir = Path(args.case_dir).resolve() if args.case_dir else CASES / slugify(args.prompt_id)
    cases = _load_cases(cases_dir)
    if args.limit:
        cases = cases[: args.limit]
    variants = [parse_variant(item) for item in (args.variant or ["base"])]
    names = [variant.name for variant in variants]
    if len(set(names)) != len(names):
        raise SystemExit("变体名不能重复")

    runs = max(1, args.runs)
    total = len(cases) * len(variants) * runs
    print(f"cases={len(cases)} variants={names} runs={runs} → {total} calls")
    if args.dry_run:
        for case in cases:
            print(f"  {case['case_id']} {case.get('title') or ''}")
        return 0

    require_paid("run")
    spec = await _resolve(args, cases)
    model = args.model or spec.model_for(args.purpose or "generate")
    enable_thinking = spec.enable_thinking
    if args.enable_thinking != "auto":
        enable_thinking = args.enable_thinking == "true"

    run_dir = RUNS / f"{now_stamp()}__{slugify(args.prompt_id)}"
    outputs_dir = run_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    variant_snapshot = run_dir / "variants"
    variant_snapshot.mkdir(exist_ok=True)
    if any(variant.path for variant in variants):
        for variant in variants:
            if variant.path is None:
                continue
            target = variant_snapshot / f"{variant.name}{variant.path.suffix}"
            target.write_text(variant.snapshot_text() or "", encoding="utf-8")

    manifest: dict[str, Any] = {
        "prompt_id": args.prompt_id,
        "created_at": datetime.now(UTC).isoformat(),
        "cases_dir": str(cases_dir),
        "case_ids": [case["case_id"] for case in cases],
        "case_count": len(cases),
        "variants": names,
        "variant_files": {
            variant.name: (str(variant.path) if variant.path else None) for variant in variants
        },
        "runs": runs,
        "model": model,
        "provider": spec.provider,
        "base_url": spec.base_url,
        "max_tokens": args.max_tokens,
        "temperature": args.temperature,
        "enable_thinking": enable_thinking,
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    results_path = run_dir / "results.jsonl"
    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    rows: list[dict[str, Any]] = []
    lock = asyncio.Lock()

    async def one(case: dict[str, Any], variant: Variant, repeat: int) -> None:
        messages = apply_variant(case, variant)
        async with semaphore:
            if case.get("schema_id"):
                outcome = await _call_structured(
                    spec,
                    case,
                    messages=messages,
                    max_tokens=args.max_tokens,
                    temperature=args.temperature,
                )
            else:
                import httpx

                async with httpx.AsyncClient(trust_env=True) as client:
                    outcome = await _call_text(
                        client,
                        spec,
                        messages=messages,
                        model=args.model or spec.model_for(
                            args.purpose or str(case.get("purpose") or "generate")
                        ),
                        max_tokens=args.max_tokens,
                        temperature=args.temperature,
                        enable_thinking=enable_thinking,
                        timeout=args.timeout,
                    )
        text = str(outcome.get("text") or "")
        output_path = outputs_dir / f"{variant.name}__{case['case_id']}__r{repeat}.txt"
        if text:
            output_path.write_text(text + "\n", encoding="utf-8")
        scored = score_text(
            text if text else str(outcome.get("error") or ""),
            with_slop=bool(text) and not case.get("schema_id"),
        )
        row: dict[str, Any] = {
            "variant": variant.name,
            "case_id": case["case_id"],
            "title": case.get("title") or "",
            "repeat": repeat,
            "status": outcome.get("status"),
            "error": outcome.get("error"),
            "output_file": str(output_path.relative_to(run_dir)) if text else None,
            "input_tokens": outcome.get("input_tokens"),
            "output_tokens": outcome.get("output_tokens"),
            "finish_reason": outcome.get("finish_reason"),
            "latency_ms": outcome.get("latency_ms"),
            "parsed_ok": outcome.get("parsed_ok"),
            **scored,
        }
        async with lock:
            rows.append(row)
            with results_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(
                f"  [{len(rows):3d}/{total}] {variant.name:10s} {case['case_id']} "
                f"r{repeat} {row['status']} chars={row['chars']} slop={row['slop']}"
            )

    await asyncio.gather(
        *(
            one(case, variant, repeat)
            for case in cases
            for variant in variants
            for repeat in range(runs)
        )
    )
    report = write_report(run_dir, manifest, rows)
    print(f"report: {report}")
    print(f"html: {write_report_html(run_dir)}")
    return 0


# ==============================================================
# 6) ablate：把提示词切成块，逐块删掉，看输出怎么变
# ==============================================================


def split_prompt_blocks(text: str, pattern: str = "") -> list[tuple[str, str]]:
    """按空行（或自定义正则）切块，返回 [(可读标签, 块正文), ...]。"""
    parts = re.split(pattern or r"\n\s*\n", text)
    blocks: list[tuple[str, str]] = []
    for part in parts:
        cleaned = part.strip()
        if not cleaned:
            continue
        first = cleaned.splitlines()[0]
        label = re.sub(r"[#*`>\-\[\]【】\s]+", " ", first).strip()[:20]
        blocks.append((label or cleaned[:20], cleaned))
    return blocks


def apply_ablation(
    messages: Sequence[dict[str, Any]], target: str, drop_index: int | None
) -> list[dict[str, Any]]:
    """返回删掉第 ``drop_index`` 块（``None`` = 不删）后的 messages 副本。"""
    out: list[dict[str, Any]] = []
    for item in messages:
        role = normalize_role(item.get("role"))
        content = item.get("content")
        text = content if isinstance(content, str) else str(content or "")
        if role == target and drop_index is not None:
            blocks = split_prompt_blocks(text)
            if 0 <= drop_index < len(blocks):
                text = "\n\n".join(
                    block for index, (_, block) in enumerate(blocks) if index != drop_index
                )
        out.append({"role": role, "content": text})
    return out


def _target_text(messages: Sequence[dict[str, Any]], target: str) -> str:
    for item in messages:
        if normalize_role(item.get("role")) == target:
            content = item.get("content")
            return content if isinstance(content, str) else str(content or "")
    return ""


async def ablate_lab(args: argparse.Namespace) -> int:
    cases_dir = (
        Path(args.case_dir).resolve() if args.case_dir else CASES / slugify(args.prompt_id)
    )
    cases = _load_cases(cases_dir)
    if args.limit:
        cases = cases[: args.limit]
    target = args.target
    per_case_blocks = [
        split_prompt_blocks(_target_text(case["messages"], target)) for case in cases
    ]
    total_blocks = max((len(blocks) for blocks in per_case_blocks), default=0)
    if total_blocks == 0:
        raise SystemExit(f"case 的 {target} 消息是空的，没得拆")
    if args.max_blocks:
        total_blocks = min(total_blocks, args.max_blocks)
    labels: list[tuple[str, int]] = []
    for index in range(total_blocks):
        label = next(
            (blocks[index][0] for blocks in per_case_blocks if index < len(blocks)), ""
        )
        chars = sum(
            len(blocks[index][1]) for blocks in per_case_blocks if index < len(blocks)
        ) // max(1, sum(1 for blocks in per_case_blocks if index < len(blocks)))
        labels.append((label or f"block {index + 1}", chars))

    variants = ["full"] + [f"drop-{index + 1:02d}" for index in range(total_blocks)]
    runs = max(1, args.runs)
    total = len(cases) * len(variants) * runs
    print(f"cases={len(cases)} variants={len(variants)} runs={runs} → {total} calls")
    if args.dry_run:
        print(f"target={target} blocks={total_blocks}")
        for index, (label, chars) in enumerate(labels, 1):
            print(f"  drop-{index:02d}  {chars:5d} 字  {label}")
        return 0

    require_paid("ablate")
    spec = await _resolve(args, cases)
    model = args.model or spec.model_for(args.purpose or "generate")
    enable_thinking = spec.enable_thinking
    if args.enable_thinking != "auto":
        enable_thinking = args.enable_thinking == "true"

    run_dir = RUNS / f"{now_stamp()}__ablate__{slugify(args.prompt_id)}"
    outputs_dir = run_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "prompt_id": args.prompt_id,
        "created_at": datetime.now(UTC).isoformat(),
        "cases_dir": str(cases_dir),
        "case_ids": [case["case_id"] for case in cases],
        "case_count": len(cases),
        "variants": variants,
        "variant_files": {name: None for name in variants},
        "runs": runs,
        "model": model,
        "provider": spec.provider,
        "base_url": spec.base_url,
        "max_tokens": args.max_tokens,
        "temperature": args.temperature,
        "enable_thinking": enable_thinking,
        "ablation": {
            "target": target,
            "blocks": [
                {"id": f"drop-{index + 1:02d}", "label": label, "chars": chars}
                for index, (label, chars) in enumerate(labels)
            ],
        },
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    md_lines = [
        f"# 消融表 · {args.prompt_id} · target={target}",
        "",
        "| 变体 | 删掉的块（首行） | 平均字数 |",
        "|---|---|---:|",
    ]
    for index, (label, chars) in enumerate(labels, 1):
        md_lines.append(f"| drop-{index:02d} | {label} | {chars} |")
    (run_dir / "ablation.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    results_path = run_dir / "results.jsonl"
    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    rows: list[dict[str, Any]] = []
    lock = asyncio.Lock()

    async def one(case: dict[str, Any], variant: str, repeat: int) -> None:
        drop_index = None if variant == "full" else int(variant.split("-")[1]) - 1
        messages = apply_ablation(case["messages"], target, drop_index)
        async with semaphore:
            outcome = await _invoke_once(
                spec,
                case,
                messages,
                model=model,
                max_tokens=args.max_tokens,
                temperature=args.temperature,
                enable_thinking=enable_thinking,
                timeout=args.timeout,
            )
        text = str(outcome.get("text") or "")
        output_path = outputs_dir / f"{variant}__{case['case_id']}__r{repeat}.txt"
        if text:
            output_path.write_text(text + "\n", encoding="utf-8")
        scored = score_text(
            text if text else str(outcome.get("error") or ""),
            with_slop=bool(text) and not case.get("schema_id"),
        )
        row: dict[str, Any] = {
            "variant": variant,
            "case_id": case["case_id"],
            "title": case.get("title") or "",
            "repeat": repeat,
            "status": outcome.get("status"),
            "error": outcome.get("error"),
            "output_file": str(output_path.relative_to(run_dir)) if text else None,
            "input_tokens": outcome.get("input_tokens"),
            "output_tokens": outcome.get("output_tokens"),
            "finish_reason": outcome.get("finish_reason"),
            "latency_ms": outcome.get("latency_ms"),
            "parsed_ok": outcome.get("parsed_ok"),
            **scored,
        }
        async with lock:
            rows.append(row)
            with results_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(
                f"  [{len(rows):3d}/{total}] {variant:8s} {case['case_id']} r{repeat} "
                f"{row['status']} chars={row['chars']} slop={row['slop']}"
            )

    await asyncio.gather(
        *(
            one(case, variant, repeat)
            for case in cases
            for variant in variants
            for repeat in range(runs)
        )
    )
    report = write_report(run_dir, manifest, rows)
    html_path = write_report_html(run_dir)
    print(f"report: {report}")
    print(f"ablation: {run_dir / 'ablation.md'}")
    print(f"html: {html_path}")
    return 0


# ==============================================================
# 7) judge：匿名 A/B（离线出卷 / 在线让模型判）
# ==============================================================


JUDGE_RUBRIC = """你是中文写作评测员。下面给出同一题目的两篇成稿，匿名标记为 A 和 B。
按下面的顺序比较，不要按篇幅长短打分：
1. 哪篇更像一个具体的人写的：开头是否具体、段落节奏是否自然、有没有模板感或 AI 腔；
2. 哪篇信息更实：事实和数字是否有出处与口径，论述是否有推进，而不是换个说法重复；
3. 哪篇更值得普通读者读完。

只输出一个 JSON 对象，不要解释，不要 Markdown 围栏：
{"winner": "A" 或 "B" 或 "tie", "reason": "30 字以内"}
"""


def _judge_pairs(
    run_dir: Path, variant_a: str, variant_b: str, repeat: int
) -> tuple[list[dict[str, Any]], Path]:
    rows = [
        json.loads(line)
        for line in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    index: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("repeat") != repeat or row.get("status") != "ok":
            continue
        index[f"{row['variant']}::{row['case_id']}"] = row
    case_ids = list(
        dict.fromkeys(str(row["case_id"]) for row in rows if row.get("variant") == variant_a)
    )
    pairs: list[dict[str, Any]] = []
    for case_id in case_ids:
        row_a = index.get(f"{variant_a}::{case_id}")
        row_b = index.get(f"{variant_b}::{case_id}")
        if row_a is None or row_b is None:
            continue
        text_a = (run_dir / str(row_a["output_file"])).read_text(encoding="utf-8").strip()
        text_b = (run_dir / str(row_b["output_file"])).read_text(encoding="utf-8").strip()
        rng = random.Random(f"{case_id}:{variant_a}:{variant_b}".encode())
        swapped = rng.random() < 0.5
        pairs.append(
            {
                "pair_id": case_id,
                "title": row_a.get("title") or "",
                "text_A": text_b if swapped else text_a,
                "text_B": text_a if swapped else text_b,
                "A_from": variant_b if swapped else variant_a,
                "B_from": variant_a if swapped else variant_b,
            }
        )
    return pairs, run_dir / "judge"


def _parse_winner(text: str) -> tuple[str, str] | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    winner = str(data.get("winner") or "").strip().upper()
    if winner not in {"A", "B", "TIE"}:
        return None
    return winner, str(data.get("reason") or "").strip()[:120]


async def judge_lab(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve() if args.run and args.run != "latest" else _latest_run()
    if run_dir is None:
        raise SystemExit("没有找到 run，先跑 run 子命令")
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    if args.a not in manifest["variants"] or args.b not in manifest["variants"]:
        raise SystemExit(f"变体不在本次 run 中：{manifest['variants']}")
    pairs, judge_dir = _judge_pairs(run_dir, args.a, args.b, args.repeat)
    judge_dir.mkdir(parents=True, exist_ok=True)
    if not pairs:
        raise SystemExit("没有可配对的稿子（确认两个变体都跑成功）")
    key = [
        {"pair_id": p["pair_id"], "A_from": p["A_from"], "B_from": p["B_from"]} for p in pairs
    ]
    (judge_dir / "key.json").write_text(
        json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if not args.live:
        lines = [
            f"# 盲评卷 · {manifest['prompt_id']}",
            "",
            f"- A = `{args.a}` / B = `{args.b}` 的匿名对照（每对内部已随机换位）",
            "- 人工使用：读完每题后在 `胜者` 后填 A / B / tie；对照解析用 `key.json`",
            "",
        ]
        for pair in pairs:
            lines.extend(
                [
                    f"## {pair['pair_id']} · {pair['title']}",
                    "",
                    "### A",
                    "",
                    pair["text_A"],
                    "",
                    "### B",
                    "",
                    pair["text_B"],
                    "",
                    "胜者（A / B / tie）：____",
                    "",
                ]
            )
        paper = judge_dir / "pairs.md"
        paper.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"blind paper: {paper}")
        return 0

    require_paid("judge --live")
    case_for_workspace = next(
        (
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(
                (CASES / slugify(manifest["prompt_id"])).glob("*.json")
            )
        ),
        None,
    )
    spec = await _resolve(args, [case_for_workspace] if case_for_workspace else [])
    model = args.judge_model or spec.smart_model
    results: list[dict[str, Any]] = []
    import httpx

    async with httpx.AsyncClient(trust_env=True) as client:
        for pair in pairs:
            user = f"题目：{pair['title']}\n\n【A】\n{pair['text_A']}\n\n【B】\n{pair['text_B']}"
            messages = [
                {"role": "system", "content": JUDGE_RUBRIC},
                {"role": "user", "content": user},
            ]
            outcome = await _call_text(
                client,
                spec,
                messages=messages,
                model=model,
                max_tokens=300,
                temperature=0.0,
                enable_thinking=False,
                timeout=120.0,
            )
            parsed = _parse_winner(str(outcome.get("text") or ""))
            entry: dict[str, Any] = {
                "pair_id": pair["pair_id"],
                "A_from": pair["A_from"],
                "B_from": pair["B_from"],
                "status": outcome.get("status"),
                "error": outcome.get("error"),
                "raw": outcome.get("text"),
            }
            if parsed is not None:
                winner, reason = parsed
                entry["winner_label"] = winner
                entry["winner"] = (
                    "tie"
                    if winner == "TIE"
                    else (pair["A_from"] if winner == "A" else pair["B_from"])
                )
                entry["reason"] = reason
            results.append(entry)
            print(f"  {pair['pair_id']}: {entry.get('winner', entry['status'])}")
    with (judge_dir / "results.jsonl").open("w", encoding="utf-8") as handle:
        for entry in results:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    wins: dict[str, int] = {args.a: 0, args.b: 0, "tie": 0, "failed": 0}
    for entry in results:
        key_name = "failed" if "winner" not in entry else str(entry["winner"])
        wins[key_name] = wins.get(key_name, 0) + 1
    lines = [
        f"# 盲评结果 · {args.b} vs {args.a}（本题 {len(pairs)} 对，model={model}）",
        "",
        f"- {args.a}: {wins.get(args.a, 0)} 胜 | {args.b}: {wins.get(args.b, 0)} 胜 | "
        f"tie: {wins['tie']} | 失败: {wins['failed']}",
        "",
        "| case | winner | reason |",
        "|---|---|---|",
    ]
    for entry in results:
        reason = str(entry.get("reason") or entry.get("error") or "")[:70]
        lines.append(f"| {entry['pair_id']} | {entry.get('winner', 'failed')} | {reason} |")
    (judge_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"judge report: {judge_dir / 'report.md'}")
    return 0


def _latest_run() -> Path | None:
    if not RUNS.exists():
        return None
    dirs = [path for path in RUNS.iterdir() if path.is_dir()]
    return max(dirs, key=lambda path: path.stat().st_mtime, default=None)


async def dump_prompt(args: argparse.Namespace) -> int:
    """把改完的代码提示词导出成变体文件：``--target module:CONSTANT``。"""
    module_name, _, attr = args.target.partition(":")
    if not module_name or not attr:
        raise SystemExit("--target 写成 module:CONSTANT，例如 xing.prompts.articles:ARTICLE_SYSTEM")
    module = importlib.import_module(module_name)
    value = getattr(module, attr)
    text = value if isinstance(value, str) else str(value)
    out = Path(args.out) if args.out else LIB / "variants" / f"{slugify(attr)}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text.strip() + "\n", encoding="utf-8")
    print(f"{len(text)} chars -> {out}")
    return 0


# ==============================================================
# 8) serve：本地交互调试台（编辑 system/user → 试跑 → 与原版并排看）
# ==============================================================


WORKBENCH_FILE = Path(__file__).with_name("prompt_lab_workbench.html")


class _AsyncRunner:
    """在后台线程跑一个持久事件循环：HTTP 处理器是同步线程，模型调用是 async。"""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True, name="prompt-lab-loop")
        self.thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro: Any, timeout: float = 330.0) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)


def _catalog(cases_root: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not cases_root.exists():
        return entries
    for directory in sorted(cases_root.iterdir()):
        if not directory.is_dir():
            continue
        files = sorted(directory.glob("*.json"))
        if not files:
            continue
        prompt_id = directory.name
        try:
            first = json.loads(files[0].read_text(encoding="utf-8"))
            prompt_id = str(first.get("prompt_id") or prompt_id)
        except (OSError, json.JSONDecodeError):
            pass
        entries.append({"prompt_id": prompt_id, "count": len(files)})
    return entries


def _load_cases_by_prompt(cases_root: Path, prompt_id: str) -> list[dict[str, Any]]:
    directory = cases_root / slugify(prompt_id)
    if not directory.is_dir():
        return []
    cases: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        data.setdefault("case_id", path.stem)
        cases.append(data)
    return cases


def _make_workbench_handler(
    runner: _AsyncRunner, page: str, cli: argparse.Namespace
) -> type[Any]:
    from http.server import BaseHTTPRequestHandler
    from urllib.parse import parse_qs, urlparse

    state: dict[str, Any] = {"spec": None, "model": None}
    spec_lock = threading.Lock()

    async def resolve_spec(case: dict[str, Any]) -> Any:
        ns = argparse.Namespace(
            workspace=cli.workspace or case.get("workspace_id"),
            user=cli.user,
            connection_id=cli.connection_id,
        )
        spec = await _resolve(ns, [case])
        state["model"] = cli.model or spec.smart_model
        return spec

    class Handler(BaseHTTPRequestHandler):
        server_version = "PromptLabWorkbench/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            _ = (fmt, args)

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict[str, Any]) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 4_000_000:
                raise ValueError("请求体为空或过大")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return payload

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/cases":
                params = parse_qs(parsed.query)
                prompt_id = (params.get("prompt_id") or [""])[0]
                data: dict[str, Any] = {
                    "prompts": _catalog(CASES),
                    "model": state.get("model"),
                }
                if prompt_id:
                    data["prompt_id"] = prompt_id
                    data["cases"] = _load_cases_by_prompt(CASES, prompt_id)
                self._json(200, data)
                return
            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
            parsed = urlparse(self.path)
            try:
                body = self._read_json()
                if parsed.path == "/api/run":
                    self._handle_run(body)
                elif parsed.path == "/api/save":
                    self._handle_save(body)
                else:
                    self._json(404, {"error": "not found"})
            except Exception as exc:  # noqa: BLE001 - 把错误回给页面
                self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

        def _handle_run(self, body: dict[str, Any]) -> None:
            prompt_id = str(body.get("prompt_id") or "")
            case_id = str(body.get("case_id") or "")
            raw_messages = body.get("messages")
            if not isinstance(raw_messages, list) or not raw_messages:
                raise ValueError("messages 不能为空")
            messages = normalize_messages(
                [item for item in raw_messages if isinstance(item, dict)]
            )
            case = next(
                (
                    item
                    for item in _load_cases_by_prompt(CASES, prompt_id)
                    if str(item.get("case_id")) == case_id
                ),
                None,
            )
            if case is None:
                raise ValueError(f"找不到 case：{prompt_id} / {case_id}")
            options = body.get("options") if isinstance(body.get("options"), dict) else {}
            max_tokens = int(options.get("max_tokens") or 4000)
            temperature_raw = options.get("temperature")
            temperature = None if temperature_raw is None else float(temperature_raw)
            thinking_raw = options.get("enable_thinking")
            thinking = thinking_raw if isinstance(thinking_raw, bool) else None
            with spec_lock:
                if state["spec"] is None:
                    state["spec"] = runner.submit(resolve_spec(case))
                spec = state["spec"]
            purpose = cli.purpose or str(case.get("purpose") or "generate")
            model = cli.model or spec.model_for(purpose)
            if thinking is None:
                thinking = spec.enable_thinking
            outcome = runner.submit(
                _invoke_once(
                    spec,
                    case,
                    messages,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    enable_thinking=thinking,
                    timeout=cli.timeout,
                ),
                timeout=cli.timeout + 30,
            )
            text = str(outcome.get("text") or "")
            scored = score_text(
                text if text else str(outcome.get("error") or ""),
                with_slop=bool(text) and not case.get("schema_id"),
            )
            result = {
                "status": outcome.get("status"),
                "error": outcome.get("error"),
                "text": text,
                "raw_text": outcome.get("raw_text"),
                "parsed_ok": outcome.get("parsed_ok"),
                "latency_ms": outcome.get("latency_ms"),
                "input_tokens": outcome.get("input_tokens"),
                "output_tokens": outcome.get("output_tokens"),
                "metrics": scored,
                "model": model,
            }
            self._json(200, result)

        def _handle_save(self, body: dict[str, Any]) -> None:
            raw_name = str(body.get("name") or "").strip()
            name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name).strip("._")
            if not name:
                raise ValueError("变体名只能包含字母、数字、点、下划线和连字符")
            raw_messages = body.get("messages")
            if not isinstance(raw_messages, list) or not raw_messages:
                raise ValueError("messages 不能为空")
            messages = normalize_messages(
                [item for item in raw_messages if isinstance(item, dict)]
            )
            path = LIB / "variants" / f"{name}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"messages": messages}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            self._json(200, {"path": str(path), "variant": f"cand={path}"})

    return Handler


async def serve_lab(args: argparse.Namespace) -> int:
    if not WORKBENCH_FILE.exists():
        raise SystemExit(f"缺少工作台页面：{WORKBENCH_FILE}")
    from http.server import ThreadingHTTPServer

    runner = _AsyncRunner()
    handler = _make_workbench_handler(
        runner, WORKBENCH_FILE.read_text(encoding="utf-8"), args
    )
    try:
        server = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as exc:
        runner.close()
        raise SystemExit(f"端口 {args.port} 起不来：{exc}") from exc
    host, port = server.server_address[:2]
    print(f"workbench: http://{host}:{port}/  (Ctrl+C 退出)")
    print(f"变体保存到：{LIB / 'variants'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
        runner.close()
    return 0


# ==============================================================
# CLI
# ==============================================================


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="提示词评测台（prompt lab）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_collect = sub.add_parser("collect", help="从 llm_calls 导出固定 case")
    p_collect.add_argument("--prompt-id", default="")
    p_collect.add_argument("--days", type=int, default=7)
    p_collect.add_argument("--limit", type=int, default=6)
    p_collect.add_argument("--scan", type=int, default=0)
    p_collect.add_argument("--purpose", default="")
    p_collect.add_argument("--output-mode", default="")
    p_collect.add_argument("--one-per-title", action="store_true")
    p_collect.add_argument("--cases-dir", default="")
    p_collect.add_argument("--list", action="store_true")
    p_collect.add_argument(
        "--from-task",
        default="",
        help="从某个写稿任务导出 case（默认取当时真实请求；配 --rebuild 按当前代码重拼）",
    )
    p_collect.add_argument(
        "--rebuild",
        action="store_true",
        help="配合 --from-task：用当前 system 与 _build_prompt 重新拼装 user（改了装配后回归用）",
    )
    p_collect.set_defaults(func=collect_cases, is_async=True)

    p_run = sub.add_parser("run", help="按变体并发回放 case")
    p_run.add_argument("--prompt-id", required=True)
    p_run.add_argument("--case-dir", default="")
    p_run.add_argument("--variant", action="append", default=[])
    p_run.add_argument("--runs", type=int, default=3)
    p_run.add_argument("--limit", type=int, default=0)
    p_run.add_argument("--max-tokens", type=int, default=4000)
    p_run.add_argument("--temperature", type=float, default=None)
    p_run.add_argument("--enable-thinking", choices=("auto", "true", "false"), default="auto")
    p_run.add_argument("--concurrency", type=int, default=3)
    p_run.add_argument("--timeout", type=float, default=300.0)
    p_run.add_argument("--workspace", default="")
    p_run.add_argument("--user", default="")
    p_run.add_argument("--connection-id", default="")
    p_run.add_argument("--model", default="")
    p_run.add_argument("--purpose", default="")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.set_defaults(func=run_lab, is_async=True)

    p_judge = sub.add_parser("judge", help="匿名 A/B 盲评（离线出卷或在线判）")
    p_judge.add_argument("--run", default="latest")
    p_judge.add_argument("--a", required=True)
    p_judge.add_argument("--b", required=True)
    p_judge.add_argument("--repeat", type=int, default=0)
    p_judge.add_argument("--live", action="store_true")
    p_judge.add_argument("--judge-model", default="")
    p_judge.add_argument("--workspace", default="")
    p_judge.add_argument("--user", default="")
    p_judge.add_argument("--connection-id", default="")
    p_judge.set_defaults(func=judge_lab, is_async=True)

    p_dump = sub.add_parser("dump", help="把代码里的提示词常量导出成变体文件")
    p_dump.add_argument(
        "--target",
        required=True,
        help="module:CONSTANT，如 xing.prompts.articles:ARTICLE_SYSTEM",
    )
    p_dump.add_argument("--out", default="")
    p_dump.set_defaults(func=dump_prompt, is_async=True)

    p_html = sub.add_parser("html", help="把运行结果渲染成单文件 HTML 报告")
    p_html.add_argument("--run", default="all", help="run 目录路径，或 latest / all")
    p_html.add_argument("--out", default="")
    p_html.set_defaults(func=html_report, is_async=True)

    p_ablate = sub.add_parser("ablate", help="把提示词切成块逐块删掉，看输出怎么变")
    p_ablate.add_argument("--prompt-id", required=True)
    p_ablate.add_argument("--case-dir", default="")
    p_ablate.add_argument("--target", choices=("system", "user"), default="system")
    p_ablate.add_argument("--limit", type=int, default=0)
    p_ablate.add_argument("--max-blocks", type=int, default=0)
    p_ablate.add_argument("--runs", type=int, default=2)
    p_ablate.add_argument("--max-tokens", type=int, default=4000)
    p_ablate.add_argument("--temperature", type=float, default=None)
    p_ablate.add_argument("--enable-thinking", choices=("auto", "true", "false"), default="auto")
    p_ablate.add_argument("--concurrency", type=int, default=3)
    p_ablate.add_argument("--timeout", type=float, default=300.0)
    p_ablate.add_argument("--workspace", default="")
    p_ablate.add_argument("--user", default="")
    p_ablate.add_argument("--connection-id", default="")
    p_ablate.add_argument("--model", default="")
    p_ablate.add_argument("--purpose", default="")
    p_ablate.add_argument("--dry-run", action="store_true")
    p_ablate.set_defaults(func=ablate_lab, is_async=True)

    p_serve = sub.add_parser("serve", help="启动本地交互调试台（浏览器改提示词、试跑、对比）")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--timeout", type=float, default=300.0)
    p_serve.add_argument("--workspace", default="")
    p_serve.add_argument("--user", default="")
    p_serve.add_argument("--connection-id", default="")
    p_serve.add_argument("--model", default="")
    p_serve.add_argument("--purpose", default="generate")
    p_serve.set_defaults(func=serve_lab, is_async=True)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(asyncio.run(args.func(args)))


if __name__ == "__main__":
    sys.exit(main())
