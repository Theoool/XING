"""知识库接口。

上传是两段式：``presign`` 拿直传 URL → 浏览器 PUT → ``commit`` 收尾。
少一段都不行：没有 presign，字节要过 API；没有 commit，服务端不知道
「用户说传完了」，也就没法算 sha256 去重、没法排解析任务。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from xing.api.deps import CurrentUserId, KnowledgeWrite, WorkspaceCtx, WorkspaceDb
from xing.core.errors import ApiError
from xing.knowledge.parser import ParseFailed
from xing.retrieval import service as retrieval
from xing.schemas.knowledge import (
    AssetCommitOut,
    AssetOut,
    AssetPresign,
    AssetPresignOut,
    BulkArchive,
    BulkArchiveOut,
    ItemBrief,
    ItemKind,
    ItemLibrary,
    ItemOut,
    ItemTopicRef,
    ItemUpdate,
    KnowledgeTemplateCreate,
    KnowledgeTemplateOut,
    KnowledgeTemplateUpdate,
    SearchHit,
    UrlImport,
    UsageSummary,
)
from xing.services import knowledge_service, query_record_service, topic_knowledge_service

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


@router.post(
    "/assets/{asset_id}/cancel",
    status_code=204,
    summary="取消上传",
    description="取消尚未提交的 presign 占位行，并清理可能已上传的对象。",
)
async def cancel_asset_upload(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb, _perm: KnowledgeWrite
) -> Response:
    await knowledge_service.cancel_upload(
        session, workspace_id=workspace_id, asset_id=asset_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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


@router.get(
    "/templates",
    response_model=list[KnowledgeTemplateOut],
    summary="结构模板列表",
)
async def list_templates(
    workspace_id: UUID,
    session: WorkspaceDb,
    kind: str | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[KnowledgeTemplateOut]:
    return await knowledge_service.list_templates(
        session, workspace_id=workspace_id, kind=kind, status=status, limit=limit
    )


@router.post(
    "/templates",
    response_model=KnowledgeTemplateOut,
    status_code=201,
    summary="新建结构模板",
)
async def create_template(
    workspace_id: UUID,
    payload: KnowledgeTemplateCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: KnowledgeWrite,
) -> KnowledgeTemplateOut:
    return await knowledge_service.create_template(
        session, workspace_id=workspace_id, payload=payload, user_id=user_id
    )


@router.patch(
    "/templates/{template_id}",
    response_model=KnowledgeTemplateOut,
    summary="更新结构模板",
)
async def update_template(
    workspace_id: UUID,
    template_id: UUID,
    payload: KnowledgeTemplateUpdate,
    session: WorkspaceDb,
    _perm: KnowledgeWrite,
) -> KnowledgeTemplateOut:
    return await knowledge_service.update_template(
        session, workspace_id=workspace_id, template_id=template_id, payload=payload
    )


@router.delete("/templates/{template_id}", status_code=204, summary="删除结构模板")
async def delete_template(
    workspace_id: UUID, template_id: UUID, session: WorkspaceDb, _perm: KnowledgeWrite
) -> Response:
    await knowledge_service.delete_template(
        session, workspace_id=workspace_id, template_id=template_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/templates/{template_id}/use",
    response_model=KnowledgeTemplateOut,
    summary="记一次模板使用",
)
async def use_template(
    workspace_id: UUID, template_id: UUID, session: WorkspaceDb, _perm: KnowledgeWrite
) -> KnowledgeTemplateOut:
    return await knowledge_service.use_template(
        session, workspace_id=workspace_id, template_id=template_id
    )


@router.get("/items", response_model=list[ItemBrief], summary="知识条目列表")
async def list_items(
    workspace_id: UUID,
    session: WorkspaceDb,
    kind: ItemKind | None = None,
    library: ItemLibrary | None = None,
    pillar_id: UUID | None = None,
    unarchived: bool = False,
    confirmed: bool | None = None,
    asset_id: UUID | None = None,
    #: 一次最多 500 条。真实库现在 213 条，200 的上限会让「总数 213」和
    #: 「列表只看到 200」同时出现 —— 少的那 13 条没有任何入口能找到。
    #: 真正的解是游标分页（P1 待做），在那之前先把天花板抬到能装下一个人的全部素材。
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[ItemBrief]:
    return await knowledge_service.list_items(
        session,
        workspace_id=workspace_id,
        kind=kind,
        library=library,
        pillar_id=pillar_id,
        unarchived=unarchived,
        confirmed=confirmed,
        asset_id=asset_id,
        limit=limit,
    )


@router.get(
    "/usage",
    response_model=UsageSummary,
    summary="知识调用报表",
    description=(
        "回答「存的东西有没有被用」。`eligible` 是分母（入库满 stale_days 天且已归栏目），"
        "`used_eligible` 是分子（有过 INJECTED 或 CITED）。`eligible = 0` 时前端应显示"
        "「暂无数据」而不是 0% —— 那代表素材还没进入可评估状态，不代表一条没被用过。"
    ),
)
async def usage_summary(
    workspace_id: UUID,
    session: WorkspaceDb,
    stale_days: Annotated[int, Query(ge=1, le=365)] = 30,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> UsageSummary:
    return await knowledge_service.usage_summary(
        session,
        workspace_id=workspace_id,
        stale_days=stale_days,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/items/bulk-archive",
    response_model=BulkArchiveOut,
    summary="批量归栏目 / 换分区",
    description="只改 library 与 pillar_id，不碰正文。一次最多 200 条。",
)
async def bulk_archive(
    workspace_id: UUID,
    payload: BulkArchive,
    session: WorkspaceDb,
    _perm: KnowledgeWrite,
) -> BulkArchiveOut:
    return await knowledge_service.bulk_archive(
        session, workspace_id=workspace_id, payload=payload
    )


@router.get("/items/{item_id}", response_model=ItemOut, summary="知识条目详情")
async def get_item(workspace_id: UUID, item_id: UUID, session: WorkspaceDb) -> ItemOut:
    return await knowledge_service.get_item(session, workspace_id=workspace_id, item_id=item_id)


@router.get(
    "/items/{item_id}/topics",
    response_model=list[ItemTopicRef],
    summary="这条知识被哪些选题引用",
    description="反查连接层：给定原子，回答「它支撑谁、被谁否掉」。",
)
async def list_item_topics(
    workspace_id: UUID,
    item_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ItemTopicRef]:
    return await topic_knowledge_service.list_topics_for_item(
        session, workspace_id=workspace_id, item_id=item_id, limit=limit
    )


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
