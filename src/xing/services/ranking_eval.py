"""兼容入口：推荐排序离线评测纯函数已下沉到 ``xing.evals.ranking_eval``。

``xing.evals`` 是纯领域包（无 IO），``core/eval_gate.py`` 可以直接引用；
本模块只保留再导出，兼容旧的 ``xing.services.ranking_eval`` 引用路径。
"""

from __future__ import annotations

from xing.evals.ranking_eval import (
    ADOPTED_STATUSES,
    STATUS_GRADE,
    dcg_at_k,
    evaluate_ranking,
    funnel_rates,
    grade_for_status,
    mrr,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)

__all__ = [
    "ADOPTED_STATUSES",
    "STATUS_GRADE",
    "dcg_at_k",
    "evaluate_ranking",
    "funnel_rates",
    "grade_for_status",
    "mrr",
    "ndcg_at_k",
    "precision_at_k",
    "recall_at_k",
]
