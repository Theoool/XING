"""语义保真度审计：选题 → 取证 → 成稿，每一跳还剩多少「原文」。

这不是一个「质量评分」脚本，它只回答四个可数的问题：

1. 写作任务里，有多少比例在**写作时**拿得到证据？
2. 拿得到证据的稿子，证据带宽（证据字数 / 正文字数）是多少？
3. 正文里的 ``[n]`` 锚点密度是多少？零锚点占比多少？
4. 证据的源头还剩多少原文？（``external_events`` 是否留全文）

四个数字必须一起看。锚点密度高但带宽低，说明引用集中在少数几句；
带宽够但零锚点，说明模型没被要求引用；原文留存为 0，前三个数字都只是
「对摘要的忠实度」，不是对事实的忠实度。

用法::

    .venv/Scripts/python.exe scripts/eval/audit_semantic_fidelity.py
    .venv/Scripts/python.exe scripts/eval/audit_semantic_fidelity.py --days 90 --json

只读，使用 ``xing_worker``（BYPASSRLS）以便跨租户统计；不写任何表。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import UUID

import asyncpg

ANCHOR = re.compile(r"\[(\d{1,2})\]")

#: 与 ``xing.core.config.settings.worker_database_url`` 保持一致，可用环境变量覆盖。
DEFAULT_DSN = "postgresql://xing_worker:xing_worker_dev_pwd@localhost:5432/xing"


@dataclass
class RouteStat:
    route: str
    tasks: int = 0
    with_topic: int = 0
    with_brief: int = 0
    with_evidence: int = 0
    drafts: int = 0
    zero_anchor: int = 0
    #: 创意链里已经挂了选题的篇数（P0 之后应该从 0 变成全部）。
    creative_with_topic: int = 0
    anchor_per_kchar: list[float] = field(default_factory=list)


@dataclass
class Report:
    days: int
    routes: list[RouteStat]
    evidence_chars: list[int]
    body_chars: list[int]
    topic_events: dict[str, Any]
    events: dict[str, Any]
    validation: dict[str, Any]

    @property
    def bandwidth(self) -> list[float]:
        out = []
        for ev, body in zip(self.evidence_chars, self.body_chars, strict=False):
            if body:
                out.append(ev / body)
        return out

    def summary(self) -> dict[str, Any]:
        bw = self.bandwidth
        anchors = [x for r in self.routes for x in r.anchor_per_kchar]
        drafts = sum(r.drafts for r in self.routes)
        zero = sum(r.zero_anchor for r in self.routes)
        return {
            "drafts": drafts,
            "zero_anchor_ratio": round(zero / drafts, 3) if drafts else None,
            "anchor_per_kchar_median": round(statistics.median(anchors), 2) if anchors else None,
            "bandwidth_median": round(statistics.median(bw), 3) if bw else None,
            "bandwidth_max": round(max(bw), 3) if bw else None,
            "full_text_ratio": self.events.get("full_text_ratio"),
            "factcheck_ratio": self.validation.get("factcheck_ratio"),
        }


async def _routes(conn: asyncpg.Connection, days: int) -> list[RouteStat]:
    """三条写作入口，按「入参是否带 topic / brief / 证据」分组。

    三条入口的差别不是命名，而是**证据从哪来**：

    - ``plan_content`` 链：goal → plan → research → write，全程没有选题，也没有证据。
    - 选题链：expand → score → deepen → write，证据来自 ``topic_events``。
    - 对话/创意链：brief_doc 进任务，证据取决于 ``conversations.topic_id`` 是否为空。
    """
    rows = await conn.fetch(
        """
        SELECT t.id,
               t.task_type,
               nullif(t.input->>'topic_id', '')       AS topic_id,
               nullif(t.input->>'origin', '')         AS origin,
               (t.input ? 'brief_doc')                AS has_brief,
               coalesce(length(cv.body), 0)           AS body_len,
               cv.body
          FROM tasks t
          LEFT JOIN contents c  ON c.source_task_id = t.id AND c.deleted_at IS NULL
          LEFT JOIN content_versions cv
                 ON cv.content_id = c.id
                AND cv.version_number = (
                      SELECT max(version_number) FROM content_versions
                       WHERE content_id = c.id)
         WHERE t.task_type = 'write_content'
           AND t.status = 'SUCCEEDED'
           AND t.created_at > now() - ($1 || ' days')::interval
        """,
        str(days),
    )

    ev_by_topic = {
        str(tid): (int(n), int(chars))
        for tid, n, chars in (
            (r["topic_id"], r["n"], r["chars"])
            for r in await conn.fetch(
                """
                SELECT topic_id, count(*) AS n, coalesce(sum(length(quote)), 0) AS chars
                  FROM topic_events
                 WHERE topic_id = ANY($1::uuid[])
                 GROUP BY topic_id
                """,
                [UUID(r["topic_id"]) for r in rows if r["topic_id"]],
            )
        )
    }

    buckets: dict[str, RouteStat] = {
        "选题链": RouteStat("选题链"),
        "对话/创意链": RouteStat("对话/创意链"),
        "无选题（plan_content）": RouteStat("无选题（plan_content）"),
    }
    for row in rows:
        origin = (row["origin"] or "").upper()
        # 入口要按 origin 判，不能按有没有 topic_id 判：P0 之后创意稿也会挂
        # 选题（为了拿到编号证据），按 topic_id 判会让创意链的零锚点「消失」
        # ——指标看起来变好，实际是分类挪了位置。
        if origin in ("CREATIVE", "CHAT") or (not origin and row["has_brief"]):
            key = "对话/创意链"
        elif origin == "TOPIC" or row["topic_id"]:
            key = "选题链"
        else:
            key = "无选题（plan_content）"
        stat = buckets[key]
        if key == "对话/创意链" and row["topic_id"]:
            stat.creative_with_topic += 1
        stat.tasks += 1
        stat.with_topic += 1 if row["topic_id"] else 0
        stat.with_brief += 1 if row["has_brief"] else 0
        ev_n, ev_chars = ev_by_topic.get(row["topic_id"], (0, 0)) if row["topic_id"] else (0, 0)
        if ev_n:
            stat.with_evidence += 1
        body = row["body"] or ""
        if len(body) < 400:
            continue  # stub / 占位稿不计入锚点统计
        stat.drafts += 1
        n = len(ANCHOR.findall(body))
        if n == 0:
            stat.zero_anchor += 1
        stat.anchor_per_kchar.append(n / (len(body) / 1000))

    return [s for s in buckets.values() if s.tasks]


async def _bandwidth(conn: asyncpg.Connection, days: int) -> tuple[list[int], list[int]]:
    rows = await conn.fetch(
        """
        SELECT length(cv.body) AS body_len,
               (SELECT coalesce(sum(length(te.quote)), 0)
                  FROM topic_events te
                 WHERE te.topic_id = nullif(t.input->>'topic_id', '')::uuid) AS ev_chars
          FROM contents c
          JOIN content_versions cv ON cv.content_id = c.id
          JOIN tasks t ON t.id = c.source_task_id
         WHERE c.deleted_at IS NULL
           AND t.task_type = 'write_content'
           AND t.status = 'SUCCEEDED'
           AND t.created_at > now() - ($1 || ' days')::interval
           AND length(cv.body) > 800
           AND nullif(t.input->>'topic_id', '') IS NOT NULL
        """,
        str(days),
    )
    return [int(r["ev_chars"]) for r in rows], [int(r["body_len"]) for r in rows]


async def _sources(conn: asyncpg.Connection) -> dict[str, Any]:
    row = await conn.fetchrow(
        """
        SELECT count(*) AS n,
               count(*) FILTER (WHERE raw_payload ? 'full_text') AS full_text,
               count(*) FILTER (WHERE length(coalesce(summary, '')) > 0) AS has_summary,
               coalesce(avg(length(coalesce(summary, ''))), 0)::int AS avg_summary
          FROM external_events
        """
    )
    topic = await conn.fetchrow(
        """
        SELECT count(*) AS n,
               coalesce(avg(length(quote)), 0)::int AS avg_quote,
               coalesce(max(length(quote)), 0) AS max_quote
          FROM topic_events
         WHERE quote IS NOT NULL AND quote <> ''
        """
    )
    n = int(row["n"]) or 1
    return {
        "events": int(row["n"]),
        "full_text": int(row["full_text"]),
        "full_text_ratio": round(int(row["full_text"]) / n, 4),
        "avg_summary_chars": int(row["avg_summary"]),
        "topic_events": int(topic["n"]),
        "avg_quote_chars": int(topic["avg_quote"]),
        "max_quote_chars": int(topic["max_quote"]),
    }


async def _validation(conn: asyncpg.Connection) -> dict[str, Any]:
    row = await conn.fetchrow(
        """
        SELECT count(*) AS n,
               count(*) FILTER (WHERE metadata ? 'facts_used') AS facts_used,
               count(*) FILTER (WHERE metadata ? 'factcheck')  AS factcheck,
               count(*) FILTER (WHERE metadata ? 'grounding')  AS grounding
          FROM content_versions
        """
    )
    n = int(row["n"]) or 1
    return {
        "versions": int(row["n"]),
        "facts_used": int(row["facts_used"]),
        "factcheck": int(row["factcheck"]),
        "grounding": int(row["grounding"]),
        "factcheck_ratio": round(int(row["factcheck"]) / n, 4),
    }


async def collect(days: int, dsn: str) -> Report:
    conn = await asyncpg.connect(dsn)
    try:
        routes = await _routes(conn, days)
        ev, body = await _bandwidth(conn, days)
        sources = await _sources(conn)
        validation = await _validation(conn)
    finally:
        await conn.close()
    return Report(
        days=days,
        routes=routes,
        evidence_chars=ev,
        body_chars=body,
        topic_events={
            "n": sources["topic_events"],
            "avg_quote_chars": sources["avg_quote_chars"],
            "max_quote_chars": sources["max_quote_chars"],
        },
        events={
            "n": sources["events"],
            "full_text": sources["full_text"],
            "full_text_ratio": sources["full_text_ratio"],
            "avg_summary_chars": sources["avg_summary_chars"],
        },
        validation=validation,
    )


def render(report: Report) -> str:
    s = report.summary()
    lines = [f"语义保真度审计（近 {report.days} 天）", "=" * 46]

    lines.append("\n【三条写作入口】")
    lines.append(f"{'入口':<22}{'任务':>5}{'有证据':>7}{'成稿':>5}{'零锚点':>7}{'锚点/千字':>10}")
    for r in report.routes:
        med = statistics.median(r.anchor_per_kchar) if r.anchor_per_kchar else 0.0
        lines.append(
            f"{r.route:<22}{r.tasks:>5}{r.with_evidence:>7}{r.drafts:>5}"
            f"{r.zero_anchor:>7}{med:>10.2f}"
        )
    creative_linked = sum(r.creative_with_topic for r in report.routes)
    if creative_linked:
        lines.append(f"  创意链中已挂选题：{creative_linked} 篇（证据通路已接通）")

    lines.append("\n【证据带宽】（证据字数 / 正文字数）")
    bw = report.bandwidth
    if bw:
        lines.append(
            f"  n={len(bw)}  中位 {statistics.median(bw):.1%}"
            f"  最低 {min(bw):.1%}  最高 {max(bw):.1%}"
        )
        lines.append("  <10% 意味着正文里九成以上的句子没有可回溯材料")
    else:
        lines.append("  无样本")

    lines.append("\n【原文留存】")
    lines.append(
        f"  external_events {report.events['n']} 条，含全文 "
        f"{report.events['full_text']} 条（{report.events['full_text_ratio']:.1%}），"
        f"摘要均长 {report.events['avg_summary_chars']} 字"
    )
    lines.append(
        f"  topic_events {report.topic_events['n']} 条，引文均长 "
        f"{report.topic_events['avg_quote_chars']} 字，"
        f"最长 {report.topic_events['max_quote_chars']} 字"
    )

    lines.append("\n【校验覆盖】")
    v = report.validation
    lines.append(
        f"  正文版本 {v['versions']}，带 facts_used {v['facts_used']}，"
        f"带 factcheck {v['factcheck']}，带 grounding {v['grounding']}"
    )

    lines.append("\n【结论】")
    lines.append(
        f"  成稿 {s['drafts']} 篇，零锚点 {s['zero_anchor_ratio']:.0%}，"
        f"锚点中位 {s['anchor_per_kchar_median']} 个/千字，"
        f"证据带宽中位 {s['bandwidth_median']:.1%}"
    )
    return "\n".join(lines)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--dsn", default=DEFAULT_DSN)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    report = await collect(args.days, args.dsn)
    if args.json:
        payload = {
            "summary": report.summary(),
            "routes": [asdict(r) for r in report.routes],
            "events": report.events,
            "topic_events": report.topic_events,
            "validation": report.validation,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render(report))


if __name__ == "__main__":
    asyncio.run(main())
