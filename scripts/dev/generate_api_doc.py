# ruff: noqa: E501
#!/usr/bin/env python
"""Generate docs/API.md from the live FastAPI application.

The endpoint reference, parameter tables, request/response schemas and error
catalog are derived from code, so the document cannot silently drift from the
implementation. Run from the repository root (host Python, not the api
container -- docs/ is not mounted there):

    .venv/Scripts/python scripts/dev/generate_api_doc.py
    .venv/Scripts/python scripts/dev/generate_api_doc.py --check
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import difflib
import importlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from xing import __version__  # noqa: E402
from xing.core.authz import ROLE_PERMISSIONS  # noqa: E402
from xing.main import create_app  # noqa: E402

SPEC = create_app().openapi()
SCHEMAS: dict[str, dict[str, Any]] = SPEC.get("components", {}).get("schemas", {})
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
METHOD_ORDER = {m: i for i, m in enumerate(HTTP_METHODS)}

DOMAINS = [
    {
        "key": "system",
        "title": "系统与元信息",
        "tags": ["health", "meta"],
        "intro": "健康探针不经过 `/api/v1` 前缀，用于容器编排判断存活与就绪；`ping` 只回显版本。",
    },
    {
        "key": "auth",
        "title": "认证与账号",
        "tags": ["auth"],
        "intro": "邮箱密码、会话管理、邮箱验证、密码重置，以及 GitHub OAuth（网页回调与桌面端回环票据）。登录成功后服务端种 HttpOnly Cookie，也接受 `Authorization: Bearer`。",
    },
    {
        "key": "workspace",
        "title": "工作区与成员",
        "tags": ["workspaces", "members", "today"],
        "intro": "工作区是租户边界；成员接口管理角色、邀请与所有权转让；`/today` 聚合今天页需要的作品、选题与线索。只有 `POST /invites/{token}/accept` 不在工作区路径下，因为接受邀请时用户可能还不是成员。",
    },
    {
        "key": "model-connections",
        "title": "模型连接",
        "tags": ["model-connections"],
        "intro": "模型连接把厂商接入配置与默认模型绑定从环境变量搬到数据层：个人连接（`/me/model-connections`）、工作区连接（`/workspaces/{workspace_id}/model-connections`）与工作区模型设置（`/model-settings`）。密钥只写不读，响应只回显掩码与状态。",
    },
    {
        "key": "strategy",
        "title": "战略",
        "tags": ["strategies"],
        "intro": "战略是版本化对象。修改配置必须“新增版本”，不能原地覆盖；同一工作区同时最多一条 `ACTIVE` 战略。",
    },
    {
        "key": "profile",
        "title": "IP 档案",
        "tags": ["ip-profiles"],
        "intro": "一个工作区一份 IP 档案，档案本身版本化；内容支柱、风格档案、证据画像与观点分析都挂在档案下。",
    },
    {
        "key": "intel",
        "title": "外部事件与热点",
        "tags": ["events", "hot-topics", "hotlist"],
        "intro": "`events/ingest` 是外部热点进入系统的唯一入口；`hot-topics` 是旧口径的资产热点候选（已标记废弃，线索统一读 `leads`）；`hotlist` 抓取各平台榜单并支持把条目推进调研。",
    },
    {
        "key": "topic",
        "title": "选题与决策",
        "tags": ["topics", "decisions", "topic-ledger"],
        "intro": "选题链路是“推荐 → 选定/拒绝”，选定会同时写一条决策记录“为什么”。`readiness` 回答能不能选，`chain` 回答七环走到哪。`topic-ledger` 是选题之前的决策账本：受众问题（需求侧）、选题卡（三路来源共用，状态机 + 过期 + 组合体检），选定后 promote 成 `expand_topics` 任务进入七环。",
    },
    {
        "key": "content",
        "title": "内容与编辑",
        "tags": ["contents", "editorial", "voice", "works", "workflows"],
        "intro": "内容正文通过版本接口追加，不直接 PATCH 正文；编辑流程（editorial run）把评审、修订和人工终审串成可推进的状态机。",
    },
    {
        "key": "publish",
        "title": "配图与发布",
        "tags": ["illustrations", "publications", "wechat", "publishing", "browser-agent"],
        "intro": "成稿配图分槽位与候选图；发布登记记录最终发布事实；公众号接口提供排版模板；publishing 管理浏览器设备、平台账号和发布任务；browser-agent 是本地 Worker 的设备令牌协议。",
    },
    {
        "key": "asset",
        "title": "素材与媒体",
        "tags": ["assets", "media", "collections", "taxonomy", "import-jobs"],
        "intro": "素材库覆盖版本、变体、标签、权限、回收站与导出；媒体接口负责对象存储直传；批量导入统一建批次并跟踪进度；集合与标签体系负责组织素材。",
    },
    {
        "key": "creative",
        "title": "创作工作台",
        "tags": ["creative", "conversations", "ask", "article-briefs", "article-drafts", "recommendations", "viral", "authors"],
        "intro": "先谈清楚写什么，再写：创作会话挖信号/出创意/写简报，对话接口产出简报与初稿，ASK 负责基于内容的问答，推荐接口聚合发现页数据，viral 提供一键追爆款报告，authors 提供作者追踪（作者 / 作品 / 指标快照）。",
    },
    {
        "key": "knowledge",
        "title": "知识库与记忆",
        "tags": ["knowledge", "memories"],
        "intro": "知识库管理知识条目、资料资产、检索、模板与选题关联；记忆接口管理可复用的长期事实、偏好与图谱。",
    },
    {
        "key": "signal",
        "title": "情报采集",
        "tags": ["leads", "rss", "digests"],
        "intro": "线索接口输出判定与简报；RSS 接口管理采集源、条目与运行记录；摘要接口生成日报/周报。",
    },
    {
        "key": "agent",
        "title": "智能体与能力",
        "tags": ["agent", "capabilities"],
        "intro": "智能体对话支持同步执行与 SSE 流式进度；run notes 保存工作记忆并接受人工插话；配方与工具接口暴露只读注册表和运行审计。",
    },
    {
        "key": "ops",
        "title": "任务与看板",
        "tags": ["tasks", "analytics", "activity"],
        "intro": "异步任务统一走队列与重试；分析与活动接口提供质量、成本和时间线视图。",
    },
    {
        "key": "dev",
        "title": "开发辅助",
        "tags": ["dev"],
        "intro": "仅在 `APP_ENV=development` 下可用，用于造测试用户和读取开发期邮件。生产环境访问返回 404。",
    },
]

DOMAIN_BY_TAG = {tag: d for d in DOMAINS for tag in d["tags"]}
_DOMAIN_TAGS = [tag for d in DOMAINS for tag in d["tags"]]
_duplicate_tags = sorted({tag for tag in _DOMAIN_TAGS if _DOMAIN_TAGS.count(tag) > 1})
if _duplicate_tags:
    raise RuntimeError(f"DOMAINS 中标签被重复登记：{', '.join(_duplicate_tags)}")


# --------------------------------------------------------------------- helpers


def iter_contexts(routes):
    for route in routes:
        contexts = getattr(route, "effective_route_contexts", None)
        if contexts is not None:
            yield from contexts()
            continue
        original = getattr(route, "original_router", None)
        if original is not None:
            yield from iter_contexts(original.routes)
            continue
        children = getattr(route, "routes", None)
        if children and not hasattr(route, "endpoint"):
            yield from iter_contexts(children)


def route_permissions(dependant) -> set[str]:
    found: set[str] = set()

    def walk(dep) -> None:
        call = getattr(dep, "call", None)
        closure = getattr(call, "__closure__", None)
        if closure:
            try:
                names = call.__code__.co_freevars
            except AttributeError:
                names = ()
            for name, cell_value in zip(names, closure, strict=False):
                if name != "permission":
                    continue
                with contextlib.suppress(ValueError):
                    found.add(str(cell_value.cell_contents))
        for sub in dep.dependencies or []:
            walk(sub)

    walk(dependant)
    return found


def route_requires_auth(dependant) -> bool:
    call = getattr(dependant, "call", None)
    if call is not None and getattr(call, "__name__", "") in {
        "get_current_user",
        "get_browser_device_context",
    }:
        return True
    return any(route_requires_auth(sub) for sub in dependant.dependencies or [])


def is_streaming(context) -> bool:
    annotation = getattr(context.endpoint, "__annotations__", {}).get("return", "")
    return "StreamingResponse" in str(annotation) or context.path.endswith("/stream")


def collapse(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def cell(text: Any) -> str:
    return collapse(text).replace("|", "\\|")


def ref_name(schema: dict[str, Any]) -> str | None:
    ref = schema.get("$ref")
    if isinstance(ref, str):
        return ref.rsplit("/", 1)[-1]
    return None


def deref(schema: dict[str, Any]) -> dict[str, Any]:
    name = ref_name(schema)
    if name and name in SCHEMAS:
        return SCHEMAS[name]
    return schema


def fmt_type(schema: dict[str, Any] | None) -> str:
    if not schema:
        return "any"
    name = ref_name(schema)
    if name:
        return f"[{name}](#schema-{name})"
    if "anyOf" in schema:
        parts = []
        nullable = False
        for item in schema["anyOf"]:
            if item.get("type") == "null":
                nullable = True
            else:
                parts.append(fmt_type(item))
        text = " | ".join(parts) or "null"
        if nullable:
            text += " | null"
        return text
    if "oneOf" in schema:
        return " | ".join(fmt_type(item) for item in schema["oneOf"])
    if "allOf" in schema:
        return " & ".join(fmt_type(item) for item in schema["allOf"])
    kind = schema.get("type")
    if kind == "array":
        return f"{fmt_type(schema.get('items'))}[]"
    if kind == "object":
        extra = schema.get("additionalProperties")
        if isinstance(extra, dict):
            return f"map<string, {fmt_type(extra)}>"
        return "object"
    if kind == "string":
        fmt = schema.get("format")
        if fmt and fmt not in ("date-time", "uuid", "email"):
            return f"string({fmt})"
        return "string"
    return kind or "any"


def field_note(prop: dict[str, Any]) -> str:
    bits: list[str] = []
    if prop.get("description"):
        bits.append(collapse(prop["description"]))
    enum = prop.get("enum")
    if enum:
        bits.append("枚举：" + " / ".join(f"`{v}`" for v in enum[:12]))
    const = prop.get("const")
    if const is not None:
        bits.append(f"固定值：`{const}`")
    fmt = prop.get("format")
    if fmt:
        bits.append(f"格式：{fmt}")
    minimum, maximum = prop.get("minimum"), prop.get("maximum")
    if minimum is not None or maximum is not None:
        bits.append(f"取值：{minimum if minimum is not None else '−∞'}–{maximum if maximum is not None else '+∞'}")
    min_len, max_len = prop.get("minLength"), prop.get("maxLength")
    if min_len is not None or max_len is not None:
        bits.append(f"长度：{min_len if min_len is not None else 0}–{max_len if max_len is not None else '∞'}")
    if prop.get("pattern"):
        bits.append(f"正则：`{collapse(prop['pattern'])[:80]}`")
    return "；".join(bits) or "—"


def schema_properties(schema: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    target = deref(schema)
    properties: dict[str, Any] = {}
    required: set[str] = set(target.get("required") or [])
    if "allOf" in target:
        for part in target["allOf"]:
            part_props, part_required = schema_properties(part)
            properties.update(part_props)
            required |= part_required
    properties.update(target.get("properties") or {})
    return properties, required


def default_cell(prop: dict[str, Any]) -> str:
    if "default" not in prop:
        return "—"
    return f"`{json.dumps(prop['default'], ensure_ascii=False)}`"


def render_field_table(schema: dict[str, Any], lines: list[str]) -> None:
    properties, required = schema_properties(schema)
    if not properties:
        lines.append(f"类型：`{fmt_type(schema)}`。")
        lines.append("")
        return
    lines.append("| 字段 | 类型 | 必填 | 默认 | 说明 |")
    lines.append("|---|---|---|---|---|")
    for name, prop in properties.items():
        lines.append(
            "| `{}` | {} | {} | {} | {} |".format(
                name,
                cell(fmt_type(prop)),
                "是" if name in required else "否",
                cell(default_cell(prop)),
                cell(field_note(prop)),
            )
        )
    lines.append("")


def body_schema(operation: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    body = operation.get("requestBody")
    if not body:
        return None
    content = body.get("content") or {}
    for content_type in (
        "application/json",
        "multipart/form-data",
        "application/x-www-form-urlencoded",
        "application/octet-stream",
    ):
        if content_type in content:
            return content_type, content[content_type].get("schema") or {}
    if content:
        content_type = next(iter(content))
        return content_type, content[content_type].get("schema") or {}
    return None


def response_label(schema: dict[str, Any]) -> str:
    if not schema:
        return "无响应体"
    name = ref_name(schema)
    if name:
        return fmt_type(schema)
    if schema.get("type") == "array":
        return fmt_type(schema)
    props = schema.get("properties") or {}
    if "items" in props and "next_cursor" in props:
        return f"`Page<{fmt_type(props['items'])}>`"
    return fmt_type(schema)


def markdown_table_escape(text: Any) -> str:
    return collapse(text).replace("\n", " ")


# ------------------------------------------------------------- error catalog


def _api_error_rows(path: Path) -> set[tuple[int, str, str]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    rows: set[tuple[int, str, str]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name != "ApiError" or len(node.args) < 3:
            continue
        args = node.args[:3]
        if not all(isinstance(arg, ast.Constant) for arg in args):
            continue
        status, code, message = (arg.value for arg in args)
        if isinstance(status, int) and isinstance(code, str) and isinstance(message, str):
            rows.add((status, code, message))
    return rows


ERROR_CACHE: dict[Path, set[tuple[int, str, str]]] = {}


def errors_in(path: Path) -> set[tuple[int, str, str]]:
    path = path.resolve()
    if path not in ERROR_CACHE:
        ERROR_CACHE[path] = _api_error_rows(path)
    return ERROR_CACHE[path]


def module_path(module: str) -> Path | None:
    base = ROOT / "src" / Path(*module.split("."))
    if base.with_suffix(".py").exists():
        return base.with_suffix(".py")
    if (base / "__init__.py").exists():
        return base / "__init__.py"
    return None


def imported_modules(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if not node.module or not node.module.startswith("xing."):
                continue
            names.add(node.module)
            for alias in node.names:
                names.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("xing."):
                    names.add(alias.name)
    return names


def domain_error_rows(tags: list[str]) -> list[tuple[int, str, str]]:
    rows: dict[tuple[int, str], set[str]] = {}
    seen_files: set[Path] = set()
    queue: list[Path] = []
    # 路由按业务域分包：api/v1/<domain>/<module>.py，按文件名反查即可。
    routes_root = ROOT / "src/xing/api/v1"
    module_index = {
        path.stem: path
        for path in routes_root.rglob("*.py")
        if path.name not in ("__init__.py", "router.py")
    }
    if "recipes" in module_index:
        module_index["capabilities"] = module_index["recipes"]
    for tag in tags:
        if tag == "health":
            candidates = [ROOT / "src/xing/api/routes/health.py"]
        elif tag == "meta":
            candidates = [ROOT / "src/xing/api/router.py"]
        else:
            candidates = [module_index.get(tag.replace("-", "_"), routes_root / "_none_.py")]
        queue.extend(path for path in candidates if path.exists())
    while queue:
        path = queue.pop().resolve()
        if path in seen_files:
            continue
        seen_files.add(path)
        for status, code, message in sorted(errors_in(path)):
            rows.setdefault((status, code), set()).add(message)
        for module in imported_modules(path):
            target = module_path(module)
            if target is None:
                continue
            target = target.resolve()
            text = str(target).replace("\\", "/")
            if "/src/xing/" not in text:
                continue
            if any(part in text for part in ("/api/", "/schemas/", "/models/", "/core/", "/db/")):
                continue
            if target not in seen_files:
                queue.append(target)
    return [
        (status, code, " / ".join(sorted(messages)))
        for (status, code), messages in sorted(rows.items())
    ]


def all_error_rows() -> list[tuple[int, str, str]]:
    rows: set[tuple[int, str, str]] = set()
    for path in (ROOT / "src/xing").rglob("*.py"):
        rows |= errors_in(path)
    return sorted(rows)


# ---------------------------------------------------------------- route model


def collect_operations() -> list[dict[str, Any]]:
    contexts = list(iter_contexts(create_app().routes))
    operations: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for context in contexts:
        for method in sorted(context.methods or [], key=lambda m: METHOD_ORDER.get(m, 99)):
            if method not in HTTP_METHODS:
                continue
            key = (method, context.path)
            if key in seen:
                continue
            seen.add(key)
            operation = (SPEC.get("paths", {}).get(context.path) or {}).get(method.lower())
            if operation is None:
                raise RuntimeError(f"OpenAPI operation missing for {method} {context.path}")
            tags = operation.get("tags") or context.tags or ["other"]
            operations.append(
                {
                    "method": method,
                    "path": context.path,
                    "tag": tags[0],
                    "summary": collapse(operation.get("summary") or context.summary or context.name),
                    "description": (operation.get("description") or context.description or "").strip(),
                    "auth": route_requires_auth(context.dependant),
                    "permissions": sorted(route_permissions(context.dependant)),
                    "streaming": is_streaming(context),
                    "deprecated": bool(operation.get("deprecated")),
                    "operation": operation,
                }
            )
    return operations


def collect_state_constants() -> list[tuple[str, str, list[str]]]:
    specs = [
        ("xing.models.auth", "UserStatus", "用户"),
        ("xing.models.core", "WorkspaceStatus", "工作区"),
        ("xing.models.capability", "RecipeRunStatus", "配方运行"),
        ("xing.models.capability", "ToolCallStatus", "工具调用"),
        ("xing.models.content", "ContentStatus", "内容"),
        ("xing.models.content", "ApprovalStatus", "审批"),
        ("xing.models.creative", "SessionStatus", "创作会话"),
        ("xing.models.creative", "IdeaStatus", "创意"),
        ("xing.models.decision", "DecisionStatus", "决策"),
        ("xing.models.editorial", "EditorialRunStatus", "编辑流程"),
        ("xing.models.production", "ProductionStatus", "生产"),
        ("xing.models.production", "PublicationStatus", "发布"),
        ("xing.models.profile", "PillarStatus", "内容支柱"),
        ("xing.models.runtime", "AgentRunStatus", "Agent 运行"),
        ("xing.models.strategy", "StrategyStatus", "战略"),
        ("xing.models.task", "TaskStatus", "任务"),
        ("xing.models.topic", "TopicStatus", "选题"),
    ]
    rows: list[tuple[str, str, list[str]]] = []
    for module_name, class_name, label in specs:
        try:
            module = importlib.import_module(module_name)
            cls = getattr(module, class_name)
        except (ImportError, AttributeError):
            continue
        values = [value for key, value in vars(cls).items() if key.isupper() and isinstance(value, str)]
        if values:
            rows.append((label, class_name, values))
    return rows


# ------------------------------------------------------------------ rendering


def build_document() -> str:
    operations = collect_operations()
    ops_by_tag: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for operation in operations:
        ops_by_tag[operation["tag"]].append(operation)

    number = 0
    for domain in DOMAINS:
        for tag in domain["tags"]:
            for operation in ops_by_tag.get(tag, []):
                number += 1
                operation["number"] = number

    unknown_tags = sorted(tag for tag in ops_by_tag if tag not in DOMAIN_BY_TAG)
    if unknown_tags:
        raise RuntimeError(
            "以下 OpenAPI 标签未归入任何业务域，请先在 generate_api_doc.py 的 DOMAINS 中登记："
            + ", ".join(unknown_tags)
        )
    missing_tags = sorted(
        tag for domain in DOMAINS for tag in domain["tags"] if tag not in ops_by_tag
    )
    if missing_tags:
        raise RuntimeError(
            "DOMAINS 中声明了 OpenAPI 里不存在的标签（请修正或删除）：" + ", ".join(missing_tags)
        )

    path_count = len(SPEC.get("paths", {}))
    deprecated = [op for op in operations if op["deprecated"]]
    generated_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    lines: list[str] = []
    add = lines.append

    add("# XING API 参考")
    add("")
    add(f"> **版本** `{__version__}` · **生成时间** {generated_at}")
    add(
        f"> **覆盖范围** {path_count} 条路径 · {len(operations)} 个操作 · "
        f"{len(SCHEMAS)} 个 Schema · {len(DOMAINS)} 个业务域"
    )
    if deprecated:
        add(f"> **已废弃** {len(deprecated)} 个操作（保持兼容，不再演进；见[附录 D](#sec-deprecated)）")
    add("> **机器可读** `GET /openapi.json`（仅 `APP_DEBUG=true`） · **交互式调试** `GET /docs`")
    add("")
    add("本文档由 `scripts/dev/generate_api_doc.py` 直接读取当前 FastAPI 应用生成：端点、参数、请求体、响应结构和鉴权依赖均以代码为准。手写部分只描述跨端点的约定与流程。改完接口后重新运行生成脚本即可，不要手工同步表格。")
    add("")
    add("---")
    add("")

    add("## 目录")
    add("")
    add("- [1. 基础约定](#sec-basics)")
    add("- [2. 业务域与端点](#sec-domains)")
    for index, domain in enumerate(DOMAINS, start=1):
        count = sum(len(ops_by_tag.get(tag, [])) for tag in domain["tags"])
        add(f"  - [2.{index} {domain['title']}（{count}）](#domain-{domain['key']})")
    add("- [3. 状态与枚举](#sec-enums)")
    add("- [4. 端到端示例](#sec-flows)")
    add("- [附录 A：数据模型](#sec-schemas)")
    add("- [附录 B：错误码目录](#sec-errors)")
    add("- [附录 C：重新生成](#sec-regenerate)")
    add("- [附录 D：已废弃接口](#sec-deprecated)")
    add("")
    add("---")
    add("")

    add('<a id="sec-basics"></a>')
    add("## 1. 基础约定")
    add("")
    add("### 1.1 Base URL")
    add("")
    add("| 环境 | Base URL |")
    add("|---|---|")
    add("| 本地开发 | `http://localhost:8000` |")
    add("| 容器内互访 | `http://api:8000` |")
    add("| 桌面端本地代理 | 由 Electron 主进程提供，目标指向上述地址 |")
    add("")
    add("业务接口统一前缀 `/api/v1`。健康检查 `/healthz`、`/readyz` 不带该前缀。认证接口在 `/api/v1/auth`，登录前不需要租户；其余业务接口统一为 `/api/v1/workspaces/{workspace_id}/...`。")
    add("")
    add("### 1.2 请求与响应")
    add("")
    add("- 请求体与响应体都是 JSON，字段名 `snake_case`；`Content-Type: application/json`。文件上传例外，见 1.8。")
    add("- 主键为 UUIDv7（时间有序）。时间字段为 ISO-8601 带时区，例如 `2026-12-13T10:30:12.481903+00:00`。")
    add("- 金额、分数为 JSON number；空值统一 `null`，不用空字符串占位。")
    add("- 列表接口默认直接返回数组，例如 `GET /topics` → `TopicOut[]`。只有键集分页接口返回 `{items, next_cursor}`，见 1.6。")
    add("- `204` 表示成功且无响应体；`202` 表示异步受理，响应通常是 `TaskRef`，见 1.7。")
    add("- 字段级约束（长度、范围、枚举、格式）在每个接口的“请求体”表和附录 A 中列出。")
    add("")
    add("### 1.3 认证")
    add("")
    add("会话是服务端对象（`user_sessions` 表），客户端持有同一个 token 的两种携带方式：")
    add("")
    add("| 场景 | 携带方式 |")
    add("|---|---|")
    add("| 浏览器 / Electron | HttpOnly Cookie `xing_session`，`SameSite=Lax`，JS 读不到 |")
    add("| 移动端 / 小程序 / 脚本 | `Authorization: Bearer <token>` |")
    add("")
    add("- `POST /auth/login` 的 `remember=true` 签发 30 天会话，否则 12 小时；会话在剩余寿命不足一半时滑动续期。")
    add("- `POST /auth/logout` 撤销当前会话，幂等；即使没有有效会话也返回 `204`。")
    add("- 邮箱验证链接 24 小时有效，密码重置链接 1 小时有效（以服务端配置为准）。")
    add("- GitHub OAuth 支持网页回调与桌面端回环：桌面端先用 `desktop/start` 拿授权 URL，系统浏览器完成后由后端把 code 换成一次性 ticket，再由 `desktop/exchange` 换取会话。")
    add("- 开发环境固定账号：`dev@xing.dev` / `xing-dev-2026`，首次启动自动创建，所属工作区 `XING Dev`，角色 OWNER。生产环境不会创建。")
    add("")
    add("**无需登录即可调用的接口**：")
    add("")
    add("| 方法 | 路径 | 说明 |")
    add("|---|---|---|")
    for operation in operations:
        if not operation["auth"]:
            add(f"| {operation['method']} | `{operation['path']}` | {markdown_table_escape(operation['summary'])} |")
    add("")
    add("其余接口都必须携带有效会话；带 `workspace_id` 的接口还要求当前用户是该工作区成员。")
    add("")
    add("### 1.4 权限模型")
    add("")
    add("角色只有四种：`OWNER`、`ADMIN`、`EDITOR`、`VIEWER`。权限矩阵如下（由 `xing.core.authz.ROLE_PERMISSIONS` 生成）：")
    add("")
    permissions = sorted({perm.value for values in ROLE_PERMISSIONS.values() for perm in values})
    add("| 权限 | OWNER | ADMIN | EDITOR | VIEWER |")
    add("|---|---|---|---|---|")
    for permission in permissions:
        marks = []
        for role in ("OWNER", "ADMIN", "EDITOR", "VIEWER"):
            granted = any(perm.value == permission for perm in ROLE_PERMISSIONS.get(role, ()))
            marks.append("✓" if granted else "—")
        add(f"| `{permission}` | {' | '.join(marks)} |")
    add("")
    add("- 租户 ID 只从路径取，不从 header 取；“header 说 A、路径是 B”的越权在结构上不存在。")
    add("- 非成员访问工作区：单条资源返回 `404 WORKSPACE_NOT_FOUND`，写入可能由 RLS 映射为 `403 WORKSPACE_FORBIDDEN`，列表可能返回空数组。")
    add("- 成员但缺权限：`403 FORBIDDEN`，`details` 带 `permission` 与 `role`。每个接口所需的权限写在详情页的“权限”一行。")
    add("")
    add("### 1.5 错误契约")
    add("")
    add("所有错误返回 `Content-Type: application/problem+json`（RFC 9457）：")
    add("")
    add("```json")
    add("{")
    add('  "type": "https://xing.local/errors/topic_not_found",')
    add('  "title": "TOPIC_NOT_FOUND",')
    add('  "status": 404,')
    add('  "detail": "选题不存在",')
    add('  "code": "TOPIC_NOT_FOUND"')
    add("}")
    add("```")
    add("")
    add("参数校验失败统一为 `422 VALIDATION_ERROR`，额外带 `details.fields`：")
    add("")
    add("```json")
    add('{"code":"VALIDATION_ERROR","status":422,"detail":"请求参数校验失败","details":{"fields":[{"field":"limit","message":"Input should be less than or equal to 100"}]}}')
    add("```")
    add("")
    add("数据库错误在全局映射，不泄露 SQL：")
    add("")
    add("| SQLSTATE | HTTP | code | 含义 |")
    add("|---|---|---|---|")
    add("| 23505 | 409 | `CONFLICT` | 唯一约束冲突，`details.constraint` 给出索引名 |")
    add("| 23503 | 422 | `FOREIGN_KEY_VIOLATION` | 引用了不存在的对象 |")
    add("| 23502 | 422 | `NOT_NULL_VIOLATION` | 缺必填字段 |")
    add("| 23514 | 422 | `CONSTRAINT_VIOLATION` | 违反 CHECK 约束 |")
    add("| 42501 | 403 | `WORKSPACE_FORBIDDEN` | RLS 拒绝写入 |")
    add("| 其他 | 500 | `DATABASE_ERROR` | `details.sqlstate` 便于排查 |")
    add("")
    add(f"全部业务错误码（当前共 {len(all_error_rows())} 条）按状态码列在[附录 B](#sec-errors)。各业务域开头另有本域高频错误表。")
    add("")
    add("### 1.6 分页")
    add("")
    add("只有两类列表使用键集分页：`GET /workspaces/{id}/events` 与 RSS 运行记录（`/rss/runs`、`/rss/sources/{id}/runs`）。响应结构：")
    add("")
    add("```json")
    add('{"items": [ ... ], "next_cursor": "MjAyNi0xMi0xM1QxMDozMDoxMi4"}')
    add("```")
    add("")
    add("| 参数 | 说明 |")
    add("|---|---|")
    add("| `limit` | 1–100，默认 20 |")
    add("| `cursor` | 上一页的 `next_cursor`，不透明字符串 |")
    add("")
    add("- `next_cursor=null` 表示没有下一页。游标编码 `(created_at, id)`，不要自己拼，也不要跨数据集复用。")
    add("- 其余列表接口用 `limit` 截断、按时间倒序，直接返回数组，没有总数。")
    add("")
    add("### 1.7 异步任务与 SSE")
    add("")
    add("耗时操作返回 `202 Accepted` 与 `TaskRef`：")
    add("")
    add("```json")
    add('{"task_id": "019aa1b2-...-...", "dedup_key": "article-brief:..."}')
    add("```")
    add("")
    add("随后轮询 `GET /workspaces/{id}/tasks/{task_id}`，必要时读 `/tasks/{task_id}/trail` 查看执行轨迹。任务状态见第 3 节。")
    add("")
    add("有三条「模型文字流」SSE 接口，都返回 `text/event-stream`，每帧形如 `data: {json}` 后跟空行，事件用 JSON 里的 `type` 字段区分。因为请求是 POST，浏览器原生 `EventSource` 不适用，请用 `fetch` 读取流：")
    add("")
    add("| 接口 | 事件顺序 |")
    add("|---|---|")
    add("| `POST .../agent/conversations/{id}/messages/stream` | `intent` → `tool` / `tool_result` 若干 → `delta` 若干（最终回答增量）→ `answer`（完整回答 + 引用）→ `done` |")
    add("| `POST .../ask/conversations/{id}/messages/stream` | `citations`（检索引用，先于回答到达）→ `delta` 若干 → `done`（含落库后的 `user_message` / `assistant_message`） |")
    add("| `POST .../conversations/{id}/messages/stream` | `delta` 若干 → `done`（含 `user_message` / `assistant_message`；意图是排动作时没有 `delta`） |")
    add("")
    add("- 任何一条流异常时都以 `error` 结束，`message` 可直接展示。")
    add("- `done` 里的消息带落库后的真实 id，前端据此替换流式占位；不要拿占位 id 调后续接口。")
    add("- 流式接口不自动重连：重放请求会重复扣费 / 重复落库，断线后请重新拉对话详情。")
    add("")
    add("### 1.8 文件上传")
    add("")
    add("对象存储直传采用两段式：")
    add("")
    add("1. `POST .../media/upload/presign` 或 `POST .../knowledge/assets/presign` 获取上传 URL 与对象 ID；")
    add("2. 客户端直接 `PUT` 文件字节到该 URL；")
    add("3. `POST .../upload/{media_id}/commit` 或 `POST .../knowledge/assets/{asset_id}/commit` 收尾入库。")
    add("")
    add("小文件也可走 `POST /assets/import-file`（`multipart/form-data`）一次完成。大小上限以接口返回与 `FILE_TOO_LARGE` 错误为准。")
    add("")
    add("### 1.9 幂等与并发")
    add("")
    add("- `POST /events/ingest` 按 `(workspace_id, source_type, external_id)` 幂等，重复提交不会产生第二行。")
    add("- `POST /topics/recommend` 幂等，可安全重试。")
    add("- `POST /contents/{id}/approve` 对已 `READY` 的内容幂等。")
    add("- 清空回收站必须显式 `confirm=true`；创作会话重挖/重出题需要 `force=true`。")
    add("- 版本化对象（战略、IP 档案、内容正文）没有“原地改历史”的接口，回滚=把旧内容复制成新版本。")
    add("")
    add("---")
    add("")

    add('<a id="sec-domains"></a>')
    add("## 2. 业务域与端点")
    add("")
    add("每个业务域先给出本域错误码与端点索引，再逐条展开参数、请求体和响应。路径中的 `{workspace_id}` 等为 UUID 路径参数。")
    add("")

    for domain_index, domain in enumerate(DOMAINS, start=1):
        tags = domain["tags"]
        domain_ops = [op for tag in tags for op in ops_by_tag.get(tag, [])]
        add(f'<a id="domain-{domain["key"]}"></a>')
        add(f"### 2.{domain_index} {domain['title']}（{len(domain_ops)} 个操作）")
        add("")
        add(domain["intro"])
        add("")

        errors = domain_error_rows(tags)
        if errors:
            add("**本域错误码**")
            add("")
            add("| HTTP | code | 说明 |")
            add("|---|---|---|")
            for status, code, message in errors:
                add(f"| {status} | `{code}` | {markdown_table_escape(message)} |")
            add("")

        add("**端点索引**")
        add("")
        add("| # | 方法 | 路径 | 说明 | 认证 | 权限 |")
        add("|---|---|---|---|---|---|")
        for operation in domain_ops:
            if not operation["auth"]:
                auth_label = "公开"
                permission_label = "—"
            elif operation["permissions"]:
                auth_label = "登录"
                permission_label = "`" + "`, `".join(operation["permissions"]) + "`"
            else:
                auth_label = "登录"
                permission_label = "成员" if "{workspace_id}" in operation["path"] else "—"
            add(
                "| {num} | {method} | [`{path}`](#op-{num}) | {summary} | {auth} | {permission} |".format(
                    num=operation["number"],
                    method=operation["method"],
                    path=operation["path"],
                    summary=(
                        ("**已废弃** · " if operation["deprecated"] else "")
                        + markdown_table_escape(operation["summary"])
                    ),
                    auth=auth_label,
                    permission=permission_label,
                )
            )
        add("")

        for operation in domain_ops:
            operation_heading(operation, add)
            add("")

        add("---")
        add("")
    add('<a id="sec-enums"></a>')
    add("## 3. 状态与枚举")
    add("")
    add("| 对象 | 常量类 | 取值 |")
    add("|---|---|---|")
    for label, class_name, values in collect_state_constants():
        add(f"| {label} | `{class_name}` | {' / '.join(f'`{v}`' for v in values)} |")
    add("")
    add("**核心状态机**")
    add("")
    add("```text")
    add("战略   DRAFT ──activate──> ACTIVE ──(被别的战略激活)──> PAUSED ──activate──> ACTIVE")
    add("                          └──> ARCHIVED（不能新增版本/激活）")
    add("")
    add("选题   CANDIDATE / RECOMMENDED ──select──> SELECTED ──(产出后)──> USED")
    add("                              └──reject──> REJECTED")
    add("                              └──超期──> EXPIRED")
    add("")
    add("决策   PROPOSED ──approve──> APPROVED ──(执行)──> EXECUTED")
    add("          └──reject──> REJECTED        （被新决策替代 → SUPERSEDED）")
    add("")
    add("内容   DRAFT ──(审批通过/署名)──> READY ──(发布)──> 保持 READY + PUBLISHED 发布记录")
    add("          └──archive──> ARCHIVED        （待审由 approvals.PENDING 表达，不占内容状态）")
    add("")
    add("任务   PENDING ──依赖满足──> READY ──worker 领取──> RUNNING ──> SUCCEEDED")
    add("          │                    │                     ├──> FAILED（重试耗尽）")
    add("          │                    │                     ├──> WAITING（等人工）")
    add("          │                    │                     └──> RETRYING ──退避到期──> READY")
    add("          └────────────────────┴──────────────────────> CANCELLED")
    add("")
    add("编辑   RUNNING ──> PASSED / WAITING_HUMAN / FAILED / CANCELLED")
    add("```")
    add("")
    add("审批记录 `approvals.status` 独立于内容状态：`PENDING → APPROVED / REJECTED`，被新结论作废时 `CANCELLED`。")
    add("")
    add("---")
    add("")

    add('<a id="sec-flows"></a>')
    add("## 4. 端到端示例")
    add("")
    add("### 4.1 登录并确认身份")
    add("")
    add("```bash")
    add("BASE=http://localhost:8000")
    add("curl -s -c cookies.txt -X POST \"$BASE/api/v1/auth/login\" \\")
    add("  -H 'Content-Type: application/json' \\")
    add("  -d '{\"email\":\"dev@xing.dev\",\"password\":\"xing-dev-2026\",\"remember\":true}'")
    add("")
    add("curl -s -b cookies.txt \"$BASE/api/v1/auth/me\"")
    add("WS=$(curl -s -b cookies.txt \"$BASE/api/v1/workspaces\" | python -c \"import json,sys;print(json.load(sys.stdin)[0]['id'])\")")
    add("```")
    add("")
    add("### 4.2 内容主链：战略 → 事件 → 选题 → 内容 → 审批")
    add("")
    add("```bash")
    add("SID=$(curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/strategies\" \\")
    add("  -H 'Content-Type: application/json' \\")
    add("  -d '{\"name\":\"2026 Q4\",\"strategy_config\":{\"content_directions\":[\"AI 与创作者\"]}}' \\")
    add("  | python -c \"import json,sys;print(json.load(sys.stdin)['id'])\")")
    add("curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/strategies/$SID/activate\"")
    add("")
    add("curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/events/ingest\" \\")
    add("  -H 'Content-Type: application/json' \\")
    add("  -d '{\"source_type\":\"NEWS\",\"external_id\":\"demo-001\",\"title\":\"AI 编程工具发布新版\",\"summary\":\"支持跨文件重构\",\"url\":\"https://example.com/1\",\"source_published_at\":\"2026-12-13T00:00:00Z\"}'")
    add("")
    add("TID=$(curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/topics/recommend?limit=5\" \\")
    add("  | python -c \"import json,sys;print(json.load(sys.stdin)[0]['id'])\")")
    add("curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/topics/$TID/select\" \\")
    add("  -H 'Content-Type: application/json' -d '{\"rationale\":\"时效性强，素材足够\"}'")
    add("")
    add("CID=$(curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/contents\" \\")
    add("  -H 'Content-Type: application/json' \\")
    add("  -d \"{\\\"title\\\":\\\"实测：AI 编程工具的新版本\\\",\\\"topic_id\\\":\\\"$TID\\\",\\\"body\\\":\\\"正文初稿\\\"}\" \\")
    add("  | python -c \"import json,sys;print(json.load(sys.stdin)['id'])\")")
    add("curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/contents/$CID/approve\" \\")
    add("  -H 'Content-Type: application/json' -d '{\"comment\":\"可以发\"}'")
    add("```")
    add("")
    add("### 4.3 Agent 流式执行")
    add("")
    add("```bash")
    add("CONV=$(curl -s -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/agent/conversations\" \\")
    add("  -H 'Content-Type: application/json' -d '{\"title\":\"写一篇实时热点\"}' \\")
    add("  | python -c \"import json,sys;print(json.load(sys.stdin)['id'])\")")
    add("")
    add("curl -N -b cookies.txt -X POST \"$BASE/api/v1/workspaces/$WS/agent/conversations/$CONV/messages/stream\" \\")
    add("  -H 'Content-Type: application/json' \\")
    add("  -d '{\"content\":\"写一篇关于今天 AI 热点的高质量文章\",\"mode\":\"act\"}'")
    add("```")
    add("")
    add("### 4.4 两段式上传")
    add("")
    add("```text")
    add("POST /workspaces/{ws}/media/upload/presign   -> {media_id, upload_url, ...}")
    add("PUT  <upload_url>                            -> 文件字节")
    add("POST /workspaces/{ws}/media/upload/{media_id}/commit")
    add("```")
    add("")
    add("---")
    add("")

    add('<a id="sec-schemas"></a>')
    add("## 附录 A：数据模型")
    add("")
    add(f"共 {len(SCHEMAS)} 个 Schema，按名称排序。字段类型中的链接会跳到对应 Schema；`| null` 表示可空，`[]` 表示数组，`map<string, T>` 表示动态键对象。")
    add("")
    for schema_name in sorted(SCHEMAS):
        schema = SCHEMAS[schema_name]
        add(f'<a id="schema-{schema_name}"></a>')
        add(f"### {schema_name}")
        add("")
        description = collapse(schema.get("description"))
        if description:
            add(description)
            add("")
        render_field_table(schema, lines)
    add("---")
    add("")
    add('<a id="sec-errors"></a>')
    add("## 附录 B：错误码目录")
    add("")
    errors = all_error_rows()
    by_status: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for status, code, message in errors:
        by_status[status].append((code, message))
    add(f"当前源码中可直接静态提取的业务错误共 {len(errors)} 条（同状态码同 code 只列一次）。数据库与校验错误另见 1.5。")
    add("")
    for status in sorted(by_status):
        add(f"### HTTP {status}")
        add("")
        add("| code | 说明 |")
        add("|---|---|")
        merged: dict[str, set[str]] = defaultdict(set)
        for code, message in by_status[status]:
            merged[code].add(message)
        for code in sorted(merged):
            add(f"| `{code}` | {markdown_table_escape(' / '.join(sorted(merged[code])))} |")
        add("")
    add("---")
    add("")

    add('<a id="sec-regenerate"></a>')
    add("## 附录 C：重新生成")
    add("")
    add("```bash")
    add("# 仓库根目录（宿主机 Python；api 容器没挂 docs/，在容器里跑写不到宿主机）")
    add(".venv/Scripts/python scripts/dev/generate_api_doc.py")
    add("# 只校验 docs/API.md 是否最新，不写文件；过期时打印差异并返回非零")
    add(".venv/Scripts/python scripts/dev/generate_api_doc.py --check")
    add("```")
    add("")
    add("也可以 `make apidoc` / `make apidoc-check`（二者固定在宿主机执行）。脚本会读取当前工作树中的 FastAPI 应用并覆盖 `docs/API.md`。它不连接数据库、不启动服务，只做应用装配与 OpenAPI 生成。新增路由模块后，记得在 `src/xing/api/v1/<域>/router.py` 中挂载，否则不会出现在文档里；新增了 OpenAPI 标签则要同时在 `generate_api_doc.py` 的 `DOMAINS` 中登记，否则生成会直接失败。")
    add("")
    add("---")
    add("")

    add('<a id="sec-deprecated"></a>')
    add("## 附录 D：已废弃接口")
    add("")
    if deprecated:
        add(
            f"以下 {len(deprecated)} 个操作在路由上标记了 `deprecated=True`：仍保持可用以兼容旧客户端，"
            "但不再演进，新界面不得接入。"
        )
        add("")
        add("| 方法 | 路径 | 摘要 | 废弃说明 |")
        add("|---|---|---|---|")
        for operation in sorted(deprecated, key=lambda item: (item["path"], item["method"])):
            note = collapse(operation["description"]).split("。", 1)[0] or "—"
            add(
                f"| {operation['method']} | [`{operation['path']}`](#op-{operation['number']}) | "
                f"{markdown_table_escape(operation['summary'])} | {markdown_table_escape(note)} |"
            )
    else:
        add("当前没有标记为废弃的接口。")
    add("")
    return "\n".join(lines).rstrip() + "\n"


def operation_heading(operation: dict[str, Any], add) -> None:
    add(f'<a id="op-{operation["number"]}"></a>')
    add(f"#### {operation['number']}. `{operation['method']} {operation['path']}` — {operation['summary']}")
    add("")
    if operation["description"]:
        add(operation["description"])
        add("")

    if not operation["auth"]:
        auth = "公开"
    elif operation["permissions"]:
        auth = "需要登录 · 权限 `" + "`, `".join(operation["permissions"]) + "`"
    else:
        auth = "需要登录 · 工作区成员" if "{workspace_id}" in operation["path"] else "需要登录"
    meta = []
    if operation["deprecated"]:
        meta.append("**已废弃** 旧接口，见[附录 D](#sec-deprecated)")
    meta.append(f"**认证** {auth}")
    if operation["streaming"]:
        meta.append("**流式** SSE")
    if "202" in (operation["operation"].get("responses") or {}):
        meta.append("**异步** 202 + `TaskRef`")
    add(" · ".join(meta))
    add("")

    parameters = operation["operation"].get("parameters") or []
    if parameters:
        add("**参数**")
        add("")
        add("| 名称 | 位置 | 类型 | 必填 | 默认 | 说明 |")
        add("|---|---|---|---|---|---|")
        for parameter in parameters:
            schema = parameter.get("schema") or {}
            note = field_note(schema)
            if parameter.get("description"):
                note = collapse(parameter["description"]) + (f"；{note}" if note != "—" else "")
            add(
                "| `{}` | {} | {} | {} | {} | {} |".format(
                    parameter["name"],
                    parameter.get("in", ""),
                    cell(fmt_type(schema)),
                    "是" if parameter.get("required") else "否",
                    cell(default_cell(schema)),
                    cell(note),
                )
            )
        add("")

    body = body_schema(operation["operation"])
    if body:
        content_type, schema = body
        name = ref_name(schema)
        label = f"[{name}](#schema-{name})" if name else fmt_type(schema)
        add(f"**请求体** · `{content_type}` · {label}")
        add("")
        field_lines: list[str] = []
        render_field_table(schema, field_lines)
        for line in field_lines:
            add(line)

    add("**响应**")
    add("")
    add("| 状态 | 内容 |")
    add("|---|---|")
    if operation["streaming"]:
        add("| 200 | `text/event-stream`，`data: {json}` 帧 |")
    else:
        responses = operation["operation"].get("responses") or {}
        for status in sorted(responses, key=lambda value: (value == "default", value)):
            response = responses[status]
            if status == "422":
                add("| 422 | `VALIDATION_ERROR`（problem+json） |")
                continue
            content = response.get("content") or {}
            if not content:
                add(f"| {status} | 无响应体 |")
                continue
            if "application/json" in content:
                add(f"| {status} | {response_label(content['application/json'].get('schema') or {})} |")
            elif "text/event-stream" in content:
                add(f"| {status} | `text/event-stream` |")
            else:
                add(f"| {status} | {', '.join(content)} |")
    add("")

    common = []
    if operation["auth"]:
        common.append("`401 UNAUTHENTICATED`")
    if "{workspace_id}" in operation["path"]:
        common.append("`404 WORKSPACE_NOT_FOUND`")
    if operation["permissions"]:
        common.append("`403 FORBIDDEN`")
    if operation["operation"].get("parameters") or body_schema(operation["operation"]):
        common.append("`422 VALIDATION_ERROR`")
    if common:
        add("**错误** 通用：" + "、".join(common) + "。本域专有错误见本节开头的错误表。")
    else:
        add("**错误** 无额外通用错误；本域专有错误见本节开头的错误表。")


def _without_generated_at(text: str) -> str:
    return re.sub(
        r"^> \*\*版本\*\*.*$",
        "> **版本** <generated-at>",
        text,
        count=1,
        flags=re.M,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate or check docs/API.md from the FastAPI app.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只校验 docs/API.md 是否最新（忽略生成时间），过期时返回非零",
    )
    args = parser.parse_args()

    document = build_document()
    target = ROOT / "docs" / "API.md"
    if args.check:
        if not target.exists():
            print(f"{target.relative_to(ROOT)} does not exist; run `make apidoc`.")
            return 1
        current = target.read_text(encoding="utf-8")
        if _without_generated_at(current) == _without_generated_at(document):
            print(f"{target.relative_to(ROOT)} is up to date.")
            return 0
        print(
            f"{target.relative_to(ROOT)} is out of date. Run `make apidoc` "
            "(or `.venv/Scripts/python scripts/dev/generate_api_doc.py`) and commit the result."
        )
        diff = list(
            difflib.unified_diff(
                _without_generated_at(current).splitlines(keepends=True),
                _without_generated_at(document).splitlines(keepends=True),
                fromfile="docs/API.md (current)",
                tofile="docs/API.md (generated)",
                n=1,
            )
        )
        print("".join(diff[:80]).rstrip())
        if len(diff) > 80:
            print(f"... ({len(diff) - 80} more diff lines)")
        return 1

    target.write_text(document, encoding="utf-8")
    operations = collect_operations()
    deprecated_count = sum(1 for operation in operations if operation["deprecated"])
    print(
        f"wrote {target.relative_to(ROOT)}: {len(operations)} operations "
        f"({deprecated_count} deprecated), {len(SCHEMAS)} schemas, {len(DOMAINS)} domains"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
