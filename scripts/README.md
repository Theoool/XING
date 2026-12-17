# scripts

只放**命令入口**，不放库代码。所有脚本都在仓库根目录执行。

| 目录 | 用途 | 脚本 |
|---|---|---|
| `db/` | 回填与数据修复，默认可重跑 | `backfill_chunks.py` 补建检索切片；`backfill_event_embeddings.py` 回填事件语义向量（标题+摘要，只补 NULL）；`backfill_event_full_text.py` 回填事件全文；`backfill_pillars.py` 按来源稿件归栏目；`repair_ip_profile_labels.py` 修身份标签 |
| `eval/` | 离线评测与实验，不进 CI | `audit_semantic_fidelity.py` 语义保真度审计；`eval_intent_router.py` 意图路由对比；`eval_run.py` / `eval_report.py` 金标跑分与汇总；`eval_recommendations.py` 按线索实际去向评测推荐排序（P@k / nDCG / 漏斗）；`gepa_voice.py` 文风规则挖掘 |
| `dev/` | 本地联调与工具 | `check_frontend_api.py` 前端调用与结构契约 vs OpenAPI（宿主机运行）；`check_migration_safety.py` 检查新迁移是否兼容滚动升级；`check_empty_session.py` 空会话探测；`generate_api_doc.py` 生成/`--check` 校验 `docs/API.md`（宿主机运行）；`lazy_fetch_spike.py` 按需抓取基准；`run_topic_chain.py` 全链路手动验证；`smoke_flow.py` 桌面端工作流冒烟 |

根目录保留：

- `app_role.sql` / `worker_role.sql`：数据库角色与授权（RLS 前提，由 `dev.sh approle` 等消费）；
- `backup.sh`：数据库备份。

约定见 [`docs/PROJECT_LAYOUT.md`](../docs/PROJECT_LAYOUT.md) §4。
