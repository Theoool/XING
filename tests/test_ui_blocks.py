"""UI block 映射（ui_blocks.py / agent_ui.py）：纯函数，不碰 DB。"""

from __future__ import annotations

import json

from xing.graphs import ui_blocks as ub
from xing.schemas.agent_ui import MAX_BLOCK_CHARS, MAX_BLOCK_ITEMS, validate_block


def test_content_search_maps_to_asset_list_with_dedupe() -> None:
    blocks = ub.blocks_from_tool_result(
        "content.search",
        {
            "ok": True,
            "data": [
                {
                    "content_id": "c1",
                    "title": "标题一",
                    "content": "正文" * 100,
                    "score": 0.91234,
                },
                {"content_id": "c1", "title": "重复命中", "content": "x", "score": 0.5},
                {"content_id": "c2", "title": "", "content": "", "score": 0.4},
            ],
        },
    )
    assert len(blocks) == 1
    block = blocks[0]
    assert block["kind"] == "asset_list" and block["v"] == 1
    assert block["title"] == "命中 2 篇内容"
    items = block["props"]["items"]
    assert [item["id"] for item in items] == ["c1", "c2"]
    assert items[0]["score"] == 0.912
    assert items[0]["snippet"].endswith("…") and len(items[0]["snippet"]) <= 90
    assert items[1]["title"] == "（无标题内容）"
    assert block["props"]["total"] == 2 and block["props"]["truncated"] is False


def test_knowledge_search_maps_to_asset_list() -> None:
    blocks = ub.blocks_from_tool_result(
        "knowledge.search",
        {
            "ok": True,
            "data": [
                {
                    "asset_id": "a1",
                    "item_id": "i1",
                    "item_title": "知识 A",
                    "filename": "a.md",
                    "item_kind": "NOTE",
                    "content": "一段切片",
                    "score": 0.2,
                },
                {"asset_id": None, "item_id": "i2", "filename": "b.pdf", "content": "c"},
            ],
        },
    )
    assert len(blocks) == 1
    items = blocks[0]["props"]["items"]
    assert [(i["id"], i["title"], i["kind"]) for i in items] == [
        ("a1", "知识 A", "NOTE"),
        ("i2", "b.pdf", "KNOWLEDGE"),
    ]


def test_task_list_and_single_task_result() -> None:
    rows = [
        {"id": "t1", "task_type": "write_content", "status": "RUNNING"},
        {
            "id": "t2",
            "task_type": "publish",
            "status": "FAILED",
            "created_at": "2026-12-23T00:00:00",
        },
    ]
    blocks = ub.blocks_from_tool_result("task.list", {"ok": True, "data": rows})
    assert len(blocks) == 1 and blocks[0]["kind"] == "task_list"
    assert blocks[0]["title"] == "2 个任务"
    assert [i["id"] for i in blocks[0]["props"]["items"]] == ["t1", "t2"]

    created = {"id": "t9", "task_type": "write_content", "status": "READY", "error": None}
    one = ub.blocks_from_tool_result("task.create", {"ok": True, "data": created})
    assert len(one) == 1 and one[0]["title"] == "已创建任务"
    assert one[0]["props"]["items"][0]["id"] == "t9"

    # 失败 / 非法数据不产块
    assert ub.blocks_from_tool_result("task.create", {"ok": False, "data": {"id": "t9"}}) == []
    assert ub.blocks_from_tool_result("task.create", {"ok": True, "data": {"error": "不许"}}) == []
    assert ub.blocks_from_tool_result("memory.recall", {"ok": True, "data": []}) == []


def test_blocks_are_deterministic_and_oversized_results_are_trimmed() -> None:
    data = [
        {"content_id": f"c{i}", "title": f"标题 {i}", "content": "长" * 200, "score": 0.1}
        for i in range(30)
    ]
    first = ub.blocks_from_tool_result("content.search", {"ok": True, "data": data})
    second = ub.blocks_from_tool_result("content.search", {"ok": True, "data": data})
    assert first == second, "同一结果必须得到同一组块（id 稳定，重发即覆盖）"

    block = first[0]
    assert len(block["props"]["items"]) <= MAX_BLOCK_ITEMS
    assert block["props"]["total"] == 30
    assert block["props"]["truncated"] is True
    assert len(json.dumps(block, ensure_ascii=False)) <= MAX_BLOCK_CHARS


