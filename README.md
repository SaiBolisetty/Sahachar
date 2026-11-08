# Sahachar

A voice-first assistant for Indian home and micro businesses. The owner talks to it in Telugu,
Hindi or English, the way they would talk to a helper standing next to them. It remembers people,
products, orders, money and promises as a graph that grows from conversation, and does the work.
It is also a general helper: it gives advice and ideas from its own knowledge, writes messages for
customers, and works out sums, always keeping its own knowledge apart from the owner's records.

The design is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). This file is how to run it.

## What is here

| Piece | Where | What it does |
|---|---|---|
| MCP core | `mcp_server/` | The business brain. 29 business tools plus operations tools. Validation, act-or-ask, arithmetic, memory and audit all live inside the tools. |
| Assistant | `channels/agent.py` | Gemini on Vertex AI, or a model behind the OpenAI-style API such as DeepSeek (`AI_PROVIDER` in `.env`; see `mcp_server/openai_style.py`). An MCP client of the core, nothing more. Replies stream line by line through the amount check. |
| Speech | `channels/speech.py` | Sarvam speech to text and text to speech. |
| Web console | `channels/web/` | The conversation with voice and photos, the back office (Today, Orders, Money, Customers, Products, Reminders, Stock, Shared links), the memory graph at `/graph`, and the worker for reminders and the morning brief. |
| Owner's app | `channels/web/owner.py` | The same app for an owner's phone, in Telugu, Hindi or English: sign-in with a PIN, one business, installable, with push notifications. Runs on port 8630. |
| WhatsApp | `channels/whatsapp/` | The same assistant on the owner's WhatsApp, through the Meta Cloud API. Starts only when its four settings are present. |
| Customer pages | `channels/public.py` | A shared list (price list, statement, orders, dues, a menu), a bill and a payment page, opened from signed links the owner forwards. |
| Replay test set | `evals/`, `scripts/replay.py` | 87 owner messages across six kinds of business, replayed against the live model and scored by code. |
| Database | `supabase/migrations/` | Postgres with pgvector. Runs on Supabase or the local Docker container. |

## Run it

