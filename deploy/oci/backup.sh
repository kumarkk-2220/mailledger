#!/usr/bin/env bash
# Nightly encrypted Postgres backup -> OCI Object Storage (S3-compatible, 20 GB Always Free).
#
# One-time setup:
#   age-keygen -o ~/mailledger-backup.key        # keep this file OFF the server (password manager)
#   export AGE_RECIPIENT=$(grep -o 'age1.*' ~/mailledger-backup.key)   # public key -> put in crontab line
#   rclone config   # new remote "oci", type "s3", provider "Other",
#                   # endpoint https://<namespace>.compat.objectstorage.<region>.oraclecloud.com,
#                   # keys from OCI console -> User settings -> Customer secret keys
#   crontab -e:
#     30 2 * * * AGE_RECIPIENT=age1... RCLONE_DEST=oci:mailledger-backups /path/to/repo/deploy/oci/backup.sh >> /var/log/mailledger-backup.log 2>&1
set -euo pipefail
: "${AGE_RECIPIENT:?set AGE_RECIPIENT (age public key)}"
RCLONE_DEST="${RCLONE_DEST:-}"
KEEP_DAYS="${KEEP_DAYS:-14}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT_DIR="$REPO/backups"
mkdir -p "$OUT_DIR"
cd "$REPO"
set -a; source .env; set +a

STAMP="$(date +%Y%m%d-%H%M%S)"
FILE="$OUT_DIR/mailledger-$STAMP.dump.age"
docker compose exec -T postgres pg_dump -U "${POSTGRES_USER:-mailledger}" -d "${POSTGRES_DB:-mailledger}" -Fc \
  | age -r "$AGE_RECIPIENT" > "$FILE"
echo "$(date -Is) wrote $FILE ($(du -h "$FILE" | cut -f1))"

find "$OUT_DIR" -name 'mailledger-*.dump.age' -mtime +"$KEEP_DAYS" -delete
if [[ -n "$RCLONE_DEST" ]]; then
  rclone copy "$FILE" "$RCLONE_DEST/"
  rclone delete --min-age "${KEEP_DAYS}d" "$RCLONE_DEST/"
  echo "$(date -Is) uploaded to $RCLONE_DEST"
fi
