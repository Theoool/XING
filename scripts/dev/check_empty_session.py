"""空工作区新建创作会话时，后端到底做了什么。

分三种「没有资产」的场景，逐一实测，记录每一步的状态码、任务数、模型调用数：

  A. 全新工作区，0 篇资产          —— 用户真的什么都没导入
  B. 有资产，但一篇原子都没提取    —— 导入了但没走提取
  C. 有资产、有原子，但范围选空    —— 界面上勾了 0 篇

A 和 C 的差别在于：C 在前端根本表达不出来（未勾选会自动取前 20 篇），
所以只能直接打接口来验证。

用法：uv run python scripts/dev/check_empty_session.py
"""

from __future__ import annotations

import contextlib
import sys
import time
import uuid

import httpx

BASE = "http://localhost:8000/api/v1"


class Api:
    """会话走 HttpOnly Cookie，客户端保持住 cookie 就行，不传 Bearer。"""

    def __init__(self, email: str, password: str) -> None:
        self.c = httpx.Client(base_url=BASE, timeout=30.0, follow_redirects=True)
        self.email = email
        self.password = password
        self.ws = ""

    def register(self) -> None:
        r = self.c.post(
            "/auth/register",
            json={"email": self.email, "password": self.password, "display_name": "空会话实验"},
        )
        if r.status_code not in (200, 201, 409):
            raise SystemExit(f"register {r.status_code} {r.text[:300]}")
        r = self.c.post("/auth/login", json={"email": self.email, "password": self.password})
        if r.status_code >= 300:
            raise SystemExit(f"login {r.status_code} {r.text[:300]}")
        self.ws = r.json()["workspaces"][0]["id"]

    def call(self, method: str, path: str, **kw) -> httpx.Response:
        return self.c.request(method, f"/workspaces/{self.ws}{path}", **kw)

    def tasks(self) -> list[dict]:
        r = self.call("GET", "/tasks")
        return r.json() if r.status_code == 200 else []


def show(label: str, r: httpx.Response, keys: list[str] | None = None) -> dict:
    ok = r.status_code < 300
    body = {}
    with contextlib.suppress(Exception):
        body = r.json()
    detail = ""
    if isinstance(body, dict):
        err = body.get("error")
        err_code = err.get("code") if isinstance(err, dict) else None
        code = body.get("code") or err_code
        msg = body.get("message") or body.get("detail") or ""
        if code or msg:
            detail = f"  {code or ''} {str(msg)[:90]}"
        if keys:
            detail += "  " + " ".join(f"{k}={body.get(k)}" for k in keys if k in body)
    print(f"  {'通' if ok else '阻'} {r.status_code:3}  {label}{detail}")
    return body


def wait_task(api: Api, task_id: str, timeout: float = 120.0) -> dict:
    started = time.time()
    last: dict = {}
    while time.time() - started < timeout:
        r = api.call("GET", f"/tasks/{task_id}")
        if r.status_code == 200:
            last = r.json()
            if last.get("status") in ("SUCCEEDED", "FAILED", "CANCELLED"):
                return last
        time.sleep(1.5)
    return last


def scenario_a() -> None:
    print("\n=== A. 全新工作区，0 篇资产 ===")
    api = Api(f"empty-{uuid.uuid4().hex[:8]}@xing-demo.com", "EmptyCase2026")
    api.register()
    print(f"  新工作区 {api.ws}")

    assets = api.call("GET", "/assets").json()
    print(f"  资产数 = {len(assets)}   任务数 = {len(api.tasks())}")

    preview = api.call("POST", "/creative/scope/preview", json={"mode": "ALL", "ids": []})
    show("scope/preview (mode=ALL)", preview, ["count"])

    r = api.call(
        "POST",
        "/creative/sessions",
        json={"goal": "写一篇关于内容资产化的文章", "audience": "产品负责人", "format": "长文",
              "source_scope": {"mode": "ALL", "ids": []}},
    )
    sess = show("创建会话 (mode=ALL)", r, ["id", "status", "resolved_count"])
    sid = sess.get("id")

    if sid:
        mine = api.call("POST", f"/creative/sessions/{sid}/mine")
        show("挖掘信号 mine", mine, ["task_id", "dedup_key"])
        show("出题 ideas/generate", api.call("POST", f"/creative/sessions/{sid}/ideas/generate"))
        show("查看会话", api.call("GET", f"/creative/sessions/{sid}"), ["status", "signal_count"])
        show("列创意", api.call("GET", f"/creative/sessions/{sid}/ideas"))

    print(f"  → 之后任务总数 = {len(api.tasks())}")
    return api


def scenario_b() -> None:
    print("\n=== B. 有资产，但没提取原子 ===")
    api = Api(f"noatom-{uuid.uuid4().hex[:8]}@xing-demo.com", "NoAtom2026")
    api.register()

    for i in range(2):
        r = api.call(
            "POST",
            "/assets/import",
            json={"title": f"未提取样本 {i+1}",
                  "text": "内容资产化指的是把文章里的判断、证据、框架提取成可复用的单元。"
                          "返工成本远高于生成成本，这是内容团队最常忽略的账。"
                          "热点与资产要取交集，只在当下成立的判断不是资产，是新闻。",
                  "asset_type": "NOTE", "asset_kind": "SOURCE", "source_type": "PASTE"},
        )
        if r.status_code >= 300:
            print(f"  导入失败 {r.status_code} {r.text[:150]}")
    print(f"  资产数 = {len(api.call('GET', '/assets').json())}")

    r = api.call(
        "POST",
        "/creative/sessions",
        json={"goal": "写一篇关于内容资产化的文章", "audience": "产品负责人", "format": "长文",
              "source_scope": {"mode": "ALL", "ids": []}},
    )
    sess = show("创建会话 (mode=ALL)", r, ["id", "resolved_count"])
    sid = sess.get("id")
    if not sid:
        return

    r = api.call("POST", f"/creative/sessions/{sid}/mine")
    ref = show("挖掘信号 mine", r, ["task_id"])
    if ref.get("task_id"):
        t = wait_task(api, ref["task_id"])
        err = t.get("error") or {}
        code = err.get("code") if isinstance(err, dict) else err
        print(f"      任务 {t.get('status')}  code={code}  retry={t.get('retry_count')}")
    show("会话状态", api.call("GET", f"/creative/sessions/{sid}"), ["status", "signal_count"])
    show("出题 ideas/generate", api.call("POST", f"/creative/sessions/{sid}/ideas/generate"))


def scenario_c() -> None:
    print("\n=== C. 直接传空 ASSET 范围 ===")
    api = Api(f"emptyscope-{uuid.uuid4().hex[:8]}@xing-demo.com", "EmptyScope2026")
    api.register()
    show("创建会话 (mode=ASSET, ids=[])", api.call(
        "POST", "/creative/sessions",
        json={"goal": "空范围", "audience": "产品负责人", "format": "长文",
              "source_scope": {"mode": "ASSET", "ids": []}},
    ))
    show("创建会话 (mode=COLLECTION, ids=[])", api.call(
        "POST", "/creative/sessions",
        json={"goal": "空范围", "audience": "产品负责人", "format": "长文",
              "source_scope": {"mode": "COLLECTION", "ids": []}},
    ))


def main() -> int:
    try:
        httpx.get(f"{BASE}/auth/me", timeout=3)
    except Exception as exc:
        print(f"后端不可达：{exc}")
        return 1
    scenario_a()
    scenario_b()
    scenario_c()
    print("\n完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
