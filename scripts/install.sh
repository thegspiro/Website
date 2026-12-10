#!/bin/sh
# Creates .env for docker-compose.yml with generated secrets. POSIX sh; runs
# on Unraid, any Linux host or macOS. Never prints a secret.
#
#   sh scripts/install.sh
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
env_file="$root/.env"

if [ -e "$env_file" ]; then
    echo "install.sh: $env_file already exists; leaving it unchanged." >&2
    exit 1
fi

rand_b64() {
    # $1 bytes of randomness, base64 on one line.
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -base64 "$1" | tr -d '\n'
    else
        head -c "$1" /dev/urandom | base64 | tr -d '\n'
    fi
}

rand_password() {
    # Letters and digits only, so the value is safe inside a database URL.
    rand_b64 48 | tr -dc 'A-Za-z0-9' | cut -c1-40
}

printf 'Public address of the site [https://thelogbook.us]: '
read -r base_url || base_url=""
base_url=${base_url:-https://thelogbook.us}
case "$base_url" in
    https://*|http://*) ;;
    *) echo "install.sh: the address must start with https://" >&2; exit 1 ;;
esac
case "$base_url" in
    *[!A-Za-z0-9:/._-]*) echo "install.sh: the address has characters that are not allowed" >&2; exit 1 ;;
esac

printf 'Cloudflare Tunnel token (input hidden, Enter to add later): '
stty -echo 2>/dev/null || true
read -r tunnel_token || tunnel_token=""
stty echo 2>/dev/null || true
printf '\n'
case "$tunnel_token" in
    *[!A-Za-z0-9=_.-]*) echo "install.sh: that does not look like a tunnel token" >&2; exit 1 ;;
esac

umask 077
sed \
    -e "s|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=$base_url|" \
    -e "s|^TUNNEL_TOKEN=.*|TUNNEL_TOKEN=$tunnel_token|" \
    -e "s|^MYSQL_PASSWORD=.*|MYSQL_PASSWORD=$(rand_password)|" \
    -e "s|^MYSQL_ROOT_PASSWORD=.*|MYSQL_ROOT_PASSWORD=$(rand_password)|" \
    -e "s|^SECRET_KEY=.*|SECRET_KEY=$(rand_b64 32)|" \
    -e "s|^ENCRYPTION_KEY=.*|ENCRYPTION_KEY=$(rand_b64 32)|" \
    "$root/.env.example" > "$env_file"

echo "Wrote $env_file (readable by you only)."
if [ -z "$tunnel_token" ]; then
    echo "Add TUNNEL_TOKEN to it before starting the stack."
fi
echo "Next: docker compose up -d --build"
echo "Then: docker compose exec api python -m app.cli create-admin you@example.com"
