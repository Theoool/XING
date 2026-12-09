"""Editorial control plane（P1 上下文编译与门禁，P2 流程状态与决策）。

子模块按需导入：``xing.editorial.tokens`` / ``packs`` / ``gates`` /
``compiler`` / ``registry`` / ``state`` / ``control``。

**这里刻意不做聚合导入。** ``context/builder`` 依赖 ``editorial.tokens``，
而 ``editorial.compiler`` 又依赖 ``prompts.render``（后者反过来依赖
``context.builder``）—— 在包初始化时把子模块全拉起来会形成一个真实的循环：
builder → editorial/__init__ → compiler → prompts.render → builder。
"""
