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
#   sh backup.sh --check NAME    check that backup NAME is complete and can
#                                be restored, changing nothing
#   sh backup.sh --restore NAME [--stale-lock OWNER]
#                                restore backup NAME into the database and
#                                /attachments-rw (use scripts/restore.sh)
#   sh backup.sh --lock-owner    print the container holding the lock, if any
#
# --restore exits 0 when restored, 4 when it refused before changing
# anything (lock held, backup unusable), and anything else (3 on a failed
# step, 1 on a signal) when data may have changed. --stale-lock OWNER says
# the caller has seen that container OWNER, which holds the lock, is no
# longer running; the lock is removed only if OWNER still holds it.
#
# Each backup is a folder named by its UTC time, e.g. 20261212T040000Z,
# holding db.sql.gz, attachments.tgz and SHA256SUMS. Folders older than
# BACKUP_KEEP_DAYS (default 14) are removed after a good backup.
#
# Backups and restores take the lock /backups/.lock, so they never overlap
# (it needs GNU mv -T, which the mysql:8.0 image has).
# It names the container that took it, so a lock left by a stopped container
# can be told from a live one; a lock older than six hours is treated as left
# by a crash. Clearing such a lock happens inside /backups/.lock.recover, one
# run at a time. That guard is only left behind if a run is killed outright
# while clearing a dead lock; the log then says to remove it by hand.
set -eu
# Backups hold every ticket and account: readable by their owner only.
umask 077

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

# The container's hostname is its short id unless compose sets one.
me=$(cat /etc/hostname 2>/dev/null || echo unknown)

# The lock is the folder /backups/.lock holding a file that names the
# holder's container. It is built under a private name and renamed into
# place, and renamed away again before it is deleted, so it is never seen
# without its owner: a rename fails onto a folder that is not empty, which a
# live lock never is. The folder is readable by every user and writable
# only by its creator; renaming it needs write access to /backups alone, so
# a lock left by a previous BACKUP_UID can still be read and cleared.
# On INT or TERM: drop the recovery guard if this run holds it, then exit,
# which also releases the backup lock through the EXIT trap.
on_signal() {
    if [ "${guard_held:-}" = 1 ]; then
        rmdir "$backups/.lock.recover" 2>/dev/null || true
    fi
    exit 1
}

take_lock() {
    tmp="$backups/.lock.new.$me.$$"
    rm -rf "$tmp"
    mkdir -m 0755 "$tmp" 2>/dev/null || return 1
    if ! (umask 022 && printf '%s\n' "$me" >"$tmp/owner"); then
        rm -rf "$tmp"
        return 1
    fi
    if mv -T "$tmp" "$backups/.lock" 2>/dev/null; then
        trap 'clear_lock' EXIT
        trap 'on_signal' INT TERM
        return 0
    fi
    rm -rf "$tmp"
    return 1
}

clear_lock() {
    # A fresh name each time: a retired lock another user owns may not be
    # removable, and must not block the next release.
    old=$(mktemp -d "$backups/.lock.old.$me.XXXXXX") || return 1
    # A lock folder replaces the empty folder in place: moving a folder to
    # another parent needs write access to it, which a lock left by an
    # earlier backup user does not give. A symlink lock (the older format)
    # cannot replace a folder, so it moves inside the fresh one instead.
    # It replaces a placeholder file there, and a rename onto a file fails
    # for a folder, so this branch can never move a folder lock.
    dest="$old"
    if [ -L "$backups/.lock" ]; then
        dest="$old/lock"
        if ! : >"$dest"; then
            rmdir "$old" 2>/dev/null || true
            return 1
        fi
    fi
    if mv -T "$backups/.lock" "$dest" 2>/dev/null; then
        # Another user's leftover folder may not be removable; prune retries.
        rm -rf "$old" 2>/dev/null || true
    else
        rmdir "$old" 2>/dev/null || true
    fi
}

stale_by_age() {
    [ -n "$(find "$backups" -maxdepth 1 -name .lock -mmin +360 2>/dev/null)" ]
}

