"""模型价格表与「预留上界」计算。

预算的正确性依赖一件事：**预留额必须是真实花费的上界**。
只要这条成立，结算时 ``total_cost + reserved_cost <= max_cost`` 必然仍成立，
``CHECK`` 永远不会在结算路径上触发 —— 也就不会出现「越界把明细一起回滚，
供应商收了钱而库里查无此账」的账实脱节。

所以这里刻意不用「平均 token 估算」。两个上界都是可证明的：

- 输入：BPE / SentencePiece 的一个 token 至少覆盖 1 个字符，
  所以 ``token 数 ≤ 字符数``。用字符数当输入上界，对中英文都成立。
- 输出：调用时把 ``max_output_tokens`` 传给模型，供应商不会超过它。

价格用 Decimal 而不是 float：单次调用可能低到 1e-6，
累加几百次之后 float 的误差会变成「预算明明没超却被判超」。
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

#: numeric(18,8) 的精度。预留额向上取整，避免因为截断而少留。
QUANT = Decimal("0.00000001")

#: 未列入的模型直接报错，不给「默认价」。价格猜错等于预算失效，
#: 而预算失效是静默的 —— 宁可启动失败。
DEFAULT_MAX_OUTPUT = 4096


@dataclass(frozen=True, slots=True)
class ModelPrice:
    #: 美元 / 1K tokens
    input_per_1k: Decimal
    output_per_1k: Decimal
    #: 该模型单次调用的输出上限
    max_output_tokens: int = DEFAULT_MAX_OUTPUT


class UnknownModel(RuntimeError):
    """模型不在价格表里。不允许猜测价格。"""


#: 价格会变。这里是唯一真相，改价只改这一处。
PRICES: dict[str, ModelPrice] = {
    "gpt-4o-mini": ModelPrice(Decimal("0.00015"), Decimal("0.00060"), 16384),
    "gpt-4o": ModelPrice(Decimal("0.00250"), Decimal("0.01000"), 16384),
    # 本地确定性 provider，价格纯属占位：它不产生真实费用，
    # 但预算链路必须有非零价格才能被测试到。
    "stub-1": ModelPrice(Decimal("0.00010"), Decimal("0.00040"), 2048),
    # 阿里云 MaaS（compatible-mode）上的 flash 档。单价是**预算估算用的近似值**，
    # 不是账单口径 —— 真实计费以供应商账单为准。留在这里是为了让
    # 「预留 → 结算」有确定的数字可算，而不是靠猜。
    "qwen3.7-flash": ModelPrice(Decimal("0.00005"), Decimal("0.00040"), 8192),
    # 3.8 是同一档位的后续型号（当前网关上的可用型号，3.7 已下线）。
    # 单价沿用 3.7-flash 的近似值：这里只服务于「预留 → 结算」的上界，
    # 真实计费仍以供应商账单为准；拿到账单后按实际价格改这一行。
    "qwen3.8-flash": ModelPrice(Decimal("0.00005"), Decimal("0.00040"), 8192),
    # 向量模型。两个 0 不是占位，是语义：
    #   output_per_1k = 0   —— embedding 没有输出 token，只有输入。
    #   max_output_tokens = 0 —— 于是 reserve_upper_bound(model, chars, None)
    #                            算出的上界恰好只有输入部分，不需要第二个函数。
    # 官方单价约 ¥0.0005/1K token（≈ $0.00007）。这里取 0.0001 是**故意略高**：
    # 预留多留一点只是效率问题，留少了会让预算 CHECK 在结算路径上触发。
    "text-embedding-v3": ModelPrice(Decimal("0.00010"), Decimal("0"), 0),
}


def price_of(model: str) -> ModelPrice:
    try:
        return PRICES[model]
    except KeyError:
        raise UnknownModel(f"模型不在价格表: {model!r}（在 agents/pricing.py 补价格）") from None


def cost_with(price: ModelPrice, input_tokens: int, output_tokens: int) -> Decimal:
    """按给定价格计算花费。

    BYOK 连接的价格来自用户配置，不一定在全局 ``PRICES`` 里；把价格作为
    参数传进来，避免为了支持自定义模型去污染全局价格表。
    """
    return (
        (Decimal(input_tokens) * price.input_per_1k + Decimal(output_tokens) * price.output_per_1k)
        / Decimal(1000)
    ).quantize(QUANT)


def reserve_with(price: ModelPrice, prompt_chars: int, max_output_tokens: int | None) -> Decimal:
    out = max_output_tokens or price.max_output_tokens
    raw = (
        Decimal(prompt_chars) * price.input_per_1k
        + Decimal(out) * price.output_per_1k
    ) / Decimal(1000)
    return raw.quantize(QUANT, rounding=ROUND_CEILING)


def cost_of(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """真实花费。四舍五入到 numeric(18,8)。"""
    return cost_with(price_of(model), input_tokens, output_tokens)


def reserve_upper_bound(model: str, prompt_chars: int, max_output_tokens: int | None) -> Decimal:
    """调用前要预留的额度。

    向上取整：宁可多留一点点，也不能少留 —— 少留就会在结算时撞 CHECK。
    """
    return reserve_with(price_of(model), prompt_chars, max_output_tokens)
