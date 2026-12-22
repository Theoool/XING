"""把已有原子按「来源稿件」归到栏目。

背景：``pillar_id`` 全表为 0，不是人懒得点，是 ``ip_content_pillars`` 从来没建过
—— 上游战略文档里早就写了六个内容方向，只是没有落到表里。所以这个脚本做两件事：

1. 按战略里的 ``pillars[].name`` / ``rule`` 建栏目（已存在则跳过，不覆盖人改过的）；
2. 按「来源稿件」把原子归进去。

为什么按来源稿件而不是按句子关键词：一条原子只有 30-60 字，单句里的「电影」
「医院」都是噪声；而它来自哪篇文章是确定的。41 篇文章 → 41 个判断，人可以逐条
复核；212 条原子 → 212 个关键词猜测，没人能复核。

映射表写死在 ``ARTICLE_TO_PILLAR`` 里，而不是让模型现场判断 —— 归档是低频、
高影响的动作，判断应该可审计、可 review、可改一次全量重放。

默认 dry-run，加 ``--apply`` 才写库：

    python scripts/db/backfill_pillars.py
    python scripts/db/backfill_pillars.py --apply

跳过测试工作区：``--workspace`` 指定名字，默认「晚风与算法」。
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select, text

from xing.db.session import SessionLocal, bind_rls
from xing.db.worker import privileged_worker_session, dispose
from xing.models.core import Workspace
from xing.models.profile import IpContentPillar, IpProfile
from xing.schemas.knowledge import BulkArchive
from xing.schemas.profile import PillarCreate
from xing.services import ip_profile_service, knowledge_service

#: 栏目名与说明，逐字取自 ``strategies`` 里 ACTIVE 版本的 ``pillars[].name/rule``。
#: 抄一遍而不是运行时读 JSON：这里要的是「人确认过的一份清单」，不是随战略
#: 版本漂移的东西。
PILLARS: dict[str, str] = {
    "日常现场": "地铁、理发店、楼下小店、体检报告：必须有一个能拍成照片的画面。",
    "中年处境": "父母、孩子、旧友、工作里的位置；不诉苦，只描述。",
    "吃": "食物只是引子，写人和时间；不探店、不测评。",
    "读书观影": "只借一个由头，不写书评影评。",
    "人与技术": "平台如何改变说话方式；论战只对观点不对人。",
    "旧事": "云南、少年、离开的地方；写具体物件，不写乡愁。",
}

#: 稿件标题 → 栏目。标题来自 ``contents.title``，同一标题多份副本共用一条。
#:
#: 边界判断（供复核，不是自动结果）：
#: - 「当AI能完美模拟顺从…」写的是讨好型人格，但落点是 AI 伴侣如何重塑心理
#:   结构，归 人与技术。
#: - 「错题本里的幽灵」写的是育儿焦虑，AI 学习机只是场景，归 中年处境。
#: - 「考验人性」「用意不善的娱乐」讲的是拍摄与传播机制，归 人与技术。
#: - 「纽约太近」与「地铁里的沉默」同源于纽约地铁事件，前者写公共空间的不安，
#:   后者从地铁里的对话起笔，一并归 日常现场。
ARTICLE_TO_PILLAR: dict[str, str] = {
    # 人与技术
    "AI 写作的真实成本不在模型调用费": "人与技术",
    "为什么热点和资产要取交集": "人与技术",
    "事实检查不是审稿，是给判断上保险": "人与技术",
    "内容的复利来自变体，不是数量": "人与技术",
    "内容资产化：为什么你的旧文章一直在贬值": "人与技术",
    "冷启动：前十篇决定后面一百篇": "人与技术",
    "别变成老年人上网": "人与技术",
    "别把 AI 当作者，把它当编辑": "人与技术",
    "当 AI 能完美执行简报时，人类的价值在于定义资产边界": "人与技术",
    '当AI能完美模拟顺从，讨好者的困境将从“无人爱”变为“无人真”': "人与技术",
    "当文章不再是终点：用“模块化思维”重写内容生产流程": "人与技术",
    "无尽的解释": "人与技术",
    "用意不善的娱乐": "人与技术",
    "简报比初稿更重要": "人与技术",
    "让 AI 想象我家": "人与技术",
    "考验人性": "人与技术",
    # 日常现场
    "台阶与界限": "日常现场",
    "在凌晨五点醒来": "日常现场",
    "地铁里的沉默": "日常现场",
    "破茧后的轻盈": "日常现场",
    "自信": "日常现场",
    "纽约太近": "日常现场",
    # 中年处境
    "保持乐观并且耐心": "中年处境",
    "其实所有人都在暗暗为你加油": "中年处境",
    "带头休个假": "中年处境",
    "无需敌人的喜欢": "中年处境",
    "每句话都很烦": "中年处境",
    "解析：不要介入他人因果": "中年处境",
    "讨好不是善良，而是自我吞噬的开始": "中年处境",
    "越热情越易分手？恋爱初期的反直觉陷阱": "中年处境",
    "过度付出不是爱，而是低自尊的防御性控制": "中年处境",
    "错题本里的幽灵": "中年处境",
    # 吃
    "再啰嗦几句减肥": "吃",
    "减重的段位": "吃",
    "那碗没敢动的红烧肉": "吃",
    # 读书观影
    "在两条街之外": "读书观影",
    "审美总是最先被放弃的": "读书观影",
    "起立一下是应该的": "读书观影",
    "阶段总结：应该用什么听音乐": "读书观影",
    # 旧事
    "善款的重量": "旧事",
    "求医记": "旧事",
}


async def _load(workspace_name: str) -> tuple[Workspace, IpProfile, dict[str, int], str]:
    """读出目标工作区、档案、「稿件标题 → 原子数」，以及该工作区的 OWNER。

    读走 worker 连接（它绕过 RLS，能一次性看到全量），写才走应用连接 ——
    ``ip_content_pillars`` 只授权给 xing_app，worker 在那边是 permission denied。

    之所以要 OWNER 的 ``user_id``：写时候 ``bind_rls`` 绑的是**当前用户**，
    而策略判的是 ``is_workspace_member(workspace_id)``。绑 dev 默认身份去改
    真实用户的工作区，档案会被策略过滤成「不存在」—— 报错是
    ``PROFILE_NOT_FOUND``，看起来像数据丢了。
    """
    async with privileged_worker_session() as session:
        row = (
            await session.execute(
                select(Workspace).where(Workspace.name == workspace_name)
            )
        ).scalar_one_or_none()
        if row is None:
            raise SystemExit(f"没有叫「{workspace_name}」的工作区")
        workspace = row
        profile = (
            await session.execute(
                select(IpProfile).where(IpProfile.workspace_id == workspace.id)
            )
        ).scalar_one_or_none()
        if profile is None:
            raise SystemExit(f"「{workspace_name}」还没有 IP 档案，无处挂栏目")
        owner_id = await session.scalar(
            text(
                "SELECT user_id FROM workspace_members "
                "WHERE workspace_id = :ws AND role = 'OWNER' LIMIT 1"
            ),
            {"ws": str(workspace.id)},
        )
        if owner_id is None:
            raise SystemExit(f"「{workspace_name}」没有 OWNER，无法以成员身份写 RLS")
        rows = (
            await session.execute(
                text(
                    """
                    SELECT c.title, count(*) AS n
                      FROM knowledge_items i
                      JOIN contents c ON c.id = i.source_asset_id
                     WHERE i.workspace_id = :ws
                     GROUP BY 1
                    """
                ),
                {"ws": str(workspace.id)},
            )
        ).all()
        by_title = {title: int(n) for title, n in rows}
    return workspace, profile, by_title, str(owner_id)


async def run(workspace_name: str, apply: bool) -> int:
    workspace, profile, by_title, owner_id = await _load(workspace_name)
    print(f"工作区 {workspace.name} ({workspace.id}) 档案 {profile.display_name}")

    mapped = {t: n for t, n in by_title.items() if t in ARTICLE_TO_PILLAR}
    unmapped = {t: n for t, n in by_title.items() if t not in ARTICLE_TO_PILLAR}
    per_pillar: dict[str, int] = {}
    for title, n in mapped.items():
        per_pillar[ARTICLE_TO_PILLAR[title]] = per_pillar.get(ARTICLE_TO_PILLAR[title], 0) + n

    total = sum(mapped.values())
    print(f"稿件 {len(by_title)} 篇 → 可归 {len(mapped)} 篇 / {total} 条原子")
    if unmapped:
        print(f"未分类（保持原样）：{len(unmapped)} 篇 / {sum(unmapped.values())} 条")
        for title, n in sorted(unmapped.items(), key=lambda kv: -kv[1]):
            print(f"    ? {n:>3}  {title}")
    print()
    for name in PILLARS:
        n = per_pillar.get(name, 0)
        share = (n / total) if total else 0.0
        print(f"    {name:<6} {n:>4} 条  weight≈{share:.3f}")
    print()

    async with SessionLocal() as session:
        await bind_rls(session, user_id=owner_id, workspace_id=workspace.id)

        existing = {
            p.name: p
            for p in (
                await session.execute(
                    select(IpContentPillar).where(
                        IpContentPillar.workspace_id == workspace.id,
                        IpContentPillar.profile_id == profile.id,
                    )
                )
            ).scalars()
        }
        print(f"已有栏目：{sorted(existing) or '无'}")

        if not apply:
            print("\n(dry-run) 加 --apply 才写库")
            return 0

        pillar_ids: dict[str, object] = {}
        for name, rule in PILLARS.items():
            if name in existing:
                pillar_ids[name] = existing[name].id
                print(f"  = 复用 {name}")
                continue
            weight = round(per_pillar.get(name, 0) / total, 3) if total else 0.25
            out = await ip_profile_service.add_pillar(
                session,
                workspace_id=workspace.id,
                profile_id=profile.id,
                payload=PillarCreate(name=name, description=rule, weight=weight),
            )
            pillar_ids[name] = out.id
            print(f"  + 新建 {name} weight={weight}")

        archived = 0
        #: 一篇稿件一条 UPDATE：一次一篇文章的原子，粒度与人工复核一致。
        #: 走 ``knowledge_service.bulk_archive`` 而不是裸 UPDATE，为了共用
        #: 「栏目必须属于本工作区」那条校验和 updated_at 的写法。
        for title, pillar_name in ARTICLE_TO_PILLAR.items():
            if title not in by_title:
                continue
            async with privileged_worker_session() as wsession:
                ids = [
                    row[0]
                    for row in (
                        await wsession.execute(
                            text(
                                "SELECT id FROM knowledge_items "
                                "WHERE workspace_id = :ws AND source_asset_id IN "
                                "(SELECT id FROM contents WHERE title = :title "
                                " AND workspace_id = :ws)"
                            ),
                            {"ws": str(workspace.id), "title": title},
                        )
                    ).all()
                ]
            if not ids:
                continue
            out = await knowledge_service.bulk_archive(
                session,
                workspace_id=workspace.id,
                payload=BulkArchive(item_ids=ids, pillar_id=pillar_ids[pillar_name]),
            )
            archived += out.updated
            print(f"  → {title[:28]:<28} {out.updated:>3} 条  {pillar_name}")

        print(f"\n归档 {archived} 条")
    return archived


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default="晚风与算法", help="工作区名字")
    parser.add_argument("--apply", action="store_true", help="真的写库")
    args = parser.parse_args()

    async def _main() -> None:
        try:
            await run(args.workspace, args.apply)
        finally:
            await dispose()

    asyncio.run(_main())


if __name__ == "__main__":
    main()