def test_sources_block_from_citations() -> None:
    cites = [
        {"type": "task", "id": "t1", "label": "write_content"},
        {"type": "task", "id": "t1", "label": "重复"},
        {"type": "content_chunk", "id": "c1", "label": "标题 A", "title": "标题 A"},
    ]
    blocks = ub.blocks_from_citations(cites)
    assert len(blocks) == 1
    block = blocks[0]
    assert block["kind"] == "sources"
    items = block["props"]["items"]
    assert [i["n"] for i in items] == [1, 2]
    assert [(i["type"], i["id"]) for i in items] == [("task", "t1"), ("content_chunk", "c1")]
    assert items[1]["title"] == "标题 A"
    assert block["props"]["truncated"] is False
    assert ub.blocks_from_citations([]) == []


def test_sources_block_caps_at_item_limit() -> None:
    cites = [{"type": "task", "id": f"t{i}", "label": "x"} for i in range(MAX_BLOCK_ITEMS + 3)]
    block = ub.blocks_from_citations(cites)[0]
    assert len(block["props"]["items"]) == MAX_BLOCK_ITEMS
    assert block["props"]["truncated"] is True


def test_approval_card_states_and_arg_shrinking() -> None:
    calls = [{"tool": "task.create", "args": {"task_type": "write_content", "blob": "x" * 5000}}]
    pending = ub.approval_card_block(run_id="r1", calls=calls, question="要执行吗？")
    assert pending is not None
    assert pending["kind"] == "approval_card"
    assert pending["props"]["state"] == "pending"
    assert pending["props"]["run_id"] == "r1"
    assert len(json.dumps(pending, ensure_ascii=False)) <= MAX_BLOCK_CHARS
    call = pending["props"]["calls"][0]
    assert call["tool"] == "task.create" and len(call["args"]["blob"]) <= 49

    decided = ub.approval_card_block(
        run_id="r1", calls=calls, question="要执行吗？", state="approved"
    )
    assert decided is not None and decided["props"]["state"] == "approved"
    assert decided["id"] == pending["id"], "裁决前后是同一张卡（同 id 覆盖）"

    assert ub.approval_card_block(run_id="r1", calls=[], question="q") is None


def test_validate_block_rejects_unknown_kind_and_extra_fields() -> None:
    assert validate_block({"id": "b1", "kind": "nope", "props": {}}) is None
    bad = {"id": "b1", "kind": "sources", "props": {"items": [], "extra": 1}}
    assert validate_block(bad) is None
    ok = validate_block({"id": "b1", "kind": "sources", "props": {"items": []}})
    assert ok is not None and ok["v"] == 1


def test_sse_event_maps_ui_and_approval_request() -> None:
    from xing.graphs.events import RunEvent
    from xing.services.agent_service import _sse_event

    block = {"id": "b1", "kind": "sources", "v": 1, "props": {"items": []}}
    ui = _sse_event(RunEvent.for_ui(block, run_id="r1"))
    assert ui == {"type": "ui", "block": block, "run_id": "r1"}
    odd = _sse_event(RunEvent.for_ui({"oops": 1}, run_id="r1"))
    assert odd == {"type": "ui", "block": {"oops": 1}, "run_id": "r1"}

    approval = _sse_event(
        RunEvent.for_approval_request(
            {
                "run_id": "r1",
                "calls": [{"tool": "task.create", "args": {}}],
                "question": "q",
            },
            run_id="r1",
        )
    )
    assert approval == {
        "type": "approval_request",
        "run_id": "r1",
        "calls": [{"tool": "task.create", "args": {}}],
        "question": "q",
    }
