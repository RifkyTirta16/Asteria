#!/usr/bin/env bash
set -euo pipefail
umask 077

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-./data/pg_backups}"
KEEP_COUNT="${KEEP_COUNT:-14}"
PG_USER="${PG_USER:-asteria}"
PG_DB="${PG_DB:-asteria}"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/asteria-pg-${STAMP}.dump"
TMP_FILE="${OUT_FILE}.tmp"

cleanup() {
  rm -f "$TMP_FILE"
}
trap cleanup EXIT

docker compose -f "$COMPOSE_FILE" exec -T postgres \
  pg_dump -U "$PG_USER" -d "$PG_DB" -Fc > "$TMP_FILE"

if [ ! -s "$TMP_FILE" ]; then
  echo "BACKUP_FAILED: empty dump archive" >&2
  exit 1
fi

docker compose -f "$COMPOSE_FILE" exec -T postgres \
  pg_restore --list < "$TMP_FILE" >/dev/null

mv "$TMP_FILE" "$OUT_FILE"
chmod 600 "$OUT_FILE"

# Rotate old backups keeping only the newest KEEP_COUNT archives.
ls -1t "${BACKUP_DIR}"/asteria-pg-*.dump 2>/dev/null \
  | tail -n "+$((KEEP_COUNT + 1))" \
  | xargs -r rm -f --

echo "PG_BACKUP_OK: $(basename "$OUT_FILE") (keep=${KEEP_COUNT})"
