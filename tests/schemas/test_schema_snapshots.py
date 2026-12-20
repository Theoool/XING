"""结构化输出契约的 JSON Schema 快照（规范 §15）。

schema 是模型输出与业务代码之间唯一的形状约定（规范 §5「形状只定义一次」）。
改字段名 / 类型 / 描述都必须让这个快照跟着变 —— 那意味着 prompt 的语义、
评测集和下游解析都要一起过一遍，不能悄悄漂。

更新方式：``XING_UPDATE_SNAPSHOTS=1 uv run pytest tests/schemas``。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from xing.graphs.smoke import SmokeAnswer

SNAPSHOTS = Path(__file__).with_name("__snapshots__")

#: schema 名 → (类, 快照文件)
CONTRACTS: dict[str, type[BaseModel]] = {"smoke_answer": SmokeAnswer}


def _snapshot_path(name: str) -> Path:
    return SNAPSHOTS / f"{name}.json"


def _check(name: str, model: type[BaseModel]) -> None:
    schema: Any = model.model_json_schema()
    path = _snapshot_path(name)
    if os.environ.get("XING_UPDATE_SNAPSHOTS") == "1" or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return
    expected = json.loads(path.read_text(encoding="utf-8"))
    assert schema == expected, (
        f"{name} 的 JSON Schema 变了。确认这是有意改动并同步 prompt / 评测后，"
        f"用 XING_UPDATE_SNAPSHOTS=1 uv run pytest tests/schemas 更新快照。"
    )


def test_smoke_answer_schema_snapshot() -> None:
    _check("smoke_answer", SmokeAnswer)
