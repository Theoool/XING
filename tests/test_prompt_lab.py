"""prompt_lab 的纯函数：角色归一、变体覆盖、指标与报告口径。

回放与计分在真实运行里验；这里钉住三件会悄悄错的事：

1. LangChain 落库的消息角色是 ``human``，Chat Completions 只认 ``user`` ——
   不归一，请求会 400。
2. ``.txt`` 变体只换 system，``.json`` 变体可换 system/user 或整组 messages。
3. slop 只在带「文章语义」的输出上才算；提示词脚手架标签泄漏要能被识别。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    path = ROOT / "scripts" / "eval" / "prompt_lab.py"
    spec = importlib.util.spec_from_file_location("prompt_lab_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lab = _load()


def _case(messages: list[dict[str, str]]) -> dict:
    return {
        "case_id": "c1",
        "title": "测试题",
        "prompt_id": "xing/writer",
        "messages": messages,
    }


def test_normalize_role_maps_langchain_names():
    messages = lab.normalize_messages(
        [{"role": "system", "content": "s"}, {"role": "human", "content": "u"}]
    )
    assert [item["role"] for item in messages] == ["system", "user"]


def test_apply_base_variant_normalizes_without_changing_text():
    case = _case([{"role": "system", "content": "旧"}, {"role": "human", "content": "问题"}])
    out = lab.apply_variant(case, lab.Variant(name="base"))
    assert out[0]["content"] == "旧"
    assert out[1] == {"role": "user", "content": "问题"}


def test_apply_txt_variant_replaces_only_system(tmp_path: Path):
    variant_file = tmp_path / "cand.txt"
    variant_file.write_text("新的 system 提示词", encoding="utf-8")
    case = _case([{"role": "system", "content": "旧"}, {"role": "human", "content": "问题"}])
    out = lab.apply_variant(case, lab.Variant(name="cand", path=variant_file))
    assert out[0]["content"] == "新的 system 提示词"
    assert out[1]["content"] == "问题"


def test_apply_json_variant_can_replace_user(tmp_path: Path):
    variant_file = tmp_path / "cand.json"
    variant_file.write_text(json.dumps({"user": "新的问题"}), encoding="utf-8")
    case = _case([{"role": "system", "content": "旧"}, {"role": "human", "content": "问题"}])
    out = lab.apply_variant(case, lab.Variant(name="cand", path=variant_file))
    assert out[0]["content"] == "旧"
    assert {"role": "user", "content": "新的问题"} in out


def test_score_text_flags_scaffolding_and_computes_paragraphs():
    text = "第一段信息。\n\n第二段也是信息。\n\n【硬约束】不该出现。"
    scored = lab.score_text(text, with_slop=False)
    assert scored["paragraphs"] == 3
    assert "【硬约束】" in scored["leaks"]
    assert scored["slop"] is None


def test_score_text_skips_slop_for_structured_json():
    scored = lab.score_text('{"items": []}', with_slop=False)
    assert scored["slop"] is None


def test_parse_winner_accepts_fenced_noise_and_rejects_garbage():
    ok = lab._parse_winner('流程如下 {"winner": "a", "reason": "更具体"} 完')
    assert ok == ("A", "更具体")
    assert lab._parse_winner('{"winner": "C"}') is None
    assert lab._parse_winner("没有 JSON") is None


def test_report_marks_failed_and_leaking_rows(tmp_path: Path):
    manifest = {
        "prompt_id": "xing/writer",
        "created_at": "2026-12-28T00:00:00Z",
        "case_count": 1,
        "variants": ["base", "cand"],
        "runs": 2,
        "model": "m",
        "provider": "p",
        "base_url": "u",
    }
    rows = [
        {
            "variant": "base",
            "case_id": "c1",
            "title": "题",
            "repeat": 0,
            "status": "ok",
            "chars": 100,
            "slop": 4,
            "slop_risk": "LOW",
            "leaks": [],
            "latency_ms": 10,
        },
        {
            "variant": "base",
            "case_id": "c1",
            "title": "题",
            "repeat": 1,
            "status": "ok",
            "chars": 110,
            "slop": 8,
            "slop_risk": "MEDIUM",
            "leaks": [],
            "latency_ms": 12,
        },
        {
            "variant": "cand",
            "case_id": "c1",
            "title": "题",
            "repeat": 0,
            "status": "error",
            "error": "timeout",
            "chars": 0,
            "slop": None,
            "slop_risk": None,
            "leaks": [],
            "latency_ms": 100,
        },
    ]
    path = lab.write_report(tmp_path, manifest, rows)
    text = path.read_text(encoding="utf-8")
    assert "| base | 2 | 2 |" in text
    assert "| cand | 1 | 0 |" in text
    assert "timeout" in text
    assert "4 / 8" in text  # base 同输入的重复波动


def test_render_html_escapes_outputs_and_lists_variants(tmp_path: Path):
    manifest = {
        "prompt_id": "xing/writer",
        "created_at": "2026-12-28T00:00:00Z",
        "case_count": 1,
        "case_ids": ["c1"],
        "cases_dir": str(tmp_path),
        "variants": ["base", "cand"],
        "runs": 1,
        "model": "m",
        "provider": "p",
        "base_url": "u",
    }
    (tmp_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    (tmp_path / "outputs").mkdir()
    (tmp_path / "outputs" / "base__c1__r0.txt").write_text(
        "正文第一段。\n\n<script>alert(1)</script>", encoding="utf-8"
    )
    rows = [
        {
            "variant": "base",
            "case_id": "c1",
            "title": "题",
            "repeat": 0,
            "status": "ok",
            "chars": 30,
            "slop": 2,
            "slop_risk": "LOW",
            "slop_hits": [],
            "leaks": [],
            "latency_ms": 10,
            "output_file": "outputs/base__c1__r0.txt",
        },
        {
            "variant": "cand",
            "case_id": "c1",
            "title": "题",
            "repeat": 0,
            "status": "error",
            "error": "timeout <bad>",
            "chars": 0,
            "slop": None,
            "slop_risk": None,
            "leaks": [],
            "latency_ms": 100,
        },
    ]
    (tmp_path / "results.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    html = lab.render_html([tmp_path])
    assert "提示词评测台" in html
    assert "xing/writer" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    assert "timeout &lt;bad&gt;" in html
    assert "展开全部正文" in html


def test_split_blocks_and_ablate_removes_only_target_block():
    assert lab.split_prompt_blocks("甲\n\n乙") == [("甲", "甲"), ("乙", "乙")]
    messages = [
        {"role": "system", "content": "第一块\n\n第二块"},
        {"role": "user", "content": "问题\n\n更多"},
    ]
    dropped = lab.apply_ablation(messages, "system", 0)
    assert dropped[0]["content"] == "第二块"
    assert dropped[1]["content"] == "问题\n\n更多"
    untouched = lab.apply_ablation(messages, "system", None)
    assert untouched == messages
    out_of_range = lab.apply_ablation(messages, "system", 9)
    assert out_of_range[0]["content"] == "第一块\n\n第二块"


def test_workbench_page_and_catalog(tmp_path: Path):
    assert lab.WORKBENCH_FILE.exists()
    page = lab.WORKBENCH_FILE.read_text(encoding="utf-8")
    for marker in ("runCompare", "saveBtn", "/api/run", "/api/save", "system", "user"):
        assert marker in page
    case_dir = tmp_path / "xing_writer"
    case_dir.mkdir()
    (case_dir / "c1.json").write_text(
        json.dumps({"case_id": "c1", "prompt_id": "xing/writer", "messages": []}),
        encoding="utf-8",
    )
    catalog = lab._catalog(tmp_path)
    assert catalog == [{"prompt_id": "xing/writer", "count": 1}]
    assert lab._load_cases_by_prompt(tmp_path, "xing/writer")[0]["case_id"] == "c1"
