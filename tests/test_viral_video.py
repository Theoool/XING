"""一键追爆款 · 本地上传视频：字幕提取 + 视频结构卡端到端契约。"""

from __future__ import annotations

import json
from uuid import UUID

from tests._chat_stub import patch_legacy_recipe_model
from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import privileged_worker_session
from xing.llm.direct import TaskResponse as LlmResponse
from xing.models.task import Task
from xing.viral.transcribe import (
    TranscriptResult,
    TranscriptSegment,
    compute_video_stats,
    transcribe_file,
)
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler

VIDEO_STRUCTURE = {
    "thesis": "收藏不等于学会，真正的问题是执行阻力",
    "hook": {
        "type": "提问",
        "first_sentence": "你收藏了几百个方法，为什么一个都没用上？",
        "why_it_works": "戳中收藏党的痛点",
    },
    "beats": [
        {
            "start_s": 0.0,
            "end_s": 2.5,
            "role": "钩子",
            "summary": "提问戳痛点",
            "quote": "你收藏了几百个方法，为什么一个都没用上？",
        },
        {
            "start_s": 2.5,
            "end_s": 7.0,
            "role": "论据",
            "summary": "解释收藏错觉",
            "quote": "收藏让你误以为自己在进步",
        },
        {
            "start_s": 7.0,
            "end_s": 12.0,
            "role": "收尾",
            "summary": "给出行动",
            "quote": "从删掉三个用不上的方法开始",
        },
    ],
    "pacing_note": "开场 3 秒直接抛问题，信息密度高",
    "emotion_arc": ["好奇", "共鸣", "行动"],
    "retention_devices": ["开场提问", "反常识解释", "清单式行动"],
    "transferable_templates": ["提问开场+反常识解释+行动清单"],
    "cta": "先收藏，再删掉三个方法",
    "non_replicable_factors": [],
    "risks": ["避免把个案说成普遍规律"],
}
VIDEO_STRUCTURE["transferable_templates"] = [
    "提问开场+反常识解释+行动清单",
    "先用痛点把人留下，再给一个可执行动作",
    "用「不是…而是…」的反常识句做转折",
]

GENE_CARD = {
    "thesis": "收藏不是学习，行动才是",
    "hook": {
        "type": "提问",
        "pattern": "先问一个收藏党都有共鸣的问题",
        "why_it_works": "让人想确认自己是不是被说中了",
    },
    "structure": [
        {"part": "钩子", "role": "制造冲突", "summary": "先问为什么收藏没用上"},
        {"part": "论据", "role": "用场景证明", "summary": "解释收藏错觉"},
        {"part": "收尾", "role": "给出行动", "summary": "删掉三个用不上的方法"},
    ],
    "emotion_triggers": ["被理解", "焦虑"],
    "stance": "收藏不等于学会",
    "audience_tension": "收藏很多但不会用",
    "evidence_types": ["个人经历"],
    "transferable_patterns": ["提问开场", "反常识解释", "行动清单"],
    "non_replicable_factors": [],
    "risks": ["避免绝对化"],
}

ANGLES = [
    {
        "id": "a1",
        "title": "别再收藏方法了",
        "angle": "从执行阻力切入",
        "hook": "你收藏了几百个方法，为什么一个都没用上？",
        "why_it_fits": "受众被信息过载困住",
        "differentiation": "把矛头从方法质量转向执行成本",
        "evidence_needed": ["用户访谈"],
        "risk_level": "LOW",
        "similarity_risk": "LOW",
        "score": 88,
        "recommended": True,
    },
    {
        "id": "a2",
        "title": "真正的门槛是决策",
        "angle": "从决策疲劳切入",
        "hook": "你不是缺方法，你是缺一个不用再选的机会。",
        "why_it_fits": "和原文立场相反",
        "differentiation": "提出反方视角",
        "evidence_needed": ["决策疲劳研究"],
        "risk_level": "MEDIUM",
        "similarity_risk": "LOW",
        "score": 76,
        "recommended": False,
    },
    {
        "id": "a3",
        "title": "给新手的减法清单",
        "angle": "换人群",
        "hook": "刚入行最该做的不是学更多，而是先删掉三件事。",
        "why_it_fits": "人群更具体",
        "differentiation": "换人群 + 清单",
        "evidence_needed": ["新手样本"],
        "risk_level": "LOW",
        "similarity_risk": "MEDIUM",
        "score": 70,
        "recommended": False,
    },
]

