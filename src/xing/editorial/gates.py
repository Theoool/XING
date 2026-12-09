"""质量门禁（P1：G6 接地检查）。

只做机器能判定的事：编号是否越界、锚点密度、证据带宽、是否有段落
不被任何证据支持。它不判断「写得好不好」——那是评审 Agent 的事，
而且必须由人最终签字。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_ANCHOR = re.compile(r"\[(\d{1,2})\]")


@dataclass(frozen=True)
class GroundingReport:
    evidence_count: int
    evidence_chars: int
    chars: int
    anchors: int
    anchor_per_kchar: float
    bandwidth: float
    citation_range_ok: bool
    out_of_range: tuple[int, ...] = ()
    unsupported_ratio: float | None = None
    degraded: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "evidence_count": self.evidence_count,
            "evidence_chars": self.evidence_chars,
            "bandwidth": self.bandwidth,
            "anchors": self.anchors,
            "anchor_per_kchar": self.anchor_per_kchar,
            "citation_range_ok": self.citation_range_ok,
            "degraded": self.degraded,
        }
        if self.out_of_range:
            data["out_of_range"] = list(self.out_of_range)
        if self.unsupported_ratio is not None:
            data["unsupported_ratio"] = self.unsupported_ratio
        data.update(self.extra)
        return data


def body_chars(body: str) -> int:
    """正文字数：去掉所有空白后计字符，与用户感知的「字」对齐。"""
    return len("".join(body.split()))


def check_grounding(
    *,
    body: str,
    evidence_count: int,
    evidence_chars: int,
    valid_indices: set[int] | tuple[int, ...] | None = None,
    unsupported_ratio: float | None = None,
    chars: int | None = None,
) -> GroundingReport:
    chars = body_chars(body) if chars is None else chars
    found = [int(match) for match in _ANCHOR.findall(body)]
    anchors = len(found)
    allowed = set(valid_indices) if valid_indices is not None else set(range(1, evidence_count + 1))
    out_of_range = tuple(sorted({index for index in found if index not in allowed}))
    bandwidth = round(evidence_chars / chars, 4) if chars else 0.0
    return GroundingReport(
        evidence_count=evidence_count,
        evidence_chars=evidence_chars,
        chars=chars,
        anchors=anchors,
        anchor_per_kchar=round(anchors / (chars / 1000), 2) if chars else 0.0,
        bandwidth=bandwidth,
        citation_range_ok=not out_of_range,
        out_of_range=out_of_range,
        unsupported_ratio=unsupported_ratio,
        degraded=evidence_count == 0 or (evidence_count > 0 and anchors == 0),
    )
