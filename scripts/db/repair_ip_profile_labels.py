"""修掉「词频拼出来的身份」。

旧版 ``derive_profile`` 把出现频率最高的三个词用「 / 」拼成 domain，再生成
``<domain>创作者`` 当 headline。结果是 ``自己 / 什么 / 那么创作者``，而写作
提示词第一段就是「作者档案（要像这个人写的）」—— 模型会照它写。

这个脚本只处理**明显是旧逻辑生成**的行：

- domain 里带 ``" / "``；
- 或 headline 以「创作者」结尾且前半段含 ``" / "``；
- 或 target_audience 以「关注」开头且含 ``" / "``。

命中后把它们清空/改成工作区名字；``positioning`` 只有等于旧模板那句话时才清空。
用户后来手写的定位不会被覆盖。默认 dry-run，加 ``--apply`` 才写库。

    python scripts/db/repair_ip_profile_labels.py
    python scripts/db/repair_ip_profile_labels.py --apply
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from xing.db.worker import privileged_worker_session, dispose
from xing.models.core import Workspace
from xing.models.profile import IpProfile

LEGACY_POSITIONING = "从自己的资产和判断出发，解释具体问题。"


def _is_legacy(domain: str | None, headline: str | None, audience: str | None) -> bool:
    if domain and " / " in domain:
        return True
    if headline and headline.endswith("创作者") and " / " in headline:
        return True
    return bool(audience and audience.startswith("关注") and " / " in audience)


async def main(apply: bool) -> int:
    changed = 0
    async with privileged_worker_session() as session:
        rows = (
            await session.execute(
                select(IpProfile, Workspace.name).join(
                    Workspace, Workspace.id == IpProfile.workspace_id
                )
            )
        ).all()
        for profile, workspace_name in rows:
            if not _is_legacy(profile.domain, profile.headline, profile.target_audience):
                continue
            changed += 1
            print(
                f"[legacy] {profile.workspace_id} headline={profile.headline!r} "
                f"domain={profile.domain!r} audience={profile.target_audience!r}"
            )
            if not apply:
                continue
            profile.headline = workspace_name
            profile.domain = None
            profile.target_audience = None
            if profile.positioning == LEGACY_POSITIONING:
                profile.positioning = ""
        if apply:
            await session.commit()
    print(f"{'fixed' if apply else 'would fix'}: {changed}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    async def _amain() -> int:
        try:
            return await main(args.apply)
        finally:
            await dispose()

    raise SystemExit(asyncio.run(_amain()))
