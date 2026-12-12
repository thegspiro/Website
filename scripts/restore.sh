#!/bin/sh
# Restore the site from a backup made by the backup service. Run on the
# Docker host from anywhere; POSIX sh.
#
#   sh scripts/restore.sh                      list backups
#   sh scripts/restore.sh 20261212T040000Z --yes
#
# Restoring replaces every table and every attachment with the backup's
# copy; anything added since that backup is lost, and everyone signs in
# again. The backup is checked first, while the site is still running; then
# the API, worker and backup service are stopped while it runs and started
# again afterwards. If the restore fails part-way they stay stopped, so a
# half-restored site is never served.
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

if ! docker compose run --rm --no-deps restore --check "$name"; then
    echo "restore.sh: backup $name cannot be restored; nothing was changed." >&2
    exit 1
fi

docker compose stop api worker backup
set +e
docker compose run --rm --no-deps restore --restore "$name"
status=$?
set -e
if [ "$status" -eq 3 ]; then
    echo "restore.sh: the restore failed after it started changing data." >&2
    echo "The site is left stopped. Fix the cause shown above and run this again," >&2
    echo "or restore another backup." >&2
    exit 1
fi
docker compose up -d
if [ "$status" -ne 0 ]; then
    echo "restore.sh: nothing was restored (see above); the site is running again." >&2
    exit 1
fi
echo "Restored $name. Migrations ran again on start, so the schema is current."
