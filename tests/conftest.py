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
# 图片素材测试不出网：Pexels/生图在用例里用 stub 或直接写库。
os.environ["PEXELS_API_KEY"] = ""
# 视觉复核在单测里默认关闭；需要时用 monkeypatch 打开。
# OAuth 放最后一起清空：.env 里配了真实 GitHub App 供界面登录用，
# 但测试断言的是「没配 client 就隐藏按钮」，不能让本地 .env 决定测试结果。
os.environ["GITHUB_CLIENT_ID"] = ""
os.environ["GITHUB_CLIENT_SECRET"] = ""
os.environ["VISION_ENABLED"] = "false"
os.environ["TAVILY_IMAGE_SEARCH_ENABLED"] = "false"
# LangSmith trace 在测试里恒关：开了就会把 prompt 正文发到外部服务，而
# 单测要的是「离线可复现」。新运行时（xing/llm/observability.py）也只认这个值。
os.environ["LANGSMITH_TRACING"] = "false"

# Windows 的默认事件循环是 Proactor，psycopg 的 async 连接（LangGraph 的
# Postgres checkpointer 用的）在它上面不可用；pytest-asyncio 每个用例都按当前
# policy 新建 loop，所以在这里换成 Selector 策略。
import asyncio as _asyncio  # noqa: E402
import sys as _sys  # noqa: E402

if _sys.platform == "win32":
    _asyncio.set_event_loop_policy(_asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]
os.environ["LANGCHAIN_TRACING_V2"] = "false"

# 预签名 URL 的 host 必须是「跑测试的这个进程能连上的那个」。
#
# compose 给容器注入的是 ``S3_ENDPOINT=minio:9000`` + ``S3_PUBLIC_ENDPOINT=
# localhost:9000``（对外地址给浏览器用）。而测试是在 api 容器里执行的，
# ``localhost:9000`` 指向容器自己 —— 于是 14 个存储用例全部 ConnectError。
# 置空后回退成 ``s3_endpoint``：容器内是 minio:9000，宿主机直跑是
# localhost:9000，两边都自洽，而且签名用的 host 与请求的 host 是同一个。
os.environ["S3_PUBLIC_ENDPOINT"] = ""

# 测试库隔离硬门禁：pytest 只允许连接名字以 _test 结尾的数据库。
#
# 之前 pytest 直接跑在开发库 xing 上，每跑一次就留下 100+ 个 @x.test 账号、
# 一批 UUID 命名工作区和几千条 dev 会话（2026-12-15 清理过 1679 个测试账号）。
# 现在 `make test` / `./dev.sh test` 会先重建 xing_test 并注入连接串；
# 绕过入口直接跑 pytest 时在这里立刻失败，而不是悄悄污染开发库。
from urllib.parse import urlparse  # noqa: E402

_test_db_url = os.environ.get("DATABASE_URL", "").replace("+asyncpg", "")
_test_db_name = urlparse(_test_db_url).path.lstrip("/")
if not _test_db_name.endswith("_test"):
    raise RuntimeError(
        "pytest 只能连接独立测试库（库名必须以 _test 结尾），"
        f"当前 DATABASE_URL 指向 {_test_db_name or '<未设置>'}。\n"
        "请使用 `make test` 或 `./dev.sh test`（会自动重建并迁移 xing_test）。"
    )
for _env_name in ("DATABASE_ADMIN_URL", "WORKER_DATABASE_URL"):
    _value = os.environ.get(_env_name, "")
    if _value:
        _name = urlparse(_value.replace("+asyncpg", "")).path.lstrip("/")
        if not _name.endswith("_test"):
            raise RuntimeError(
                f"{_env_name} 必须指向独立测试库（*_test），当前指向 {_name}。\n"
                "请使用 `make test` 或 `./dev.sh test`。"
            )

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

from datetime import UTC, datetime, timedelta  # noqa: E402
from uuid import UUID  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from xing.cache.redis import close_redis  # noqa: E402
from xing.core.config import settings  # noqa: E402
from xing.core.dev_identity import ensure_dev_identity  # noqa: E402
from xing.core.security import generate_token, hash_token  # noqa: E402
from xing.db.session import SessionLocal, dispose_engine  # noqa: E402
from xing.db.worker import dispose as dispose_worker  # noqa: E402
from xing.main import app  # noqa: E402
from xing.models.auth import UserSession  # noqa: E402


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
    # Redis 客户端也是模块级单例，同样会跨事件循环复用。
    # 补上这一步之前，任何用到限流/邮件的用例在第二个测试起就报
    # ``Event loop is closed`` —— 看起来像限流代码的问题，实际是测试夹具的。
    await close_redis()


async def issue_session_token(user_id: UUID) -> str:
    """给指定用户直接插一条会话，返回明文 token。

    为什么不走 ``/auth/login``：绝大多数用例要的是「已登录的客户端」，不是
    「登录接口对不对」。走接口会让每个用例多两次 argon2 计算（约 160ms），
    几百个用例就是几十秒。登录接口由 ``test_auth.py`` 单独覆盖。
    """
    token = generate_token()
    now = datetime.now(UTC)
    async with SessionLocal() as db:
        db.add(
            UserSession(
                user_id=user_id,
                token_hash=hash_token(token),
                auth_method="password",
                created_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(days=30),
            )
        )
        await db.commit()
    return token


@pytest.fixture
async def client():
    """已登录（dev 用户）的 HTTP 客户端。

    定义在 conftest 而不是各文件：认证接通后，每个 API 用例都需要一个有效会话，
    复制粘贴八份只会让「新加一个测试文件」多一个必忘的步骤。
    """
    identity = await ensure_dev_identity()
    assert identity is not None, "development 环境必须能创建 dev 身份"
    token = await issue_session_token(identity.user_id)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={settings.session_cookie_name: token},
    ) as instance:
        yield instance


@pytest.fixture
def auth_headers():
    """``await auth_headers(other_user_id)`` 得到另一个用户的认证头。

    用于租户隔离：换成别的用户访问同一工作区，读为空、写被拒。
    """

    async def _headers(user_id: UUID) -> dict[str, str]:
        token = await issue_session_token(user_id)
        return {"Authorization": f"Bearer {token}"}

    return _headers
