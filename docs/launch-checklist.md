# Launch checklist

Work down the list before pointing `thelogbook.us` at the new site. Each
item says how to check it.

## Server

- [ ] `.env` made with `scripts/install.sh`, and copied somewhere safe off
      the server (it holds the encryption key).
- [ ] On Unraid: `MYSQL_DATA`, `ATTACHMENTS_DATA` and `BACKUP_DIR` point at
      `appdata` folders ([docs/unraid.md](unraid.md)).
- [ ] `docker compose ps` shows api, worker, mysql, redis, backup and tunnel
      running, and api as healthy.
- [ ] `docker compose logs migrate` ends without errors.

## Cloudflare

- [ ] The tunnel's public hostname points at `http://api:8000`. Test it
      first on a spare hostname, such as `new.thelogbook.us`.
- [ ] Cloudflare Access protects `admin` and `admin/*`. In a private window,
      both `/admin` and `/admin/login` show Cloudflare's login first.
- [ ] Optional: Turnstile keys are in `.env`, and the contact and quote
      forms show the check.

## Admin

- [ ] `python -m app.cli create-admin` run for each admin. Each one signs
      in with password and authenticator code.
- [ ] Optional: add a passkey under Admin > Passkeys, sign out, and sign in
      with it.
- [ ] Ticket categories and response targets look right (Admin > Categories,
      Response targets).
- [ ] At least one saved reply added.

## Email (Google Workspace)

- [ ] `SMTP_HOST`, `SMTP_USERNAME`, an app password in `SMTP_PASSWORD`, and
      `MAIL_FROM` set. `MAIL_NOTIFY_TO` set if alerts should go somewhere
      other than `MAIL_FROM`.
- [ ] `IMAP_HOST=imap.gmail.com` set to add emailed answers to their
      conversations, and the status line at the bottom of the dashboard
      opens to show the last read.
- [ ] `SECURITY_CONTACT` set, and `/.well-known/security.txt` shows it.
- [ ] The status line at the bottom of the admin dashboard says email is
      working.
- [ ] Open a test ticket from a test department. The alert arrives, and its
      link opens the ticket after sign-in.

## Customer portal

- [ ] Add a test department and contact, send yourself the invite, and
      finish sign-up with an authenticator.
- [ ] Open a ticket with a screenshot attached. Reply from admin with a PDF.
      Both files download on the other side.
- [ ] Send the test department a quote and accept it in the portal. The
      hours appear on the department page.
- [ ] Afterwards, disable the test contact. Departments can't be deleted
      from the admin pages, so name the test one clearly, e.g.
      "Test department".

## Content

- [ ] Home, Features, One place, Our story, Support & pricing: the copy is
      final, with no placeholder names or prices.
- [ ] `/help/` shows the current docs. An old docs link such as
      `/docs/training/02-training/` redirects to `/help/...`.
- [ ] Legal pages (Terms, Privacy, Support agreement) reviewed by an
      attorney and switched on.

## Backups

- [ ] `docker compose logs backup` shows a finished backup.
- [ ] `sh scripts/restore.sh` lists it.
- [ ] Restore tested once: on a spare copy of the stack, or before real
      customers sign up.
- [ ] The backups folder is copied off the server on a schedule.

## Cut over

- [ ] Move the `thelogbook.us` public hostname from the old docs tunnel to
      this site's tunnel.
- [ ] Visit `https://thelogbook.us`, `/help/`, `/portal` and `/admin` from a
      phone on mobile data.
- [ ] Stop the old docs stack.

## GitHub

- [ ] Repository settings: "Allow auto-merge" on, and a branch rule on
      `main` that requires the `backend`, `frontend`, `scripts` and `image`
      checks.
