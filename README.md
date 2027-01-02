# The Logbook website

The business website for [The Logbook](https://github.com/thegspiro/the-logbook):
what the app is, how to install it, help docs, and requests for paid support.
It is served at [thelogbook.us](https://thelogbook.us), with the documentation
at [thelogbook.us/help](https://thelogbook.us/help/).

## What it does

| Area | Where | Notes |
| --- | --- | --- |
| Public pages | `/`, `/features`, `/one-place`, `/our-story`, `/pricing`, `/install`, `/faq`, `/changelog` | Server-rendered HTML; the pages work without script. The only scripts are Cloudflare Turnstile on the two forms, a small typing filter on the quote form, one that plays the home page's videos in place, and one that closes an open menu on Escape or a click elsewhere |
| Help docs | `/help/` | Built from The Logbook's own `docs-site/` and served as files |
| Forms | `/quote`, `/contact` | Stored in MySQL; CSRF token, honeypot, per-IP rate limit, optional Turnstile |
| Customer portal | `/portal/` | React app for department contacts: sign in, a home page with support hours left, open tickets and quotes to answer, open tickets, read and add replies, see the department's details |
| Admin | `/admin` | Password + authenticator code, or a passkey; its own workspace with a sidebar (counts of waiting tickets and new requests), a "Next up" dashboard and chat-style tickets; quote requests, messages, departments and contacts, tickets, content-refresh status |

### Content that stays current

A background worker checks The Logbook's repository every
`CONTENT_SYNC_MINUTES` (60 by default) and once when it starts:

- **Content refresh**: the README's feature and module lists, the Unraid quick
  start, the FAQ, releases and repository stats come from the GitHub API. They
  are rendered from Markdown, sanitised with an allow-list and stored in
  MySQL. If GitHub fails, the last good copy stays up.
  The buyer questions at the top of `/faq` are this site's own text, in
  `backend/content/buyer-faq.md`.
- **Help build**: when the branch head changes, the worker clones the
  repository, runs `docs-site/build.sh` (MkDocs) with
  `SITE_URL=<PUBLIC_BASE_URL>/help/`, and switches `/help` to the new build
  only after it succeeds. The Content-Security-Policy the build produces is
  served with its pages.
- **Help look**: before running `build.sh`, the worker lays the website's own
  look over the clone's `docs-site/` (never the source repository), from
  `backend/app/help_theme/`. Every help page gets the site's header and
  footer (rendered from the same templates as every other page), a help bar
  with search, the help sections as tabs, and `static/css/help.css`. The help
  home page asks "What do you need to do?" over a search box, beside the
  drawing of the station. Help takes its colours, corners and font from the
  same values in `static/css/tokens.css` as the public pages. The site is
  called "The Logbook Help"; there is no light/dark switch, the pages follow
  the device like the rest of the site. The help tabs for Features, Why The
  Logbook and FAQ are dropped, and `/help/features/`, `/help/why/` and
  `/help/faq/` redirect to `/features`, `/` and `/faq`. The Logbook's one
  Videos page is split up: `/help/videos/` shows a card for each playlist,
  and each playlist (a `##` heading in `docs-site/content/videos.md`) gets
  its own page, continued on further pages after 24 videos. Playlists and
  their videos are in chapter order, from the number that starts each file name in
  `video-production/youtube-links.csv`. New videos and
  playlists need no change here; see "New YouTube videos" below for how
  uploads get here without a row in that file. A change to the
  overlay rebuilds `/help` at the next check even if the source has not
  changed. Until that build is ready, visitors see the last one. Each build
  carries its own copy of its stylesheet and scripts (`/help/lb/`), so the
  last one keeps its look while the new one is being made.

- **New YouTube videos**: once a day, at `YOUTUBE_CHECK_HOUR` in
  `YOUTUBE_CHECK_TIMEZONE` (5 AM Eastern by default), the worker reads the
  channel's videos and public playlists from the YouTube Data API
  (`backend/app/youtube.py`) and keeps the list in the help volume. The help
  build adds the uploads that `youtube-links.csv` does not have to its own
  clone, matched by title, and runs The Logbook's `place_videos.py` there, so
  they appear on the Videos pages and in the guides. A row in the file always
  wins. An upload whose title matches no video, or that YouTube will not play
  on other sites, is left out and listed on the admin dashboard. If YouTube
  cannot be reached, the last list stays in use and the check runs again at
  the next hour. Off until `YOUTUBE_API_KEY` is set.
- **Help library**: the training guides, the wiki and the reference pages
  explain the same things in different places, so before the build
  `backend/app/help_theme/library.py` brings them together. Nothing changes in
  The Logbook's repository, and every document keeps its address.
  - Each subject has one page (`/help/tasks/<subject>/` for the app,
    `/help/server/<subject>/` for the server) with its tasks, problems, guide
    chapters, setup and developer pages, and what changed lately. The menus are
    Use the app, Run your server, Fix a problem, Developers and Videos.
  - Every section of a training guide with numbered steps gets a page,
    `/help/tasks/<subject>/<task>/` (`tasks.py`): the section's published
    video, then its steps, with longer notes folded away.
  - Every problem gets a page, `/help/fix/<subject>/<problem>/`, and every error
    code one at `/help/fix/codes/<code>/` (`problems.py`). They come from
    `docs/TROUBLESHOOTING.md`, `docs/ERROR_CODES.md`,
    `docs/ERROR_MESSAGES_COMPLETE.md` and the table at the end of each guide.
  - The project's own records (change audits, owner decisions, plans) are out
    of the menus and the search, and listed at `/help/developers/records/`.
    Dates are left out of headings; the headings' anchors do not change.
  - `subjects.py` says which subject a document or a troubleshooting section
    belongs to. A new wiki page with a usual name (`Integration-…`,
    `Deployment-…`) finds its subject by itself. Any other new page is listed
    under "Other reference" on the Developers page, and a new troubleshooting
    section under "Everything else", until it is sorted there. The worker logs
    the pages it could not sort.
  - `task_titles.py` holds names for sections whose heading does not stand
    alone, the common tasks, and extra search words for tasks.
- **Help search**: the search boxes look first through
  `/help/tasks/search.json`, a list of the tasks, problems, codes and guides,
  as people type (`backend/app/static/js/help-find.js`). It understands an error
  code however it is typed, a pasted message, everyday words for things the
  guides call something else ("truck", "kicked out") and misspellings. It runs in
  the browser and sends nothing anywhere. The words that mean the same are the
  `SAME` list in that file; what people say about one problem goes in `ALSO_SAID`
  in `subjects.py`. The full text of every guide is searched below those results.

Links in synced content point at the `/help` page for a guide when the help
build publishes it, and at GitHub otherwise.

### Short videos on the home page

The row of short videos comes from one list, `backend/content/videos.toml`:
title, description, YouTube ID or link, cover picture and the words shown on
screen. Edit only that file to add, remove or reorder videos; covers go in
`backend/app/static/img/videos/`. A video is on the page once it has both an
ID and its words, and the section is left out while no video does. A mistake
in the list fails the tests; on a running site it is logged and leaves the
section out. The site has to be rebuilt and redeployed for a change to show.

Neither this row nor the overview video further down loads anything from
YouTube until someone presses play. The player then comes from `www.youtube-nocookie.com`, which the site's
Content-Security-Policy already allows as a frame.

### Old docs addresses

`thelogbook.us` used to serve the docs at its root. Any address that is not a
page of this site but is a page of the help build gets a permanent redirect to
`/help/...` (for example `/docs/training/02-training/`). The old `/faq/` and
`/features/` go to this site's own FAQ and Features pages.

### Customer portal

Contacts cannot sign themselves up. In admin, open **Departments**, add the
department and its contacts, then press **Create invite link** beside a
contact. Send them the link (it works once, for `PORTAL_INVITE_DAYS`, 7 by
default). On it they choose a password and add an authenticator app, and from
then on sign in at `/portal/` with both, or with a passkey they add later (see
[Passkeys](#passkeys)). **Reset sign-in** on the same row clears a contact's
password, authenticator and passkeys, signs them out and gives you a new link;
**Disable** signs them out and stops them signing in.

Five wrong passwords or codes in a row lock that contact's account for 15
minutes, but only from the address that sent them, so someone who knows a
contact's email cannot lock them out from elsewhere. Wrong authenticator codes
are also counted across all addresses: 20 in an hour pause the code step for
that account for 15 minutes, which only someone who already has the password
can trigger. A reset sign-in starts every count afresh. Each address is also
limited to `LOGIN_RATE_LIMIT_PER_15MIN` sign-in attempts.

Tickets they open appear under **Tickets** in admin, where you reply and set
the status. Your replies show in the portal as "The Logbook support", never
with your admin email. The department's private notes are never sent to the
portal.

While a contact types a new ticket, the portal suggests up to three `/help`
guides that match the subject and description, using the search index of the
current `/help` build. Links open in a new tab so the draft is kept. The draft
is sent in a POST body (never in a URL or access log), is not stored, and each
contact may ask for suggestions 600 times an hour. If `/help` has not been
built yet, or nothing matches well, no suggestions are shown.

The department's primary contact can press **Download your data** on the
portal's department page to get one JSON file with the department's details
and plan totals, every contact, every ticket with its conversation, rating and
attachment names (not the files), and the quotes sent to them. Admin notes,
internal ticket notes, time-entry notes and draft quotes are never included.
Each download is recorded in the customer audit log as `department_exported`,
and each contact may download 10 times an hour.

### Passkeys

Contacts and admins can add up to 10 passkeys each and then sign in with a
fingerprint, face or device PIN, with no password or code. Contacts add them
under **Account** in the portal, admins under **Passkeys** in the admin
sidebar; both ask for the current password first. Password and authenticator
code keep working and are the way back in when a device is lost.

- Passkeys belong to the host name in `PUBLIC_BASE_URL`, and the site has to be
  opened at exactly that address, over HTTPS (or `http://localhost`). After a
  move to another domain everyone signs in with their password and adds new
  ones.
- The database keeps only the public half of each passkey, which cannot be
  used to sign in.
- A pause after wrong passwords does not stop a passkey, because a passkey
  cannot be guessed. A disabled account is always refused.
- **Reset sign-in** (contacts) and `create-admin` for an existing email
  (admins) remove that person's passkeys. Restoring a backup brings back the
  passkeys it holds, like the passwords, so remove any that were lost since.
- Adding, removing and using one is recorded in the audit logs.

### Quote requests and messages

What people send through the public quote and contact forms is listed under
**Inquiries** in the admin menu, and new ones also show on the dashboard. Open
one to:

- **Reply.** The person gets your reply by email from `MAIL_FROM`, with their
  message quoted below it, and the page shows whether the email went out. Email
  has to be set up first (see below). Their answer arrives in that mailbox. With
  `IMAP_HOST` set it is added to the page within a few minutes; otherwise paste
  it in with **Add an answer they emailed you**. Either way the request goes
  back to new.
- **Convert to ticket.** This makes a ticket handled by you with the whole
  conversation and your private notes (as an internal note), and closes the
  request. Pick a department or name a new one; the person becomes a contact
  there. Someone who is already a contact keeps their department.
- **Delete.** Tick spam in the lists, or open one and choose
  delete. After a confirmation page it is gone for good, with its private notes
  and replies; only backups made earlier still hold it. A reply still waiting
  to be emailed is sent first, then removed. If something changes after the
  confirmation page opens, nothing is deleted. One that became a ticket cannot
  be deleted, because the ticket depends on it.

A person who became a contact this way has no portal sign-in yet, so replies on
their ticket are emailed to them in full, without files, and quiet-ticket
follow-up skips the ticket. Create an invite link for them on the department
page to move them to the portal; once they sign up, they get the usual notices.

### Ticket and customer tools

- **Ticket page:** set priority (P1 Urgent to P4 Low, new tickets start at P3),
  a category, and who handles it. Add internal notes, which only admins see and
  the portal never receives. Log time in minutes, billable or not, and start a
  reply from a saved reply with **Use**.
- **Categories** (admin menu): add, rename or hide ticket categories. A fresh
  install starts with Install, Upgrade, Something broken, How do I…, Moving
  records in, Training and Other. Renaming relabels every ticket in that
  category; hiding takes it out of the ticket page's list, and tickets already
  in it keep it. Nothing is deleted.
- **Response targets** (admin menu): hours to respond within, per priority.
  The clock runs while a ticket is new or waiting on you, and restarts when you
  reply. Leave a priority blank for no target. Overdue tickets are flagged in
  the list, on the ticket and on the dashboard.
- **Department page:** record their plan, renewal date and Logbook version,
  and add hours they bought. Billable time logged on their tickets counts
  against those hours. The portal's department page shows the plan, the hours
  left and a usage bar, but never your time notes or invoice notes.
- **Dashboard:** "Next up" lists what to answer, soonest first: late tickets,
  tickets due within a day, follow-ups due, new inquiries (longest wait
  first), sales gone quiet, plans about to renew, then the rest.
  Each group shows up to 10. Without response targets, tickets are listed by
  priority above the inquiries. Beside it are the departments with the fewest
  hours left and recent ratings. One line at the bottom says whether email and
  site updates work; it opens by itself when something needs attention.
- **Follow-ups** (admin menu): set a date and a short note on the page of a
  quote request, message, quote or department, to get back to them. It shows on
  the dashboard from that date until you press **Done**. Only admins see these.
  When an inquiry becomes a ticket, its open follow-ups move to the department.
  The same page lists what has **gone quiet**: answered inquiries that are not
  closed and sent quotes with nothing new for 7 days, plus sent quotes that
  expire within 2 days or already have. One with a follow-up set is left out
  until that is done. **Renewals** are plans whose renewal date is within 30
  days or has passed. Dates are in UTC.
- **History** (on a department's page): their inquiries, quotes, tickets, done
  follow-ups and bought hours in one dated list, newest first. Write down a
  call, meeting or email there too, and change or delete it later; only admins
  see these notes. An inquiry is listed when it became one of their tickets or
  quotes, or came from the address of one of their contacts. Dates are in UTC.
- **Follow-up on quiet tickets:** a ticket set to "Waiting on customer" with
  no new message for `TICKET_REMINDER_DAYS` (7 by default) gets one reminder
  email to the department. If they still have not replied by
  `TICKET_AUTO_RESOLVE_DAYS` (14 by default, and never sooner than that
  difference after the reminder email was actually sent), it is marked
  resolved with a short note in the conversation. Replying reopens it. If
  the reminder email could not be delivered, the ticket is left open. The
  ticket page shows the date, or why there is none.
  `TICKET_AUTO_RESOLVE_DAYS=0` turns this off. The worker checks hourly.

### Sales board

**Sales** in the admin menu shows every open sale by stage: new, talking,
writing a quote, quote sent. Below are the ones won and lost in the last 90
days. Each card has its value, its next follow-up date and how long it has been
there. The stage comes from the request and its quotes, so cards move by
themselves:

- **New** has not been answered. **Talking** has, or became a ticket that is
  still open.
- **Won** means a quote was accepted. **Lost** means the last quote was
  declined, or the request was closed without one. A quote withdrawn to
  be replaced does not count.

**Add a lead** is for a department that called or that you met. Your notes are
kept as private notes and are never emailed or shown to them. Without an email
address you can't reply, make a ticket or write a quote until you add one.

**Why sales are lost.** A department can say why when it declines a quote. You
can fill in or correct the reason on the quote's page, or choose one when you
withdraw a quote or close a request. A quote withdrawn with a reason counts as
lost; one without counts as replaced. The board adds up the reasons.

**All quotes** lists every quote, by status if you like.

### Quotes

On a quote request's page, open **Write a quote** and choose the department, or
name a new one; the person becomes a contact there. For a quote that did not
start with a request, go to the department's page and choose **Write a quote**. Add up to 8 lines, each a
service or prepaid support hours, with a quantity and a price each. Save it
as a draft, check what the department will see, then press **Send**.

- **Price list** (admin menu): keep your usual services and prices there, then
  add them to a quote with **Add to the quote** and change them as needed. It
  starts empty. Changing it never changes quotes already written.
- Each line is paid once, every month or every year. The total is what is due
  to start: lines paid once, plus the first month or year of the others. What
  repeats is shown below it. Nothing is charged or invoiced by itself. Prepaid
  hours are always paid once.
- The department sees the quote under **Quotes** in the portal and accepts or
  declines it. When email is on, their primary contact gets a link, once they
  have a portal sign-in. The quote's page warns you if they don't.
- Accepting adds the hours lines to the department's support hours, and you
  get an email.
- A sent quote can't be changed. Withdraw it and use **Copy to a new draft**.
- A quote past its valid-until date can no longer be accepted.

Amounts are in US dollars and stored as whole cents.

### Ticket attachments

Both sides can attach files to a ticket message: up to 5 per message,
10 MB each. Allowed are images (PNG, JPG, GIF, WebP), PDF, text and log
files, CSV, and Word or Excel (.docx, .xlsx). A file is refused when its
contents don't match its extension.

- In the portal, contacts choose files when they open a ticket or reply.
- On the admin ticket page, choose files under the reply box; a reply needs
  some text when it has files.
- Files download (never open in the page) for your admins and for the
  ticket's own department only.
- Files are kept in the `logbook-website-attachments` volume, not in MySQL.
  They are not scanned for viruses, so open them with the usual care.

### Email (Google Workspace)

Email is off until `SMTP_HOST` and `MAIL_FROM` are set in `.env`. With
Google Workspace:

1. In the support mailbox's Google Account, turn on 2-Step Verification and
   create an app password (Security > App passwords).
2. Set `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USERNAME` and
   `MAIL_FROM` to the support address, and `SMTP_PASSWORD` to the app
   password. Optionally set `MAIL_NOTIFY_TO` to send alerts somewhere else.
3. `docker compose up -d`.

What gets sent:

- **To you:** a new ticket goes to `MAIL_NOTIFY_TO` (or `MAIL_FROM`). A
  department's reply goes to whoever handles the ticket, or to the same
  address when nobody does.
- **To the department:** when you reply, the contact who opened the ticket
  gets a notice with a link to the portal. If that contact can no longer sign
  in, the primary contact gets it instead.
- **Follow-up:** the same contact gets the quiet-ticket reminder and the
  notice that the ticket was marked resolved.
- **To someone without a portal sign-in** who used a public form: your reply
  itself, since email is the only way to reach them.

Notices about portal tickets never include the message itself, so ticket
details never end up sitting in an inbox.

Emails are saved with the change they report, and the worker sends them
within a minute. A failed send is retried with a growing delay, up to 8
tries. The status line at the bottom of the admin dashboard opens to show how
many are waiting, any that could not be sent, and the last error. A failure
holds it open for seven days.

#### Answers people send by email

Set `IMAP_HOST=imap.gmail.com` and restart, and the worker reads new mail in
the support mailbox's inbox every two minutes. It signs in with `SMTP_USERNAME`
and `SMTP_PASSWORD` unless `IMAP_USERNAME` and `IMAP_PASSWORD` are set. In
Google Workspace, IMAP access must be on for the mailbox (Admin console > Apps
> Google Workspace > Gmail > End User Access).

- **Matching:** an answer is matched by the Message-ID of the email it replies
  to. If a mail program drops that, the tag in the subject, such as
  `[Message #12]`, is used, but only for people who wrote in through a public
  form and only from the address they gave.
- **What happens:** the new text is added to the conversation without the
  quoted history, and the request goes back to new or the ticket to waiting on
  you, even if it was closed. An answer from a different address says so.
- **Automatic replies** are added but change nothing else. **Returned mail**
  marks the reply it carried as not delivered.
- **Attached files** are named in the conversation but stay in the mailbox.
- **Your mailbox is only read.** Nothing is marked read, moved or deleted. Mail
  that answers none of the site's emails is skipped by its headers and not
  stored. Only the inbox is read, so a Gmail filter that archives answers hides
  them from the site.

The first read looks back seven days. The status line at the bottom of the admin
dashboard opens to show when the mailbox was last read, or why it could not be.

### Legal pages

The Terms of Service and Privacy Policy are Markdown in
`backend/content/legal/`. They are drafts for attorney review and stay
hidden (404, no footer link) until two things are true:
`LEGAL_PAGES_ENABLED=true`, and every fill-in field such as
`[BUSINESS NAME]` has been replaced. **Admin > Legal pages** shows each
page, whether it is live, and the fields still to fill in. The Support
Services Agreement is signed per customer, so it isn't a web page.

### security.txt

Set `SECURITY_CONTACT` to an email address or an `https://` page and the site
publishes `/.well-known/security.txt` (RFC 9116) so researchers know where to
report a problem. `Expires` is always six months ahead. `/security.txt`
redirects there. While the setting is empty both return 404.

### Our Story, "One place" and Accessibility pages

These are Markdown files in [`backend/content/`](backend/content/). Edit them
and redeploy; links in them are used as written.

### Screenshots and icons

The pictures on Home and Features are cut from screenshots of The Logbook's demo
department (made-up data) in the app's training guides, and saved in
`backend/app/static/img/screens/`. When those guides get new images, refresh
them from a checkout of the-logbook (needs Pillow 13 with WebP) and redeploy:

```sh
python3 scripts/refresh_screenshots.py /path/to/the-logbook
```

The small `clip-` pictures on Home and the `crop-` pictures on Home and Features
are cut out of those screenshots at fixed positions, so check them after a
refresh and adjust `CLIPS`, `CROPS` and `PHONE_CROPS` in the script if the
app's layout moved. `static/img/share.png` is the picture other sites show for a
link to ours: the station drawing beside the site's name, 1200 by 630.
The list of source files is at the top of the script; the page tests fail if a
page names a picture that is not there.

The cutaway fire station is drawn by a script (standard library only). Each room
stands for one module. To change the drawing, edit the script and run it; it
writes the Home drawing, the pictures and `station.css`, and a backend test
fails if they are out of date:

```sh
python3 scripts/draw_station.py
```

Icons come from Lucide and live in one sprite,
`backend/app/static/img/icons.svg`.

## Layout

```text
backend/
  app/            FastAPI app, worker, templates, static files
  alembic/        database migrations
  content/        the site's own Markdown pages
  tests/          pytest (unit + MySQL/Redis integration)
frontend/         customer portal (React, Vite, Tailwind); built into the image
docker-compose.yml
scripts/install.sh
```

## Deploy (Unraid, any Linux Docker host, or a cloud VM)

Needs Docker with Compose v2. On Unraid, follow [docs/unraid.md](docs/unraid.md),
which keeps the data in `appdata` folders. Before going live, work through
[docs/launch-checklist.md](docs/launch-checklist.md).

1. In Cloudflare Zero Trust, create a tunnel for this site (Networks >
   Tunnels > Create a tunnel > Cloudflared). Copy its token. Under Public
   Hostname, add `thelogbook.us` with service `http://api:8000`.
2. Clone this repository on the host and create `.env`:

   ```sh
   sh scripts/install.sh
   ```

   It asks for the public address and the tunnel token and generates the
   database passwords and keys. Optionally set `MYSQL_DATA` to a host folder
   such as `/mnt/user/appdata/logbook-website/mysql`.
3. Start it:

   ```sh
   docker compose up -d --build
   ```

   The `migrate` service applies database migrations before the API and
   worker start.
4. Create your admin account. This also enrols your authenticator app; scan
   the QR code it prints and enter a code to confirm:

   ```sh
   docker compose exec api python -m app.cli create-admin you@example.com
   ```

   Running it again for the same email resets the password and authenticator,
   removes that admin's passkeys and signs them out everywhere.
5. Put Cloudflare Access in front of the admin pages, so only you can reach
   the sign-in form. The app's own account lockout (5 wrong passwords locks
   the admin for 15 minutes) could otherwise be triggered by anyone who
   learns the admin email. In Cloudflare Zero Trust:
   - Access controls > Applications > Create new application > Self-hosted
     and private.
   - Add two public hostnames on your domain: path `admin` and path
     `admin/*`. A wildcard path does not cover its parent, so both are
     needed.
   - Add a policy with action Allow that includes only your email address,
     and enable a login method such as One-time PIN.
   - Create, then check in a private browser window that `/admin` and
     `/admin/login` both show the Cloudflare login first.
6. Optional: add a Cloudflare Turnstile site and put its keys in `.env`
   (`TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`), then
   `docker compose up -d`.

### Moving thelogbook.us from the old docs tunnel

The Logbook's `docs-site/` stack currently serves `thelogbook.us`. Once this
stack is running and `/help/` shows the docs (check it on a test hostname
first), move the `thelogbook.us` public hostname from the docs tunnel to this
site's tunnel in Cloudflare. Old docs links keep working through the
redirects above. The docs stack can then be stopped.

### Backups

The `backup` service backs up the database and the ticket attachments every
24 hours (`BACKUP_EVERY_HOURS`) and keeps 14 days (`BACKUP_KEEP_DAYS`). It
also backs up on start when the last good backup is older than that, so
`docker compose up -d` before an upgrade gives you a fresh one. `/help` is
rebuilt from GitHub and is not backed up.

Each backup is a folder such as `20261212T040000Z` with `db.sql.gz`,
`attachments.tgz` and `SHA256SUMS`. By default they go to the
`logbook-website-backups` volume. Set `BACKUP_DIR` to a host folder (for
example `/mnt/user/backups/logbook-website` on Unraid) and copy that folder
off the server as well; a backup on the same disk doesn't survive the disk.

```sh
docker compose logs backup                        # what it did
docker compose run --rm backup --now              # one backup now
sh scripts/restore.sh                             # list backups
sh scripts/restore.sh 20261212T040000Z --yes      # restore one
```

The database and attachments themselves live in Docker volumes unless you
set `MYSQL_DATA` and `ATTACHMENTS_DATA` to host folders. On Unraid, set
both: volumes live inside the Docker vDisk, which is lost if it is ever
recreated. An attachments folder must be owned by uid 10001
(`chown 10001:10001 <folder>`).

Restoring replaces all tables and attachments with the backup's copy, so
anything newer is lost, and everyone signs in again. It checks the backup
first while the site is still up, then stops the API, worker and backup
service, restores, and starts the stack again, which re-runs migrations.
The site is started again only when the restore worked or refused before
changing anything; if it fails or is interrupted part-way, the site stays
stopped so a half-restored copy is never served. Only one restore runs at a
time, backups and restores never overlap, and backup files are readable by
their owner only. A lock left by a backup that was stopped part-way names
the container that took it, and the next restore clears it once that
container has stopped.

### Upgrading

```sh
git pull
docker compose up -d --build
```

The ticket tools upgrade (migration `20261211_0003`) only adds columns and
tables and keeps every existing ticket. Tickets already waiting on you start
their response clock from their last activity. Rolling it back
(`alembic downgrade 20261211_0002`) deletes notes, time, hours, saved replies
and targets, so back up first.

The ticket reminder upgrade (migration `20261212_0008`) adds two empty columns.
Existing quiet tickets get their reminder on the first hourly check and are
resolved no sooner than the difference between the two settings after it.
Rolling it back (`alembic downgrade 20261212_0007`) only drops those columns.

The inquiry upgrade (migration `20261224_0009`) adds one table and three empty
columns. Existing quote requests, messages and tickets are unchanged. To undo
it, run `alembic downgrade 20261212_0008` before going back to the older
version; that deletes the replies saved on requests but keeps every ticket.

The mailbox upgrade (migration `20261224_0010`) adds one table and two empty
columns, and nothing is read until `IMAP_HOST` is set. Rolling it back
(`alembic downgrade 20261224_0009`) drops them; answers already added stay.

The passkey upgrade (migration `20261225_0011`) adds two empty tables and
changes no existing account. Rolling it back
(`alembic downgrade 20261224_0010`) deletes everyone's passkeys; they still sign
in with their password and authenticator code.

The follow-up upgrade (migration `20261230_0012`) adds one empty table. Rolling
it back (`alembic downgrade 20261225_0011`) deletes the follow-ups.

The sales upgrade (migration `20261230_0013`) adds two columns and changes no
existing quote or request. Rolling it back (`alembic downgrade 20261230_0012`)
drops them: quotes stay but are no longer tied to a request.

The lost sales upgrade (migration `20261230_0014`) adds two empty columns to
quotes and to quote requests. Rolling it back (`alembic downgrade
20261230_0013`) deletes the reasons saved in them.

The price list upgrade (migration `20261230_0015`) adds an empty table and marks
every existing quote line as paid once, so no total changes. Rolling it back
(`alembic downgrade 20261230_0014`) deletes the price list and which lines
repeat; the lines and totals stay.

The history upgrade (migration `20261230_0016`) adds one empty table. Rolling it
back (`alembic downgrade 20261230_0015`) deletes the calls and notes written
down since.

### Server commands

```sh
docker compose exec api python -m app.cli sync-content        # refresh content now
docker compose exec worker python -m app.cli build-help --force   # rebuild /help now
docker compose exec worker python -m app.cli check-videos     # look for new YouTube videos now
docker compose exec api python -m app.cli disable-admin you@example.com
```

The admin page also has a "Refresh content and help now" button.

### New YouTube videos

1. In the [Google Cloud console](https://console.cloud.google.com/), create or
   pick a project, then enable
   [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com).
2. Under [Credentials](https://console.cloud.google.com/apis/credentials),
   create an API key. Restrict it to YouTube Data API v3.
3. Set `YOUTUBE_API_KEY` in `.env` and run `docker compose up -d`. The first
   check runs when the worker starts.

To turn it off, empty `YOUTUBE_API_KEY` and run `docker compose up -d` again;
the next help build drops the videos it had added.

## Configuration

All settings are environment variables; see [`.env.example`](.env.example)
for the full list and [`backend/app/config.py`](backend/app/config.py) for
defaults and validation. No secret has a default.

## Development

```sh
cd backend
python3.15 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
black --check . && isort --check-only . && flake8
```

Integration tests need MySQL 8 and Redis. With Docker:

```sh
docker run -d --name website-mysql -p 3307:3306 -e MYSQL_ROOT_PASSWORD=rootpw \
  -e MYSQL_DATABASE=website_test -e MYSQL_USER=website -e MYSQL_PASSWORD=websitepw mysql:8.4
docker run -d --name website-redis -p 6380:6379 redis:7-alpine
export TEST_DATABASE_URL=mysql+aiomysql://website:websitepw@127.0.0.1:3307/website_test
export TEST_REDIS_URL=redis://127.0.0.1:6380/0
python -m pytest
```

Without those two variables the integration tests are skipped and the unit
tests still run.

The customer portal (Node 26):

```sh
cd frontend
npm ci
npm run format:check && npm run lint && npm run typecheck
npm test
npm run build   # writes frontend/dist
```

To serve your local build from the API, set `PORTAL_DIR` to the absolute path
of `frontend/dist`. `npm run dev` serves the portal with hot reload and
proxies `/api` and `/static` to an API on `127.0.0.1:8077`.

### Styles

Colours, type sizes, spacing, corners and shadows are defined once, as CSS
custom properties, in `backend/app/static/css/tokens.css`, with a dark-mode
value wherever one differs. `site.css` (admin and attachment pages) imports it.
`public.css` adds the public pages' look on top of `site.css`; their colours,
square corners and font (Public Sans) are the `.site-look` values in
`tokens.css`, which the shared header and footer use on /help too. The portal
has the same look: `frontend/index.html` links `tokens.css` and puts
`site-look` on the body, and `frontend/src/index.css` maps Tailwind's colours,
corners and font onto those values. Change a value there, not in the
stylesheets that use it. Keep every text colour at 7:1
contrast or better on the surfaces it sits on. A backend test fails if a
stylesheet or template uses a token that `tokens.css` does not define.

Templates link stylesheets, scripts and fonts with `{{ asset("css/public.css") }}`
(`backend/app/assets.py`). The address it gives has a version in it that
changes when any file in `backend/app/static/` does, so browsers and
Cloudflare never show a new page with the last version's files. Restart the
API after editing one of them to get a new version. Addresses without a
version still work.

## Credits

The logo, favicon and screenshots in `backend/app/static/img/` are copied from
The Logbook's repository, which is MIT licensed. The icons are from
[Lucide](https://lucide.dev) (ISC License). The font on the public pages is
[Public Sans](https://public-sans.digital.gov) (SIL Open Font License 1.1, see
`backend/app/static/fonts/public-sans-OFL.txt`).
