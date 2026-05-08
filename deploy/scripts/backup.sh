#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# backup.sh – резервна копія БД Agency Bot
#
# Додай до cron (щоденно о 03:00):
#   0 3 * * * root /var/www/agency_bot/deploy/scripts/backup.sh >> /var/log/agency_bot/backup.log 2>&1
# ──────────────────────────────────────────────────────────────────────────────
set -euo pipefail

BACKUP_DIR="/var/backups/agency_bot"
DB_NAME="agency_bot"
DB_USER="agency"
KEEP_DAYS=14   # зберігати резервні копії N днів

mkdir -p "$BACKUP_DIR"

TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="$BACKUP_DIR/${DB_NAME}_${TIMESTAMP}.sql.gz"

echo "[$(date +%T)] Creating backup: $BACKUP_FILE"
sudo -u postgres pg_dump "$DB_NAME" | gzip > "$BACKUP_FILE"

# Видалити старі резервні копії
find "$BACKUP_DIR" -name "*.sql.gz" -mtime "+$KEEP_DAYS" -delete

echo "[$(date +%T)] Backup done. Size: $(du -sh "$BACKUP_FILE" | cut -f1)"
echo "[$(date +%T)] Backups in $BACKUP_DIR:"
ls -lh "$BACKUP_DIR"