# Clear a lock whose holder has stopped and take it. $1 is "age" (older
# than six hours) or the container id that must still hold it. Recoveries
# run one at a time inside the guard folder /backups/.lock.recover, and the
# lock is checked again inside it, so the lock retired is the one found
# dead and never one a live run took since: only a recovery removes a lock
# that is not its own.
recover_lock() {
    guard="$backups/.lock.recover"
    # A signal while the guard is made or removed is held until ownership
    # is recorded, so the handler never leaves our guard or removes another.
    pending_signal=
    trap 'pending_signal=1' INT TERM
    if mkdir "$guard" 2>/dev/null; then
        guard_held=1
    fi
    trap 'on_signal' INT TERM
    [ -z "$pending_signal" ] || on_signal
    if [ "${guard_held:-}" != 1 ]; then
        # Never removed by another run: removing a guard by name could remove
        # a fresh one. It is held for a moment and dropped on a signal, so it
        # is only left behind if a run is killed outright inside it.
        if [ -n "$(find "$backups" -maxdepth 1 -name .lock.recover -mmin +10 2>/dev/null)" ]; then
            log "a run clearing a dead lock was killed and left $guard;" \
                "when no backup or restore is running, remove it with: rmdir $guard"
        fi
        trap - INT TERM
        return 1
    fi
    recovered=1
    if [ "$1" = age ]; then
        if stale_by_age; then
            log "removing a lock left by a run that stopped more than six hours ago"
            clear_lock
            if take_lock; then recovered=0; fi
        fi
    elif [ -n "$1" ] && [ "$(lock_owner)" = "$1" ]; then
        log "removing the lock left by container $1, which has stopped"
        clear_lock
        if take_lock; then recovered=0; fi
    fi
    trap 'pending_signal=1' INT TERM
    # Ownership ends only once the guard is gone: if rmdir is interrupted,
    # the signal handler still removes it.
    if rmdir "$guard" 2>/dev/null || [ ! -d "$guard" ]; then
        guard_held=
    fi
    if [ "$recovered" = 0 ]; then
        trap 'on_signal' INT TERM
    else
        trap - INT TERM
    fi
    [ -z "$pending_signal" ] || on_signal
    return "$recovered"
}

lock() {
    take_lock && return 0
    stale_by_age && recover_lock age && return 0
    return 1
}

unlock() {
    clear_lock
    trap - EXIT INT TERM
}

# Prints nothing when there is no lock (an empty folder is not a lock: a
# rename replaces it), the holder's container id, or "unknown" when the
# owner cannot be read.
lock_owner() {
    # A symlink lock from an earlier build of this script names its owner.
    if [ -L "$backups/.lock" ]; then
        readlink "$backups/.lock" || echo unknown
        return 0
    fi
    [ -d "$backups/.lock" ] || return 0
    if ! contents=$(ls -A "$backups/.lock" 2>/dev/null); then
        echo unknown
        return 0
    fi
    [ -n "$contents" ] || return 0
    owner=$(cat "$backups/.lock/owner" 2>/dev/null) || owner=
    printf '%s\n' "${owner:-unknown}"
}

writable() {
    probe="$backups/.write-test.$$"
    if ! (: >"$probe") 2>/dev/null; then
        log "cannot write to /backups as uid $(id -u); give BACKUP_DIR to that user" \
            "(BACKUP_UID/BACKUP_GID) or leave BACKUP_UID unset"
        return 1
    fi
    rm -f "$probe"
}

schema_ready() {
    # The site's tables exist once migrations have recorded a revision.
    rev=$(mysql -h mysql -u "$MYSQL_USER" -N -B -e "SELECT version_num FROM alembic_version" \
        "$MYSQL_DATABASE" 2>/dev/null) || rev=
    [ -n "$rev" ]
}

discard() {
    rm -rf "$work"
    log "$1"
    return 1
}

# Every step is checked explicitly: this runs as `backup_once || ...`, where
# the shell ignores set -e inside the function.
backup_once() {
    if ! lock; then
        log "another backup or a restore is running; skipping"
        return 1
    fi
    backup_steps
    status=$?
    unlock
    return "$status"
}

backup_steps() {
    if ! schema_ready; then
        log "the database has no site tables yet (migrations have not run); skipping"
        return 1
    fi
    name=$(date -u +%Y%m%dT%H%M%SZ)
    work="$backups/.partial-$name"
    rm -rf "$work"
    mkdir "$work" || discard "cannot create $work" || return 1
    log "starting $name"
    # Written to a file first: a pipe would hide a mysqldump failure.
    mysqldump -h mysql -u "$MYSQL_USER" --single-transaction --no-tablespaces \
        --default-character-set=utf8mb4 "$MYSQL_DATABASE" >"$work/db.sql" ||
        discard "database dump failed" || return 1
    gzip "$work/db.sql" || discard "compressing the database dump failed" || return 1
    gzip -t "$work/db.sql.gz" || discard "the compressed dump does not read back" || return 1
    tar -czf "$work/attachments.tgz" -C /attachments --exclude=./.incoming . ||
        discard "attachments archive failed" || return 1
    (cd "$work" && sha256sum db.sql.gz attachments.tgz >SHA256SUMS) ||
        discard "writing checksums failed" || return 1
    (cd "$work" && sha256sum -c --status SHA256SUMS) ||
        discard "the backup does not match its checksums" || return 1
    mv "$work" "$backups/$name" || discard "publishing $name failed" || return 1
    # Replaced rather than touched, so a marker left by another owner (after
    # BACKUP_UID changed) does not stop it being updated.
    if ! { : >"$backups/.last-success.new" &&
        mv -f "$backups/.last-success.new" "$backups/last-success"; }; then
        rm -f "$backups/.last-success.new"
        log "could not record $name as the last good backup"
        return 1
    fi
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
    # Lock folders being built or retired by a run that was stopped.
    find "$backups" -mindepth 1 -maxdepth 1 -type d \( -name '.lock.new.*' -o -name '.lock.old.*' \) \
        -mmin +60 -exec rm -rf {} + 2>/dev/null || true
}

