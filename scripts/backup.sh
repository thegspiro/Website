#!/bin/sh
# Database and attachments backups. Runs inside the `backup` service of
# docker-compose.yml (the mysql:8.0 image), which mounts:
#   /backups      where backups go (BACKUP_DIR)
#   /attachments  the ticket attachments volume, read-only
# and connects to MySQL as the site's own database user.
#
#   sh backup.sh [--now]         one backup now
#   sh backup.sh --every HOURS   keep running; back up when the last good
#                                backup is older than HOURS (checked hourly)
#   sh backup.sh --restore NAME  restore backup NAME into the database and
#                                /attachments-rw (use scripts/restore.sh)
#
# Each backup is a folder named by its UTC time, e.g. 20261212T040000Z,
# holding db.sql.gz, attachments.tgz and SHA256SUMS. Folders older than
# BACKUP_KEEP_DAYS (default 14) are removed after a good backup.
set -eu

backups=/backups
keep_days=${BACKUP_KEEP_DAYS:-14}
: "${MYSQL_USER:?}" "${MYSQL_DATABASE:?}" "${MYSQL_PWD:?}"
export MYSQL_PWD # read by mysqldump and mysql, so the password is not in argv

log() {
    printf '%s backup: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2
}

is_number() {
    case $1 in
        '' | *[!0-9]*) return 1 ;;
        *) return 0 ;;
    esac
}

is_name() {
    case $1 in
        [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) return 0 ;;
        *) return 1 ;;
    esac
}

backup_once() {
    name=$(date -u +%Y%m%dT%H%M%SZ)
    work="$backups/.partial-$name"
    rm -rf "$work"
    mkdir -p "$work"
    log "starting $name"
    # Written to a file first: a pipe would hide a mysqldump failure.
    if ! mysqldump -h mysql -u "$MYSQL_USER" --single-transaction --no-tablespaces \
        --default-character-set=utf8mb4 "$MYSQL_DATABASE" >"$work/db.sql"; then
        rm -rf "$work"
        log "database dump failed"
        return 1
    fi
    gzip "$work/db.sql"
    if ! tar -czf "$work/attachments.tgz" -C /attachments --exclude=./.incoming .; then
        rm -rf "$work"
        log "attachments archive failed"
        return 1
    fi
    (cd "$work" && sha256sum db.sql.gz attachments.tgz >SHA256SUMS)
    mv "$work" "$backups/$name"
    touch "$backups/last-success"
    log "finished $name ($(du -sk "$backups/$name" | cut -f1) KB)"
    prune
}

prune() {
    find "$backups" -mindepth 1 -maxdepth 1 -type d \
        -name '[0-9]*T[0-9]*Z' -mtime +"$keep_days" -print | while IFS= read -r old; do
        log "removing $(basename "$old"), older than $keep_days days"
        rm -rf "$old"
    done
    # Leftovers from a backup that was interrupted.
    find "$backups" -mindepth 1 -maxdepth 1 -type d -name '.partial-*' -mmin +360 \
        -exec rm -rf {} +
}

due() {
    [ -z "$(find "$backups" -maxdepth 1 -name last-success -mmin -"$1" 2>/dev/null)" ]
}

restore() {
    name=$1
    if ! is_name "$name" || [ ! -d "$backups/$name" ]; then
        log "no backup named $name in BACKUP_DIR"
        exit 1
    fi
    if [ ! -d /attachments-rw ]; then
        log "restore needs the attachments volume at /attachments-rw; use scripts/restore.sh"
        exit 1
    fi
    (cd "$backups/$name" && sha256sum -c SHA256SUMS) >&2
    log "restoring database from $name"
    gzip -dc "$backups/$name/db.sql.gz" |
        mysql -h mysql -u "$MYSQL_USER" --default-character-set=utf8mb4 "$MYSQL_DATABASE"
    log "restoring attachments from $name"
    find /attachments-rw -mindepth 1 -maxdepth 1 ! -name .incoming -exec rm -rf {} +
    tar -xzf "$backups/$name/attachments.tgz" -C /attachments-rw
    log "restored $name"
}

case ${1:-} in
    '' | --now)
        backup_once
        ;;
    --every)
        hours=${2:-}
        if ! is_number "$hours" || [ "$hours" -lt 1 ]; then
            log "--every needs a whole number of hours"
            exit 2
        fi
        is_number "$keep_days" || { log "BACKUP_KEEP_DAYS must be a whole number"; exit 2; }
        log "backing up every $hours hours, keeping $keep_days days"
        while :; do
            if due $((hours * 60)); then
                backup_once || log "will try again in an hour"
            fi
            sleep 3600
        done
        ;;
    --restore)
        restore "${2:-}"
        ;;
    *)
        log "unknown option $1"
        exit 2
        ;;
esac
