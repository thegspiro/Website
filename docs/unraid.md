# Running the site on Unraid

The site is a Docker Compose stack: several containers that start together
from `docker-compose.yml`. Unraid's built-in Docker page runs one container
per template, so it can't run this stack on its own. Use a compose plugin
instead. The steps below need a terminal (Unraid's web terminal or SSH)
for the first setup only.

## 1. Get `docker compose`

Install a compose plugin from **Apps** (Community Applications). Search for
"Compose Manager" and install it. Several plugins with that name are listed;
any of them works if it provides the `docker compose` command. Check in a
terminal:

```sh
docker compose version
```

It should print v2 or later.

## 2. Make folders for the data

Keep the data in `appdata` on the array or cache, not inside Docker volumes.
Docker volumes live in Unraid's Docker vDisk, and recreating that vDisk
(a common fix for Docker problems) deletes them.

```sh
mkdir -p /mnt/user/appdata/logbook-website/mysql \
         /mnt/user/appdata/logbook-website/attachments \
         /mnt/user/appdata/logbook-website/backups
chown 10001:10001 /mnt/user/appdata/logbook-website/attachments
```

The attachments folder belongs to uid 10001, the user the site runs as.
MySQL sets the owner of its own folder itself.

## 3. Get the code

Put the repository in a folder of its own, for example
`/mnt/user/appdata/logbook-website/app`. Either clone it with `git` (if your
server has it), or download it on your computer and copy the folder over an
SMB share.

```sh
cd /mnt/user/appdata/logbook-website
git clone https://github.com/thegspiro/Website.git app
```

## 4. Configure

```sh
cd /mnt/user/appdata/logbook-website/app
sh scripts/install.sh
```

It asks for the public address and the Cloudflare tunnel token, and
generates the passwords and keys. Then open `.env` and set the three folders:

```
MYSQL_DATA=/mnt/user/appdata/logbook-website/mysql
ATTACHMENTS_DATA=/mnt/user/appdata/logbook-website/attachments
BACKUP_DIR=/mnt/user/appdata/logbook-website/backups
```

Keep `.env` private: it holds the database password and encryption keys.
Copy it somewhere safe (a password manager is ideal). A backup can't be
restored without the `ENCRYPTION_KEY` it was made with, because sign-in
authenticator secrets are encrypted with it.

## 5. Start it

From the plugin's page, add the stack by pointing it at the `app` folder.
Or run this from the terminal:

```sh
cd /mnt/user/appdata/logbook-website/app
docker compose up -d --build
```

The first build takes several minutes. Then follow the main README from
**Create your admin account** onward.

## 6. Updating

```sh
cd /mnt/user/appdata/logbook-website/app
git pull
docker compose up -d --build
```

Starting the stack also makes a fresh backup when the last one is more than
a day old. Database migrations run on their own before the site starts.

## 7. Copy backups off the server

`BACKUP_DIR` is on the same server as the data. Add the backups folder to
whatever already copies your shares elsewhere: another machine, a USB disk,
or cloud storage. A backup that only lives on the server is lost with the
server.

Backup files are readable by their owner only, since they hold every ticket
and account. By default that owner is root, so copy them with a tool that
runs as root, such as a User Scripts `rsync` job. To read them over an SMB
share instead, own the folder and every backup already in it as Unraid's
share user:

```sh
chown -R 99:100 /mnt/user/appdata/logbook-website/backups
```

and set `BACKUP_UID=99` and `BACKUP_GID=100` in `.env`. Keep that share
private.

## Ports and networking

Nothing listens on the server's own ports. All traffic arrives through the
Cloudflare tunnel container, so no port forwarding or Unraid port mapping is
needed.
