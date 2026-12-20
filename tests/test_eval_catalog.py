"""D 泳道：dataset catalog、experiment 指标与门禁口径。"""

from __future__ import annotations

from pathlib import Path

from xing.core.eval_gate import check_experiment_report, check_metrics_contract, offline_gate
from xing.evals.datasets import (
    AGENT_NAMES,
    all_dataset_specs,
    dataset_name,
    experiment_name,
    validate_catalog,
)
from xing.evals.langsmith_sync import sync_datasets
from xing.evals.metrics import (
    build_experiment_report,
    check_experiment_payload,
    summarize_calls,
)

ROOT = Path(__file__).resolve().parents[1]


class FakeClient:
    def __init__(self, existing: set[str] | None = None) -> None:
        self.datasets: dict[str, list[dict]] = {name: [{"seed": 1}] for name in (existing or set())}
        self.created: list[str] = []

    def has_dataset(self, *, dataset_name: str) -> bool:
        return dataset_name in self.datasets

    def create_dataset(self, dataset_name: str, **kwargs) -> object:
        self.created.append(dataset_name)
        self.datasets.setdefault(dataset_name, [])
        return object()

    def list_examples(self, *, dataset_name: str) -> list[dict]:
        return self.datasets.get(dataset_name, [])

    def create_examples(self, *, dataset_name: str, examples: list[dict]) -> object:
        self.datasets[dataset_name] = examples
        return object()


def test_dataset_catalog_covers_all_b_agents_and_legacy_evals() -> None:
    assert validate_catalog(ROOT) == []
    names = {spec.name for spec in all_dataset_specs()}
    for agent in AGENT_NAMES:
        assert dataset_name(agent) in names
    assert "xing/editorial/golden@v1" in names
    assert dataset_name("opinion", split="failing") == "xing/opinion/failing"
    assert experiment_name("opinion", "v3").startswith("opinion-v3-")


def test_offline_gate_includes_dataset_and_metrics_contracts() -> None:
    assert check_metrics_contract() == []
    assert offline_gate(ROOT) == []


def test_sync_datasets_is_idempotent() -> None:
    specs = list(all_dataset_specs())[:2]
    client = FakeClient(existing={specs[0].name})
    report = sync_datasets(client, specs)
    assert specs[0].name in report["skipped"]
    assert specs[1].name in report["created"]
    assert report["examples"] == specs[1].count
    assert client.datasets[specs[1].name]


def test_experiment_metrics_and_gate() -> None:
    rows = [
        {
            "agent": "opinion",
            "passed": True,
            "status": "SUCCEEDED",
            "output_mode": "json_schema",
            "latency_ms": 100,
            "cost": 0.01,
        },
        {
            "agent": "opinion",
            "passed": True,
            "status": "SUCCEEDED",
            "output_mode": "function_calling",
            "latency_ms": 300,
            "cost": 0.02,
        },
        {
            "agent": "scorer",
            "passed": False,
            "status": "FAILED",
            "output_mode": "json_schema",
            "latency_ms": 200,
            "error": {"code": "INVALID_OUTPUT"},
        },
    ]
    metrics = summarize_calls(rows)
    assert metrics["schema_fallback_rate"] == 0.5
    report = build_experiment_report(
        agent="opinion", prompt_version="v1", dataset=dataset_name("opinion"), rows=rows
    )
    issues = check_experiment_payload(
        report,
        {"max_invalid_output_rate": 0.02, "max_schema_fallback_rate": 0.05, "min_pass_rate": 0.8},
    )
    assert any("invalid_output_rate" in issue for issue in issues)
    assert any("schema_fallback_rate" in issue for issue in issues)
    assert any("opinion pass_rate" in issue or "pass_rate" in issue for issue in issues)


def test_experiment_report_file_gate(tmp_path: Path) -> None:
    report = build_experiment_report(
        agent="opinion",
        prompt_version="v1",
        dataset=dataset_name("opinion"),
        rows=[
            {
                "agent": "opinion",
                "passed": True,
                "status": "SUCCEEDED",
                "output_mode": "json_schema",
            }
        ],
    )
    path = tmp_path / "experiment.json"
    path.write_text(__import__("json").dumps(report, ensure_ascii=False), encoding="utf-8")
    assert check_experiment_report(path, ROOT) == []
