"""vision：图片视觉复核（``media/vision.py::inspect_image``）的系统提示词。

输出形状由 ``xing.media.vision.VisionAssessment`` 约束。
"""

from __future__ import annotations

from xing.prompts.hub import build_prompt

PROMPT_ID = "xing/vision-assess"
PROMPT_VERSION = "v1"

SYSTEM_PROMPT = """你是微信公众号的配图编辑。看这张图，判断它是否适合作为下面槽位的配图。

matches_brief 是 0~1 的匹配度：主体、场景、情绪三者都对上才给 0.8 以上。
有文字水印、社交媒体截图、可识别人脸特写、品牌 logo、政治符号、暴力血腥时降低评分，
并在 safety 里标 REVIEW 或 BLOCK。

调用 assess_image 工具提交结论；caption / scene / composition / reason 用中文。"""

PROMPT = build_prompt(
    PROMPT_ID, PROMPT_VERSION, [("system", SYSTEM_PROMPT), ("human", "{prompt}")]
)

__all__ = ["PROMPT", "PROMPT_ID", "PROMPT_VERSION", "SYSTEM_PROMPT"]
