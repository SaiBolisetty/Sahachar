# Putting Business Brain on a server

This takes the whole service to one small server with HTTPS: the core, the operator console, the
owner's app, the customer pages and, if you use it, the WhatsApp webhook.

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
3. Set `OPS_DOMAIN=ops.<domain>` for Caddy (the block is in `deploy/Caddyfile`) and point the DNS at the server.

With both secrets set, every console route except the customer pages (`/v`, `/f`, `/bill`, `/pay`) and
`/health` needs the session; sign-in is at `/admin/login`; five wrong tries lock the account for fifteen
minutes; a code is accepted once; every action while signed in is written to `admin_audit`
(`GET /api/admin/audit`). The landing page never links to the console.