Needs Docker, Python 3.11 and [uv](https://docs.astral.sh/uv/).

```bash
uv venv .venv --python 3.11
uv pip install --python .venv/Scripts/python.exe -r requirements.txt

docker compose up -d                              # Postgres + pgvector on port 5433
.venv/Scripts/python scripts/db_migrate.py        # applies supabase/migrations, creates the app role
.venv/Scripts/python run.py
```

Then open:

- http://127.0.0.1:8610 to talk to it. Type, or tap the mic. This is the operator console: no login, every business.
- http://127.0.0.1:8630 for the owner's app. Press **Invite the owner** in the console to get a sign-in link.
- http://127.0.0.1:8610/graph to watch the memory graph. Click a node, open a turn, drag the replay slider.

`.env` needs `VERTEX_CREDENTIALS` (a service account JSON, base64 or inline, or a path) and
`SARVAM_API_KEY`. Everything else has a default; see [.env.example](.env.example).

## Connect another assistant

The core is an ordinary MCP server at `http://127.0.0.1:8765/mcp`. In the console, press
**Connect an assistant** to create a token bound to one business, then for Claude Code:

```bash
claude mcp add --transport http business-brain http://127.0.0.1:8765/mcp --header "Authorization: Bearer <token>"
```

A token sees the business tools for its own business only. To run the core over stdio for a local
MCP host instead, bind it to one business with an environment variable:

```bash
BRAIN_SELLER=<seller id or phone> .venv/Scripts/python -m mcp_server
```

## Tests

```bash
.venv/Scripts/python -m pytest          # 163 tests against the dev database, through the MCP layer. No model calls.
.venv/Scripts/python scripts/replay.py  # the replay test set on the live model. Costs about twenty rupees a run.
bash scripts/db-test.sh                 # all migrations on a throwaway database, plus the SQL smoke test
.venv/Scripts/python scripts/live_check.py --voice    # a real Telugu conversation on Vertex AI and Sarvam. Costs a few paise.
```

## Change something safely

Before and after a change to the prompt, a tool or the model, run the replay set and compare:

```bash
.venv/Scripts/python scripts/replay.py --baseline evals/baseline.json     # what broke, what got fixed
.venv/Scripts/python scripts/replay.py --only money --repeat 3            # one area, three times (the model varies)
.venv/Scripts/python scripts/replay.py --thinking low --out run.json      # try a setting without editing .env
.venv/Scripts/python scripts/replay.py --stored                           # also replay what owners answered
```

Cases live in `evals/cases.yaml`. Each runs on a throwaway business and is scored on the tools
called, the reply and what ended up saved. `evals/baseline.json` is the last full run: 60 of 60.

## On a server

[docs/DEPLOY.md](docs/DEPLOY.md) takes it to one server with HTTPS, a database, nightly backups and
error alerts: `deploy/docker-compose.yml`, `deploy/Caddyfile` and `Dockerfile`.

## WhatsApp

Set `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET` and `WHATSAPP_VERIFY_TOKEN`
(see `.env.example`), start `run.py`, and point a public HTTPS address at
`http://127.0.0.1:8620/webhook`. In the Meta app dashboard, save that address as the webhook with
the same verify token and subscribe to `messages`. Only the phone number a business was created
with is answered. Text, voice notes, photos and button taps work. Voice replies are not sent.

## What is not built yet

- **WhatsApp against Meta itself.** The channel is built and tested against a stand-in for the Graph
  API. It has not yet talked to a real number: that needs the four credentials and a public address.
- **A bill as a picture on WhatsApp.** The console draws the bill and saves it as a PNG. On WhatsApp the
  bill goes as text with a link, because drawing a picture on the server needs an image library.
- **A UPI QR code.** A payment reminder carries the amount, the UPI id and a payment link.
- **A real deployment.** The image builds and the compose file is written, but it has not run on a
  server with a domain. Push notifications are tested at the protocol level, not yet on a real phone.
- **Sign-in by SMS code.** Owners sign in with an invite link and a PIN. There is no SMS provider.
- **OAuth for third-party assistants.** Tokens are static bearer tokens today.
- **Localised confirmation text.** Button labels follow the seller's language; the one-line summary
  on a confirmation card is English. The assistant's own sentence is in the owner's language.

## Things to know

- **The console's own sign-in.** On a laptop the operator console (8610) is open and must stay unreachable
  from outside the machine. Before it gets an address, set `ADMIN_PASSWORD_HASH` and `ADMIN_TOTP_SECRET`
  (both from `scripts/admin_secret.py`): then every console route except the customer pages needs a
  session from `/admin/login` (user name, password, authenticator code), five wrong tries lock the account,
  a code is accepted once, and every action while signed in is written to `admin_audit`. `docs/DEPLOY.md`
  has the Caddy block for `ops.<domain>` and the SSH-tunnel alternative.
- **The front page.** A visitor to the owner's app (`/` on port 8630, or `/site` on either app) sees
  the public landing page, `channels/web/static/site/index.html`, in Telugu, Hindi or English. It is
  served with a policy that names its one inline script by hash, so nothing else can run on it. Set
  `const CONTACT` at the top of its script to show a "write to us" address.
- **Catalogue photos are the one photo that is kept.** A photo sent in chat is read and dropped; one
  the owner puts on a product (Products screen, or "idi avakaya photo" in chat) is stored in the
  `files` table under the business's row-level security, shrunk on the phone first, and shown through
  a signed `/f/…` link. With photos, a shared price list opens as a catalogue grid. Because the
  consent text changed to say so, every owner is asked to agree again (version `2026-11-pilot-3`).
- **The calculator path.** The Today screen has a keypad: an amount, In or Out, how it was paid
  (cash, UPI, card) or what it was for (raw material, rent, salary...). Each tap is a turn through
  `record_money`, so it lands in the same ledger as a spoken entry; a payment from a known customer
  comes back with a receipt ready to forward. Money out is always booked under one of a fixed set of
  heads, whatever word was used; the Money screen's "Where the money went" sums today, this week and
  this month in code (`compute kind=money_summary`).
- The cost meter uses estimated rates set in the environment (`PRICE_*`, `USD_INR`, `SARVAM_*`).
  Set them to your real rates before trusting the rupee figure.
- Port 8000 was already in use on the development machine, so the console defaults to 8610.
- Semantic recall uses `gemini-embedding-2`. On short romanised Telugu sentences its similarity
  scores sit close together, so name matching leads and meaning adds at most three nodes of context.
