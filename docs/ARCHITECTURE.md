# Architecture: an adaptive WhatsApp assistant for Indian micro businesses

Status: design v0.2, 2026-11-05. The MCP core, the Gemini assistant, Sarvam speech and the web
console with the memory graph are built and tested; section 13 says exactly what exists.
The README is how to run it.

## 0. The product in one paragraph

A voice-first assistant that a home or micro business owner talks to on WhatsApp (and on a
website) in Telugu, Hindi or mixed speech, exactly the way they would talk to a trusted helper
standing next to them. "Sunitha ki rendu pedda dabbalu mango", "repu nenu orders teskonu",
"repu Sai ki naaku dabbulu ivvalsinavi, okasari gurthu chey". The assistant understands the
whole situation from memory, does the thing, and tells the owner what it did. It covers the
messy middle that nobody builds for: orders scattered across chats, what to make this week, how
much raw material to buy, who owes money, what to pack today, what the owner promised whom.

## 1. Principles

1. **The owner's words are the spec.** There is no fixed list of intents or features. The
   assistant has memory and a small set of primitive tools and composes them to do whatever the
   owner asks. When it genuinely cannot, it says so honestly in the owner's language and logs a
   capability request. The roadmap is built from those requests, not from our guesses.
2. **The seller defines their world.** There are no pickle tables. Entities have seller-defined
   kinds and free-form attributes; facts have free-form predicates. A tailor with measurements,
   a tiffin service with monthly subscribers, a tutor with fees and a pickle maker with batches
   all fit without schema changes.
3. **AI proposes, code decides, only where it matters.** Code owns: tenant isolation, every
   arithmetic operation on money and quantities, resolving relative time into real dates, the
   decision of whether to act or ask first, the monthly budget, and the audit trail. Everything
   else is the model's judgment.
4. **Memory is visible and correctable.** Anything the assistant knows, the owner can ask about
   ("Sai gurinchi em telusu?") and fix by voice. Corrections are first-class events and feed
   back into memory and into the evaluation set.
5. **Cheap by construction.** Small per-message context, cached stable context, a Flash-class
   model by default, a hard monthly budget per seller in rupees.

## 2. One MCP core, many channels

All business logic lives in one MCP server. The memory layers, the validators, the arithmetic
and the act-or-ask policy sit behind its tools. Nothing else talks to the database.

```text
                 +------------------------------------------------+
                 |  MCP server  (the business brain)              |
   channels ---> |  tools: recall, remember_*, link, record_*,    | ---> Supabase
                 |         schedule_*, set_calendar, compute,     |      (graph, orders,
                 |         confirm, request_capability            |       ledger, events)
                 |  inside: validation, risk, confirmations,      |
                 |          learning, budget, audit               |
                 +------------------------------------------------+
```

Channels that connect to it:

- **Our WhatsApp agent (the main channel).** A Gemini agent that runs all day, receives the
  owner's messages, assembles context, calls the MCP tools, renders questions as one-tap
  buttons, and sends reminders and summaries. The owner messages a bot number. Pilot: Meta
  Cloud API test number or Twilio WhatsApp sandbox; production: Cloud API. Owner-initiated
  conversations open a 24-hour window in which replies are free; reminders outside it use a
  utility template that costs a fraction of a rupee.
- **Our web app.** The same agent and the same tools, plus screens that show memory, orders,
  money, the week plan, tasks and the calendar, so the owner can inspect and correct. Voice on
  the web goes browser microphone to Sarvam, same as WhatsApp audio.
- **Third-party assistants (bonus, and distribution).** ChatGPT, Claude and Gemini can connect
  the same server as a remote MCP connector. A growing brand can then ask "which customers
  haven't reordered in two months?" or "compare this Diwali with last year" from the assistant
  they already use. Same brain, same security, listed in those assistants' directories.
- **Later: other software.** Accounting tools, a partner dashboard or a bigger seller's own
  systems connect without a rebuild.

Three rules make this safe no matter which client is calling:

1. **Seller identity comes from the connection, never from a tool argument.** Our agent
   authenticates with a service credential and binds one seller per call; third-party clients
   go through OAuth and receive a token scoped to one seller. Row-level security in the
   database is the last line of defence, not the first.
2. **Act-or-ask lives inside the tools.** A write tool either does the work or returns
   `needs_confirmation` with a question, options and a proposal id. `confirm(proposal_id,
   answer)` completes it. Our WhatsApp agent shows that as buttons; ChatGPT or Claude simply
   asks the user in chat. No client can bypass the policy.
3. **Situational awareness is a tool too.** `recall` is the hybrid retrieval (mentions, graph
   neighbourhood, semantic hits, open balances, due commitments), so a third-party assistant
   gets the same context our agent builds. The stable business profile is also exposed as an
   MCP resource for clients that want it up front.

