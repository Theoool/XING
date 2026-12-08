"""失败处置表：把「失败」从二分变成按原因的决策。

改造前 ``runner._record_failure`` 只有一条判断::

    permanent = isinstance(exc, NonRetryableError)

于是「供应商限流」和「Agent 代码抛了 ValueError」走同一条路：消耗一次重试额度、
等 10 秒、再来。这有两个真缺陷：

1. **限流在消耗重试额度。** 429 三次，任务被判 FAILED —— 而任务本身完全没错，
   重跑就能成功。真实原因被埋在「重试耗尽」后面。
2. **退避是线性的、没有抖动。** 一批任务同时失败就会在同一秒醒来，
   把刚刚恢复的供应商再打一遍（惊群）。

这里的表只管「怎么处置」，不管「重试几次」——额度的上限仍然由
``tasks.max_retries`` 与数据库 CHECK 守住，应用层不重新定义它。

三条处置：

    permanent=True     直接终态。确定性失败，重试一万次也是同一结局。
    transient=True     环境问题。**不消耗重试额度**，但受 ``task_transient_grace``
                       约束 —— 否则供应商长期 429 时任务会永远转圈。
    都不是             普通失败。消耗一次额度，指数退避 + 抖动。

分类靠异常链（``exc`` / ``__cause__`` / ``__context__``）上的类名与
``status_code``，不 import 供应商 SDK。理由：``openai`` 只在配了 key 的环境里
装得下，而 worker 必须在没装它时也能启动；类名与状态码是 SDK 的公开稳定面。
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from xing.core.config import settings
from xing.core.errors import NonRetryableError

RATE_LIMIT = "RATE_LIMIT"
PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"

#: SDK 异常类名 → 错误码。按类名匹配而不是 isinstance：
#: 见模块头注释（不 import 供应商 SDK）。
_TRANSIENT_BY_NAME: dict[str, str] = {
    "RateLimitError": RATE_LIMIT,
    "APITimeoutError": PROVIDER_TIMEOUT,
    "APIConnectionError": PROVIDER_UNAVAILABLE,
    "InternalServerError": PROVIDER_UNAVAILABLE,
    "ServiceUnavailableError": PROVIDER_UNAVAILABLE,
    "TimeoutError": PROVIDER_TIMEOUT,
    "ReadTimeout": PROVIDER_TIMEOUT,
    "ConnectTimeout": PROVIDER_TIMEOUT,
}

#: 没拿到结构化状态码时，退回文本线索。刻意保守：只认很明确的说法，
#: 把不确定的异常归到「普通失败」比归到「不消耗额度」安全 ——
#: 后者会让真正该放弃的任务无限重试。
_RATE_LIMIT_HINTS = ("429", "rate limit", "rate_limit", "too many requests", "quota exceeded")
_TIMEOUT_HINTS = ("timed out", "timeout", "deadline exceeded")
_UNAVAILABLE_HINTS = (
    "502",
    "503",
    "504",
    "overloaded",
    "temporarily unavailable",
    "service unavailable",
    "connection reset",
    "connection refused",
)


@dataclass(frozen=True, slots=True)
class Disposition:
    """一次失败的处置方式。"""

    code: str
    #: 确定性失败：不做任何重试，直接终态。
    permanent: bool = False
    #: 环境问题：不消耗重试额度。与 ``permanent`` 互斥。
    transient: bool = False


def _chain(exc: BaseException) -> list[BaseException]:
    seen: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in seen and len(seen) < 5:
        seen.append(current)
        current = current.__cause__ or current.__context__
    return seen


def _status_code(exc: BaseException) -> int | None:
    """取 HTTP 状态码。不同 SDK 暴露在不同层（``exc`` / ``orig`` / ``cause``）。"""
    for err in _chain(exc):
        for obj in (err, getattr(err, "orig", None)):
            value = getattr(obj, "status_code", None)
            if isinstance(value, int):
                return value
    return None


def _text(exc: BaseException) -> str:
    parts = [type(e).__name__ for e in _chain(exc)]
    parts.append(str(exc))
    return " ".join(parts).lower()


def classify(exc: BaseException) -> Disposition:
    """按异常本身判断处置方式。纯函数，不碰数据库。"""
    if isinstance(exc, NonRetryableError):
        # 确定性失败。预算耗尽、输入非法、run 已终结都属于这一类：
        # 重试会得到同一个结果，只是多花一次钱并堵住队列。
        return Disposition(exc.code, permanent=True)

    for err in _chain(exc):
        code = _TRANSIENT_BY_NAME.get(type(err).__name__)
        if code is not None:
            return Disposition(code, transient=True)

    status = _status_code(exc)
    if status == 429:
        return Disposition(RATE_LIMIT, transient=True)
    if status is not None and 500 <= status < 600:
        return Disposition(PROVIDER_UNAVAILABLE, transient=True)
    # 400/401/403/404/422 是请求本身的问题：重试只会重复同一段错误。
    # 典型例子是供应商内容审核返回 400（data_inspection_failed）。
    if status in (400, 401, 403, 404, 422):
        return Disposition(f"PROVIDER_HTTP_{status}", permanent=True)

    text = _text(exc)
    if any(hint in text for hint in _RATE_LIMIT_HINTS):
        return Disposition(RATE_LIMIT, transient=True)
    if any(hint in text for hint in _TIMEOUT_HINTS):
        return Disposition(PROVIDER_TIMEOUT, transient=True)
    if any(hint in text for hint in _UNAVAILABLE_HINTS):
        return Disposition(PROVIDER_UNAVAILABLE, transient=True)

    # 未知错误用类名当错误码：与改造前一致，排查时能直接对上是哪种异常。
    return Disposition(type(exc).__name__)


def retry_delay(
    attempt: int,
    *,
    base: float | None = None,
    cap: float | None = None,
) -> float:
    """第 ``attempt`` 次失败后的退避秒数：``base * 2^(n-1)``，封顶 ``cap``，再抖动。

    抖动取 ``[0.5, 1.0]`` 而不是 ``±10%``：同时失败的一批任务需要被拉开，
    而不是整体平移 —— 平移之后它们仍然是同一秒醒来。

    ``attempt`` 从 1 起。负数按 1 处理，避免调用方传 0 时算出 ``base/2``。
    """
    base = settings.task_retry_base_seconds if base is None else base
    cap = settings.task_retry_max_seconds if cap is None else cap
    exponent = max(0, attempt - 1)
    ceiling = min(cap, base * (2.0**exponent))
    return ceiling * random.uniform(0.5, 1.0)


def grace_attempts(previous: object) -> int:
    """从上一轮写入的 ``tasks.error`` 里读「已经宽限过几次」。

    没有单独的列可用（``retry_count`` 记的是消耗额度的次数，两者语义不同，
    混用会让「限流不消耗额度」变成「限流不计数」）。放在 error jsonb 里
    不优雅，但这条信息本来就只服务于同一个错误的重试决策，与错误同生共死。
    """
    if not isinstance(previous, dict):
        return 0
    value = previous.get("grace_attempts")
    return value if isinstance(value, int) and value >= 0 else 0


__all__ = [
    "PROVIDER_TIMEOUT",
    "PROVIDER_UNAVAILABLE",
    "RATE_LIMIT",
    "Disposition",
    "classify",
    "grace_attempts",
    "retry_delay",
]
