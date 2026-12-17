#!/usr/bin/env python
"""Check desktop API calls against the live FastAPI OpenAPI schema.

This is intentionally a *contract smoke test*, not a TypeScript parser:
it looks for ``http.get/post/...`` and ``downloadRequest`` template literals,
normalizes workspace prefixes and interpolation, then compares method+path.

Unknown calls fail the command. Backend operations with no frontend caller are
reported as warnings, excluding dev/health/meta and provider-specific OAuth
paths that are opened by the Electron main process rather than this client.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from xing.main import create_app  # noqa: E402

SPEC = create_app().openapi()
METHODS = ("get", "post", "put", "patch", "delete")

CALL_RE = re.compile(
    r"http\.(get|post|patch|put|delete|upload)\s*(?:<[^;()]*?>)?\s*\(\s*([`'\"])(.*?)\2",
    re.S,
)
DOWNLOAD_RE = re.compile(r"downloadRequest\s*\(\s*([`'\"])(.*?)\1", re.S)


def normalize(path: str) -> str:
    path = re.sub(r"\$\{ws\([^}]+\)\}", "/workspaces/{workspace_id}", path)
    path = re.sub(r"\$\{(?:qs|query|suffix|force|reason|params)[\s\S]*$", "", path)
    path = re.sub(r"\$\{[^}]*\}", "{}", path)
    path = path.split("?")[0]
    if path.startswith(("/workspaces", "/auth", "/invites", "/dev", "/hotlist", "/me")):
        path = "/api/v1" + path
    if path.endswith("/"):
        path = path[:-1]
    return re.sub(r"\{[^}]+\}", "{}", path)


def backend_index() -> dict[tuple[str, str], tuple[str, str, str]]:
    index: dict[tuple[str, str], tuple[str, str, str]] = {}
    for path, operations in SPEC.get("paths", {}).items():
        for method, operation in operations.items():
            if method not in METHODS:
                continue
            key = (method.upper(), re.sub(r"\{[^}]+\}", "{}", path))
            index[key] = (
                path,
                operation.get("summary", ""),
                (operation.get("tags") or ["?"])[0],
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
        path = normalize(raw)
        candidates = [path]
        # OAuth provider paths are produced by the Electron main process.
        if "oauth/github/" in path:
            candidates.append(path.replace("oauth/github/", "oauth/{}/"))
        # Token is concatenated in account.ts: '/invites/' + token + '/accept'.
        if raw.startswith("/invites/"):
            candidates.append("/api/v1/invites/{}/accept")
        # Decision approve/reject is a ternary in the template literal.
        if "${approve ? 'approve' : 'reject'}" in raw:
            base = raw.split("${approve ? 'approve' : 'reject'}")[0]
            candidates.extend([normalize(base + "approve"), normalize(base + "reject")])
        match = next(
            (
                (method, item)
                for item in candidates
                if (method, re.sub(r"\{[^}]+\}", "{}", item)) in backend
            ),
            None,
        )
        if match is None:
            unknown.append((method, raw, file, line))
        else:
            used.add((match[0], re.sub(r"\{[^}]+\}", "{}", match[1])))

    if unknown:
        print("Unknown frontend API calls:")
        for method, raw, file, line in unknown:
            print(f"  {method:6} {raw}  ({file}:{line})")
        return 1

    ignored_tags = {"dev", "health", "meta", "auth"}
    unused = [
        (method, path, summary, tag)
        for (method, norm), (path, summary, tag) in backend.items()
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