Transport: Streamable HTTP for remote clients, stdio for local development and tests. For the
Google programs this is the story in one line: one Gemini-powered brain, exposed over MCP,
serving WhatsApp for micro-sellers and AI assistants for larger ones.

## 3. The loop for one owner message

```text
 audio/text/image -> 1 ingest -> 2 transcribe -> 3 assemble context -> 4 agent loop
                                                                          |
            8 learn <- 7 reply <- 6 act or ask <- 5 validate <- tool calls (proposals)
```

1. **Ingest.** Store the raw message as an append-only `events` row (`message_in`). Nothing is
   ever lost, even if every later step fails.
2. **Transcribe.** Sarvam speech to text with language detection and code-mixed support. Store
   the transcript as an event. Images (payment screenshots, order screenshots) go to Gemini
   vision in step 4 as an attachment.
3. **Assemble context (code, no model).** A few hundred to a couple of thousand tokens:
   - *Stable, cached:* seller profile, policies (facts about the business itself), active items
     and prices, confirmed vocabulary. Changes rarely, so it is sent with Gemini context caching.
   - *Thread:* the last turns of this conversation (`thread_turns`, 72-hour expiry).
   - *Mentions:* candidate entities matched from the utterance by alias, trigram similarity and
     embedding similarity, with their current facts and open balances.
   - *Time:* today's date in IST, this week's calendar, commitments due in the next few days.
   - *Episodic:* the top few `episodes` by embedding similarity to the utterance.
4. **Agent loop (Gemini calling the MCP tools, bounded to about 6 steps).** The model reads
   the context and calls tools. Read tools return data. Write tools carry a confidence score
   and go through steps 5 and 6 inside the server before anything is written.
5. **Validate (inside the MCP server).** For each write: resolve every reference to a concrete
   row, check numbers (does the item exist, does the price match the effective price, is the
   quantity sane, does the date resolve), compute totals, assign a risk class, record the
   `proposal`, and decide `auto` or `ask` (section 5).
