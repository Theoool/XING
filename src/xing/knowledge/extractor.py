"""原子提取：一篇内容 → 若干条带原文引用的判断单元。

## 什么是原子

不是摘要，不是金句，也不是章节标题。一条原子是**一个可以被后续创作单独引用
的判断**：一个立场（OPINION）、一个可验证的事实（KNOWLEDGE）、一个具体案例
（CASE），或作者亲历的事（EXPERIENCE）。

后面的信号挖掘（W3）只做组合与对比，不再读原文。所以原子抽漏了，信号就一定
漏；原子抽歪了，后面所有创意都跟着歪。这一步的质量上限就是整个洞察引擎的上限。

## 唯一的硬门槛：quote 必须是原文子串

模型很擅长「总结得像那么回事」，也很擅长把没说过的话说得像引用。所以这里
不相信模型的自觉，只相信一条机检：

    quote 去掉空白后，必须是当前版本正文去掉空白后的子串

不满足就丢弃并计数（``discarded``），**不做「尽力修正」**。修一次就会引入一个
模型没写、人也没说过的新句子，而它此后会被当作原文引用。

去空白而不是逐字节比对：PDF 与网页转来的正文里，同一个句子常被换行切成几段。
把换行当成伪造，等于把真引文也一起丢掉。去空白只抹掉空白字符，不改变文字
顺序，所以「拼凑」仍然会被拦住。

## 为什么先调模型、再开事务

删旧原子 + 插新原子必须在同一个事务里（否则中途失败会留下半个原子集）。但模型
调用要几秒到几十秒，把它包进事务会长时间占着连接、挡住租约续期（见
``worker/context.py`` 的说明）。所以顺序是：**先调模型并校验，再开一个只做写入
的短事务**。模型失败时旧原子原样保留 —— 这比「先删后调」安全得多。

## 幂等

同一篇内容重复提取，结果必须一致。做法是先删该内容的全部原子再插入：

- 按内容而不是按版本删：改稿后旧版本的原子已经没有对应正文，留着只会在信号
  挖掘里和新原子重复。原子是派生数据，可随时从不可变版本重算。
- 删除放在写事务里，所以「提取失败」不会留下空表。

契约见 ``docs/PRD.md`` F1-09、F2-10；来源字段见 ``0024_atoms_source_asset``。
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.llm import task_runtime as runtime
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentVersion
from xing.models.knowledge import KnowledgeAsset, KnowledgeItem
from xing.models.runtime import LlmPurpose
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

TASK_TYPE = "extract_atoms"
AGENT_NAME = "atom_extractor"

#: 一次提取的成本上限。一篇文章一次调用，几千 token，正常花费在分级钱以内；
#: 上限的作用是「配置错了不会烧穿一个工作区的账」，不是日常预算。
MAX_COST = Decimal("0.5")

#: 送进模型的正文上限。更长的文章先只抽前半段，并在返回值里标 ``truncated``——
#: 静默截断会让人以为「后半段没有值得抽的东西」，那是个查不出来的错。
MAX_INPUT_CHARS = 12_000

#: 一次最多保留多少条。超过就截断并计数：一篇文章真正的判断很少超过十条，
#: 多出来的多半是同一句话的不同说法。
MAX_ATOMS = 20

#: 导入的长文档比一篇文章长得多：允许最多 200 条原子，超出只留 DOCUMENT。
MAX_ATOMS_PER_ASSET = 200
#: 抽完原子后重排索引。与 parse 阶段的 embed 用不同 dedup_key，
#: 否则先跑完的那条会把「带原子的重索引」当成重复任务吞掉。
_PRIORITY = 10

#: 引文最短长度（去空白后）。没有这个下限，``"AI"``、``"效率"`` 这类词到处都能
#: 命中，机检会退化成「几乎不拦」。6 是中文里「一个能独立成意的短语」的下限：
#: 短于它的片段无法判断是不是在说同一件事，长了又会把正常的短句引文拦掉。
MIN_QUOTE_CHARS = 6

#: 模型压缩后的陈述上限。
MAX_STATEMENT_CHARS = 120

#: 抽出来的原子不是满分事实：引文过了机检，但「这句话是不是这个意思」还要人认。
#: 满分（1.0）留给 ``confirmed_by_user``。
ATOM_CONFIDENCE = Decimal("0.8")

AtomKind = Literal["OPINION", "KNOWLEDGE", "CASE", "EXPERIENCE"]


class Atom(BaseModel):
    """模型输出的一条原子。``quote`` 是待验证的候选，不是已接受的事实。"""

    kind: AtomKind
    #: 压缩后的陈述。可以转述，但不能引入原文没有的信息。
    statement: str = Field(min_length=1, max_length=MAX_STATEMENT_CHARS * 2)
    #: 原文片段。机检通过才入库。
    quote: str = Field(min_length=1, max_length=1000)


class AtomBatch(BaseModel):
    atoms: list[Atom] = Field(default_factory=list)


#: 给 StubProvider 合成确定性响应用（见 ``agents/schemas.py`` 的约定）。
#: 与 ``AtomBatch`` 漂移由 ``tests/test_atoms_extract.py`` 的契约用例发现。
ATOMS_SHAPE = {
    "atoms": [
        {"kind": "enum:OPINION|KNOWLEDGE|CASE|EXPERIENCE", "statement": "str", "quote": "str"}
    ]
}

SYSTEM_PROMPT = """你在做「原子提取」：从作者自己写的文章里，找出可复用的最小判断单元。

