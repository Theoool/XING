"""XING 桌面端工作流端到端冒烟：按真实顺序走一遍，逐段报告「通/断」。

不进 CI。用途是回答两个问题：
  1. 现在这套后端 + worker，一条内容能不能从资产走到初稿？
  2. 断在哪一段、断的原因是什么？

用法（项目根目录）：

    uv run python scripts/dev/smoke_flow.py                # 全流程，已有数据会复用
    uv run python scripts/dev/smoke_flow.py --fresh        # 强制重新导入 10 篇
    uv run python scripts/dev/smoke_flow.py --only index   # 只跑到索引

前置：api + db + redis 已起，且 **worker 必须在线**
（`docker compose --profile worker up -d`）。worker 不在线时所有异步步骤
只会停在 READY，脚本会直接退出而不是空等。
"""

from __future__ import annotations

import argparse
import sys
import time

import httpx

BASE = "http://localhost:8000/api/v1"
EMAIL = "designer@xing-demo.com"
PWD = "XingDemo2026"

ARTICLES = [
    ("内容资产化：为什么你的旧文章一直在贬值",
     "大多数团队把内容当消耗品。写完一篇，发出去，然后它就开始贬值——平台算法变了、链接失效了、观点过期了。"
     "真正的问题不是写得不够多，而是写出来的东西没有被结构化。一篇好文章里至少有三种可复用的东西："
     "一个判断、一组证据、一个可以被反复引用的框架。如果这些东西只存在于一个 3000 字的页面里，"
     "那么它只能被读一次。\n\n"
     "内容资产化的第一步是承认：文章是容器，资产是内容。一个十人内容团队一年产出约 240 篇长文，"
     "其中能被第二次引用的不到 8%。原因不是质量，而是检索成本——当你需要论证一个观点时，"
     "你找不到三个月前那篇文章里的那段话。把内容切成可检索的原子，成本是一次性的，收益是复利的。"),
    ("AI 写作的真实成本不在模型调用费",
     "很多团队在算 AI 写作的账时，只算了 token 成本。一篇 3000 字的文章，模型调用费可能不到两毛钱。"
     "但真实成本是：编辑读一遍要 20 分钟，发现三处事实错误要查证 15 分钟，语气不对要重写 30 分钟。"
     "加起来是 65 分钟人力，按每小时 150 元算，接近 160 元。\n\n"
     "所以优化方向不应该是「让模型更便宜」，而是「让返工更少」。返工的根源是模型不知道你的判断标准。"
     "如果你只给它一个标题，它只能写一篇平均水平的文章；如果你给它读者状态、核心命题、"
     "每一节要证明什么、哪些证据可以用，返工率会显著下降。这就是简报存在的意义。"),
    ("简报比初稿更重要",
     "写作中最贵的错误发生在动笔之前。选题错了，写得再好也没用；角度错了，证据再足也说服不了人。"
     "简报的作用是在花掉 3000 字之前，先把这几件事定下来："
     "读者现在相信什么、你要他改成相信什么、凭什么。\n\n"
     "一份合格的简报至少要回答五个问题：读者是谁、他已经知道什么、他卡在哪、你的核心命题是什么、"
     "每一节承担什么论证任务。缺任何一个，模型都会用平均答案填补，而平均答案就是没人愿意读的答案。"
     "实践中我们发现，花 15 分钟改简报，能省下 40 分钟的改稿。"),
    ("为什么热点和资产要取交集",
     "追热点是最容易做、也最容易白做的事。热点有流量，但流量不等于资产——一条追热点的内容，"
     "两周后就没有价值了。而只写自己熟悉的东西，又容易变成自说自话，没人关心。\n\n"
     "真正的机会在交集：一个正在被讨论的话题，恰好能用你独有的材料去回答。判断标准有三个："
     "这个话题的讨论里有没有一个明显的空白、你的资产里有没有能填这个空白的证据、"
     "填完之后这个判断能不能在半年后还成立。第三个标准最容易被忽略：只在当下成立的判断不是资产，是新闻。"),
    ("事实检查不是审稿，是给判断上保险",
     "AI 写的内容最容易出的问题不是语句不通，而是把一个似是而非的说法写得非常自信。"
     "读者不会逐条核查，但只要有一条被抓住，整篇的可信度就没了。\n\n"
     "事实检查要区分三种情况：有出处支持的、与出处冲突的、找不到出处的。第一种可以直接用，"
     "第二种必须改，第三种要么补证据，要么明确标成「我的判断」。把第三种伪装成第一种，"
     "是内容团队最常见的自欺。可操作的做法是：每一条带数字或具体事实的句子，都必须能指回一个可点击的来源。"),
    ("内容的复利来自变体，不是数量",
     "一篇长文写完后，大多数团队的做法是发出去就结束了。但同一份材料可以支撑五种形态："
     "长文、短帖、图文、口播稿、问答。这不是一稿多投的偷懒，而是让同一个判断在不同的注意力场景里被遇到。\n\n"
     "关键在于变体不是缩写。短帖要保留的是最反直觉的那个判断，口播稿要保留的是节奏和停顿，"
     "图文要保留的是可以被截图的那一句。如果只是把长文砍短，得到的是没有信息量的摘要。"
     "变体的成本应该接近零；如果做一条短帖要重新想一遍，说明母文没把可复用的判断显式标出来。"),
    ("观点地图：看见自己这几年在变什么",
     "写作者很少回看自己三年前的观点。但恰恰是这些变化，构成了最有价值的素材——"
     "因为你曾经相信的东西，正是你的读者现在相信的东西。\n\n"
     "把过去的内容按时间排开，标出反复出现的判断、后来被推翻的判断、以及一直在回避的问题，"
     "会得到一张观点地图。它的用处不是自我审视，而是找选题：「我为什么改主意了」几乎是最好的题目，"
     "因为你有完整的证据链，也有真实的转折。难点在于诚实：承认改过主意，反而增加可信度。"),
    ("冷启动：前十篇决定后面一百篇",
     "内容系统最难的是从零到一。没有资产，反推不出画像；没有画像，写出来的东西没有辨识度；"
     "没有辨识度，就不会有人愿意提供更多材料。这是一个死循环。\n\n"
     "打破它的方法很朴素：先手动导入十篇你写过的东西。不需要完美，不需要分类，"
     "只要是真实发布过的、你自己还认的就行。十篇足够让系统看出你的关注点、论证习惯、语言节奏。"
     "这十篇的作用不是训练模型，而是建立坐标系——之后每一篇新内容都会被放进这个坐标系里。"),
    ("别把 AI 当作者，把它当编辑",
     "把 AI 当作者，你会得到一篇结构完整、观点正确、毫无记忆点的文章。把它当编辑，"
     "你会得到一个会追问「这一节要证明什么」的对话者。\n\n"
     "区别在于谁承担判断。作者要决定写什么、为什么写、给谁写；编辑只负责让这些决定更清楚。"
     "如果你让 AI 决定写什么，它只能选最安全的答案，而最安全的答案通常是最无聊的。"
     "所以在流程设计上，人的位置应该在最前面：选题、简报、判断。"
     "AI 的位置在中间：展开、找证据、检查、变形。"),
    ("可托付的内容系统长什么样",
     "一个内容系统要能被托付，需要满足三个条件。第一，它记得你说过什么——不是存下来，"
     "而是能被检索和引用。第二，它知道你的标准——不是泛泛的「写得好」，而是具体的读者状态、"
     "论证要求、语气边界。第三，它敢说不知道——找不到证据时明确标出来，而不是编一个看起来合理的说法。\n\n"
     "这三条对应三种能力：结构化存储、画像与简报、事实检查。缺任何一个，系统都只能做「生成」，"
     "不能做「托付」。大多数工具停在第一条：能存能搜，但你每次用都要重新解释一遍背景。"),
]