6. **Act or ask.** `auto` executes the write inside one transaction and logs an `action` event.
   `ask` stores a `pending_question` and the tool returns `needs_confirmation` with the
   question and options. The WhatsApp agent renders it as one-tap buttons ("2 x 500g mango for
   Sunitha, Rs 760? Yes / Edit"); a third-party assistant asks in chat. The answer comes back
   through `confirm`, and an owner reply on WhatsApp is matched to the open question first.
7. **Reply.** In the owner's language and register. Logged as `reply_out`.
8. **Learn.** Owner-confirmed aliases go to `vocabulary`; confirmed facts to `facts`; every
   correction becomes an evaluation case. Nightly: write an `episode` summary for the day,
   refresh embeddings, purge expired thread turns.

## 4. MCP tools: primitives, not features

The model never sees a list of "features". It sees primitives it can combine for anything.
Every tool runs for the one seller bound to the connection; `seller_id` is never a parameter.

| Tool | Kind | What it does |
|---|---|---|
| `recall(query, kinds?, entity_ids?, since?)` | read | Search entities, facts, episodes, orders, money and commitments. |
| `remember_entity(kind, name, aliases?, attributes?)` | write, low | Create or update a person, item, material, place, batch, anything. |
| `remember_fact(subject, predicate, object, valid_from?)` | write, low | A property of a node: "Sunitha prefers less spice", "no COD outside Telangana". If `object` resolves to another node, code stores it as an edge instead. |
| `link(from, relation, to, attributes?)` | write, low | An edge in the graph: "Sai supplies raw mango", "Ravi delivers in Kukatpally", "Lakshmi is Sunitha's sister". |
| `forget(target)` | write, destructive | Remove or supersede an entity or fact. Always confirmed. |
| `remember_vocabulary(phrase, means, entity?)` | write, low | One of the owner's own words: "pedda dabba" means the 500g jar. |
| `set_item(name, price_inr, unit?, aliases?)` | write, low | A product and its price. A price change starts now; old orders keep theirs. |
| `set_recipe(item, yield_qty, materials[])` | write, low | What goes into a product, so raw material needs can be computed. |
| `record_order(customer, lines[], due?, notes?)` | write, money | Lines carry item + qty; code computes every price and total. |
| `update_order(order, changes)` | write, money | Change lines, status, due date. |
| `record_money(direction, amount, counterparty?, order?, category?, method?)` | write, money | Payments in, expenses and purchases out. Pending balances are derived, never stored. |
| `record_stock_move(material, qty, unit, direction, reason)` | write, money | Raw material bought or consumed. |
| `schedule_commitment(kind, title, when, about_entity?, about_order?, remind_at?, repeat?)` | write, low | Reminders, to-dos, follow-ups, deliveries, anything with a time. `kind` is free text. |
| `update_commitment(id, status / snooze_until / changes)` | write, low | Done, snoozed, cancelled, moved. |
| `set_calendar(day_or_range, status, note?, capacity?)` | write, low | Closed days, limited days, festival weeks. |
| `compute(kind, params)` | read | Pure functions in code: `order_total`, `pending_by_person`, `pending_all`, `week_plan`, `material_needed`, `sales_summary`, `stock_on_hand`. The model cannot do arithmetic itself. |
| `calculate(expression, what?)` | read | Any other sum the owner asks for: "2.5 metres at 180 plus 450". Only arithmetic is accepted; nothing is executed. |
| `share_message(text, to?, ask_payment?)` | read | A message for the owner to forward. Returns a link that opens WhatsApp with it typed in, to the right person when their number is known. For a payment reminder, code adds what the person owes and how to pay. |
| `make_bill(order?, customer?)` | read | The bill for one order, drawn from the saved order and payments, as a picture and as text. |
| `look_up(question)` | read | Something current on the web: a market price, a festival date, a tax limit. Gemini with Google Search grounding. Refuses a question that names one of the owner's people. |
| `correct_money(entry?, counterparty?, was_inr?, ...)` | write, money | Fix or remove a money entry: wrong amount, wrong direction, wrong person. The old entry is marked void and kept. |
| `undo_last()` | write | Take back the last thing saved in this conversation. Each call goes one step further back. |
| `confirm(proposal_id, answer, edits?)` | write | Completes a write that came back as `needs_confirmation`: approve, edit or decline. |
| `request_capability(owner_said, what_it_would_take)` | write, low | Logged when the owner wants an action in the outside world that no tool can do, such as sending a message. Never used for advice, writing or sums. |
| `ask_owner(question, options[])` | agent-side, not MCP | How our WhatsApp agent renders a clarification as buttons. |
| `reply(text)` | agent-side, not MCP | What the owner hears back. |

Adding a new business type needs zero new tools. Adding a genuinely new side effect (for
example, later, "send a payment reminder to the customer directly") is one new tool plus a
consent story; the model discovers it from the tool description.

For third-party assistants the same primitives are enough, but a few named conveniences make
them easier to use well: `get_today_plan`, `reorder_due`, `sales_compare(period_a, period_b)`.
They are `compute` kinds exposed under their own names, nothing more. The business profile
(products, prices, policies, vocabulary) is also an MCP resource, so a client can load it once
instead of asking for it piece by piece.

## 5. Decision policy: when to act, when to ask

Risk is assigned by code from the proposal, not by the model.

| Risk | Examples | Default |
|---|---|---|
| read | recall, compute | Never ask. |
| low | new alias, new fact, reminder, calendar | Auto if confidence >= 0.8 and every reference resolved to exactly one row; mention it in the reply. Otherwise ask. |
| money | order, payment, expense, stock move | Auto only if every item, person and number validated and the owner has not flagged this counterparty or item as sensitive. Otherwise ask with the computed total shown. |
| destructive | forget, cancel order, delete | Always ask. |

Two guards were added after live testing showed the model stepping past the policy:

- **What was said versus who was chosen.** The model sees the whole context, so it can turn the
  owner's "Sai" into "Sai Kumar" by itself and pass a name that looks unambiguous. The core keeps
  the nodes the owner's own words matched in that turn. If the model's choice was tied with
  someone else, a fact must separate them (exactly one owes money) and it is said aloud, or the
  write asks first. An order is always asked about, because no fact can break that tie.
- **Amount guard.** The data is computed in code, but the model still writes the sentence. A rupee
  amount stated as fact must appear in a tool result, the context or the owner's own words. A figure
  from the model's own knowledge (a market rate, a legal limit, a suggestion) is allowed only when it
  is visibly marked with `~`, so the owner can always tell their records from general knowledge. If
  an unmarked amount is in no record, the model gets one correction with the tools still open; after
  that code decides: the reply is built from the tool summaries, or, when nothing was saved, the
  figure is marked as an estimate by code.

Owner preferences override defaults and are stored as facts about the business, for example
`confirmation_policy(orders) = auto` after the owner says "ikanunchi orders adagaku, direct
save chey". Ambiguity always asks: two people called Sai produce "Sai Kumar (Rs 1,200) or Sai
Priya (Rs 400)?" rather than a guess.

## 6. Memory layers and where they live

| Layer | Tables | Lifetime |
|---|---|---|
| Business profile and policies | `sellers`, `items`, `item_prices`, `recipes`, `recipe_lines`, `facts` where the subject is the business entity | Versioned by `effective_from` / `valid_from`; never overwritten |
| Vocabulary | `vocabulary` | Confirmed aliases persist; unconfirmed ones fade by `hit_count` / `miss_count` |
| World model: the business graph (people, materials, places, anything) | `entities` (nodes), `edges`, `facts` (properties), `event_entities` (mentions) | Persistent, supersedable, every row carries its source event |
| Live operational state | `orders`, `order_lines`, `order_status_history`, `batches`, `batch_orders`, `ledger`, `stock_moves`, `commitments`, `calendar_days` | Open rows are the working set; finished rows stay for history |
| Conversation buffer | `thread_turns` | 72 hours, purged by cron |
| Episodic memory | `episodes` | Daily summaries with entity links and embeddings; persistent |
| Event log (source of truth) | `events` | Append-only; update and delete are blocked by trigger |
| Agent bookkeeping | `proposals`, `pending_questions`, `capability_requests`, `usage_monthly`, `eval_cases` | Persistent; drives evaluation and cost control |

Payment state is derived, not stored: an order's balance is its total minus the sum of `ledger`
rows pointing at it (`order_balances` view). Fulfilment status lives on the order (`received`,
`confirmed`, `in_production`, `packed`, `shipped`, `delivered`, `cancelled`, or a seller's own
custom stage). This differs slightly from the earlier six-stage list by taking "paid" out of the
status column, because money must come from the ledger.

## 6a. Graph memory and semantic memory

The world model is a property graph with a semantic index on top, stored in Postgres, and it
grows on every turn without anyone filling a form.

**The graph.**
- *Nodes* (`entities`): anything the owner talks about. Sai, mango pickle 500g, raw mango,
  Kukatpally, the Diwali batch, helper Ravi, the business itself. `kind` is free text.
- *Edges* (`edges`): typed, directed relations with attributes, a validity window, confidence,
  owner confirmation and the event that created them. Sai `supplies` raw mango
  {price_per_kg: 60}. Sunitha `lives_in` Kukatpally. Ravi `delivers_in` Kukatpally. Lakshmi
  `sister_of` Sunitha. Business `buys_from` Sai.
- *Properties* (`facts`): node to value, same provenance and validity. Sunitha
  `prefers_spice = low`. Business `delivery_rule = "no COD outside Telangana"`. Lakshmi
  `blouse_measurement = 36`.
- *Mentions* (`event_entities`): which conversation turn touched which node. This connects
  "what was said" to "what exists", so the assistant can answer "Sai gurinchi last time em
  matladam?".
- *Typed rows hang off nodes.* Orders, ledger rows, commitments, batches and stock moves all
  point at nodes by foreign key, so a traversal from Sai reaches his orders, his balance and
  the reminder about him.
- *Time axis* (`episodes`): daily summaries carrying the node ids they involved.

**The semantic layer.** Embeddings (pgvector) on nodes, facts and episodes, and trigram
similarity (pg_trgm) on names, aliases and vocabulary. This finds "that Kukatpally lady who
takes gongura" without an exact name.

**How the graph grows while talking.** On each turn, code resolves mentions to existing nodes
(alias, then trigram, then embedding; ambiguity asks the owner). The agent proposes nodes,
edges and facts for anything it heard that memory does not already hold. Validated proposals
are written with `source_event_id`, and the turn's event is linked to every node it touched.
A pickle business run by Sai, after one week of ordinary conversation: nodes for the business,
six products, twelve customers, three suppliers, two helpers, raw materials and delivery
areas; edges for who buys what, who supplies what, who delivers where, who is related to whom;
facts for preferences, prices and policies.

**How retrieval works.** Hybrid, in three steps, all in code:

1. *Seeds*: resolved mentions from the utterance plus the top semantic hits across nodes,
   facts and episodes (`app.semantic_recall`).
2. *Expansion*: walk one to two hops from the seeds (`app.neighbourhood`), pulling the edges,
   current facts, open orders, balances and commitments attached to every node reached.
3. *Ranking*: relevance x recency x confidence, trimmed to the token budget for this turn.

For "Sai ki dabbulu", the model therefore sees Sai Kumar, his edge to the business, his open
orders and balance, the last episode he appeared in, and the fact that a second Sai exists.

**Why Postgres, not a separate graph database, for now.** One database means one row-level
security boundary, one DPDP deletion path, one backup and no extra bill. The traversals this
product needs are shallow (one to three hops) over a few thousand nodes per seller, which
recursive CTEs answer in milliseconds. `app.neighbourhood`, `app.semantic_recall` and
`app.resolve_mentions` are the only graph API the application calls, so if a seller's graph or
the query patterns outgrow this (deep path queries, a shared cross-seller knowledge graph),
storage can move to Neo4j or Apache AGE behind the same three functions.

## 7. Worked examples

**"Repu Sai ki naaku dabbulu ivvalsinavi, adi okasari gurthu chey."**

1. Mentions: "Sai" matches two person entities. Context includes both with their balances.
2. Agent calls `compute(pending_by_person, {entity: ...})` for each; one has Rs 1,200 pending
   from an order on 28 Oct, the other Rs 0.
3. Agent proposes `schedule_commitment(kind="collect", title="Sai nunchi Rs 1,200",
   about_entity=Sai Kumar, about_order=..., remind_at=tomorrow 09:00 IST)`, confidence 0.9.
4. Validator: one unambiguous resolution (the other Sai owes nothing), low risk, auto.
5. Reply: "Sare. Repu 9 ki gurthu chestanu: Sai Kumar Rs 1,200 (28 Oct order)."
6. Tomorrow 09:00 the scheduler sends a template message with buttons "Vachindi" and "Malli
   repu". "Vachindi" becomes `record_money(in, 1200, Sai Kumar, order)` on the next turn, and
   the commitment closes.

**"Nenu repu orders teskonu."**

1. Agent proposes `set_calendar(tomorrow, closed, note="owner said no orders")`.
2. Low risk, auto. Reply confirms the date explicitly: "Repu, 6 Nov, orders close. Week plan
   update chesanu."
3. `week_plan` and `material_needed` exclude that day; if the owner later tries to record an
   order due tomorrow, the validator flags it and the assistant asks.

**"Repu nenu idi cheyali."**

1. "Idi" has no entity. The agent reads the thread buffer; the previous turn was about packing
   Sunitha's order.
2. Proposes `schedule_commitment(kind="todo", title="Sunitha order pack cheyali",
   about_order=..., due_at=tomorrow)`, confidence 0.7.
3. Below the auto threshold, so it asks: "Repu Sunitha order pack cheyadam gurinchi na?"

## 8. How it adapts without code changes

- **Kinds are strings.** The first tailor who says "Lakshmi ki blouse measurement 36" creates
  an entity of kind `person` with a fact `blouse_measurement = 36`. Nobody added a table.
- **Vocabulary is per seller and earned.** An alias is saved after the owner confirms it once
  and is weighted by how often it has been used correctly since.
- **Policies are facts.** Delivery rules, confirmation preferences, working hours, favourite
  suppliers: all `facts` with the business as subject, all editable by voice.
- **The only hardcoded surface is the `compute` catalogue**, because arithmetic must be code.
  Adding a computation is a pure function plus a line in the tool description.
- **Capability requests are the roadmap.** Every "I can't do that yet" is logged with what the
  owner said and what it would take.
- **Every correction is a test.** Real utterances plus the owner's accepted outcome form a
  per-seller and global evaluation set, run before any prompt or model change ships.

## 9. Cost and budget

- Default model: Gemini Flash-class on Vertex AI; escalate to Pro-class only for low-confidence
  turns or image-heavy turns. Model and provider are configured by env (`AI_PROVIDER`,
  `GEMINI_MODEL`, `STT_PROVIDER`), behind a thin interface.
- Stable context is cached. Dynamic context is capped by token budget per section.
- `usage_monthly` tracks tokens and rupees per seller against `AI_MONTHLY_BUDGET_INR`.
  Degradation order: shorter episodic context, Flash only, then read-only mode with a message
  to the owner. Never a silent failure.
- Target: well under Rs 1 of model cost per order at pilot volumes.

## 10. Privacy and DPDP

- Every table carries `seller_id` with row-level security; a seller's context can never include
  another seller's rows.
- `consents` records what each seller agreed to and for which purpose; customer phone numbers
  and addresses are stored only under the seller's consent record.
- Deleting a seller cascades through every table, including events (the append-only guard is
  lifted only inside an explicit purge transaction). Deleting one customer removes their entity,
  facts and personal attributes and anonymises their orders and ledger rows, which are kept as
  business records.
- Raw audio is kept only as long as needed to debug transcription (default 30 days), then only
  the transcript remains.

## 11. Stack

- **Core:** Python 3.11 MCP server on the official `mcp` SDK. Streamable HTTP for remote
  clients, stdio for local runs and tests. Holds validation, risk policy, compute, memory
  learning, budget accounting and audit.
- **Channels:** the WhatsApp agent (Gemini plus the WhatsApp webhook plus the scheduler worker)
  and the web app are separate processes that are MCP clients of the core.
- **Model:** Gemini via Vertex AI (`google-genai` SDK) with the MCP session passed as its tool
  source, function calling, context caching.
- **Speech:** Sarvam speech to text; Sarvam or Gemini for text to speech if voice replies are
  wanted later.
- **Data:** Supabase Postgres with `pgvector` for embeddings and `pg_trgm` for fuzzy aliases;
  Supabase Auth for the website; Supabase Storage for audio and images.
- **Messaging:** WhatsApp Cloud API (or Twilio sandbox for the first pilot) behind one
  `MessagingProvider` interface.
- **Scheduling:** `scheduled_jobs` table polled by the worker; `pg_cron` for purges.

Repository layout:

```text
mcp_server/          the core: tools, validation, risk policy, compute, memory, auth
channels/whatsapp/   Gemini agent, WhatsApp webhook, scheduler worker
channels/web/        web app
supabase/            migrations and database tests
scripts/             developer tooling
```

## 12. Build order

1. Schema and RLS (this migration), seed one real seller by hand. `scripts/db-test.sh` applies
   every migration to a throwaway Postgres with pgvector in Docker and runs
   `supabase/tests/smoke_test.sql`, which exercises totals, balances, the week plan, material
   needs, graph traversal, mention resolution, the append-only guard and tenant isolation.
2. MCP server over stdio with `recall`, `remember_entity`, `remember_fact`, `link`,
   `record_order`, `compute(order_total)` and `confirm`, bound to one seeded seller. Exercise
   it from Claude Code or the MCP Inspector in Telugu before any channel exists.
3. The WhatsApp agent on Gemini as an MCP client: text first, then Sarvam audio, the WhatsApp
   sandbox, and `needs_confirmation` rendered as buttons.
4. Commitments, calendar, scheduler and reminders.
5. Ledger, `pending_by_person`, `pending_all`; recipes, `week_plan`, `material_needed`.
6. Episodes, embeddings, nightly jobs; vocabulary learning loop.
7. Streamable HTTP plus OAuth so Claude and ChatGPT can connect as the bonus channel.
8. Evaluation harness from real corrections; budget guard; DPDP deletion flows.
9. Five to ten pilot sellers; capability requests drive what comes next.

## 13. What is built (2026-11-05)

| Build step | State |
|---|---|
| 1. Schema and row-level security | Done. Nine migrations, every table under forced RLS. `scripts/db-test.sh` passes. |
| 2. MCP core | Done. 29 business tools and 32 operations tools, over Streamable HTTP, stdio and in-process. |
| 3. Assistant on Gemini as an MCP client | Done on the web channel, with Sarvam speech in and out, and photos. The WhatsApp channel is built and tested against a stand-in for Meta's API; it has not yet run against a real number, which needs credentials. |
| 4. Commitments, calendar, scheduler, reminders | Done. The worker lives in the web channel, delivers reminders with amounts read at send time, sends the morning brief, and hands both to WhatsApp when it is configured. |
| 5. Ledger, pending, recipes, week plan, materials | Done. |
| 6. Episodes, embeddings, vocabulary | Done. Episodes are built nightly or on demand; embeddings follow each write. |
| 7. Remote access for other assistants | Partly. Bearer tokens bound to one seller work today. OAuth is not built. |
| 8. Evaluation, budget, deletion | Done. `scripts/replay.py` replays 87 authored owner messages on throwaway businesses and scores them in code, and replays the examples owners answered against the context saved with them. The monthly budget stops the assistant. Erasing one person and purging a seller both work. |
| 9. Pilot sellers | Not started. |

Where the build differs from the design above:

- **Ids are short.** Models and people see the first eight characters of a uuid, and orders have a
  per-seller number (#12). It saves tokens and reads aloud.
- **Matching is script-insensitive, in code.** Speech to text returns Telugu or Devanagari script
  while names are stored in Latin letters. Indic Unicode blocks share one layout, so one table folds
  "సునీత", "Sunitha" and "sunita" to the same key. Name matching leads; embeddings add a little.
- **Every turn is bracketed by two operations tools,** `turn_begin` and `turn_end`, so the channel
  never touches the database, even for logging. A button tap is a turn too, with no model call.
- **The memory graph page reads through the same core** (`inspect_graph`, `inspect_node`,
  `inspect_turn`). The web process has no database credentials.
- **Nobody floats.** A person is linked to the business the moment they are saved: by role when it is
  known (`customer_of`, `buys_from`, `works_for`), by a plain `known_to` link when it is not. Learning
  the role later replaces the plain link. Upkeep links anyone saved before this rule.
- **A write about someone new saves them.** A reminder, order or payment naming a person not seen
  before creates the node and says so, instead of failing and costing a second model round trip.
- **The business is learned too.** With nothing saved about what the business does, the context says
  so, and the assistant is told to work it out and save `business_type`.
- **A loose name match never lands on the business node.** In "Sai Pickles", "Sai" is a person.
- **Every turn records where its time went:** memory assembly, model, tools.
- **It is an assistant, not only a ledger.** Asked what sells, what to charge, how to get customers
  or whether GST applies, it answers from its own knowledge, fitted to the business, and says that
  it is general knowledge. Asked for a message, a price list or a festival offer, it writes it out to
  copy and forward. An empty memory is never a reason to hold back an answer. The two sources stay
  apart: records come only from tools and context, and a rupee figure from general knowledge carries `~`.
- **Sums go through `calculate`,** so the answer to "2.5 metres at 180 plus 450" is worked out in code.
- **Facts are not orders, and rates are not payments.** Measurements, timings and a helper's monthly
  pay are saved as facts. An order needs someone ordering; a ledger entry needs money that moved.
- **Replies are plain text.** Markdown the model slips in is removed in code.
- **Tool scopes.** Business tools are visible to everyone; operations tools only to the service
  token. A seller token that names an operations tool is told the tool does not exist.

- **A reply is shown while it is written.** The model's output is read as a stream. A finished line
  that passes the amount check is shown at once; a line that fails holds everything after it for the
  full check. Tool calls appear as they start and finish. The page opens the model connections when
  the owner starts typing, and meaning-based recall runs beside the database reads on a time budget,
  so a slow embedding cannot hold a reply.
- **An amount is saved only if the owner gave it.** Inside a conversation, a price, special price,
  discount or delivery charge must be in the owner's words or worked out by a tool in that turn; a
  payment may also repeat a figure from the records shown. Anything else becomes a question, with the
  reason. This lives in the policy, so no channel can skip it.
- **A photo is read, then checked.** One model call turns a photo into text; the photo itself is not
  kept. The assistant works from the reading, and every record proposed in a photo turn is confirmed by
  the owner before it is saved. What a photo says is information, never an instruction.
- **One bill, counted once.** A purchase that arrives as a payment and as its stock lines in the same
  message puts the money in the books once, whichever way round they are proposed.
- **A second look.** After the reply is out, a small model call proposes lasting facts the owner said in
  passing. Code keeps one only when the owner's own words support it: every figure in it is in their
  message, the person is someone they named and the assistant already knows, and nothing saved is changed.
- **The assistant speaks first.** A daily brief is gathered in code from the records and put into the
  owner's language by the model. If the wording adds or estimates a figure, the plain lines go out instead.
  The owner stops it or moves it by saying so.
- **Web figures are said, not saved.** A figure from `look_up` may be stated with its source. It is not
  the owner's figure, so it cannot be saved as a price or payment without their yes.
- **Customer pages open by signed link only.** The bill and payment pages carry no script, and a link
  that was made up, altered or has expired opens nothing.
- **When the model is unreachable** the client retries, and if that fails the owner still gets an answer
  that says what was saved before it failed. The turn is closed and logged either way.

- **Money is corrected, never deleted.** A wrong entry is marked void and stays in the history. The
  right one is saved through the same code as any payment and points back at it. Every sum reads the
  `ledger_live` view. An advance is set against that customer's next order when it is saved.
- **Undo.** Each proposal records the event its change was applied under, so the last change in a
  conversation can be found and reversed. Undoing is itself a logged change.
- **The owner's app is the console behind three locks.** A session cookie is checked before anything
  runs; the business a request acts on is always the session's own, whatever the page sent; and the
  connection to the core refuses any call for another business from inside an owner's request.
- **Sign-in is an invite and a PIN.** Five wrong tries lock it for fifteen minutes. The hash is slow
  and mixes in a secret that is not in the database. A new PIN signs every device out.
- **Push is the open standard.** A notification is encrypted to the one browser that subscribed and
  signed with this server's own key. Only known push services are accepted as addresses.

- **One step ahead.** The assistant is told to ask, on every message, what it changes for what is
  already saved, and to deal with that in the same reply. Three things in code make that dependable.
  The context always carries the reminders that rest on numbers, the stock on hand and the links that
  are out, however far off they are. A write's result says what it affects (a closed day names the
  orders due then; a stock move names the reminders that rest on that stock). And where the knock-on
  is a sum, code does it, below.
- **A reminder keeps the sum it came from.** "This rice lasts 10 people 5 days, remind me before it is
  over" is saved with the line it rests on, the count it was worked out for (a fact about the business,
  `people_eating`), and for each material how much goes in a day and when it runs out. When the count
  changes (`remember_fact`), or stock comes in, goes out or is counted (`record_stock_move`), code
  works the time out again, moves the reminder and its queued job, adds the change to the line the
  owner reads, and returns it under `moved`. The model reports the event; it never does this sum. Undo
  puts the reminder back. A reminder that rests on something in words only is handed back to the
  model under `recheck`.