DRAFT = {
    "title": "收藏夹不是能力",
    "hook": "你收藏了几百个方法，为什么一个都没用上？",
    "body": (
        "## 收藏为什么像学习\n\n因为点收藏那一下，大脑先替你爽完了。\n\n"
        "## 真正卡住你的\n\n不是方法不够，是每次都要重新做判断。"
    ),
    "structure": ["钩子", "拆收藏心理", "给出减法"],
    "originality_check": {
        "rewritten_not_copied": True,
        "new_angle_added": True,
        "no_fabricated_facts": True,
    },
}


def test_transcript_text_and_stats():
    result = TranscriptResult(
        segments=[
            TranscriptSegment(0, 2000, "你收藏了很多方法"),
            TranscriptSegment(2500, 6000, "却一个都没用上"),
        ],
        language="zh",
        duration_ms=8000,
        provider="stub",
    )
    assert result.text == "你收藏了很多方法\n却一个都没用上"
    stats = compute_video_stats(result)
    assert stats["duration_s"] == 8.0
    assert stats["segment_count"] == 2
    assert stats["char_count"] == 15
    assert stats["chars_per_second"] == 1.88
    assert stats["longest_pause_ms"] == 500
    assert stats["first_sentence"] == "你收藏了很多方法"
    assert stats["language"] == "zh"
    assert stats["provider"] == "stub"


def test_stub_provider_returns_fixed_transcript(monkeypatch):
    from xing.core.config import settings

    monkeypatch.setattr(settings, "viral_asr_provider", "stub")
    result = transcribe_file("whatever.mp4")
    assert result.provider == "stub"
    assert len(result.segments) == 3
    assert "收藏" in result.text
    assert result.duration_ms == 12000


def _fake_model(prompts: list[str]):
    async def fake_call_model(*args, **kwargs):
        prompt = kwargs.get("prompt", "")
        prompts.append(prompt)
        if "RECIPE: viral.video_deconstruct" in prompt:
            payload = VIDEO_STRUCTURE
        elif "RECIPE: viral.deconstruct" in prompt:
            payload = GENE_CARD
        elif "RECIPE: viral.angle" in prompt:
            payload = {"angles": ANGLES, "recommended_angle_id": "a1"}
        elif "RECIPE: viral.draft" in prompt:
            payload = DRAFT
        else:
            raise AssertionError(f"unexpected recipe prompt: {prompt[:160]}")
        return LlmResponse(
            text=json.dumps(payload, ensure_ascii=False),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    return fake_call_model


async def _load_task(task_id: str) -> Task:
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(task_id))
    assert task is not None
    return task


async def _cancel(client, base: str, *task_ids: str) -> None:
    for task_id in task_ids:
        if task_id:
            await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})


