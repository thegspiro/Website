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
# again afterwards. The site is started again only when the restore worked
# or refused before changing anything; otherwise it stays stopped, so a
# half-restored site is never served. Only one restore runs at a time.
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

# One restore at a time on this host: a second one must not stop or start
# the site while the first is working.
hostlock="$root/.restore.lock"
if ! mkdir "$hostlock" 2>/dev/null; then
    echo "restore.sh: another restore is running. If none is, remove $hostlock" >&2
    echo "and run this again." >&2
    exit 1
fi
trap 'rmdir "$hostlock" 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM

if ! docker compose run --rm --no-deps restore --check "$name"; then
    echo "restore.sh: backup $name cannot be restored; nothing was changed." >&2
    exit 1
fi

docker compose stop api worker backup
restart() {
    docker compose up -d
    echo "restore.sh: $1; nothing was changed. Run this again when it finishes." >&2
    exit 1
}
# A backup started by hand (docker compose run backup) is not stopped above.
running=$(docker compose ps -a -q --status running backup) ||
    restart "could not list running backups"
[ -z "$running" ] || restart "a backup is still running"

# A lock left in BACKUP_DIR by a backup that was stopped part-way names the
# container that took it. If that container is no longer running, the
# restore may remove the lock, but only while that same container holds it.
stale=
owner=$(docker compose run --rm --no-deps --entrypoint sh restore /scripts/backup.sh --lock-owner) ||
    restart "could not read the backup lock"
case $owner in
    '') ;;
    *[!0-9a-f]*)
        restart "the backup lock is held by $owner"
        ;;
    *)
        alive=$(docker ps -q --filter "id=$owner") || restart "could not check the backup lock"
        [ -n "$alive" ] && restart "a backup (container $owner) holds the lock"
        stale="--stale-lock $owner"
        ;;
esac

set +e
# $stale is two words, or nothing.
# shellcheck disable=SC2086
docker compose run --rm --no-deps restore --restore "$name" $stale
status=$?
set -e
case $status in
    0)
        docker compose up -d
        echo "Restored $name. Migrations ran again on start, so the schema is current."
        ;;
    4)
        docker compose up -d
        echo "restore.sh: nothing was restored (see above); the site is running again." >&2
        exit 1
        ;;
    *)
        echo "restore.sh: the restore stopped (status $status) and may have changed data." >&2
        echo "The site is left stopped. Fix the cause shown above and run this again," >&2
        echo "or restore another backup." >&2
        exit 1
        ;;
esac