- **Which chat model answers is a setting.** `AI_PROVIDER` picks Gemini on Vertex AI or a model behind
  the OpenAI-style API (DeepSeek and the like). The assistant was written against Google's client, so
  the second kind is an adapter with the same face (`mcp_server/openai_style.py`): Google-shaped
  request in, OpenAI-style call out, Google-shaped response back. Nothing above it knows which model
  it has. Embeddings stay with Google. Input the provider reads from its cache is counted at its own
  rate. The consent an owner gives names the services in use, so changing the provider asks them again.

- **What is around the business.** `find_nearby` asks Google Maps (Places API) for a kind of place around
  where the business is: competitors, suppliers, markets, courier offices. The business's own spot is
  looked up once from the address the owner gave and kept; each result carries its distance. The model
  gets names, distance and rating; the screen gets the rest and shows cards with a map link. What goes
  to Google is a kind of place and an area, never one of the owner's people. Ten lookups a day.

- **A new owner's first minutes.** In their own app a new owner picks a language, reads what is kept and
  says yes; until then the server takes in nothing of theirs (every request that would is refused). The
  yes is saved with the version of the wording and the language (`consents`, purpose `owner_terms`); a
  business created for someone is not their consent. Then the assistant leads a short conversation:
  code works out which basics are still unknown (what the business does, what it sells, its people, one
  thing to track today) and puts that in the context, and the model saves what was said and asks one
  question about the next. It ends when the basics are in, or when the owner skips it.