async def test_upload_video_chain_with_fake_asr_and_model(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    prompts: list[str] = []
    patch_legacy_recipe_model(monkeypatch, _fake_model(prompts))

    fake_transcript = TranscriptResult(
        segments=[
            TranscriptSegment(0, 2500, "你收藏了几百个方法，为什么一个都没用上？"),
            TranscriptSegment(2500, 7000, "不是因为方法不好，而是收藏让你误以为自己在进步。"),
            TranscriptSegment(7000, 12000, "真正的改变，从删掉三个用不上的方法开始。"),
        ],
        language="zh",
        duration_ms=12000,
        provider="faster_whisper",
    )
    asr_seen: list[str] = []

    async def fake_transcribe(path: str) -> TranscriptResult:
        asr_seen.append(path)
        return fake_transcript

    monkeypatch.setattr("xing.viral.handler.transcribe_video_file", fake_transcribe)

    uploaded = await client.post(
        f"{base}/viral-reports/videos",
        files={"file": ("clip.mp4", b"fake-video-bytes", "video/mp4")},
        data={"title": "口播测试视频", "platform": "douyin"},
    )
    assert uploaded.status_code == 201, uploaded.text
    report = uploaded.json()
    assert report["media_kind"] == "VIDEO"
    assert report["platform"] == "douyin"
    assert report["title"] == "口播测试视频"
    assert report["status"] == "QUEUED"
    assert report["media_mime"] == "video/mp4"
    assert report["media_size"] == len(b"fake-video-bytes")
    assert report["video_task_id"]

    # 1) transcribe_viral_video
    transcribe_task = await _load_task(report["video_task_id"])
    assert transcribe_task.task_type == "transcribe_viral_video"
    transcribe = get_handler("transcribe_viral_video")
    assert transcribe is not None
    transcribed = await transcribe(TaskContext.from_task(transcribe_task))
    assert asr_seen, "should call ASR with a temp file path"
    assert transcribed["segment_count"] == 3
    assert transcribed["structure_task_id"]

    after_transcribe = (await client.get(f"{base}/viral-reports/{report['id']}")).json()
    assert after_transcribe["status"] == "TRANSCRIBING"
    assert after_transcribe["media_duration_ms"] == 12000
    assert len(after_transcribe["transcript"]["segments"]) == 3
    assert after_transcribe["video_stats"]["duration_s"] == 12.0
    assert "收藏了几百个方法" in after_transcribe["body"]
    assert after_transcribe["structure_task_id"] == transcribed["structure_task_id"]

    # 2) viral_video_structure
    structure_task = await _load_task(transcribed["structure_task_id"])
    assert structure_task.task_type == "viral_video_structure"
    make_structure = get_handler("viral_video_structure")
    assert make_structure is not None
    structured = await make_structure(TaskContext.from_task(structure_task))
    assert structured["beat_count"] == 3
    assert structured["analyze_task_id"]

    after_structure = (await client.get(f"{base}/viral-reports/{report['id']}")).json()
    assert after_structure["status"] == "STRUCTURING"
    assert after_structure["video_structure"]["hook"]["type"] == "提问"
    assert len(after_structure["video_structure"]["beats"]) == 3
    assert after_structure["analyze_task_id"] == structured["analyze_task_id"]

    # 3) analyze_viral（viral.deconstruct v2 接收 transcript + video_structure）
    analyze_task = await _load_task(structured["analyze_task_id"])
    analyze = get_handler("analyze_viral")
    assert analyze is not None
    analyzed = await analyze(TaskContext.from_task(analyze_task))
    assert analyzed["angles_task_id"]
    deconstruct_prompt = next(p for p in prompts if "RECIPE: viral.deconstruct" in p)
    assert "video_structure" in deconstruct_prompt
    assert "收藏让你误以为自己在进步" in deconstruct_prompt or "收藏错觉" in deconstruct_prompt

    # 4) angles → draft
    angles_task = await _load_task(analyzed["angles_task_id"])
    make_angles = get_handler("viral_angles")
    assert make_angles is not None
    angled = await make_angles(TaskContext.from_task(angles_task))
    draft_task = await _load_task(angled["draft_task_id"])
    generate = get_handler("generate_viral_draft")
    assert generate is not None
    drafted = await generate(TaskContext.from_task(draft_task))
    final = (await client.get(f"{base}/viral-reports/{report['id']}")).json()
    assert final["status"] == "DRAFT_READY"
    assert final["content_id"] == drafted["content_id"]

    await _cancel(
        client,
        base,
        analyzed["angles_task_id"],
        angled["draft_task_id"],
        structured["analyze_task_id"],
        transcribed["structure_task_id"],
        report["video_task_id"],
    )


async def test_upload_video_rejects_bad_type_and_empty_file(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    bad = await client.post(
        f"{base}/viral-reports/videos",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "VIRAL_VIDEO_TYPE_INVALID"

    empty = await client.post(
        f"{base}/viral-reports/videos",
        files={"file": ("empty.mp4", b"", "video/mp4")},
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "VIRAL_VIDEO_EMPTY"


def test_hf_endpoint_takes_effect_before_huggingface_hub_import():
    """回归：viral_asr_hf_endpoint 必须在 huggingface_hub import 之前生效。

    huggingface_hub.constants.ENDPOINT 是 import 时从 HF_ENDPOINT 求值的模块常量，
    而 faster_whisper.download_model() 调 snapshot_download 时并不传 endpoint；
    以前在 faster_whisper import 之后才 set os.environ，镜像配置等于空转。
    """
    import os
    import subprocess
    import sys

    code = (
        "import xing.viral.transcribe\n"
        "import huggingface_hub.constants as c\n"
        "print('ENDPOINT=' + c.ENDPOINT)\n"
        "print('XET=' + str(c.HF_HUB_DISABLE_XET))\n"
    )
    env = {**os.environ, "VIRAL_ASR_HF_ENDPOINT": "https://hf-mirror.example"}
    env.pop("HF_ENDPOINT", None)
    env.pop("HF_HUB_DISABLE_XET", None)
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120
    )
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert "ENDPOINT=https://hf-mirror.example" in lines, out.stdout
    assert "XET=True" in lines, out.stdout
