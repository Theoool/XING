"""Architecture boundary gate with an explicit, ratcheting baseline.

The repository already has a documented dependency direction, but for a long
time it was only prose.  This checker turns the important parts into a CI gate:

* API does not reach into models/db or pure domain packages;
* services do not import API or worker (services may drive xing.graphs);
* pure domain packages do not import services/db/SQLAlchemy/FastAPI;
* graphs do not import worker/API;
* models and core do not depend upward on services/API/worker;
* normal source code does not call session.commit(); the session context owns the
  transaction.  ``commit_phase()`` is only allowed in a tiny, reviewed allowlist
  of flows that must release a transaction before external I/O.

Existing violations live in ``architecture_baseline.json``.  They are visible
debt; the gate fails when the set grows.  Run with ``--update-baseline`` only
when intentionally burning debt down or after a reviewed migration.
"""

from __future__ import annotations

import argparse
import ast
import json
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = ROOT / "src"
XING_ROOT = SRC_ROOT / "xing"
BASELINE_PATH = Path(__file__).with_name("architecture_baseline.json")

PURE_DOMAINS = {
    "cache",
    "content",
    "context",
    "creative",
    "digest",
    "editorial",
    "evals",
    "factcheck",
    "hotlist",
    "imports",
    "insights",
    "knowledge",
    "llm",
    "media",
    "memory",
    "prompts",
    "recipes",
    "retrieval",
    "rss",
    "search",
    "sources",
    "storage",
    "style",
    "topics",
    "viral",
}

# Only these files may deliberately end a transaction before external I/O.
COMMIT_PHASE_ALLOWLIST = {
    "services/agent_service.py",
    "services/ask_service.py",
    "services/auth_service.py",
    "services/author_service.py",
    "services/conversation_service.py",
    "worker/runner.py",
}

# layer -> forbidden import prefixes
FORBIDDEN_IMPORTS: dict[str, tuple[str, ...]] = {
    "api": (
        "sqlalchemy",
        "xing.db",
        "xing.models",
        "xing.graphs",
        "xing.worker",
        "xing.content",
        "xing.editorial",
        "xing.hotlist",
        "xing.knowledge",
        "xing.retrieval",
        "xing.rss",
        "xing.style",
        "xing.llm",
    ),
    # services 与 graphs 是同一编排层的双向关系：services 负责「事务 + ORM + 事务性编排」
    # 并驱动 LangGraph 图运行（agent/ask/conversation/lead）；graphs 是纯编排层，
    # 不开 DB 会话，节点通过 services 读写数据。两者都不得 import api / worker。
    "services": ("xing.api", "xing.worker"),
    "domain": ("sqlalchemy", "fastapi", "xing.db", "xing.services", "xing.api"),
    "graphs": ("xing.api", "xing.worker"),
    "models": ("xing.services", "xing.api", "xing.worker"),
    "core": ("xing.services", "xing.api", "xing.worker"),
    "worker": ("xing.api",),
}


def _layer_for(rel: Path) -> str | None:
    parts = rel.parts
    if not parts or parts[0] == "__init__.py":
        return None
    top = parts[0]
    if top in {"api", "services", "graphs", "models", "core", "worker"}:
        return top
    if top in PURE_DOMAINS:
        return "domain"
    return None


def _module_names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module:
        return [node.module]
    return []


def _matches(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")


def _import_violations(path: Path, rel: Path, layer: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    forbidden = FORBIDDEN_IMPORTS.get(layer, ())
    out: set[str] = set()
    for node in ast.walk(tree):
        for module in _module_names(node):
            if any(_matches(module, prefix) for prefix in forbidden):
                out.add(f"{rel.as_posix()}::{layer}::{module}")
    return out


def _transaction_violations(path: Path, rel: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    out: set[str] = set()
    rel_s = rel.as_posix()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        attr = node.func.attr
        if attr == "commit" and not node.args and not node.keywords:
            if rel_s != "db/transaction.py":
                out.add(f"{rel_s}::transaction::raw_commit")
        elif (
            attr == "rollback"
            and not node.args
            and not node.keywords
            and rel_s.startswith("services/")
        ):
            # A service must not roll back a caller-owned transaction; use a
            # savepoint for an expected conflict or let the exception propagate.
            out.add(f"{rel_s}::transaction::raw_rollback")
        elif attr == "commit_phase" and rel_s not in COMMIT_PHASE_ALLOWLIST:
            out.add(f"{rel_s}::transaction::commit_phase_outside_allowlist")
    return out


def collect_violations(xing_root: Path = XING_ROOT) -> list[str]:
    violations: set[str] = set()
    for path in sorted(xing_root.rglob("*.py")):
        rel = path.relative_to(xing_root)
        layer = _layer_for(rel)
        if layer is not None:
            violations |= _import_violations(path, rel, layer)
        violations |= _transaction_violations(path, rel)
    return sorted(violations)


def load_baseline(path: Path = BASELINE_PATH) -> set[str]:
    if not path.exists():
        return set()
    payload = json.loads(path.read_text(encoding="utf-8"))
    return set(payload.get("violations", []))


def write_baseline(violations: Iterable[str], path: Path = BASELINE_PATH) -> None:
    payload = {"version": 1, "violations": sorted(set(violations))}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args()

    current = set(collect_violations())
    if args.update_baseline:
        write_baseline(current)
        print(f"Wrote {len(current)} baseline violations to {BASELINE_PATH.relative_to(ROOT)}")
        return 0

    baseline = load_baseline()
    new = sorted(current - baseline)
    resolved = sorted(baseline - current)
    if resolved:
        print(f"Architecture debt reduced: {len(resolved)} baseline entries are now clean.")
    if new:
        print(f"Architecture boundary violations grew by {len(new)}:")
        for item in new:
            print(f"  + {item}")
        print(
            "Fix the import or explicitly migrate the baseline in a reviewed change; "
            "do not add new violations."
        )
        return 1

    print(
        f"Architecture boundary gate OK: {len(current)} known violations, "
        "0 new violations."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