KNOWLEDGE_MD = """# 内容资产化的三个判断

## 判断一：文章是容器，资产是内容

一篇 3000 字的长文里，真正可复用的只有三种东西：一个经过验证的判断、一组扎实的证据、
一个可反复引用的框架。如果它们只存在于这篇文章里，那么它们只能被读一次。
把内容切成可检索的原子，成本是一次性的，收益是复利的。

## 判断二：返工成本远高于生成成本

一篇 3000 字文章的模型调用费不到两毛钱，但编辑读一遍 20 分钟、查证事实 15 分钟、
语气不对重写 30 分钟，合计 65 分钟人力约 160 元。优化方向不是让模型更便宜，而是让返工更少。
返工的根源是模型不知道你的判断标准。

## 判断三：热点与资产取交集

追热点有流量但两周后失效，只写熟悉的东西又变成自说自话。真正的机会在交集：
一个正在被讨论的话题，恰好能用你独有的材料回答。判断标准是——讨论里有明显空白、
你有能填空白的证据、结论半年后仍成立。只在当下成立的判断不是资产，是新闻。
"""


class Flow:
    def __init__(self) -> None:
        self.c = httpx.Client(base_url=BASE, timeout=900.0)
        self.ws = ""
        self.report: list[tuple[str, str, str]] = []

    def mark(self, stage: str, ok: bool, detail: str = "") -> None:
        self.report.append((stage, "通" if ok else "断", detail))
        print(f"  [{'通' if ok else '断'}] {stage}" + (f" — {detail}" if detail else ""))

    def login(self) -> None:
        r = self.c.post("/auth/login", json={"email": EMAIL, "password": PWD})
        if r.status_code >= 300:
            raise SystemExit(f"登录失败 {r.status_code}: {r.text[:200]}")
        self.ws = r.json()["workspaces"][0]["id"]
        print(f"工作区 {r.json()['workspaces'][0]['name']} ({self.ws})")

    def w(self, path: str) -> str:
        return f"/workspaces/{self.ws}{path}"

    def wait(self, tid: str, timeout: int = 600, quiet: bool = True) -> dict:
        t0 = time.time()
        last = None
        while time.time() - t0 < timeout:
            t = self.c.get(self.w(f"/tasks/{tid}")).json()
            if t["status"] != last and not quiet:
                print(f"      {t['status']}")
            last = t["status"]
            if t["status"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
                return t
            time.sleep(2)
        return {
            "status": "TIMEOUT",
            "error": {"code": "CLIENT_TIMEOUT", "message": "客户端等待超时"},
        }

    def preflight(self) -> bool:
        print("\n[0] 前置检查")
        q = self.c.get(self.w("/queue/status"))
        if q.status_code >= 300:
            self.mark("队列状态可读", False, str(q.status_code))
            return False
        s = q.json()
        online = s.get("workers_online", 0)
        self.mark("worker 在线", online > 0,
                  f"{online} 个（不在线时所有异步步骤只会停在 READY）")
        return online > 0

    def assets(self, fresh: bool) -> list[dict]:
        print("\n[1] 资产入库")
        rows = self.c.get(self.w("/assets")).json()
        if fresh or len(rows) < 5:
            for title, text in ARTICLES:
                r = self.c.post(self.w("/assets/import"), json={
                    "title": title, "text": text, "asset_type": "NOTE",
                    "asset_kind": "SOURCE", "source_type": "PASTE",
                })
                if r.status_code >= 300:
                    print(f"      导入失败 {title[:16]}: {r.status_code}")
            rows = self.c.get(self.w("/assets")).json()
        self.mark("资产导入", len(rows) >= 5, f"{len(rows)} 篇")

        # reindex：导入接口不会自动触发，必须显式调
        need = [a for a in rows if a["status"] != "ARCHIVED"]
        tids = []
        for a in need:
            r = self.c.post(self.w(f"/assets/{a['id']}/reindex"))
            if r.status_code < 300:
                tids.append(r.json()["task_id"])
        ok = 0
        for tid in tids:
            if self.wait(tid, 300)["status"] == "SUCCEEDED":
                ok += 1
        self.mark("reindex（建 content_chunks）", ok == len(tids), f"{ok}/{len(tids)}")

        # 原子提取：mine_signals 的硬前置
        tids = []
        for a in need:
            r = self.c.post(self.w(f"/contents/{a['id']}/atoms/extract"))
            if r.status_code < 300:
                tids.append((a["title"][:14], r.json()["task_id"]))
        ok, atoms = 0, 0
        for _title, tid in tids:
            t = self.wait(tid, 400)
            if t["status"] == "SUCCEEDED":
                ok += 1
                out = t.get("output") or {}
                atoms += out.get("atoms", 0) or out.get("items", 0) or 0
        self.mark("extract_atoms（写 knowledge_items）", ok == len(tids),
                  f"{ok}/{len(tids)}，原子 {atoms}")
        return rows

    def retrieval(self) -> None:
        print("\n[2] 检索可用性")
        r = self.c.get(self.w("/knowledge/search"), params={"q": "返工成本与判断标准", "k": 5})
        if r.status_code >= 300:
            self.mark("知识库检索", False, f"HTTP {r.status_code}")
            return
        d = r.json()
        hits = d if isinstance(d, list) else d.get("hits", [])
        self.mark("知识库检索命中", len(hits) > 0, f"{len(hits)} 条")
        if not hits:
            print("      → 检索只读 knowledge_chunks；资产正文进的是 content_chunks，")
            print("        原子（knowledge_items.asset_id 为 NULL）不会被 embed_knowledge 处理。")
            print(
                "        唯一可跑通的是「知识库文件」通道：presign → PUT → commit → parse → embed。"
            )
            self.upload_knowledge()

    def upload_knowledge(self) -> None:
        data = KNOWLEDGE_MD.encode()
        r = self.c.post(self.w("/knowledge/assets/presign"), json={
            "filename": "内容资产化三个判断.md", "size_bytes": len(data), "mime": "text/markdown",
        })
        if r.status_code >= 300:
            self.mark("知识库上传 presign", False, f"HTTP {r.status_code}")
            return
        p = r.json()
        up = httpx.put(p["upload_url"], content=data, headers=p["headers"], timeout=120)
        if up.status_code >= 300:
            self.mark("知识库上传 PUT", False, f"HTTP {up.status_code}")
            return
        r = self.c.post(self.w(f"/knowledge/assets/{p['asset_id']}/commit"), json={})
        self.mark("知识库 commit（触发 parse→embed）", r.status_code < 300)
        time.sleep(12)
        r = self.c.get(self.w("/knowledge/search"), params={"q": "返工成本与判断标准", "k": 5})
        d = r.json() if r.status_code == 200 else {}
        hits = d if isinstance(d, list) else d.get("hits", [])
        self.mark("补传后检索命中", len(hits) > 0, f"{len(hits)} 条")

    def creative(self) -> str | None:
        print("\n[3] 创意链")
        r = self.c.post(self.w("/creative/sessions"), json={
            "goal": "写一篇讲清楚内容资产化为什么比多写更重要的长文，面向内容团队负责人",
            "audience": "内容团队负责人 / 独立创作者",
            "format": "长文", "constraints": {},
            "source_scope": {"mode": "ALL", "ids": []},
        })
        if r.status_code >= 300:
            self.mark("建创作会话", False, f"{r.status_code} {r.text[:120]}")
            return None
        sid = r.json()["id"]
        self.mark("建创作会话", True, sid[:8])

        r = self.c.post(self.w(f"/creative/sessions/{sid}/mine"))
        if r.status_code >= 300:
            self.mark("mine_signals", False, f"{r.status_code} {r.text[:160]}")
            return sid
        t = self.wait(r.json()["task_id"], 400)
        err = (t.get("error") or {}).get("code", "")
        self.mark("mine_signals", t["status"] == "SUCCEEDED",
                  f"{t['status']} {err}".strip())
        if t["status"] != "SUCCEEDED":
            return sid

        sig = self.c.get(self.w(f"/creative/sessions/{sid}/signals")).json()
        self.mark("信号产出", len(sig) > 0, f"{len(sig)} 条")

        r = self.c.post(self.w(f"/creative/sessions/{sid}/ideas/generate"))
        if r.status_code >= 300:
            self.mark("generate_ideas", False, f"{r.status_code}")
            return sid
        t = self.wait(r.json()["task_id"], 500)
        self.mark("generate_ideas", t["status"] == "SUCCEEDED", t["status"])
        ideas = self.c.get(self.w(f"/creative/sessions/{sid}/ideas")).json()
        self.mark("创意产出", len(ideas) > 0, f"{len(ideas)} 条")
        return sid

    def draft(self, sid: str | None) -> None:
        print("\n[4] 简报 → 初稿 → 事实检查")
        if not sid:
            self.mark("简报/初稿", False, "无会话")
            return
        ideas = self.c.get(self.w(f"/creative/sessions/{sid}/ideas")).json()
        if not ideas:
            self.mark("简报/初稿", False, "无创意")
            return
        iid = ideas[0]["id"]
        r = self.c.post(self.w(f"/creative/ideas/{iid}/select"))
        if r.status_code >= 300:
            self.mark("采纳创意", False, f"{r.status_code}")
            return
        self.mark("采纳创意", True, ideas[0]["title"][:24])

        r = self.c.post(self.w(f"/creative/ideas/{iid}/brief?content_type=ARTICLE"))
        if r.status_code >= 300:
            self.mark("生成简报", False, f"{r.status_code} {r.text[:140]}")
            return
        b = self.c.get(self.w(f"/creative/ideas/{iid}/brief")).json()
        doc = b.get("brief") or {}
        self.mark("生成简报", bool(doc.get("thesis")),
                  f"v{b.get('version')}，{len(doc.get('outline') or [])} 节")

        # content_id 由初稿任务回填，首次返回是 None —— 必须轮询
        content_id = b.get("content_id")
        if not content_id:
            for _ in range(40):
                time.sleep(3)
                b = self.c.get(self.w(f"/creative/ideas/{iid}/brief")).json()
                content_id = b.get("content_id")
                if content_id:
                    break
        self.mark("初稿 content_id 回填", bool(content_id),
                  (content_id or "超时未回填")[:8])
        if not content_id:
            return

        a = self.c.get(self.w(f"/assets/{content_id}")).json()
        body = (a.get("current_version") or {}).get("body") or ""
        chars = len(body.replace(" ", "").replace("\n", ""))
        self.mark("初稿成文", chars > 800, f"{chars} 字")

        import re
        cites = sorted(set(re.findall(r"\[(\d+)\]", body)))
        self.mark("正文含引用标记", len(cites) > 0,
                  f"{len(cites)} 个" if cites else "无引用（检索为空时必然如此）")

        fc = self.c.get(self.w(f"/assets/{content_id}/fact-check"))
        items = fc.json() if fc.status_code == 200 else []
        items = items if isinstance(items, list) else items.get("items", [])
        self.mark("事实检查条目", len(items) > 0,
                  f"{len(items)} 条" if items else "0 条（review_content 只在话题七环里触发）")

    def summary(self) -> int:
        print("\n" + "=" * 60)
        print("阶段结果")
        print("=" * 60)
        for stage, st, detail in self.report:
            print(f"  {st}  {stage:34} {detail}")
        broken = [r for r in self.report if r[1] == "断"]
        print(f"\n{len(self.report) - len(broken)}/{len(self.report)} 段通过")
        return 0 if not broken else 1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true", help="强制重新导入 10 篇资产")
    ap.add_argument("--only", choices=["preflight", "index", "retrieval", "creative", "draft"])
    args = ap.parse_args()

    f = Flow()
    f.login()
    if not f.preflight():
        print("\nworker 不在线，后续异步步骤无法推进。先执行：")
        print("    docker compose --profile worker up -d")
        sys.exit(2)

    stage = args.only
    if stage in (None, "index"):
        f.assets(args.fresh)
    if stage in (None, "retrieval"):
        f.retrieval()
    sid = None
    if stage in (None, "creative", "draft"):
        sid = f.creative()
    if stage in (None, "draft"):
        f.draft(sid)
    sys.exit(f.summary())


if __name__ == "__main__":
    main()
