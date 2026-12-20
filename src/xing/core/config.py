"""应用配置。全部通过环境变量注入，容器内由 docker-compose 提供。"""

import ipaddress
import json
from functools import lru_cache
from typing import Annotated

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "XING"
    app_env: str = "development"
    app_debug: bool = True
    #: 应用级签名/派生密钥。生产环境必须显式设置足够长的随机值。
    app_secret_key: SecretStr = Field(default=SecretStr("dev-only-change-me"), repr=False)
    log_level: str = "INFO"

    # ---------------- 写作质量 ----------------
    #: 段落归因（unsupported_ratio）。默认开：每篇稿子多一次 embedding 调用，
    #: 换来「哪一段找不到证据」这件事可被机检。阈值由 evals/ 的真实跑批校准
    #: （见 TDD §9.7），不在这里拍脑袋。
    grounding_attribution: bool = True

    # ---------------- 编辑流程 ----------------
    #: Managing Editor：只在规则判不了的 edge 上征求一次受限判断。
    #: 关掉后 edge 直接走保守分支（G6→revise，G3→research_more）。
    managing_editor_enabled: bool = True
    #: 阶段任务成功后自动推进流程。关掉后只能从 /advance 手动推。
    editorial_auto_advance: bool = True

    # ---------------- 实时事件 ----------------
    realtime_heartbeat_seconds: float = Field(default=15.0, gt=0)
    #: 通知丢失时的兜底重算周期；正常情况下完全由 Redis 通知驱动。
    realtime_resync_seconds: float = Field(default=60.0, gt=0)
    #: 单进程 SSE 订阅池上限。早期规模取 128，按实际并发和多实例数量再调高。
    realtime_redis_max_connections: int = Field(default=128, ge=1)

    # ---------------- 认证 ----------------
    #
    # 会话 cookie 的名字。改名等于把所有在线用户踢下线（旧 cookie 不再被读），
    # 所以它是个需要谨慎对待的常量，不是随手可调的样式配置。
    session_cookie_name: str = "xing_session"
    #: 会话有效期（天）。滑动续期：剩余不足一半时自动延长。
    session_ttl_days: int = 30
    #: 勾了「记住我」才用满 TTL；否则登录只保留 12 小时。
    session_ttl_short_hours: int = 12
    #: 生产必须为 True。开发期是 http://localhost，Secure cookie 不会被浏览器保存。
    session_cookie_secure: bool = False
    #: 邮件里的链接前缀（前端地址，不是 API 地址）。
    app_public_base_url: str = "http://localhost:5173"
    #: 逗号分隔的可信反向代理 CIDR。只有直连对端落在这些网段时才读取 XFF。
    trusted_proxy_cidrs: str = ""

    # 邮件：console = 只打日志并进 /dev/mailbox；smtp = 真实投递。
    mail_provider: str = "console"
    mail_from: str = "XING <no-reply@xing.local>"
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True

    # GitHub OAuth App。留空 = 登录页不显示 GitHub 按钮。
    github_client_id: str = ""
    github_client_secret: str = ""
    #: 留空则按 app_public_base_url 推导；必须是 GitHub App 里登记的回调地址。
    github_redirect_uri: str = ""

    # 容器内主机名为 db / redis；本机直跑时可用环境变量覆盖为 localhost
    #
    # 应用连接必须使用非超级用户、非表 owner、NOBYPASSRLS 的角色，
    # 否则 PostgreSQL 会整体绕过 RLS（见 scripts/app_role.sql）。
    database_url: str = "postgresql+asyncpg://xing_app:xing_app_dev_pwd@localhost:5432/xing"

    # 迁移专用连接：建表 / 改表需要表 owner 权限。
    # 留空则复用 database_url（此时该角色必须有 DDL 权限）。
    database_admin_url: str = ""

    # 后台 worker 专用连接。
    # 必须与 database_url 分开：worker 的领取查询要跨租户扫 tasks，
    # 而 xing_app 是 NOBYPASSRLS 且每条 policy 都要求 app.workspace_id 匹配，
    # 用应用角色连接会导致队列只能看到「当前上下文租户」的任务。
    # 见 scripts/worker_role.sql 与 docs/AGENT_DESIGN.md §8.0。
    worker_database_url: str = (
        "postgresql+asyncpg://xing_worker:xing_worker_dev_pwd@localhost:5432/xing"
    )

    sql_echo: bool = False
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_recycle: int = 1800

    redis_url: str = "redis://localhost:6379/0"

    # ---------------- 对象存储 ----------------
    #
    # endpoint 不带协议前缀（minio-py 要的是 "host:port"）：容器内是
    # minio:9000，本机直跑是 localhost:9000。写成 URL 会让 minio-py 在
    # 解析时把 http:// 当成 host 的一部分。
    s3_endpoint: str = "localhost:9000"
    #: 预签名 URL 里的对外地址。空 = 与 ``s3_endpoint`` 相同。
    #:
    #: 必须是独立配置，不能生成后再把 host 换掉：S3 SigV4 的签名**包含 Host**，
    #: 改了 host 签名立刻失效。正确做法是用对外地址建第二个客户端专门签 URL。
    #: 容器里 API 走 minio:9000 读写，浏览器拿到的却是 localhost:9000/公网域名。
    s3_public_endpoint: str = ""
    s3_access_key: str = "xing_minio"
    s3_secret_key: str = "xing_minio_dev_pwd"
    s3_bucket: str = "xing"
    s3_region: str = "us-east-1"
    #: 生产必须为 True。这里默认 False 只服务于本地 MinIO。
    s3_secure: bool = False
    #: 预签名有效期（秒）。15 分钟够传 20MB，太长等于发一把长期钥匙。
    s3_presign_ttl: int = 900

    # ---------------- Embedding ----------------
    #
    # 平台默认 embedding。用户也可以在「模型与 API」里配置工作区级 BYOK
    # 连接，但同一工作区必须固定使用一个 1024 维向量空间。
    embedding_model: str = "text-embedding-v3"
    #: **写死在迁移与 HNSW 索引里**。改这一行要重算全量向量并重建索引，
    #: 不是改个配置就生效的事。
    embedding_dim: int = 1024
    # ---------------- 用户模型连接（BYOK） ----------------
    #: 开启后，运行时优先使用用户/工作区配置的模型连接；关闭则完全回退平台配置。
    model_connections_enabled: bool = True
    #: 模型 Key 加密主密钥（base64 32 字节）。留空时从 APP_SECRET_KEY 做域分离派生。
    model_credential_key: str = ""
    #: 测试连接的超时时间。
    model_connection_test_timeout: float = 20.0

    #: 单次请求最多几条文本 —— 这是**模型的硬限制**，不是调优参数。
    #: text-embedding-v3 / v4 是 10 行，v1 / v2 是 25 行。发多了直接 400，
    #: 而且报错只写「超出最大行数」，看不出该改成几。
    embedding_batch: int = 10

    # 逗号分隔，例如 "http://localhost:3000,http://localhost:5173"
    cors_origins: str = "*"

    openai_api_key: str = ""
    openai_base_url: str = ""
    #: 所有 OpenAI 兼容调用共享的硬约束（SDK 超时、并发闸门、输入/输出预算）。
    llm_request_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_connect_timeout_seconds: float = Field(default=10.0, gt=0)
    llm_queue_timeout_seconds: float = Field(default=10.0, gt=0)
    #: 重试交给任务队列/用户显式重跑，SDK 内重试会把一次超时放大数倍。
    llm_max_retries: int = Field(default=0, ge=0)
    llm_max_concurrency: int = Field(default=8, ge=1)
    llm_max_input_chars: int = Field(default=200_000, ge=1)
    llm_max_output_tokens: int = Field(default=16384, ge=1)
    #: 在线线索判定是面向 HTTP 的批处理，额外限制整批总耗时。
    lead_judge_timeout_seconds: float = Field(default=30.0, gt=0)

    # stub = 确定性、不联网（默认）。openai = 真实调用，需要 key。
    # 默认 stub 的理由：没有 key 也要能把「预算 → 调用 → 记账 → 回放」跑通，
    # 否则整条 Agent 链路在本地无法验证。
    llm_provider: str = "stub"
    #: 不分档时的默认模型，也是 ``llm_model_smart`` / ``llm_model_fast`` 的兜底。
    llm_model: str = "stub-1"
    #: 需要判断力的调用（规划、写作、修复）用这个。
    #: 留空 = 跟随 ``llm_model``；**故意不写死一个具体模型**：
    #: 换模型要同时确认价格表，否则预留额会算错，而算错是静默的。
    llm_model_smart: str = ""
    #: 机械性调用（打分、自检、工具选择）用这个。
    #: 留空 = 跟随 smart。两条都留空时行为与改造前完全一致 —— 单个模型。
    llm_model_fast: str = ""

    # ---------------- Agent 运行时（LangGraph + LangSmith） ----------------
    #
    # 规范见 docs/architecture/LANGGRAPH_AGENT_SPEC.md。这一组配置只服务
    # ``xing/graphs`` + ``xing/llm`` 的新运行时；旧 ``xing/agents`` 不受影响。
    #: LangSmith trace 总开关。默认关：开了之后 prompt 正文与模型回答会离开
    #: 本机，这是数据出境问题（ADR D1），必须由部署方显式同意。
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    #: 留空 = ``xing-{APP_ENV}``，与 §13 的命名约定一致。
    langsmith_project: str = ""
    #: 自托管 LangSmith 的地址；留空 = 官方云。
    langsmith_endpoint: str = ""
    #: 数据合规默认：trace 只送元数据，不送 prompt 正文与模型回答。
    langsmith_hide_inputs: bool = True
    langsmith_hide_outputs: bool = True

    #: 迁移期双轨开关：task_type → ``legacy`` / ``langgraph``。缺省 legacy。
    #: 例：``AGENT_BACKEND='{"check_opinion": "langgraph"}'``
    agent_backend: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)
    #: 图的默认预算上限；handler 不显式传时用它。步数同时是 recursion_limit。
    agent_max_steps: int = Field(default=24, ge=1)
    agent_max_cost_usd: float = Field(default=2.0, gt=0)
    agent_max_tokens: int = Field(default=400_000, ge=1)

    # ---------------- 调度 ----------------
    #
    # 一个 worker 进程内并发消费几个任务。LLM 应用 90% 的时间在等网络，
    # 串行等于把并发度绑死在进程数上。``claim_one`` 用 SKIP LOCKED，
    # 多协程并发领取不会抢到同一行。
    #
    # 每条泳道在整个任务执行期间占一条连接（handler 要自己的 session），
    # 所以别设到超过 worker 连接池的容量（worker 的 pool_size + max_overflow）。
    worker_concurrency: int = 4
    #: 收到停止信号后等在跑的任务收尾的秒数，超时才取消。
    worker_shutdown_grace: float = 30.0
    #: 失败退避：base * 2^(n-1)，上限 cap，再乘 0.5~1.0 的抖动。
    task_retry_base_seconds: float = 10.0
    task_retry_max_seconds: float = 300.0
    #: 限流 / 5xx / 超时不消耗重试额度，但也不能无限宽限 ——
    #: 供应商长期 429 时要让任务落到 FAILED，而不是永远转圈。
    task_transient_grace: int = 5

    # ---------------- RSS / 新闻源监控 ----------------
    #: worker 内的到期扫描开关。调度本身是数据库里的 next_run_at +
    #: SKIP LOCKED，不引入 APScheduler：进程存活与否由心跳暴露，任务是否
    #: 真的入队由 rss_fetch_runs 暴露。
    rss_scheduler_enabled: bool = True
    rss_scheduler_interval_seconds: float = 30.0
    rss_scheduler_batch: int = 100
    #: 单次抓取超时与手动触发的冷却，防止用户连点把对方站点打爆。
    rss_fetch_timeout_seconds: float = 20.0
    #: 单个批量采集任务内并发抓取几个源；保持温和，避免瞬时打爆出口和数据库连接池。
    rss_fetch_concurrency: int = 4
    rss_manual_cooldown_seconds: int = 60
    #: 同 URL 的多个订阅共享 canonical feed 抓取结果的最小新鲜窗口。
    #: 实际窗口还会放大到「最短订阅间隔的 75%」，避免错峰调度重复抓取。
    rss_feed_freshness_seconds: float = 300.0
    #: 单飞租约：一个 feed 同时只允许一个 worker 发 HTTP 请求。
    rss_feed_lease_seconds: int = 120
    #: 别的 worker 正在抓同一个 feed 时最多等待多久，超时后延后本订阅。
    rss_feed_wait_seconds: float = 8.0
    #: 新订阅首次分发最近多少条缓存；以及单次增量分发的上限。
    rss_feed_initial_items: int = 50
    rss_feed_sync_batch: int = 200
    #: 失败退避基数（秒），按连续失败次数指数增长，上限 30 分钟。
    rss_feed_failure_backoff_seconds: int = 60
    #: 缓存条目与抓取运行记录的保留天数；定期清理防止历史表无限增长。
    rss_feed_item_retention_days: int = 30
    rss_run_retention_days: int = 30
    #: 连续失败多少次自动暂停。0 = 不自动暂停。
    rss_auto_pause_after_failures: int = 5
    #: 本地开发可能要订阅内网 RSS（例如公司 wiki）。生产保持 False。
    rss_allow_private_hosts: bool = False
    rss_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 XING-RSSCollector/0.1"
    )
    #: 自建 RSSHub 实例的根地址，例如 https://rsshub.example.com。
    #: 为空时热榜探测直接返回「未配置」；不会把公共 rsshub.app 当成默认可信实例。
    rsshub_base: str = Field(
        default="",
        validation_alias=AliasChoices("RSSHUB_BASE", "XING_RSSHUB_BASE"),
    )

    # ---------------- 热榜（newsnow 聚合） ----------------
    #: 公共数据，采集一次全租户共享。关闭后 /hotlist 仍可读已有数据，
    #: 但 worker 不再刷新。
    hotlist_scheduler_enabled: bool = True
    #: 采集协程的扫描间隔。单个源的实际刷新间隔由 newsnow 的缓存决定
    #: （默认 10 分钟刷新、30 分钟 TTL），这里给 15 分钟足够跟上。
    hotlist_tick_seconds: float = 60.0
    hotlist_batch: int = 4
    hotlist_default_interval_minutes: int = 15
    hotlist_fetch_timeout_seconds: float = 10.0
    #: 热榜历史快照保留天数。超过后采集时顺手清理，避免时序表无限增长。
    hotlist_snapshot_retention_days: int = 14
    #: 连续失败多少次自动停用该源。0 = 不自动停用。
    hotlist_auto_pause_after_failures: int = 5
    #: newsnow 服务地址。为空时视为未配置：采集跳过，接口照常返回已有数据。
    #: 本地 docker compose 用 host.docker.internal 指向宿主机上的 newsnow。
    newsnow_base: str = Field(
        default="",
        validation_alias=AliasChoices("NEWSNOW_BASE", "XING_NEWSNOW_BASE"),
    )
    # ---------------- 发现页线索 ----------------
    #: 热点线只看最近两天，保持页面时效性。
    lead_hot_window_hours: int = 48
    #: 匹配线放宽到 7 天：热点/文章从发生到沉淀成可写选题常需要更长时间。
    lead_match_window_hours: int = 168
    #: 外部事件读取上限：7 天量级明显大于 48 小时，单独给匹配线更高上限。
    lead_hot_candidate_limit: int = 4000
    lead_match_candidate_limit: int = 16000
    #: 周窗口下匹配池要允许更多候选通过预筛，避免 120 条上限把旧 topic 截掉。
    lead_match_pool_cap: int = 480
    #: 一次显式“再判一批”最多允许消耗的模型费用；走统一 Agent 账本预留/结算。
    lead_judge_max_cost: float = 0.5
    #: 线索列表结果缓存。命中时跳过候选读取、聚类、相关性与模型判定；
    #: 判定状态变更会主动失效，数据采集变化最多滞后这么多秒。
    lead_cache_ttl_seconds: int = 30
    #: 工作区兴趣向量落 Redis 的时长，避免每个进程/重启后重复调用 embedding。
    embedding_vector_cache_ttl_seconds: int = 86400

    # 思考型模型（qwen3 系等）的思维链计入 completion_tokens，既花钱又占
    # max_output_tokens —— 给 800 上限时正文会被思考挤到截断。
    # None = 不发送该字段（OpenAI 等不支持此参数，发了会 400）；
    # False = 通过 extra_body 显式关闭思考。这是供应商相关开关，不是通用语义。
    llm_enable_thinking: bool | None = None

    # ---------------- Digest / memory ----------------
    digest_scheduler_enabled: bool = True
    # 与 worker 的 DIGEST_TICK_INTERVAL 必须一致：默认值就是实际行为，
    # 不要出现「配置写 600、代码按 60 跑」这种配置骗人的情况。
    digest_scheduler_interval_seconds: float = 60.0
    digest_timezone: str = "Asia/Shanghai"
    memory_extract_batch: int = 40
    memory_min_importance: int = 2

    # ---------------- 检索 ----------------
    #
    # stub   = 确定性假结果，离线测试与无 key 环境用（**不含任何真实信息**）
    # tavily = 显式搜索 API，返回标题/链接/正文片段，证据可回溯到原文
    # qwen   = 模型端联网搜索（复用 OPENAI_* 配置），返回带原话与出处的结构化结论，
    #          但没有可点击链接 —— 证据只能回溯到「摘要」，不能回溯到网页
    #
    # 默认 stub 的理由与 llm_provider 相同：没有 key 也要能把整条链路跑通。
    # 但生产/演示必须显式改成 tavily 或 qwen，否则内容里的「事实」是假数据。
    search_provider: str = "stub"
    search_api_key: str = ""
    search_base_url: str = "https://api.tavily.com"
    search_timeout: float = 25.0
    #: 每条 query 要几条结果。检索越深，证据越全，也越贵。
    search_max_results: int = 4

    #: 联网检索时，供应商会把检索到的全文塞进 prompt（实测一次约 7000 tokens），
    #: 这部分字符不在我们发出的 prompt 里。预算预留必须把它算进去，否则
    #: 「预留额是真实花费的上界」这条不变式会被打破，结算时触发预算 CHECK。
    search_context_chars: int = 24000

    # ---------------- 图片素材库 ----------------
    #: Pexels 只做图片发现；下载后统一写本地 MinIO。
    pexels_api_key: str = ""
    pexels_base_url: str = "https://api.pexels.com/v1"
    pexels_timeout: float = 25.0
    pexels_per_page: int = 12
    #: Tavily 图片搜索作为 Pexels 的补充；复用 SEARCH_API_KEY。
    tavily_image_search_enabled: bool = True
    tavily_image_max_results: int = 6
    #: 允许授权不明(UNKNOWN)的图片自动挂载；显式 ALL_RIGHTS_RESERVED 仍阻止。
    illustration_allow_unknown_license: bool = True
    media_max_download_bytes: int = 10 * 1024 * 1024
    media_thumb_max_px: int = 480
    illustration_auto_attach_score: float = 0.72
    #: 一篇文章最多用几张 AI 生图；超出后只能从素材库/网络里选。
    illustration_max_ai_per_content: int = 1

    # ---------------- AI 生图（兜底） ----------------
    image_model: str = "qwen-image-3.0-pro"
    image_base_url: str = (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/"
        "multimodal-generation/generation"
    )
    #: 留空回退 OPENAI_API_KEY（同一个网关）。
    image_api_key: str = ""
    image_timeout: float = 180.0
    image_negative_prompt: str = "text, watermark, logo, oversaturated, cartoon, deformed hands"

    # ---------------- 视觉复核 ----------------
    vision_enabled: bool = True
    vision_model: str = "qwen3.8-max"
    vision_timeout: float = 60.0
    vision_max_tokens: int = 400
    #: 每个槽位最多复核几张候选（库 + 网合计）。
    vision_max_candidates: int = 4

    # ---------------- 追爆款：视频字幕提取（本地 ASR） ----------------
    #: ASR 提供方：faster_whisper（本地推理，默认）| stub（无模型时给固定字幕）
    viral_asr_provider: str = "faster_whisper"
    #: faster-whisper 模型：tiny / base / small / medium / large-v3 或本地目录
    viral_asr_model: str = "small"
    viral_asr_device: str = "cpu"
    viral_asr_compute_type: str = "int8"
    #: 字幕语言：zh 固定中文；auto = 自动检测
    viral_asr_language: str = "auto"
    #: HuggingFace 镜像地址（国内网络可填 https://hf-mirror.com）；空 = 官方
    viral_asr_hf_endpoint: str = ""
    #: 上传的爆款视频大小上限（MB）与最长转写时长（秒，0 = 不截断）
    viral_video_max_mb: int = 200
    viral_video_max_seconds: int = 900

    # ---------------- 作者追踪（author tracking） ----------------
    #: 总开关：定时调度是否把到期的 tracked author 排成 browser-worker 任务。
    #: 默认关，等 author tracking 的 T1.x 全部合完再打开。
    author_sync_enabled: bool = False
    #: 每轮调度最多排几个到期作者（其余留到下一轮）。
    author_sync_batch_size: int = 10
    #: 新追踪作者的默认同步间隔（秒）与允许的最短间隔（秒）。
    author_sync_default_interval_seconds: int = 21600
    author_sync_min_interval_seconds: int = 900
    #: 单次 backfill 的最大页数与每页条数（抖音一页 20 条）。
    author_sync_max_pages: int = 10
    author_sync_page_size: int = 20
    #: 同步任务的租约时长（秒）：heartbeat 续租，过期可被回收。
    author_sync_lease_seconds: int = 300

    @field_validator("trusted_proxy_cidrs")
    @classmethod
    def _validate_trusted_proxies(cls, value: str) -> str:
        for item in value.split(","):
            raw = item.strip()
            if not raw:
                continue
            try:
                ipaddress.ip_network(raw, strict=False)
            except ValueError as exc:
                raise ValueError(f"TRUSTED_PROXY_CIDRS 包含无效 CIDR: {raw}") from exc
        return value

    @model_validator(mode="after")
    def _validate_production_safety(self) -> "Settings":
        if not self.is_production:
            return self
        problems: list[str] = []
        secret = self.app_secret_key.get_secret_value().strip()
        if secret in {"", "dev-only-change-me", "change-me", "changeme"} or len(secret) < 32:
            problems.append("APP_SECRET_KEY 必须替换为至少 32 字符的随机值")
        if self.app_debug:
            problems.append("APP_DEBUG 在生产环境必须为 false")
        if not self.session_cookie_secure:
            problems.append("SESSION_COOKIE_SECURE 在生产环境必须为 true")
        cors = self.cors_origin_list
        if not cors or "*" in cors:
            problems.append("CORS_ORIGINS 在生产环境必须是显式白名单，不能包含 *")
        if problems:
            raise ValueError("生产环境安全配置未通过: " + "；".join(problems))
        return self

    @field_validator("agent_backend", mode="before")
    @classmethod
    def _blank_agent_backend_is_empty(cls, value: object) -> object:
        """compose 用 ``${AGENT_BACKEND:-}`` 注入，未设时是空串而不是「未提供」。

        空串必须当成空 dict（= 全走 legacy）：pydantic-settings 对 dict 字段默认走
        ``json.loads``，空串会直接让整个进程起不来。所以字段标了 ``NoDecode``
        （关掉框架的解码），在这里自己解析。
        """
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return {}
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    'AGENT_BACKEND 必须是 JSON 对象，例如 {"check_opinion": "langgraph"}'
                ) from exc
            if not isinstance(parsed, dict):
                raise ValueError("AGENT_BACKEND 必须是 JSON 对象")
            return parsed
        return value

    @field_validator("llm_enable_thinking", mode="before")
    @classmethod
    def _blank_means_unset(cls, value: object) -> object:
        """compose 用 ``${VAR:-}`` 注入，未设时是空串而不是「未提供」。

        空串必须映射成 None（不发送该字段），否则会被当成 False，
        语义上等价于「显式关闭思考」—— 对不支持该参数的服务商就是 400。
        """
        return None if value == "" else value

    @property
    def langsmith_project_name(self) -> str:
        """LangSmith 项目名。没配就按环境自动命名，避免所有环境混在一个项目里。"""
        return self.langsmith_project or f"xing-{self.app_env.strip().lower() or 'local'}"

    def agent_backend_for(self, task_type: str) -> str:
        """某个 task_type 现在走哪条轨：``legacy``（默认）或 ``langgraph``。

        取值只认这两个：写错的开关值必须落回 legacy —— 迁移期宁可走旧路径，
        也不要因为一个拼写错误把任务送进还没接好的图。
        """
        value = str(self.agent_backend.get(task_type, "legacy")).strip().lower()
        return "langgraph" if value == "langgraph" else "legacy"

    @property
    def is_dev(self) -> bool:
        return self.app_env.strip().lower() in {"development", "dev", "local"}

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def trusted_proxy_networks(self) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for item in self.trusted_proxy_cidrs.split(","):
            raw = item.strip()
            if raw:
                networks.append(ipaddress.ip_network(raw, strict=False))
        return tuple(networks)

    @property
    def migration_database_url(self) -> str:
        """Alembic 使用。业务运行时永远走 database_url。"""
        return self.database_admin_url or self.database_url

    @property
    def cors_origin_list(self) -> list[str]:
        raw = self.cors_origins.strip()
        if not raw or raw == "*":
            return ["*"]
        return [item.strip() for item in raw.split(",") if item.strip()]

    @property
    def github_enabled(self) -> bool:
        """没配 client 就不显示按钮 —— 前端据此决定登录页有没有第三方入口。"""
        return bool(self.github_client_id and self.github_client_secret)

    @property
    def github_callback_url(self) -> str:
        return self.github_redirect_uri or (
            f"{self.app_public_base_url.rstrip('/')}/api/v1/auth/oauth/github/callback"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
