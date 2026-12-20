"""Upload local golden datasets to LangSmith (default dry-run).

用法：

    python scripts/eval/sync_langsmith_datasets.py             # 只列出计划
    python scripts/eval/sync_langsmith_datasets.py --only opinion,scorer
    python scripts/eval/sync_langsmith_datasets.py --apply     # 需要 LANGSMITH_API_KEY

CI 永远只跑 dry-run；``--apply`` 是显式网络操作。
"""

from __future__ import annotations

import argparse
import json
import sys

from xing.core.config import settings
from xing.evals.datasets import all_dataset_specs
from xing.evals.langsmith_sync import sync_datasets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步 LangSmith Datasets")
    parser.add_argument("--apply", action="store_true", help="真正上传（默认 dry-run）")
    parser.add_argument("--only", default="", help="逗号分隔的 dataset 名或 agent")
    args = parser.parse_args(argv)

    specs = list(all_dataset_specs())
    only = {item.strip() for item in args.only.split(",") if item.strip()}
    if only:
        specs = [spec for spec in specs if spec.name in only or spec.agent in only]
    if not specs:
        print("没有匹配的 dataset", file=sys.stderr)
        return 2
    if not args.apply:
        for spec in specs:
            print(f"{spec.name}\t{spec.count}\t{spec.source}")
        print(f"dry-run: {len(specs)} datasets, {sum(spec.count for spec in specs)} examples")
        return 0
    api_key = settings.langsmith_api_key.get_secret_value()
    if not api_key:
        print("--apply 需要 LANGSMITH_API_KEY", file=sys.stderr)
        return 2
    from langsmith import Client

    client = Client(
        api_key=api_key,
        api_url=settings.langsmith_endpoint or None,
    )
    report = sync_datasets(client, specs)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