due() {
    [ -z "$(find "$backups" -maxdepth 1 -name last-success -mmin -"$1" 2>/dev/null)" ]
}

# Checks that change nothing, so restore.sh can run them before stopping
# the site.
check() {
    name=$1
    if ! is_name "$name" || [ ! -d "$backups/$name" ]; then
        log "no backup named $name in BACKUP_DIR"
        return 1
    fi
    for f in db.sql.gz attachments.tgz SHA256SUMS; do
        [ -s "$backups/$name/$f" ] || {
            log "backup $name has no $f"
            return 1
        }
    done
    (cd "$backups/$name" && sha256sum -c --quiet SHA256SUMS) >&2 || {
        log "backup $name does not match its checksums"
        return 1
    }
    if ! { gzip -t "$backups/$name/db.sql.gz" &&
        tar -tzf "$backups/$name/attachments.tgz" >/dev/null; }; then
        log "backup $name cannot be read back"
        return 1
    fi
    if [ ! -d /attachments-rw ]; then
        log "restore needs the attachments at /attachments-rw; use scripts/restore.sh"
        return 1
    fi
    probe=/attachments-rw/.restore-test.$$
    if ! (: >"$probe") 2>/dev/null; then
        log "cannot write to the attachments folder; see docs/unraid.md for its owner"
        return 1
    fi
    rm -f "$probe"
    mysql -h mysql -u "$MYSQL_USER" -e "SELECT 1" "$MYSQL_DATABASE" >/dev/null || {
        log "cannot reach the database"
        return 1
    }
    log "backup $name is complete and can be restored"
}

sql() {
    mysql -h mysql -u "$MYSQL_USER" --default-character-set=utf8mb4 -N -B "$MYSQL_DATABASE" "$@"
}

# Empties the database first, so tables the backup did not have yet (from a
# later migration) do not keep newer rows; migrations recreate them empty.
drop_all_tables() {
    tables=$(sql -e "SELECT CONCAT('\`', REPLACE(table_name, '\`', '\`\`'), '\`')
        FROM information_schema.tables
        WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'") || return 1
    [ -z "$tables" ] && return 0
    list=$(printf '%s\n' "$tables" | paste -sd, -)
    sql -e "SET FOREIGN_KEY_CHECKS = 0; DROP TABLE $list; SET FOREIGN_KEY_CHECKS = 1;"
}

# Sign-ins in the backup may since have been ended or the account disabled;
# everyone signs in again after a restore.
end_sign_ins() {
    for t in admin_sessions customer_sessions; do
        found=$(sql -e "SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = DATABASE() AND table_name = '$t'") || return 1
        if [ "$found" = 1 ]; then
            sql -e "DELETE FROM $t" || return 1
        fi
    done
}

restore() {
    name=$1
    stale=${3:-}
    if ! lock; then
        # Removed only if the stopped container the caller named still holds
        # it; if anything else took the lock since, the restore refuses.
        if [ "${2:-}" != --stale-lock ] || [ -z "$stale" ] || ! recover_lock "$stale"; then
            log "a backup or another restore is running; try again when it finishes"
            exit 4
        fi
    fi
    # Checked again under the lock: nothing can change the backup now.
    check "$name" || exit 4
    log "restoring database from $name"
    drop_all_tables || {
        log "emptying the database failed; nothing was imported"
        exit 3
    }
    # A pipe reports only mysql's status, so a corrupt dump is flagged apart.
    gzfail=$(mktemp) || exit 3
    rm -f "$gzfail"
    imported=0
    { gzip -dc "$backups/$name/db.sql.gz" || : >"$gzfail"; } | sql || imported=$?
    if [ -e "$gzfail" ] || [ "$imported" -ne 0 ]; then
        rm -f "$gzfail"
        log "importing the database failed; the database may be partly restored"
        exit 3
    fi
    end_sign_ins || {
        log "ending old sign-ins failed"
        exit 3
    }
    log "restoring attachments from $name"
    if ! { find /attachments-rw -mindepth 1 -maxdepth 1 ! -name .incoming -exec rm -rf {} + &&
        tar -xzf "$backups/$name/attachments.tgz" -C /attachments-rw; }; then
        log "restoring attachments failed"
        exit 3
    fi
    log "restored $name"
}

case ${1:-} in
    '' | --now)
        writable || exit 2
        backup_once
        ;;
    --every)
        hours=${2:-}
        if ! is_number "$hours" || [ "$hours" -lt 1 ]; then
            log "--every needs a whole number of hours"
            exit 2
        fi
        is_number "$keep_days" || { log "BACKUP_KEEP_DAYS must be a whole number"; exit 2; }
        writable || exit 2
        log "backing up every $hours hours, keeping $keep_days days"
        while :; do
            if due $((hours * 60)); then
                backup_once || log "will try again in an hour"
            fi
            sleep 3600
        done
        ;;
    --check)
        check "${2:-}"
        ;;
    --restore)
        restore "${2:-}" "${3:-}" "${4:-}"
        ;;
    --lock-owner)
        lock_owner
        ;;
    *)
        log "unknown option $1"
        exit 2
        ;;
esac
