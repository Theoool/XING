"""RSS 订阅、canonical feed 缓存与采集运行记录。

数据分四层：

- ``rss_feeds``：URL 级抓取状态（ETag、失败退避、单飞租约），跨工作区共享；
- ``rss_feed_items``：解析后的条目缓存，按 ``(feed_id, external_id)`` 去重，
  内容变化时才推进 ``updated_at``；
- ``rss_sources``：工作区订阅配置与 ``next_run_at``；通过 ``feed_id`` 指向
  canonical feed，并用 ``feed_synced_at`` 记录本订阅已分发到的水位；
- ``rss_fetch_runs``：每个订阅的采集观测记录。源上的 ``last_*`` 只保留
  「最近一次」，历史与失败原因在 runs 里。

采集结果写入已有的 ``external_events``，不新建一张新闻表 —— 热点排序、
事件列表、幂等键都在那里。``external_events.rss_source_id`` 只回答
「这条材料从哪个源来」，不复制源名/URL，避免两处真相。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class RssFeed(Base):
    """Canonical feed：同一个规范化 URL 只有一行，跨工作区共享抓取状态。

    这里不存任何租户数据：名称、过滤规则、启用状态、next_run_at 与事件归属
    仍分别留在 ``rss_sources`` 与 ``external_events``。条件 GET 指纹与失败退避
    是 URL 级事实，不应当每个工作区各抓一遍、各记一份。
    """

    __tablename__ = "rss_feeds"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    url: Mapped[str] = mapped_column(Text, nullable=False)
    feed_title: Mapped[str | None] = mapped_column(Text)
    site_url: Mapped[str | None] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)

    #: 最近一次尝试抓取的时间（含失败与 304）。
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 最近一次拿到 200 并刷新条目快照的时间；304 不推进它。
    last_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_item_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_http_status: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_code: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    #: 失败退避窗口。窗口内其他工作区的任务直接复用失败结果，不再打对方站点。
    retry_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    #: 单飞租约：同一 feed 同时只允许一个 worker 发 HTTP 请求。
    fetch_lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetch_lease_owner: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("url", name="rss_feeds_url_key"),
        CheckConstraint("consecutive_failures >= 0", name="rss_feeds_failures_check"),
    )

    def __repr__(self) -> str:
        return f"<RssFeed {self.id} {self.url!r}>"


class RssFeedItem(Base):
    """Canonical feed 条目缓存，按 ``(feed_id, external_id)`` 去重。

    ``updated_at`` 只在内容真正变化时推进，供每个工作区按自己的
    ``rss_sources.feed_synced_at`` 做增量分发；``last_seen_at`` 标记条目最近
    一次出现在 feed 快照中的时间，用于热榜快照与过期清理。
    """

    __tablename__ = "rss_feed_items"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    feed_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("rss_feeds.id", ondelete="CASCADE", name="rss_feed_items_feed_id_fkey"),
        nullable=False,
    )
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(Text)
    categories: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 条目在本次解析结果中的顺序；热榜依赖它恢复名次。
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("feed_id", "external_id", name="rss_feed_items_feed_external_key"),
        Index("idx_rss_feed_items_feed_updated", "feed_id", text("updated_at DESC")),
        Index("idx_rss_feed_items_feed_published", "feed_id", text("published_at DESC")),
        Index("idx_rss_feed_items_last_seen", "last_seen_at"),
    )

    def __repr__(self) -> str:
        return f"<RssFeedItem {self.feed_id}:{self.external_id}>"


class RssSource(Base):
    __tablename__ = "rss_sources"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="rss_sources_workspace_id_fkey"),
        nullable=False,
    )
    #: 同一用户跨工作区互通的订阅组。同一组在每个工作区最多一行。
    share_group_id: Mapped[UUID] = mapped_column(
        Uuid, nullable=False, server_default=text("uuidv7()")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    #: Feed 地址（RSS/Atom XML），不是站点首页。
    url: Mapped[str] = mapped_column(Text, nullable=False)
    #: 用户填写或从 feed 元数据回填的站点首页。
    site_url: Mapped[str | None] = mapped_column(Text)
    #: 从 feed 里读到的标题，只做展示，不覆盖用户起的 name。
    feed_title: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)

    #: 指向 URL 级 canonical feed；同 URL 的多个工作区订阅共享这一行。
    feed_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("rss_feeds.id", ondelete="RESTRICT", name="rss_sources_feed_id_fkey"),
        nullable=False,
    )
    #: 本订阅已经分发到哪个 feed 抓取时间点（数据库时间），用于增量同步条目。
    feed_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    #: RSS / ZHIHU / WEIBO / WECHAT；平台维度，不是接入方式。
    source_platform: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'RSS'"))
    #: ARTICLE = 普通文章源；HOT_LIST = 热榜源。热榜允许 10 分钟抓取。
    feed_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ARTICLE'"))

    #: ACTIVE 才参与定时调度；PAUSED 可由用户暂停，也可因连续失败自动暂停。
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    #: 自动抓取间隔（分钟）。PRD 的合规底线是单源 ≤1 次/小时，所以下限 60。
    fetch_interval_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("60")
    )

    #: 关键词过滤：include 非空时任一命中才入库；exclude 任一命中就丢弃。
    #: 大小写不敏感，只匹配标题 + 摘要，不读全文。
    include_keywords: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    exclude_keywords: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    #: 下一次自动抓取时间。worker 的调度协程按它扫到期源。
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 最近一条条目的发布时间，用来判断源是否「还活着但内容陈旧」。
    last_item_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_http_status: Mapped[int | None] = mapped_column(Integer)

    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    #: 是否是系统自动暂停。用户手动暂停时保持 false，便于 UI 区分原因。
    auto_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    #: 条件 GET。304 说明源没变化，既省流量也降低被封的风险。
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)

    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT", name="rss_sources_created_by_fkey"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "url", name="rss_sources_workspace_url_key"),
        UniqueConstraint(
            "share_group_id",
            "workspace_id",
            name="rss_sources_share_group_workspace_key",
        ),
        CheckConstraint("status IN ('ACTIVE', 'PAUSED')", name="rss_sources_status_check"),
        CheckConstraint(
            "feed_kind IN ('ARTICLE','HOT_LIST')",
            name="rss_sources_feed_kind_check",
        ),
        CheckConstraint(
            "((feed_kind = 'HOT_LIST' AND fetch_interval_minutes BETWEEN 10 AND 1440) "
            "OR (feed_kind = 'ARTICLE' AND fetch_interval_minutes BETWEEN 60 AND 1440))",
            name="rss_sources_interval_check",
        ),
        CheckConstraint("consecutive_failures >= 0", name="rss_sources_failures_check"),
        Index("idx_rss_sources_workspace", "workspace_id", text("created_at DESC")),
        Index("idx_rss_sources_share_group", "share_group_id"),
        Index("idx_rss_sources_feed", "feed_id"),
        Index(
            "idx_rss_sources_due",
            "next_run_at",
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    @property
    def state(self) -> str:
        """界面上的一级状态：把「失效 / 异常 / 手动暂停 / 启用」一次说清。

        auto_paused 是连续失败达到阈值后系统写入的结果，代表这份订阅已经
        失效；单看 status=PAUSED 无法区分用户主动暂停还是系统放弃。
        """
        if self.auto_paused:
            return "INVALID"
        if self.consecutive_failures > 0:
            return "FAILING"
        if self.status == "PAUSED":
            return "PAUSED"
        return "ACTIVE"

    def __repr__(self) -> str:
        return f"<RssSource {self.id} {self.name!r}>"


class RssFetchRun(Base):
    __tablename__ = "rss_fetch_runs"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="rss_fetch_runs_workspace_id_fkey"),
        nullable=False,
    )
    source_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("rss_sources.id", ondelete="CASCADE", name="rss_fetch_runs_source_id_fkey"),
        nullable=False,
    )
    #: 触发这次抓取的任务。任务不会删除，SET NULL 只是防御未来清理策略。
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="rss_fetch_runs_task_id_fkey"),
    )
    #: SCHEDULE / MANUAL / API
    trigger_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: RUNNING / SUCCEEDED / FAILED / SKIPPED
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    http_status: Mapped[int | None] = mapped_column(Integer)

    #: 解析出的条目数 / 新建数 / 更新数 / 被过滤或重复丢弃数。
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    inserted_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    #: feed 标题等短元数据，便于排查「抓到了但解析成 0 条」。
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "trigger_type IN ('SCHEDULE', 'MANUAL', 'API')",
            name="rss_fetch_runs_trigger_check",
        ),
        CheckConstraint(
            "status IN ('RUNNING', 'SUCCEEDED', 'FAILED', 'SKIPPED')",
            name="rss_fetch_runs_status_check",
        ),
        Index(
            "idx_rss_fetch_runs_workspace_started",
            "workspace_id",
            text("started_at DESC"),
        ),
        Index(
            "idx_rss_fetch_runs_source_started",
            "source_id",
            text("started_at DESC"),
        ),
        Index(
            "idx_rss_fetch_runs_task",
            "task_id",
            postgresql_where=text("task_id IS NOT NULL"),
        ),
        Index(
            "idx_rss_fetch_runs_status_started",
            "workspace_id",
            "status",
            text("started_at DESC"),
        ),
    )

    def __repr__(self) -> str:
        return f"<RssFetchRun {self.id} {self.status}>"
