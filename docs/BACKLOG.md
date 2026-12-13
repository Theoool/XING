# 未作事项

> 本文件只记录尚未实现的事项摘要，不展开完整方案。  
> 更新时间：2026-12-13

## P1

### RSS 数据保留与时间窗口

- **现状**：`external_events` 目前全量保留，约 2,000 条/天；当前 18,787 行，表 34 MB、索引 105 MB，其中 `idx_external_events_search` 约 76 MB，且现有事件查询未使用 `search_vector`。
- **提案**：热库只保留最近 7 天；7 天以上归档到 MinIO / Parquet，主库只留每日统计与故事摘要。
- **不能裸删**：`lead_verdicts`、`topic_events`、`opinion_stances`、`claim_evidence`、`evidence_spans` 等外键是 `CASCADE`，直接删事件会丢选题证据。
- **保护范围**：被选题、调研、观点、证据链引用的事件，以及 `SAVED / RESEARCHING / TOPIC` 的线索，必须保留或转入 `pinned_events`。
- **下一步**：先归档 → 分批清理 → 数据量上来后按周分区并 `DETACH PARTITION`。
- **状态**：未实现，仅有方案。
