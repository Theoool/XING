"""pytest 全局夹具。"""

import os

# 测试永远跑 stub，与开发者本地的 .env 无关。
#
# 之前这两件事是耦合的：把 .env 切成真实模型好让界面能用，测试就会跟着
# 变成「真的调模型、真的花钱、还不可复现」。强制在导入应用之前改写环境变量，
# 让「界面连真模型」和「测试离线可复现」同时成立。
# 必须在 import xing.* 之前执行 —— settings 是模块级单例，导入即固化。
os.environ["LLM_PROVIDER"] = "stub"
os.environ["LLM_MODEL"] = "stub-1"
os.environ["SEARCH_PROVIDER"] = "stub"

# 跑测试时不要留着 `docker compose up` 起的那台 worker。
#
# 测试自己是消费者（claim_and_run），而队列是全租户共享的。常驻 worker 在线时
# 它会先把任务领走：于是「我建的任务」被它执行、测试的 claim 领到别的任务、
# 或者干脆空手而归 —— 表现为一两个队列相关的用例随机变红，每次还不一样。
# 这类红不是代码坏了，但它会让「全绿」失去意义：
#
#     docker compose stop worker && make test
#
# 与它无关的失败只有两类，都在本机网络边界上（见 README 的「跑测试」）：
# 预签名 URL 的用例要能访问 localhost:9000（minio 映射到宿主机），
# 在容器内跑时 localhost 指向容器自己，所以那 13 条在容器里必然是红的。

import pytest  # noqa: E402

from xing.db.session import dispose_engine  # noqa: E402
from xing.db.worker import dispose as dispose_worker  # noqa: E402


@pytest.fixture(autouse=True)
async def _dispose_engine_between_tests():
    """每个用例结束后释放连接池。

    pytest-asyncio 默认给每个用例新建事件循环，而连接池是模块级全局的：
    上一个用例留下的连接绑定在已经关闭的循环上，下个用例复用时就会在
    close/abort 阶段抛 "Event loop is closed"。清空池子比换 loop 作用域更省事，
    也顺带保证用例之间没有连接状态残留（例如残留的 RLS 上下文）。

    **两个池子都要清。** 应用侧（``db.session``）与 worker 侧（``db.worker``）
    是两条独立的引擎。只清前者时，一个用例里跑过 ``claim_and_run`` 之后，
    下一个用例会拿到「绑在已关闭循环上」的 worker 连接，报的却是
    ``got Future attached to a different loop`` —— 看起来像并发 bug，
    实际只是上一个用例的池子没关。
    """
    yield
    await dispose_engine()
    await dispose_worker()
