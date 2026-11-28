"""正文生产相关的纯逻辑（不依赖 worker / provider）。

目前只有篇幅档位表：``length`` 被 ``agents.writer``（写）与 ``agents.reviewer``
（查下限）共同使用，单独成模块是为了断开这两个模块之间的循环导入。
"""
