#!/usr/bin/env bash
# TMS 数据库每日备份脚本（建议 cron: 0 3 * * * /opt/tms/deploy/backup.sh）
set -euo pipefail

CONTAINER="${TMS_DB_CONTAINER:-tms-postgres}"
BACKUP_DIR="${TMS_BACKUP_DIR:-/opt/tms/backups}"
KEEP_DAYS="${TMS_BACKUP_KEEP_DAYS:-7}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
FILE="$BACKUP_DIR/tms_$STAMP.sql.gz"

docker exec "$CONTAINER" pg_dump -U tms -d tms --no-owner | gzip > "$FILE"
echo "[backup] created $FILE"

# 清理超过保留天数的备份
find "$BACKUP_DIR" -name "tms_*.sql.gz" -mtime "+$KEEP_DAYS" -delete
echo "[backup] cleaned backups older than $KEEP_DAYS days"