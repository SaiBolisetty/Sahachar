# Putting Business Brain on a server

This takes the whole service to one small server with HTTPS: the core, the operator console, the
owner's app, the customer pages and, if you use it, the WhatsApp webhook. For a demo without a server
of your own, see [A free demo on Render and Supabase](#a-free-demo-on-render-and-supabase) at the end.
For Google Cloud, see [On Google Cloud, in Mumbai](#on-google-cloud-in-mumbai).

## What is public and what is not

| Part | Port | Who reaches it |
|---|---|---|
| Owner's app, with bill and payment pages | 8630 | Everyone, through HTTPS. Owners sign in with a PIN. Customers open signed links. |
| WhatsApp webhook | 8620 | Meta, through HTTPS at `/webhook`. Every request must carry Meta's signature. |
| Operator console | 8610 | You only, through an SSH tunnel. It has no login and can open every business. |
| Core (MCP) | 8765 | Nothing outside the app container. |
| Database | 5432 | Nothing outside the compose network. |

The console must never get a public address. The compose file publishes it on the server's own
loopback, and the proxy has no route to it.

## What you need

- A server with Docker: 2 GB of memory is enough to start. A domain name pointed at it.
- A Vertex AI service account key and a Sarvam key, the same ones as in development.
- Ports 80 and 443 open. Nothing else.

## First start

```bash
git clone <your repository> brain && cd brain
cp deploy/.env.production.example deploy/.env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"      # run it four times, for the four secrets
nano deploy/.env                                                    # fill it in
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
docker compose -f deploy/docker-compose.yml logs -f app             # wait for "owner app http://0.0.0.0:8630"
```

The app container brings the database up to date by itself each time it starts. Caddy gets the
certificate on the first request, so the first page load takes a few seconds.

For push notifications, make the key once and put it in `deploy/.env` before owners sign in:

```bash
docker compose -f deploy/docker-compose.yml run --rm app python scripts/make_vapid.py
```

## Bringing an owner on

1. Open the console through a tunnel: `ssh -L 8610:127.0.0.1:8610 you@server`, then
   http://127.0.0.1:8610 on your own machine.
2. Create the business with the owner's phone number.
3. Press **Invite the owner** and send them the link. It works once, for seven days.
4. They open it, choose a six-digit PIN and are in. On Android, Chrome offers "Add to Home screen".
   On an iPhone it is Share, then "Add to Home Screen"; notifications need that step there.
5. Inside the app they tap **Turn on reminders** once.

A forgotten PIN is a new invite. It replaces the PIN and signs their phones out.

## Secrets that must not change

`SHARE_SECRET` is mixed into every PIN and signs every invite, bill and payment link. If it
changes, every owner has to be invited again and every link already sent stops working. The same
goes for `VAPID_PRIVATE_KEY` and reminders. Keep a copy of `deploy/.env` somewhere safe.

## Backups

The `backup` service writes a dump every night into `deploy/backups`. It never deletes: each
night's file replaces the one from the same weekday last week, and the first dump of each month is
kept under the month's name. Copy that folder off the server on a schedule of your own, and try a
restore once before you depend on it:

```bash
docker compose -f deploy/docker-compose.yml exec backup pg_restore -h db -U postgres -d brain --clean /backups/brain-Mon.dump
```

With a managed database such as Supabase, use its own backups and remove the `db` and `backup`
services as the compose file says.

## Knowing when something breaks

Set `ALERT_WEBHOOK` to a Slack or Discord incoming-webhook address. Every error is posted there
as one line: where it happened and the message. No traceback and nothing an owner wrote is sent.
The same error is reported at most once in five minutes.

`https://<your domain>/health` answers `{"status": "ok"}` and is what an uptime monitor should watch.

## Updating

```bash
git pull
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
```

Before a change to the prompt, a tool or the model goes out, run the replay set on your own
machine and compare with the baseline. That is in the README under "Change something safely".

## WhatsApp

Fill in the four `WHATSAPP_*` values and restart. In the Meta app dashboard set the webhook to
`https://<your domain>/webhook` with the same verify token, and subscribe to `messages`. Read
Meta's terms for AI assistants on the Business Platform first: whether this service is allowed
there is a decision to take before going live, not after.

## Telegram

Free, with no approval to wait for and no 24-hour rule, so it is the quickest way to put the
assistant in a chat app. In Telegram, open @BotFather, send `/newbot`, pick a name and a username
ending in `bot`, and put the token it gives in `TELEGRAM_BOT_TOKEN`. Restart. That is all: when
`OWNER_URL` is an https address the app registers `https://<your domain>/telegram/webhook` with
Telegram by itself; on a laptop with no https address it fetches messages by polling instead.

An owner opens the bot and taps **Share my number**. If that is the number their business was
set up with, the chat is tied to it, and from then on it works like WhatsApp: text, voice notes,
photos, yes/no buttons, reminders and the morning brief. `/stop` disconnects it.

Use a **second bot for a laptop**. Polling switches the bot's webhook off, so running the server's
bot on a laptop would stop it answering on the server until the server restarts.

## The operator console on a server

The console (port 8610) has no login of its own until you give it one, so by default it must stay
unreachable from outside the server. Two ways to use it:

**A. Through an SSH tunnel (no code, strongest).** Leave `CONSOLE_HOST=127.0.0.1`. From your laptop:

    ssh -L 8610:127.0.0.1:8610 user@your-server

then open `http://127.0.0.1:8610` as you do at home. Nothing is exposed.

**B. On its own address, behind the console's sign-in.**

1. `python scripts/admin_secret.py` prints `ADMIN_TOTP_SECRET` and the otpauth link; add the secret
   to your authenticator app. `python scripts/admin_secret.py --password` prints `ADMIN_PASSWORD_HASH`.
2. In `.env`: `ADMIN_USER`, `ADMIN_PASSWORD_HASH`, `ADMIN_TOTP_SECRET`, `CONSOLE_HOST=0.0.0.0`,
   `CONSOLE_URL=https://ops.<domain>`, `CONSOLE_BEHIND_PROXY=1`, optionally `ADMIN_ALLOW_IPS=1.2.3.4,5.6.7.8`
   and `ADMIN_SESSION_DAYS` (default 7).
3. Set `OPS_DOMAIN=ops.<domain>` in `deploy/.env`, take the `#` off the console block at the end of
   `deploy/Caddyfile`, and point the DNS at the server. Left on with no `OPS_DOMAIN`, that block stops Caddy.

With both secrets set, every console route except the customer pages (`/v`, `/o`, `/f`, `/bill`, `/pay`) and
`/health` needs the session; sign-in is at `/admin/login`; five wrong tries lock the account for fifteen
minutes; a code is accepted once; every action while signed in is written to `admin_audit`
(`GET /api/admin/audit`). The landing page never links to the console.

## On Google Cloud, in Mumbai

This puts the same setup on one Google Cloud server in Mumbai (asia-south1), so the data stays in India
and the reminder worker never sleeps. You run every step yourself: the scripts only prepare commands for
your own account. Nothing here touches the console's data or calls a model.

| What | Monthly cost from the credit |
|---|---|
| Server e2-small, 2 GB memory | about $15 |
| 30 GB disk and the fixed address | about $6 |

Gemini calls through Vertex AI come on top, at about ₹0.16 a message. Sarvam speech is billed by Sarvam.

Until a data agreement with owners exists, keep only test businesses on it.

### On your computer

1. Make the Vertex AI key in your Google Cloud project: a service account with the role "Vertex AI User",
   then a JSON key for it. Save the file outside this folder.
2. Make the server's settings. It asks for the Sarvam key without showing it; `--sarvam dev` copies the one
   in this computer's `.env` instead. Add `--domain app.your-domain.in` only if you have a domain to point at
   the server; without it the server uses a free name such as `34-93-10-20.sslip.io`.

   ```
   .venv/Scripts/python deploy/make_env.py --vertex-key C:/keys/sahachar-vertex.json
   ```

   Keep a copy of `deploy/.env` somewhere safe. Running the command again keeps its secrets.
3. Pack the code and the settings into one file, `.local/sahachar-deploy.tar.gz`:

   ```
   .venv/Scripts/python deploy/gcp/pack.py
   ```

### In Cloud Shell

Cloud Shell is the terminal button at the top right of the Google Cloud console. It has every tool needed.

4. Upload `sahachar-deploy.tar.gz`: the three-dot menu in Cloud Shell, then Upload.
5. Make the server once, then send the code and start it. The first start builds the app on the server and
   takes about ten minutes. The last line it prints is the app's address.

   ```
   gcloud config set project YOUR_PROJECT_ID
   mkdir -p ~/sahachar && tar xzf ~/sahachar-deploy.tar.gz -C ~/sahachar && cd ~/sahachar
   bash deploy/gcp/create_server.sh
   bash deploy/gcp/ship.sh
   rm ~/sahachar-deploy.tar.gz
   ```

6. Open the console through Cloud Shell. This keeps it off the internet. Leave the first command running,
   then press Web Preview at the top of Cloud Shell and choose "Preview on port 8080". This route has not
   been tried yet on a real Cloud Shell.

   ```
   gcloud compute ssh sahachar --zone asia-south1-a -- -N -L 8080:127.0.0.1:8610
   ```

   From there, create a business and invite its owner as in [Bringing an owner on](#bringing-an-owner-on).

### Updating

Pack again on your computer, upload the new archive to Cloud Shell, then:

```
tar xzf ~/sahachar-deploy.tar.gz -C ~/sahachar && cd ~/sahachar && bash deploy/gcp/ship.sh && rm ~/sahachar-deploy.tar.gz
```

Your other settings changes are applied. The secrets owners depend on (`SHARE_SECRET`, `VAPID_PRIVATE_KEY`)
and the database passwords are always kept from the server's own copy.

### Backups, stopping and the trial's end

The server writes a database dump every night. Copy them to Cloud Shell, then download them:

```
gcloud compute ssh sahachar --zone asia-south1-a --command "sudo tar czf - -C /opt/sahachar/deploy backups" > ~/sahachar-backups.tgz
```

To stop paying for the server while it is not needed, stop it; the disk and address still cost a little:

```
gcloud compute instances stop sahachar --zone asia-south1-a
gcloud compute instances start sahachar --zone asia-south1-a
```

The trial account closes 90 days after sign-up unless it is upgraded, and then the server stops and its data
can be lost. Take a backup before that date.

### Being found in search

Only your own domain is ever offered to search engines. On a test name (sslip.io, onrender.com, your own
machine) every page asks not to be listed, and `/robots.txt` turns crawlers away. On the real domain the
front page carries its title, description, preview picture and Telugu, Hindi and English versions
(`/?lang=hi`, `/?lang=en`), and `/sitemap.xml` lists them. The owner's app and every customer link always
ask not to be listed.

Once the domain is live, register it in Google Search Console (free): add the domain, prove you own it
with the DNS record it shows you, then submit `https://<your domain>/sitemap.xml`. Redraw the preview
picture with `python scripts/make_share_image.py` if the headline changes.

### If a step is refused

- **"Key creation is not allowed"** when making the Vertex key: your organisation blocks service account
  keys. An organisation admin can switch off the policy `iam.disableServiceAccountKeyCreation` for this project.
- **External IP refused** when the server is made: the policy `compute.vmExternalIpAccess` blocks it. An
  organisation admin can allow it for this project.
- **No HTTPS after five minutes:** `ship.sh` prints the app's and Caddy's last lines. The usual cause is that
  the domain does not point at the server yet, or that ports 80 and 443 are closed.

## A free demo on Render and Supabase

For showing the product, not for running it. The service sleeps when nobody has opened it for
fifteen minutes and takes about a minute to wake; there is no console on the host and no nightly
backup; the database pauses after a quiet week. Hosting costs nothing. The model and speech calls
are paid per use, as everywhere. Test data only, until there is a data agreement.

**How it is put together.** Render gives one public port, so `run.py` serves everything the
public needs on it: the owner's app with the customer pages, and `/webhook` passed on to the
WhatsApp channel inside the container. The operator console is not served there at all. You run
it on your own machine against the same database, which is the posture of the SSH tunnel above.
The whole service takes about 130 MB of memory, against Render's 512 MB.

### 1. The database on Supabase

1. New project, region Mumbai, a strong database password. Note the project reference, the part
   before `.supabase.co`.
2. Connect → **Session pooler**, port 5432. The direct address is IPv6-only and Render cannot
   reach it. The pooler address looks like
   `postgresql://postgres.<ref>:<password>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres`.
   That is `DATABASE_ADMIN_URL`.
3. `DATABASE_URL` is the same address with the user `app_login.<ref>` and a second password of your
   choosing. The first start creates that role with that password; nothing to do by hand. Behind
   the pooler a user is written `role.<ref>`, and the migration knows to create `app_login`.

Neon's free tier works the same way with its ordinary connection string, and never pauses a
project, only its compute, which wakes in under a second.

### 2. The service on Render

1. Push the repository to GitHub. In Render: New → Blueprint → that repository. `render.yaml` in
   the root describes the service, and Render asks for the values it cannot make up.
2. Fill in `DATABASE_URL`, `DATABASE_ADMIN_URL`, the model (`DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL`
   and `DEEPSEEK_MODEL`, or the `VERTEX_*` values with `AI_PROVIDER` removed), `SARVAM_API_KEY`,
   and the push key from `python scripts/make_vapid.py` as `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT`.
   Render generates `SHARE_SECRET` and `MCP_SERVICE_TOKEN`. Copy `SHARE_SECRET` somewhere safe:
   every PIN and every link depends on it, and the console on your machine needs the same one.
3. Deploy. The first build takes a few minutes. The log ends with `one port http://0.0.0.0:10000`,
   and `https://<name>.onrender.com/health` answers `{"status": "ok"}`. `OWNER_URL` and
   `PUBLIC_URL` need no setting: the service takes its own address from Render.
4. Keep it awake with a free uptime monitor (UptimeRobot, cron-job.org) opening `/health` every
   ten minutes. Render's free allowance is 750 instance hours a month, which is one service awake
   for the whole month. A second free service kept awake would run the allowance out.

### 3. Your console, on your own machine

The console needs the same database and the same secrets. Set them in the shell for that session,
so the development `.env` stays as it is (the environment wins over the file), and start with
`--no-worker` so that only the service delivers reminders:

```powershell
$env:DATABASE_URL = "<the app URL>"; $env:DATABASE_ADMIN_URL = "<the admin URL>"
$env:SHARE_SECRET = "<from Render>"; $env:VAPID_PRIVATE_KEY = "<the same key>"
$env:OWNER_URL = "https://<name>.onrender.com"; $env:PUBLIC_URL = $env:OWNER_URL
.venv/Scripts/python run.py --no-worker
```

Then as above: create the business, press **Invite the owner**, send the link. It opens on the
phone against Render. What you type in the console is saved in the database the phone reads.

### WhatsApp on the demo

The webhook address for the Meta dashboard is `https://<name>.onrender.com/webhook`. A sleeping
service loses nothing: Meta sends the message again, and it is handled once the service is awake.

### What the demo cannot show

Reminders at a set hour arrive only while the service is awake, which is why the monitor matters.
There is no backup unless you take one from your machine (`pg_dump` against the pooler address).
Supabase's free database is paused after a week without activity and has to be restored by hand
from its dashboard; a service kept awake keeps it active.
