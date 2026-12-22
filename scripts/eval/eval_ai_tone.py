"""离线 AI 腔体检：给一个工作区（或一个文本目录）算语料级基线。

零费用 —— 只读库里未归档的当前正文 / 目录里的文本，不调模型。换提示词、换模型
前后各跑一次，比较「AI 腔」和「篇与篇的同质化」有没有真的降下来：

    python scripts/eval/eval_ai_tone.py --workspace <uuid> --limit 200
    python scripts/eval/eval_ai_tone.py --dir outputs/texts --json

不指定 ``--workspace`` 时自动选正文最多的那个工作区。输出写到
``evals/.runs/ai-tone-<ts>/report.json``（已 gitignore），同时打印摘要。
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from xing.db.worker import privileged_worker_session, dispose
from xing.models.content import Content, ContentVersion
from xing.style import quality

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "evals" / ".runs"
_ASSET_TYPES = ("ARTICLE", "POST", "NOTE")
MIN_CHARS = 200
TEXT_SUFFIXES = {".md", ".txt"}


async def _pick_workspace() -> UUID | None:
    async with privileged_worker_session() as session:
        return await session.scalar(
            select(Content.workspace_id)
            .where(
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
                Content.asset_type.in_(_ASSET_TYPES),
            )
            .group_by(Content.workspace_id)
            .order_by(func.count().desc())
            .limit(1)
        )


async def _load_workspace_texts(workspace_id: UUID, limit: int) -> list[str]:
    async with privileged_worker_session() as session:
        rows = await session.execute(
            select(ContentVersion.body)
            .join(Content, Content.id == ContentVersion.content_id)
            .where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
                Content.asset_type.in_(_ASSET_TYPES),
                ContentVersion.version_number == Content.current_version_number,
            )
            .order_by(Content.updated_at.desc())
            .limit(limit)
        )
    bodies: list[str] = []
    for (body,) in rows.all():
        text = str(body or "").strip()
        if len(text) >= MIN_CHARS:
            bodies.append(text)
    return bodies


def _load_dir_texts(directory: Path) -> list[str]:
    files = sorted(
        path
        for path in directory.rglob("*")
        if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES
    )
    return [path.read_text(encoding="utf-8") for path in files]


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    source: dict[str, Any]
    if args.dir:
        directory = Path(args.dir).resolve()
        texts = _load_dir_texts(directory)
        source = {"kind": "dir", "path": str(directory)}
    else:
        workspace_id = UUID(args.workspace) if args.workspace else await _pick_workspace()
        if workspace_id is None:
            texts = []
            source = {"kind": "workspace", "workspace_id": None}
        else:
            texts = await _load_workspace_texts(workspace_id, args.limit)
            source = {"kind": "workspace", "workspace_id": str(workspace_id)}
    report = quality.corpus_report(texts)
    report["source"] = source
    report["generated_at"] = datetime.now(UTC).isoformat()
    return report


def _print_human(report: dict[str, Any]) -> None:
    source = report.get("source") or {}
    print(f"source: {source}")
    print(f"docs: {report['count']}")
    slop = report["slop"]
    print(
        f"slop: mean={slop['mean']} median={slop['median']} p90={slop['p90']} "
        f"medium_or_high={slop['medium_or_high_share']:.0%}"
    )
    rhythm = report.get("rhythm") or {}
    if rhythm:
        print(
            f"rhythm: sentence={rhythm['sentence_mean']} paragraph={rhythm['paragraph_mean']} "
            f"contrast={rhythm['contrast_rate']}"
        )
    shape = report.get("shape") or {}
    print(
        f"shape: mean_similarity={shape.get('mean_similarity')} "
        f"p90={shape.get('p90_similarity')} pairs={shape.get('pairs')}"
    )
    for item in report.get("top_hits") or []:
        print(f"  - {item['pattern']}: {item['count']}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="离线 AI 腔体检（零费用）")
    parser.add_argument("--workspace", default="", help="工作区 id；缺省选正文最多的那个")
    parser.add_argument("--dir", default="", help="改读一个文本目录（*.md / *.txt）")
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--out", default="", help="报告路径（默认 evals/.runs/ai-tone-<ts>/）")
    parser.add_argument(
        "--compare",
        nargs="*",
        default=None,
        help="前后对比：<before.json> [<after.json>]（缺省 after 为本次结果）",
    )
    parser.add_argument("--json", action="store_true")
    return parser



def _load_report(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _compare(paths: list[str], current: dict[str, Any]) -> dict[str, Any]:
    before = _load_report(paths[0])
    after = _load_report(paths[1]) if len(paths) > 1 else current
    return quality.compare_reports(before, after)


def _print_compare(compare: dict[str, Any]) -> None:
    counts = compare.get("counts") or {}
    print(
        f"compare: {compare['verdict']}  (docs {counts.get('before')} -> {counts.get('after')}; "
        f"improved={compare['improved'] or '-'} regressed={compare['regressed'] or '-'})"
    )
    for name, item in compare["deltas"].items():
        print(f"  {name}: {item['before']} -> {item['after']} ({item['delta']:+.4f})")


async def _amain(args: argparse.Namespace) -> int:
    report = await _run(args)
    if args.compare:
        compare = _compare(list(args.compare), report)
        report["compare"] = compare
        if not args.json:
            _print_compare(compare)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report)

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out) if args.out else RUNS / f"ai-tone-{stamp}" / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.json:
        print(f"report -> {out}")
    await dispose()
    return 0


def main() -> int:
    return asyncio.run(_amain(_parser().parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