一条原子是以下四种之一：
- OPINION：作者的判断、主张、反常识结论
- KNOWLEDGE：可验证的事实、数据、机制解释
- CASE：具体的人/公司/项目/事件，以及它的结果
- EXPERIENCE：作者亲身做过、亲历过的事

规则，按重要性排序：
1. 只从原文抽。不补全、不推论、不把两处文字合并成一句。
2. 每条必须带 quote，且 quote 必须是原文里**连续的一段**，逐字照抄。不要改标点、
   不要省略中间的字、不要用自己的话重写。quote 至少 6 个字，且要能独立成意。
3. statement 是你对这条的压缩陈述，60 字以内。可以转述，但不能引入原文没有的信息。
4. 跳过：过渡句、口号、没有信息量的判断（例如「AI 很重要」）、纯修辞。
5. 抽 3 到 12 条。宁少勿多 —— 一条站不住的原子会污染后面所有的信号。

只输出 JSON，形如：
{"atoms": [{"kind": "OPINION", "statement": "...", "quote": "..."}]}
不要 Markdown 代码块，不要任何解释。"""


def _squash(text: str) -> str:
    """去掉所有空白。只用于比对，不用于存储。"""
    return re.sub(r"\s+", "", text)


def verify_atoms(
    body: str, atoms: list[Atom], *, max_atoms: int = MAX_ATOMS
) -> tuple[list[Atom], int, int]:
    """机检 + 去重 + 截断。返回 (保留, 丢弃数, 因超上限截断数)。

    丢弃的三种情况都算 ``discarded``：引文不在原文、引文太短、与前一条重复。
    分开计数没有意义 —— 对使用者来说它们都是「模型给了但不能用」。
    """
    haystack = _squash(body)
    kept: list[Atom] = []
    seen_quote: set[str] = set()
    seen_statement: set[tuple[str, str]] = set()
    discarded = 0

    for atom in atoms:
        quote = _squash(atom.quote)
        statement = " ".join(atom.statement.split())
        key = (atom.kind, _squash(statement))

        if len(quote) < MIN_QUOTE_CHARS or quote not in haystack:
            discarded += 1
            continue
        if quote in seen_quote or key in seen_statement:
            discarded += 1
            continue
        if len(statement) > MAX_STATEMENT_CHARS:
            # 超长陈述通常是模型把一整段塞了进来 —— 那不是原子。
            discarded += 1
            continue

        seen_quote.add(quote)
        seen_statement.add(key)
        kept.append(Atom(kind=atom.kind, statement=statement, quote=atom.quote.strip()))

    over_cap = max(0, len(kept) - max_atoms)
    return kept[:max_atoms], discarded, over_cap


async def _load_source(content_id: UUID, workspace_id: UUID) -> tuple[str, int, str]:
    """取当前版本的正文。没有正文就没有可抽的东西，直接终态。"""
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(Content.title, Content.current_version_number, ContentVersion.body)
                .join(
                    ContentVersion,
                    (ContentVersion.content_id == Content.id)
                    & (ContentVersion.version_number == Content.current_version_number),
                )
                .where(
                    Content.id == content_id,
                    Content.workspace_id == workspace_id,
                    Content.deleted_at.is_(None),
                )
            )
        ).first()

    if row is None:
        raise NonRetryableError(
            "这篇内容还没有正文版本，先写点什么再提取", code="CONTENT_EMPTY"
        )
    title, version, body = row
    if not (body or "").strip():
        raise NonRetryableError("正文为空，没有可提取的内容", code="CONTENT_EMPTY")
    return str(title or ""), int(version), str(body)


async def _store(
    *,
    workspace_id: UUID,
    content_id: UUID,
    version: int,
    run_id: UUID,
    atoms: list[Atom],
    discarded: int,
    over_cap: int,
    truncated: bool,
) -> None:
    """一个短事务：删旧原子 → 插新原子 → 记事件。

    事件与原子同事务：分开写就会出现「事件说抽了 5 条、库里只有 3 条」的账，
    而这种账一旦对不上，就再也没人信它。
    """
    async with WorkerSession() as session:
        await session.execute(
            delete(KnowledgeItem).where(KnowledgeItem.source_asset_id == content_id)
        )
        session.add_all(
            [
                KnowledgeItem(
                    workspace_id=workspace_id,
                    source_asset_id=content_id,
                    source_version_number=version,
                    extraction_run_id=run_id,
                    kind=atom.kind,
                    body=atom.statement,
                    evidence_quote=atom.quote,
                    confidence=ATOM_CONFIDENCE,
                    origin="CONTENT",
                )
                for atom in atoms
            ]
        )
        session.add(
            AssetEvent(
                workspace_id=workspace_id,
                content_id=content_id,
                event_type="ATOM_EXTRACTED",
                payload={
                    "count": len(atoms),
                    "discarded": discarded,
                    "over_cap": over_cap,
                    "version": version,
                    "truncated": truncated,
                    "run_id": str(run_id),
                },
            )
        )
        await session.commit()


async def _load_asset_source(
    asset_id: UUID, workspace_id: UUID
) -> tuple[str, str | None, str, str | None]:
    """取导入资产里那条 DOCUMENT 的原文。返回 (filename, title, body, source_grade)。"""
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(
                    KnowledgeAsset.filename,
                    KnowledgeItem.title,
                    KnowledgeItem.body,
                    KnowledgeItem.source_grade,
                )
                .join(KnowledgeItem, KnowledgeItem.asset_id == KnowledgeAsset.id)
                .where(
                    KnowledgeAsset.id == asset_id,
                    KnowledgeAsset.workspace_id == workspace_id,
                    KnowledgeItem.granularity == "DOCUMENT",
                )
                .order_by(KnowledgeItem.created_at, KnowledgeItem.id)
            )
        ).first()
    if row is None:
        raise NonRetryableError(
            "这份资产没有 DOCUMENT 原文，无法抽原子", code="DOCUMENT_MISSING"
        )
    filename, title, body, source_grade = row
    return str(filename or ""), title, str(body or ""), source_grade


async def _store_asset_atoms(
    *,
    workspace_id: UUID,
    asset_id: UUID,
    run_id: UUID,
    atoms: list[Atom],
    discarded: int,
    over_cap: int,
    truncated: bool,
    source_grade: str | None,
) -> None:
    """删旧 ATOM → 写新 ATOM。DOCUMENT 原文永远保留。"""
    async with WorkerSession() as session:
        await session.execute(
            delete(KnowledgeItem).where(
                KnowledgeItem.asset_id == asset_id,
                KnowledgeItem.granularity == "ATOM",
            )
        )
        session.add_all(
            [
                KnowledgeItem(
                    workspace_id=workspace_id,
                    asset_id=asset_id,
                    extraction_run_id=run_id,
                    kind=atom.kind,
                    body=atom.statement,
                    evidence_quote=atom.quote,
                    confidence=ATOM_CONFIDENCE,
                    # 导入资料还没人归类：原子也先进 INBOX，等人决定它该去
                    # 素材库 / 观点库 / 事实库。
                    library="INBOX",
                    granularity="ATOM",
                    origin="UPLOAD",
                    source_grade=source_grade,
                )
                for atom in atoms
            ]
        )
        await session.commit()
    log.info(
        "knowledge.asset_atoms_stored",
        asset_id=str(asset_id),
        count=len(atoms),
        discarded=discarded,
        over_cap=over_cap,
        truncated=truncated,
    )




async def _extract_asset_atoms(task: TaskContext, asset_id: UUID) -> dict[str, Any]:
    filename, title, body, source_grade = await _load_asset_source(
        asset_id, task.workspace_id
    )
    if not body.strip():
        raise NonRetryableError("导入资料正文为空，没有可提取的内容", code="CONTENT_EMPTY")

    truncated = len(body) > MAX_INPUT_CHARS
    excerpt = body[:MAX_INPUT_CHARS]
    display = str(title or filename or asset_id)

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"提取导入资料原子：{display[:80]}（asset）",
            task_id=task.id,
            attempt=task.attempt,
            max_cost=MAX_COST,
            max_steps=2,
        )
    )

    try:
        step_no = await runtime.begin_step(run_id)
        batch = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.EXTRACT,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=(
                f"标题：{display}\n\n导入资料正文"
                f"{f'（前 {MAX_INPUT_CHARS} 字）' if truncated else ''}：\n{excerpt}"
            ),
            schema=AtomBatch,
            shape=ATOMS_SHAPE,
            max_output_tokens=3000,
        )
        kept, discarded, over_cap = verify_atoms(
            body, batch.atoms, max_atoms=MAX_ATOMS_PER_ASSET
        )

        await _store_asset_atoms(
            workspace_id=task.workspace_id,
            asset_id=asset_id,
            run_id=run_id,
            atoms=kept,
            discarded=discarded,
            over_cap=over_cap,
            truncated=truncated,
            source_grade=source_grade,
        )
        await runtime.finish_run(
            run_id,
            output={
                "asset_id": str(asset_id),
                "count": len(kept),
                "discarded": discarded,
                "over_cap": over_cap,
                "truncated": truncated,
            },
        )
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise

    log.info(
        "knowledge.asset_atoms_extracted",
        asset_id=str(asset_id),
        count=len(kept),
        discarded=discarded,
        over_cap=over_cap,
        truncated=truncated,
    )
    return {
        "asset_id": str(asset_id),
        "count": len(kept),
        "discarded": discarded,
        "over_cap": over_cap,
        "truncated": truncated,
    }


@handler(TASK_TYPE)
async def extract_atoms(task: TaskContext) -> dict[str, Any]:
    raw_asset = task.input.get("asset_id")
    if raw_asset:
        try:
            asset_id = UUID(str(raw_asset))
        except ValueError as exc:
            raise NonRetryableError("asset_id 不是 UUID", code="INVALID_INPUT") from exc
        return await _extract_asset_atoms(task, asset_id)

    raw_id = task.input.get("content_id")
    if not raw_id:
        raise NonRetryableError("extract_atoms 需要 input.content_id", code="INVALID_INPUT")
    content_id = UUID(str(raw_id))

    title, version, body = await _load_source(content_id, task.workspace_id)
    truncated = len(body) > MAX_INPUT_CHARS
    excerpt = body[:MAX_INPUT_CHARS]

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"提取原子：{title[:80] or content_id}（v{version}）",
            task_id=task.id,
            attempt=task.attempt,
            max_cost=MAX_COST,
            max_steps=2,
        )
    )

    try:
        step_no = await runtime.begin_step(run_id)
        batch = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.EXTRACT,
            step_no=step_no,
            system=SYSTEM_PROMPT,
            prompt=(
                f"标题：{title}\n\n正文（第 {version} 版"
                f"{f'，前 {MAX_INPUT_CHARS} 字' if truncated else ''}）：\n{excerpt}"
            ),
            schema=AtomBatch,
            shape=ATOMS_SHAPE,
            max_output_tokens=3000,
        )
        kept, discarded, over_cap = verify_atoms(body, batch.atoms)

        await _store(
            workspace_id=task.workspace_id,
            content_id=content_id,
            version=version,
            run_id=run_id,
            atoms=kept,
            discarded=discarded,
            over_cap=over_cap,
            truncated=truncated,
        )
        await runtime.finish_run(
            run_id,
            output={
                "content_id": str(content_id),
                "version": version,
                "count": len(kept),
                "discarded": discarded,
                "over_cap": over_cap,
                "truncated": truncated,
            },
        )
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise

    log.info(
        "knowledge.atoms_extracted",
        content_id=str(content_id),
        version=version,
        count=len(kept),
        discarded=discarded,
        over_cap=over_cap,
        truncated=truncated,
    )
    return {
        "content_id": str(content_id),
        "version": version,
        "count": len(kept),
        "discarded": discarded,
        "over_cap": over_cap,
        "truncated": truncated,
    }
