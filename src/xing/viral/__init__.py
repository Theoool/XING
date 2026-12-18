"""一键追爆款（chase_viral）：确定性算分 + 角度整理 + worker handler。"""

from xing.viral.angles import angle_ids, normalize_angles, pick_angle
from xing.viral.scoring import ViralityScore, content_signals, score_viral

__all__ = [
    "ViralityScore",
    "angle_ids",
    "content_signals",
    "normalize_angles",
    "pick_angle",
    "score_viral",
]
