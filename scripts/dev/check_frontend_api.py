#!/usr/bin/env python
"""Check desktop API calls and their TypeScript shapes against FastAPI OpenAPI.

Two layers are enforced:

1. Every ``http.*`` / ``downloadRequest`` call must resolve to a real method+path.
2. The TypeScript compiler extracts each call's explicit response generic and JSON
   request-body type; the OpenAPI response/request schema is then compared field by
   field (type, nullability, enum and nested object structure).

The frontend may declare a subset of response fields, but every declared field must
exist and match. Request bodies must cover backend-required fields. Calls without
an explicit generic are reported as unchecked rather than guessed.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from frontend_contract_lib import (  # noqa: E402
    build_view,
    check_shape,
    request_schema,
    response_schema,
)

from xing.main import create_app  # noqa: E402

SPEC = create_app().openapi()
METHODS = ("get", "post", "put", "patch", "delete")

CALL_RE = re.compile(
    r"http\.(get|post|patch|put|delete|upload)\s*(?:<[^;()]*?>)?\s*\(\s*([`'\"])(.*?)\2",
    re.S,
)
DOWNLOAD_RE = re.compile(r"downloadRequest\s*\(\s*([`'\"])(.*?)\1", re.S)


def normalize(path: str) -> str:
    path = path.strip()
    if len(path) >= 2 and path[0] in {"'", '"', "`"} and path[-1] == path[0]:
        path = path[1:-1]
    path = re.sub(r"\$\{ws\([^}]+\)\}", "/workspaces/{workspace_id}", path)
    path = re.sub(r"\$\{(?:qs|query|suffix|force|reason|params)[\s\S]*$", "", path)
    path = re.sub(r"\$\{[^}]*\}", "{}", path)
    path = path.split("?")[0]
    if path.startswith(("/workspaces", "/auth", "/invites", "/dev", "/hotlist", "/me")):
        path = "/api/v1" + path
    if path.endswith("/"):
        path = path[:-1]
    return re.sub(r"\{[^}]+\}", "{}", path)


def backend_index() -> dict[tuple[str, str], tuple[str, str, str, dict]]:
    index: dict[tuple[str, str], tuple[str, str, str, dict]] = {}
    for path, operations in SPEC.get("paths", {}).items():
        for method, operation in operations.items():
            if method not in METHODS:
                continue
            key = (method.upper(), re.sub(r"\{[^}]+\}", "{}", path))
            index[key] = (
                path,
                operation.get("summary", ""),
                (operation.get("tags") or ["?"])[0],
                operation,
            )
    return index


def frontend_calls() -> tuple[list[tuple[str, str, str, int]], int]:
    calls: list[tuple[str, str, str, int]] = []
    files = sorted(
        set((ROOT / "desktop/src").rglob("*.ts")) | set((ROOT / "desktop/src").rglob("*.vue"))
    )
    for file in files:
        text = file.read_text(encoding="utf-8")
        rel = str(file.relative_to(ROOT))
        for match in CALL_RE.finditer(text):
            method = match.group(1).upper()
            method = "POST" if method == "UPLOAD" else method
            line = text.count("\n", 0, match.start()) + 1
            calls.append((method, match.group(3), rel, line))
        for match in DOWNLOAD_RE.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            calls.append(("GET", match.group(2), rel, line))
    return calls, len(files)


def _candidate_paths(method: str, raw: str, backend: dict[tuple[str, str], object]):
    path = normalize(raw)
    candidates = [path]
    if "oauth/github/" in path:
        candidates.append(path.replace("oauth/github/", "oauth/{}/"))
    if raw.startswith("/invites/") or raw.startswith(("'/invites/'", '"/invites/"', "`/invites/")):
        candidates.append("/api/v1/invites/{}/accept")
    if "${approve ? 'approve' : 'reject'}" in raw:
        base = raw.split("${approve ? 'approve' : 'reject'}")[0]
        candidates.extend([normalize(base + "approve"), normalize(base + "reject")])
    for item in candidates:
        key = (method, re.sub(r"\{[^}]+\}", "{}", item))
        if key in backend:
            return key
    return None


def load_typescript_contracts() -> tuple[list[dict], str | None]:
    script = ROOT / "desktop" / "scripts" / "extract-api-contracts.cjs"
    try:
        run = subprocess.run(
            ["node", str(script)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except FileNotFoundError:
        return [], "找不到 node，无法运行 TypeScript 结构契约检查（桌面端构建需要 Node）"
    if run.returncode != 0:
        return [], f"TypeScript 结构提取失败: {run.stderr.strip()[:1000]}"
    try:
        return json.loads(run.stdout).get("records", []), None
    except ValueError as exc:
        return [], f"TypeScript 结构提取返回非法 JSON: {exc}"


def _check_contracts(
    backend: dict[tuple[str, str], tuple[str, str, str, dict]],
    records: list[dict],
) -> tuple[list[str], int, int, int]:
    errors: list[str] = []
    response_checked = 0
    request_checked = 0
    unchecked = 0
    response_cache: dict[tuple[str, str], object] = {}
    request_cache: dict[tuple[str, str], object] = {}
    for record in records:
        method = str(record.get("method") or "").upper()
        raw = str(record.get("raw") or "")
        key = _candidate_paths(method, raw, backend)
        if key is None:
            continue
        operation = backend[key][3]
        file = str(record.get("file") or "?")
        line = record.get("line") or 0
        response = record.get("response")
        if isinstance(response, dict):
            schema = response_schema(SPEC, operation)
            if schema is not None:
                view = response_cache.get(key)
                if view is None:
                    view = build_view(SPEC, schema)
                    response_cache[key] = view
                local: list[str] = []
                check_shape(response, view, path="$", request=False, errors=local)
                errors.extend(f"{file}:{line} response {msg}" for msg in local)
                response_checked += 1
        request = record.get("request")
        if isinstance(request, dict):
            schema = request_schema(operation)
            if schema is not None:
                view = request_cache.get(key)
                if view is None:
                    view = build_view(SPEC, schema)
                    request_cache[key] = view
                local = []
                check_shape(request, view, path="$", request=True, errors=local)
                errors.extend(f"{file}:{line} request {msg}" for msg in local)
                request_checked += 1
        if not isinstance(response, dict) and not isinstance(request, dict):
            unchecked += 1
    return errors, response_checked, request_checked, unchecked


def main() -> int:
    backend = backend_index()
    unknown: list[tuple[str, str, str, int]] = []
    used: set[tuple[str, str]] = set()
    calls, file_count = frontend_calls()
    print(
        f"Scanned {file_count} frontend files ({len(calls)} raw API calls) "
        "under desktop/src (host working tree)."
    )
    for method, raw, file, line in calls:
        key = _candidate_paths(method, raw, backend)
        if key is None:
            unknown.append((method, raw, file, line))
        else:
            used.add(key)
    if unknown:
        print("Unknown frontend API calls:")
        for method, raw, file, line in unknown:
            print(f"  {method:6} {raw}  ({file}:{line})")
        return 1

    records, extract_error = load_typescript_contracts()
    if extract_error:
        print(extract_error, file=sys.stderr)
        return 1
    contract_errors, response_checked, request_checked, unchecked = _check_contracts(
        backend, records
    )
    if contract_errors:
        print(f"Frontend/OpenAPI structure mismatches ({len(contract_errors)}):")
        for message in contract_errors[:200]:
            print(f"  {message}")
        if len(contract_errors) > 200:
            print(f"  ... 另有 {len(contract_errors) - 200} 条")
        return 1
    print(
        "Structure check OK: "
        f"{response_checked} response shapes, {request_checked} request bodies, "
        f"{unchecked} calls without a static typed shape."
    )

    ignored_tags = {"dev", "health", "meta", "auth"}
    unused = [
        (method, path, summary, tag)
        for (method, norm), (path, summary, tag, _operation) in backend.items()
        if (method, norm) not in used and tag not in ignored_tags
    ]
    if unused:
        print(f"Backend operations without a frontend caller (informational, {len(unused)}):")
        for method, path, summary, tag in sorted(unused, key=lambda item: (item[3], item[1])):
            print(f"  [{tag}] {method:6} {path}  {summary}")
    else:
        print("All non-internal backend operations have a frontend caller.")
    print("Frontend API contract OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
