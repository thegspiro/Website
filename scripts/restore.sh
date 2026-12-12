#!/bin/sh
# Restore the site from a backup made by the backup service. Run on the
# Docker host from anywhere; POSIX sh.
#
#   sh scripts/restore.sh                      list backups
#   sh scripts/restore.sh 20261212T040000Z --yes
#
# Restoring replaces every table and every attachment with the backup's
# copy; anything added since that backup is lost. The API and worker are
# stopped while it runs and started again afterwards.
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

if [ $# -eq 0 ]; then
    echo "Backups (newest last):"
    docker compose run --rm --no-deps --entrypoint sh backup -c \
        'find /backups -mindepth 1 -maxdepth 1 -type d -name "[0-9]*T[0-9]*Z" | sort | while read -r d; do printf "  %s  %s KB\n" "$(basename "$d")" "$(du -sk "$d" | cut -f1)"; done'
    exit 0
fi

name=$1
case $name in
    [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;;
    *)
        echo "restore.sh: give a backup name such as 20261212T040000Z" >&2
        exit 2
        ;;
esac
if [ "${2:-}" != "--yes" ]; then
    echo "restore.sh: this replaces all site data with backup $name." >&2
    echo "Run again with --yes to go ahead: sh scripts/restore.sh $name --yes" >&2
    exit 2
fi

docker compose stop api worker
docker compose run --rm --no-deps \
    -v logbook-website-attachments:/attachments-rw \
    backup --restore "$name"
docker compose up -d
echo "Restored $name. Migrations ran again on start, so the schema is current."
