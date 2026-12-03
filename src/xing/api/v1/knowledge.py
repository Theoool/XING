"""知识库接口。

上传是两段式：``presign`` 拿直传 URL → 浏览器 PUT → ``commit`` 收尾。
少一段都不行：没有 presign，字节要过 API；没有 commit，服务端不知道
「用户说传完了」，也就没法算 sha256 去重、没法排解析任务。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from xing.api.deps import KnowledgeWrite, WorkspaceCtx, WorkspaceDb
from xing.core.errors import ApiError
from xing.knowledge.parser import ParseFailed
from xing.retrieval import service as retrieval
from xing.schemas.knowledge import (
    AssetCommitOut,
    AssetOut,
    AssetPresign,
    AssetPresignOut,
    ItemBrief,
    ItemKind,
    ItemOut,
    ItemUpdate,
    SearchHit,
    UrlImport,
)
from xing.services import knowledge_service, query_record_service

router = APIRouter(prefix="/workspaces/{workspace_id}/knowledge", tags=["knowledge"])


@router.post(
    "/assets/presign",
    response_model=AssetPresignOut,
    status_code=201,
    summary="申请上传位",
    description="返回预签名 PUT URL；浏览器直接上传到对象存储，字节不经过 API。",
)
async def presign_asset(
    workspace_id: UUID,
    payload: AssetPresign,
    session: WorkspaceDb,
    _perm: KnowledgeWrite,
) -> AssetPresignOut:
    return await knowledge_service.presign(session, workspace_id=workspace_id, payload=payload)


@router.post(
    "/assets/{asset_id}/commit",
    response_model=AssetCommitOut,
    summary="提交上传",
    description=(
        "核对对象存在与大小、服务端计算 sha256、排解析任务。"
        "同一个文件第二次提交返回既有资产（duplicate=true），不会重复解析。"
    ),
)
async def commit_asset(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb, _perm: KnowledgeWrite
) -> AssetCommitOut:
    return await knowledge_service.commit(session, workspace_id=workspace_id, asset_id=asset_id)


@router.get("/assets", response_model=list[AssetOut], summary="文件列表")
async def list_assets(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AssetOut]:
    return await knowledge_service.list_assets(session, workspace_id=workspace_id, limit=limit)


@router.delete(
    "/assets/{asset_id}",
    status_code=204,
    summary="删除文件",
    description="连带删除它解析出的条目与切片；对象存储里的字节一并清掉。",
)
async def delete_asset(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb, _perm: KnowledgeWrite
) -> Response:
    await knowledge_service.delete_asset(session, workspace_id=workspace_id, asset_id=asset_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/url",
    response_model=AssetOut,
    status_code=201,
    summary="从网页导入",
    description="抓取正文存为资产，与上传文件走同一条解析链路。",
)
async def import_url(
    workspace_id: UUID, payload: UrlImport, session: WorkspaceDb, _perm: KnowledgeWrite
) -> AssetOut:
    try:
        return await knowledge_service.import_url(
            session, workspace_id=workspace_id, payload=payload
        )
    except ParseFailed as exc:
        # 抓不到、内网地址、没有正文 —— 都是「这个链接不行」，不是服务器坏了。
        raise ApiError(422, "IMPORT_FAILED", str(exc)) from exc


@router.get(
    "/search",
    response_model=list[SearchHit],
    summary="检索知识库",
    description=(
        "向量与全文两路各取 40 条候选，用 RRF 融合后返回。"
        "每条结果带 hit_path：VEC 表示只有语义命中，FTS 表示只有关键词命中，"
        "BOTH 表示两路都命中。"
    ),
)
async def search_knowledge(
    workspace_id: UUID,
    session: WorkspaceDb,
    ctx: WorkspaceCtx,
    q: Annotated[str, Query(min_length=1, max_length=500, description="查询文本")],
    k: Annotated[int, Query(ge=1, le=50, description="返回条数")] = 8,
    kinds: Annotated[
        list[ItemKind] | None,
        Query(description="只在这些条目类型里找；不传表示不限"),
    ] = None,
    min_score: Annotated[
        float | None,
        Query(ge=0, description="RRF 分数下限。两路都命中约 0.033，单路第一约 0.016"),
    ] = None,
) -> list[SearchHit]:
    timer = query_record_service.Timer()
    hits = await retrieval.search(
        session,
        workspace_id=workspace_id,
        query=q,
        k=k,
        kinds=[str(kind) for kind in kinds] if kinds else None,
        min_score=min_score,
    )

    # 检索接口是「查询」最纯粹的形态：没有会话、没有后续动作，问完就走。
    # 也正因为如此，它是唯一能干净反映「用户到底在问什么」的入口 —— 不留痕
    # 就永远不知道重复率有多高（V1 的判据依赖这条数据）。
    #
    # GET 上写库看着别扭，但这是查询台账，不是业务状态：它记的是「刚刚发生了
    # 一次查询」，与响应同时成立。写在响应之前、与读同一个事务，才不会出现
    # 「返回了结果但没记账」。
    scope = query_record_service.scope_of("WORKSPACE")
    snapshot = await query_record_service.capture_snapshot(
        session, workspace_id=workspace_id, scope=scope
    )
    await query_record_service.record(
        session,
        workspace_id=workspace_id,
        origin_type=query_record_service.ORIGIN_SEARCH,
        actor_id=ctx.user_id,
        intent_text=q,
        scope=scope,
        plan={
            "arms": ["VEC", "FTS"],
            "k": k,
            "kinds": [str(kind) for kind in kinds] if kinds else None,
            "min_score": min_score,
            # 知识库这一路是「同一张表两种臂」，不是跨源融合
            "cross_source_fusion": False,
        },
        hits=[
            query_record_service.hit_entry(
                rank=index + 1,
                chunk_id=hit.chunk_id,
                source_type="KNOWLEDGE",
                source_id=hit.item_id,
                score=hit.score,
                hit_path=hit.hit_path,
            )
            for index, hit in enumerate(hits)
        ],
        snapshot=snapshot,
        latency_ms=timer.ms,
    )
    # workspace_db 不自动提交：不在这里 commit，记录会随会话关闭一起丢掉。
    await session.commit()

    return hits


@router.get("/items", response_model=list[ItemBrief], summary="知识条目列表")
async def list_items(
    workspace_id: UUID,
    session: WorkspaceDb,
    kind: ItemKind | None = None,
    confirmed: bool | None = None,
    asset_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ItemBrief]:
    return await knowledge_service.list_items(
        session,
        workspace_id=workspace_id,
        kind=kind,
        confirmed=confirmed,
        asset_id=asset_id,
        limit=limit,
    )


@router.get("/items/{item_id}", response_model=ItemOut, summary="知识条目详情")
async def get_item(workspace_id: UUID, item_id: UUID, session: WorkspaceDb) -> ItemOut:
    return await knowledge_service.get_item(session, workspace_id=workspace_id, item_id=item_id)


@router.patch(
    "/items/{item_id}",
    response_model=ItemOut,
    summary="校订知识条目",
    description="确认、改类型、改可见性。确认只能由人发起，且不可撤回。",
)
async def update_item(
    workspace_id: UUID,
    item_id: UUID,
    payload: ItemUpdate,
    session: WorkspaceDb,
    _perm: KnowledgeWrite,
) -> ItemOut:
    return await knowledge_service.update_item(
        session, workspace_id=workspace_id, item_id=item_id, payload=payload
    )
