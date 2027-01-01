#!/usr/bin/env bash
set -euo pipefail
umask 077

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-./data/pg_backups}"
KEEP_COUNT="${KEEP_COUNT:-14}"
PG_USER="${PG_USER:-asteria}"
PG_DB="${PG_DB:-asteria}"

if [[ ! "$KEEP_COUNT" =~ ^[1-9][0-9]{0,8}$ ]]; then
  echo "BACKUP_FAILED: KEEP_COUNT must be a positive decimal integer (1-9 digits)" >&2
  exit 2
fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/asteria-pg-${STAMP}.dump"
TMP_FILE="$(mktemp "${OUT_FILE}.tmp.XXXXXXXX")"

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

# Publish atomically. Never overwrite a concurrent dump with the same timestamp.
ln -- "$TMP_FILE" "$OUT_FILE"
chmod 600 "$OUT_FILE"

# Only rotate our own UTC-stamped files. Preserve paths containing whitespace.
export LC_ALL=C
archives=()
for file in "$BACKUP_DIR"/asteria-pg-*.dump; do
  [[ -f "$file" && ! -L "$file" ]] || continue
  [[ "${file##*/}" =~ ^asteria-pg-[0-9]{8}T[0-9]{6}Z\.dump$ ]] || continue
  [[ "$file" < "$OUT_FILE" ]] && archives+=("$file")
done
for ((i=0; i<=${#archives[@]}-KEEP_COUNT; i++)); do
  rm -f -- "${archives[i]}"
done

echo "PG_BACKUP_OK: $(basename "$OUT_FILE") (keep=${KEEP_COUNT})"