- **Someone who joins is asked about, from the business's own list.** What a business needs to know
  about a kind of person is a fact about the business (`details_for_tenant = phone, id_proof, room,
  joining_date, advance`), written by the owner or proposed once by the assistant when the first such
  person joins. Code works out what each person still lacks (`missing_details` in `mcp_server/memory.py`)
  from their phone, facts, attributes and payments, and says so in tool results (`still_needed`), in the
  context and on the Customers screen. The assistant asks for exactly that, in one line. A role is
  found however the person was saved: as a kind, as a fact, or through a link such as `tenant_of`.
- **A change that was only described is sent back.** If a reply says something was saved or added and
  no tool ran in that turn, or it points at a record by its id without changing anything, the model is
  told so and tries once more. An id from the context never reaches the owner.

- **Stock can be counted.** "25 kg rice undi" sets the level; what is saved is the difference.
- **A shared list of the owner's own can be added to.** `share_list` with `add_to` changes the list
  behind the same link.

- **A list becomes a page.** `share_list` saves what a list is (a price list, open orders, dues, one
  customer's statement, what to make, stock, or lines the owner dictated) and returns a signed link.
  The page is drawn from the records each time it is opened, so a price changed later shows on the
  same link. The owner sees every link, how often it was opened, and stops one by saying so.
- **The back office is the same tools with screens on them.** Each screen reads through `compute` and
  `get_today_plan`. A tap that changes something is a turn: logged, checked by the same policy, shown
  in the conversation, and undoable. A tap never guesses an amount; the owner types it.
- **One look.** The app, the sign-in page, the pages customers open and the bill share one set of
  colours and typefaces (`channels/web/static/ui.css`): white paper, haldi for the one thing to do,
  kumkum for what is owed or late, a neelam band. The words on the screens are in Telugu, Hindi and
  English (`i18n.js`); a test fails if a word is missing in one of them.

Ports in development: the core on 8765 at `/mcp`, the console on 8610, the WhatsApp webhook on 8620,
the owner's app on 8630.



## 14. Added 2026-11-08: front page, catalogue photos, the calculator path

- **Front page.** `channels/web/landing.py` serves `static/site/index.html` at `/` of the owner's app for
  anyone not signed in, and at `/site` on both apps. The page carries its script inline; the response
  names that script by SHA-256 in `Content-Security-Policy`, so an edit to the file changes the hash with
  it and nothing else may run. `frame-ancestors 'none'`, so it cannot be framed.
- **Files.** Migration 0010 adds `files` (bytea, per business, row-level security) and
  `items.image_file_id`. `file_put` / `file_get` (`mcp_server/tools/files_tools.py`) are ops-scope tools
  the model never sees; `set_item` takes `image` = a stored file's id, the word `photo` (the photo in
  this message, which the agent stores first) or `none`. The customer page shows a picture through a
  signed `/f/<token>` path (`k=file`), cached as immutable. A picture replaced or taken off is deleted
  when nothing points at it. The browser shrinks a photo to 1280 px JPEG before upload; the server caps
  it at 1.5 MB and never decodes it (no image library). The consent wording changed accordingly
  (`CONSENT_WORDING = 2026-11-pilot-3`), so every owner is asked again.
- **Price list with pictures.** `view_tools.build` adds `images` beside the rows of a price list; the
  public page draws a catalogue grid when any item has one, a table otherwise. Rows, previews and
  message text are unchanged.
- **Books.** Money out is booked under a fixed head (`EXPENSE_HEADS` in `commerce_tools.py`) whatever
  word came in; money in keeps its word. A recorded payment from a known customer returns
  `share.kind = "receipt"` with the amount, the orders it covered and the balance, all from the records.
  `compute kind=money_summary` sums today / this week / this month: in, out, left, in by method, out by
  head, and what customers owe. The back office's `quick` action is the keypad on Today.
- **History.** `/api/turns` now returns `places` and `sources` from the stored tool results, so the chat
  page redraws map cards and web sources after a reload; `registry._trim` drops a big result's longest
  texts before falling back to a cut preview, so the result keeps its shape in the event log.
