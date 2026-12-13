#!/usr/bin/env bash
# 全量备份：数据库 dump + 每个 workspace 的导出 ZIP（含 atoms / 原件 / 关系）。
# 用法：XING_TOKEN=<登录 token> ./scripts/backup.sh
set -euo pipefail

STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="backups/${STAMP}"
API_BASE_URL="${API_BASE_URL:-http://localhost:8000}"
POSTGRES_USER="${POSTGRES_USER:-xing}"
POSTGRES_DB="${POSTGRES_DB:-xing}"

mkdir -p "${OUT}"

echo "==> pg_dump -> ${OUT}/db.sql"
docker compose exec -T db pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" > "${OUT}/db.sql"

if [[ -z "${XING_TOKEN:-}" ]]; then
  echo "!! 未设置 XING_TOKEN，跳过 workspace 导出 ZIP（数据库 dump 已完成）" >&2
  exit 0
fi

echo "==> workspace export zips"
while read -r ws; do
  [[ -z "${ws}" ]] && continue
  echo "    - ${ws}"
  curl -fsS -H "Authorization: Bearer ${XING_TOKEN}" \
    "${API_BASE_URL}/api/v1/workspaces/${ws}/assets/export" \
    -o "${OUT}/workspace-${ws}.zip"
done < <(docker compose exec -T db psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -tA -c "select id from workspaces order by created_at")

echo "==> done: ${OUT}"
