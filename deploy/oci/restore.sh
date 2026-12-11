#!/usr/bin/env bash
# Restore a backup made by backup.sh.   bash deploy/oci/restore.sh backups/mailledger-XXXX.dump.age ~/mailledger-backup.key
# Practise this once after setting up backups - an untested backup is not a backup.
set -euo pipefail
FILE="${1:?backup file}"; KEY="${2:?age private key file}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"; set -a; source .env; set +a
read -r -p "This REPLACES the current database. Type 'restore' to continue: " ok
[[ "$ok" == "restore" ]] || exit 1
docker compose stop api worker
age -d -i "$KEY" "$FILE" | docker compose exec -T postgres pg_restore -U "${POSTGRES_USER:-mailledger}" \
  -d "${POSTGRES_DB:-mailledger}" --clean --if-exists --no-owner
docker compose start api worker
echo "Restored. Mailbox credentials decrypt only with the same secrets/fernet_keys as when the backup was taken."
