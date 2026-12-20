"""LangSmith dataset synchronization (F2).

本地 catalog 是离线真相；只有显式 ``--apply`` 时才连接 LangSmith。
同步是幂等的：同名 dataset 已存在且已有 example 时跳过，不重复灌入。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol

from xing.evals.datasets import DatasetSpec


class LangSmithDatasetClient(Protocol):
    def has_dataset(self, *, dataset_name: str) -> bool: ...
    def create_dataset(
        self,
        dataset_name: str,
        *,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> object: ...
    def list_examples(self, *, dataset_name: str) -> Iterable[object]: ...
    def create_examples(self, *, dataset_name: str, examples: list[dict[str, Any]]) -> object: ...


def sync_datasets(
    client: LangSmithDatasetClient,
    specs: Iterable[DatasetSpec],
    *,
    create_missing: bool = True,
) -> dict[str, Any]:
    """Sync local catalog to LangSmith; returns per-dataset action counts."""
    report: dict[str, Any] = {"created": [], "filled": [], "skipped": [], "examples": 0}
    for spec in specs:
        if not client.has_dataset(dataset_name=spec.name):
            if not create_missing:
                report["skipped"].append(spec.name)
                continue
            client.create_dataset(
                spec.name,
                description=f"XING {spec.agent} {spec.split}@{spec.version}",
                metadata={"agent": spec.agent, "source": spec.source},
            )
            report["created"].append(spec.name)
        existing = list(client.list_examples(dataset_name=spec.name))
        if existing:
            report["skipped"].append(spec.name)
            continue
        examples = [
            {
                "inputs": row["inputs"],
                "outputs": row["outputs"],
                "metadata": row["metadata"],
            }
            for row in spec.examples
        ]
        client.create_examples(dataset_name=spec.name, examples=examples)
        report["filled"].append(spec.name)
        report["examples"] += len(examples)
    return report


__all__ = ["LangSmithDatasetClient", "sync_datasets"]
