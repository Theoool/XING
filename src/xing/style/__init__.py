"""风格资产的计算与装配。

分四块，依赖方向单向：

    measure   从正文算指纹（纯函数、无 IO、可复现）
    diff      从两版正文判「这次修改想改什么」（纯函数）
    context   把档案与范文装配成提示词里的三段（纯函数）
    evaluate  拿成稿跟作者自己的分布比，报分位数（纯函数）

上面四个模块**都不碰数据库**。取数、落库、排任务在
``services/voice_service.py`` 与 ``agents/voice.py``；这样度量逻辑可以用
测试直接钉住，而不必起一个 worker。
"""

from xing.style import context, diff, evaluate, gepa, measure, reuse, shape, title

__all__ = [
    "context",
    "diff",
    "evaluate",
    "gepa",
    "measure",
    "reuse",
    "shape",
    "title",
]
