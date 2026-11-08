-- 0001_init.sql
-- Initial schema for the adaptive WhatsApp assistant for Indian micro businesses.
-- Target: Supabase Postgres 15+ (also runs on vanilla Postgres with pgvector).
-- Design: see docs/ARCHITECTURE.md.
--
-- Shape in one breath:
--   events          append-only source of truth (every message, proposal, action, correction)
--   entities/edges/facts/event_entities   the business graph, grown on every turn
--   items/orders/ledger/recipes/batches   typed rows because code does the arithmetic
--   commitments/calendar_days/scheduled_jobs   time: promises, closed days, reminders
--   episodes        daily summaries with embeddings (time axis of the graph)
--   proposals/pending_questions/capability_requests/usage_monthly/eval_cases   agent bookkeeping
-- Every tenant table carries seller_id and is protected by row-level security.

create extension if not exists pgcrypto;
create extension if not exists vector;
create extension if not exists pg_trgm;

create schema if not exists app;

-- ---------------------------------------------------------------------------
-- Tenant resolution
-- Web requests carry seller_id as a custom claim in the Supabase JWT.
-- The API/worker runs `select set_config('app.seller_id', '<uuid>', true)` at the start of
-- each transaction and connects with a role that does NOT bypass RLS (never service_role
-- for per-seller work).
-- ---------------------------------------------------------------------------
create or replace function app.current_seller_id() returns uuid
language sql stable as $$
  select coalesce(
    nullif(current_setting('app.seller_id', true), '')::uuid,
    (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'seller_id')::uuid
  );
$$;

create or replace function app.touch_updated_at() returns trigger
language plpgsql as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

-- Append-only guard. Lifted only inside an explicit purge transaction
-- (DPDP deletion): `select set_config('app.allow_purge', 'on', true)`.
create or replace function app.block_mutation() returns trigger
language plpgsql as $$
begin
  if coalesce(current_setting('app.allow_purge', true), '') = 'on' then
    if tg_op = 'DELETE' then return old; else return new; end if;
  end if;
  raise exception '% rows cannot be changed or deleted here (set app.allow_purge = on inside a purge transaction)', tg_table_name;
end;
$$;

-- ===========================================================================
-- Tenancy
-- ===========================================================================
create table sellers (
  id                 uuid primary key default gen_random_uuid(),
  phone              text not null unique,                 -- owner's WhatsApp number, E.164
  display_name       text,
  business_name      text,
  primary_language   text not null default 'te',           -- te, hi, te-en (mixed), ...
  timezone           text not null default 'Asia/Kolkata',
  settings           jsonb not null default '{}'::jsonb,   -- custom order stages, default reminder hour, ...
  business_entity_id uuid,                                 -- the node that represents "my business"
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);
create trigger sellers_touch before update on sellers
  for each row execute function app.touch_updated_at();
-- Deleting a seller is a DPDP purge: it must be deliberate (app.allow_purge = on).
create trigger sellers_delete_is_purge before delete on sellers
  for each row execute function app.block_mutation();

create table seller_users (
  seller_id    uuid not null references sellers(id) on delete cascade,
  auth_user_id uuid not null,                              -- auth.users.id (Supabase Auth)
  role         text not null default 'owner',              -- owner | helper | viewer
  created_at   timestamptz not null default now(),
  primary key (seller_id, auth_user_id)
);

create table consents (
  id                uuid primary key default gen_random_uuid(),
  seller_id         uuid not null references sellers(id) on delete cascade,
  subject_kind      text not null,                         -- seller | customer | helper | ...
  subject_entity_id uuid,                                  -- null when the subject is the seller
  purpose           text not null,                         -- assistant_operation | reminders | ...
  granted_at        timestamptz not null default now(),
  revoked_at        timestamptz,
  source_event_id   uuid
);
create index consents_subject on consents (seller_id, subject_entity_id);

-- ===========================================================================
-- Event log: the source of truth. Append-only.
-- ===========================================================================
create table events (
  id              uuid primary key default gen_random_uuid(),
  seller_id       uuid not null references sellers(id) on delete cascade,
  occurred_at     timestamptz not null default now(),
  channel         text not null,          -- whatsapp | web | scheduler | system
  kind            text not null,          -- message_in | transcript | proposal | action | question | answer | correction | reply_out | reminder_sent | error
  actor           text not null,          -- owner | assistant | system
  thread_key      text,                   -- groups turns: owner phone, or a web session id
  parent_event_id uuid references events(id),
  payload         jsonb not null default '{}'::jsonb,
  media_ref       text,                   -- storage path for audio / image
  model           text,
  tokens_in       integer,
  tokens_out      integer,
  cost_inr        numeric(10,4)
);
create index events_seller_time on events (seller_id, occurred_at desc);
create index events_thread      on events (seller_id, thread_key, occurred_at desc);
create index events_kind        on events (seller_id, kind, occurred_at desc);
create trigger events_append_only before update or delete on events
  for each row execute function app.block_mutation();

-- Short conversation buffer (72 h). Purged by app.purge_expired().
create table thread_turns (
  id         uuid primary key default gen_random_uuid(),
  seller_id  uuid not null references sellers(id) on delete cascade,
  thread_key text not null,
  role       text not null,               -- owner | assistant
  text       text not null,
  event_id   uuid references events(id) on delete set null,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null default now() + interval '72 hours'
);
create index thread_turns_lookup on thread_turns (seller_id, thread_key, created_at desc);
create index thread_turns_expiry on thread_turns (expires_at);

-- ===========================================================================
-- The business graph. Seller-defined. Grows on every turn.
-- ===========================================================================

-- Nodes. kind is free text normalised to lower case:
-- business | person | item | material | place | batch | device | ... whatever the seller has.
create table entities (
  id                  uuid primary key default gen_random_uuid(),
  seller_id           uuid not null references sellers(id) on delete cascade,
  kind                text not null,
  name                text not null,
  aliases             text[] not null default '{}',
  phone               text,                               -- people, E.164
  attributes          jsonb not null default '{}'::jsonb,
  status              text not null default 'active',     -- active | archived | merged
  merged_into         uuid references entities(id),
  embedding           vector(768),                        -- text-embedding-005 / gemini-embedding with 768 dims
  created_by_event_id uuid references events(id) on delete set null,
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now()
);
create index entities_seller_kind on entities (seller_id, kind) where status = 'active';
create index entities_name_trgm   on entities using gin (name gin_trgm_ops);
create index entities_aliases     on entities using gin (aliases);
create index entities_phone       on entities (seller_id, phone) where phone is not null;
create index entities_embedding   on entities using hnsw (embedding vector_cosine_ops);
create trigger entities_touch before update on entities
  for each row execute function app.touch_updated_at();

alter table sellers
  add constraint sellers_business_entity_fk
  foreign key (business_entity_id) references entities(id) deferrable initially deferred;

-- Edges. Typed, directed, with validity and provenance.
-- Sai -supplies-> raw mango {price_per_kg: 60};  Sunitha -lives_in-> Kukatpally;  business -buys_from-> Sai
create table edges (
  id              uuid primary key default gen_random_uuid(),
  seller_id       uuid not null references sellers(id) on delete cascade,
  from_entity_id  uuid not null references entities(id) on delete cascade,
  relation        text not null,
  to_entity_id    uuid not null references entities(id) on delete cascade,
  attributes      jsonb not null default '{}'::jsonb,
  confidence      numeric(3,2) not null default 1.00,
  confirmed       boolean not null default false,       -- owner stated or confirmed it
  valid_from      timestamptz not null default now(),
  valid_to        timestamptz,
  source_event_id uuid references events(id) on delete set null,
  created_at      timestamptz not null default now(),
  check (from_entity_id <> to_entity_id)
);
create index edges_from on edges (seller_id, from_entity_id, relation) where valid_to is null;
create index edges_to   on edges (seller_id, to_entity_id,   relation) where valid_to is null;
create unique index edges_unique_open on edges (seller_id, from_entity_id, relation, to_entity_id)
  where valid_to is null;

-- Properties of a node. predicate is free text normalised to lower case.
-- Sunitha.prefers_spice = "low";  business.delivery_rule = "no COD outside Telangana";  Lakshmi.blouse_measurement = 36
create table facts (
  id                uuid primary key default gen_random_uuid(),
  seller_id         uuid not null references sellers(id) on delete cascade,
  subject_entity_id uuid not null references entities(id) on delete cascade,
  predicate         text not null,
  object_value      jsonb not null,
  confidence        numeric(3,2) not null default 1.00,
  confirmed         boolean not null default false,
  embedding         vector(768),                        -- of "subject predicate value" text
  source_event_id   uuid references events(id) on delete set null,
  valid_from        timestamptz not null default now(),
  valid_to          timestamptz,
  superseded_by     uuid references facts(id),
  created_at        timestamptz not null default now()
);
create index facts_subject   on facts (seller_id, subject_entity_id, predicate) where valid_to is null;
create index facts_predicate on facts (seller_id, predicate) where valid_to is null;
create index facts_embedding on facts using hnsw (embedding vector_cosine_ops);

-- Mentions: which turn touched which node.
create table event_entities (
  seller_id uuid not null references sellers(id) on delete cascade,
  event_id  uuid not null references events(id) on delete cascade,
  entity_id uuid not null references entities(id) on delete cascade,
  role      text,                                         -- mentioned | created | updated | subject
  primary key (event_id, entity_id)
);
create index event_entities_entity on event_entities (seller_id, entity_id);

-- Seller vocabulary. "pedda dabba" -> 500g jar;  "same as last time" -> pattern repeat_last_order
create table vocabulary (
  id               uuid primary key default gen_random_uuid(),
  seller_id        uuid not null references sellers(id) on delete cascade,
  phrase           text not null,
  language         text,
  target_kind      text not null,                        -- entity | value | pattern
  target_entity_id uuid references entities(id) on delete cascade,
  target_value     jsonb,
  confirmed        boolean not null default false,
  hit_count        integer not null default 0,
  miss_count       integer not null default 0,
  last_used_at     timestamptz,
  source_event_id  uuid references events(id) on delete set null,
  created_at       timestamptz not null default now()
);
create unique index vocabulary_unique on vocabulary
  (seller_id, lower(phrase), coalesce(target_entity_id, '00000000-0000-0000-0000-000000000000'::uuid));
create index vocabulary_phrase_trgm on vocabulary using gin (phrase gin_trgm_ops);

-- ===========================================================================
-- Commerce core. Typed because code, never the model, does the arithmetic.
-- ===========================================================================

-- Every item is also a node (aliases, facts and edges live there).
create table items (
  id         uuid primary key default gen_random_uuid(),
  seller_id  uuid not null references sellers(id) on delete cascade,
  entity_id  uuid not null references entities(id) on delete cascade,
  name       text not null,                               -- "Mango pickle 500g"
  unit       text not null default 'pc',                  -- pc | g | kg | ml | l | hour | month | ...
  attributes jsonb not null default '{}'::jsonb,          -- {"base":"mango pickle","size_g":500}
  active     boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (seller_id, entity_id)
);
create trigger items_touch before update on items
  for each row execute function app.touch_updated_at();

create table item_prices (
  id              uuid primary key default gen_random_uuid(),
  seller_id       uuid not null references sellers(id) on delete cascade,
  item_id         uuid not null references items(id) on delete cascade,
  price_inr       numeric(12,2) not null check (price_inr >= 0),
  effective_from  timestamptz not null default now(),
  effective_to    timestamptz,
  source_event_id uuid references events(id) on delete set null
);
create index item_prices_lookup on item_prices (item_id, effective_from desc);

create or replace function app.price_at(p_item uuid, p_at timestamptz default now())
returns numeric language sql stable as $$
  select price_inr
  from item_prices
  where item_id = p_item
    and effective_from <= p_at
    and (effective_to is null or effective_to > p_at)
  order by effective_from desc
  limit 1;
$$;

-- Recipe: making yield_qty of item.unit consumes these materials.
create table recipes (
  id             uuid primary key default gen_random_uuid(),
  seller_id      uuid not null references sellers(id) on delete cascade,
  item_id        uuid not null references items(id) on delete cascade,
  yield_qty      numeric(12,3) not null check (yield_qty > 0),
  notes          text,
  effective_from timestamptz not null default now(),
  effective_to   timestamptz
);
create index recipes_item on recipes (item_id) where effective_to is null;

create table recipe_lines (
  id                 uuid primary key default gen_random_uuid(),
  seller_id          uuid not null references sellers(id) on delete cascade,
  recipe_id          uuid not null references recipes(id) on delete cascade,
  material_entity_id uuid not null references entities(id) on delete cascade,
  qty                numeric(12,3) not null check (qty >= 0),
  unit               text not null
);
create index recipe_lines_recipe on recipe_lines (recipe_id);

-- Orders. Fulfilment status only; payment state is derived from the ledger.
create table orders (
  id                 uuid primary key default gen_random_uuid(),
  seller_id          uuid not null references sellers(id) on delete cascade,
  customer_entity_id uuid references entities(id) on delete set null,
  status             text not null default 'received',   -- received | confirmed | in_production | packed | shipped | delivered | cancelled | seller-defined
  placed_at          timestamptz not null default now(),
  due_at             timestamptz,
  subtotal_inr       numeric(12,2) not null default 0,
  discount_inr       numeric(12,2) not null default 0 check (discount_inr >= 0),
  delivery_inr       numeric(12,2) not null default 0 check (delivery_inr >= 0),
  total_inr          numeric(12,2) not null default 0,
  notes              text,
  attributes         jsonb not null default '{}'::jsonb,
  source_event_id    uuid references events(id) on delete set null,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);
create index orders_open     on orders (seller_id, status, due_at) where status not in ('delivered','cancelled');
create index orders_customer on orders (seller_id, customer_entity_id, placed_at desc);

create table order_lines (
  id             uuid primary key default gen_random_uuid(),
  seller_id      uuid not null references sellers(id) on delete cascade,
  order_id       uuid not null references orders(id) on delete cascade,
  item_id        uuid references items(id) on delete set null,
  description    text not null,                          -- free text when item_id is null (ad hoc things)
  qty            numeric(12,3) not null check (qty > 0),
  unit           text not null default 'pc',
  unit_price_inr numeric(12,2) not null,                 -- filled from app.price_at when omitted
  line_total_inr numeric(12,2) generated always as (round(qty * unit_price_inr, 2)) stored
);
create index order_lines_order on order_lines (order_id);
create index order_lines_item  on order_lines (seller_id, item_id);

create table order_status_history (
  id          uuid primary key default gen_random_uuid(),
  seller_id   uuid not null references sellers(id) on delete cascade,
  order_id    uuid not null references orders(id) on delete cascade,
  from_status text,
  to_status   text not null,
  changed_at  timestamptz not null default now(),
  event_id    uuid references events(id) on delete set null
);
create index order_status_history_order on order_status_history (order_id, changed_at);

-- Totals are always computed here, never by the model.
create or replace function app.orders_before_write() returns trigger
language plpgsql as $$
begin
  new.total_inr  := new.subtotal_inr - new.discount_inr + new.delivery_inr;
  new.updated_at := now();
  return new;
end;
$$;
create trigger orders_total before insert or update on orders
  for each row execute function app.orders_before_write();

create or replace function app.orders_status_history() returns trigger
language plpgsql as $$
begin
  if tg_op = 'INSERT' then
    insert into order_status_history (seller_id, order_id, from_status, to_status, event_id)
    values (new.seller_id, new.id, null, new.status, new.source_event_id);
  elsif new.status is distinct from old.status then
    insert into order_status_history (seller_id, order_id, from_status, to_status)
    values (new.seller_id, new.id, old.status, new.status);
  end if;
  return null;
end;
$$;
create trigger orders_history after insert or update on orders
  for each row execute function app.orders_status_history();

create or replace function app.order_lines_before_write() returns trigger
language plpgsql as $$
begin
  if new.unit_price_inr is null and new.item_id is not null then
    new.unit_price_inr := app.price_at(new.item_id, now());
  end if;
  if new.unit_price_inr is null then
    raise exception 'order line needs a price: item % has no effective price', new.item_id;
  end if;
  return new;
end;
$$;
create trigger order_lines_price before insert or update on order_lines
  for each row execute function app.order_lines_before_write();

create or replace function app.order_lines_after_write() returns trigger
language plpgsql as $$
declare
  v_order uuid;
begin
  if tg_op = 'DELETE' then v_order := old.order_id; else v_order := new.order_id; end if;
  update orders
     set subtotal_inr = coalesce((select sum(line_total_inr) from order_lines where order_id = v_order), 0)
   where id = v_order;
  return null;
end;
$$;
create trigger order_lines_total after insert or update or delete on order_lines
  for each row execute function app.order_lines_after_write();

-- Production batches and which order lines they cover.
create table batches (
  id          uuid primary key default gen_random_uuid(),
  seller_id   uuid not null references sellers(id) on delete cascade,
  item_id     uuid not null references items(id) on delete cascade,
  planned_qty numeric(12,3) not null check (planned_qty > 0),
  actual_qty  numeric(12,3),
  planned_for date not null,
  status      text not null default 'planned',           -- planned | in_progress | done | cancelled
  attributes  jsonb not null default '{}'::jsonb,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index batches_plan on batches (seller_id, planned_for, status);
create trigger batches_touch before update on batches
  for each row execute function app.touch_updated_at();

create table batch_orders (
  seller_id     uuid not null references sellers(id) on delete cascade,
  batch_id      uuid not null references batches(id) on delete cascade,
  order_line_id uuid not null references order_lines(id) on delete cascade,
  qty           numeric(12,3) not null check (qty > 0),
  primary key (batch_id, order_line_id)
);

-- Money. Payments in, purchases and expenses out. Balances are derived.
create table ledger (
  id                     uuid primary key default gen_random_uuid(),
  seller_id              uuid not null references sellers(id) on delete cascade,
  direction              text not null check (direction in ('in','out')),
  amount_inr             numeric(12,2) not null check (amount_inr > 0),
  counterparty_entity_id uuid references entities(id) on delete set null,
  order_id               uuid references orders(id) on delete set null,
  category               text,                           -- payment | refund | purchase | expense | salary | ...
  method                 text,                           -- upi | cash | bank | cod | ...
  occurred_at            timestamptz not null default now(),
  note                   text,
  attributes             jsonb not null default '{}'::jsonb,
  source_event_id        uuid references events(id) on delete set null,
  created_at             timestamptz not null default now()
);
create index ledger_order        on ledger (order_id) where order_id is not null;
create index ledger_counterparty on ledger (seller_id, counterparty_entity_id, occurred_at desc);
create index ledger_time         on ledger (seller_id, occurred_at desc);

-- Raw material movements.
create table stock_moves (
  id                 uuid primary key default gen_random_uuid(),
  seller_id          uuid not null references sellers(id) on delete cascade,
  material_entity_id uuid not null references entities(id) on delete cascade,
  direction          text not null check (direction in ('in','out')),
  qty                numeric(12,3) not null check (qty > 0),
  unit               text not null,
  reason             text,                               -- purchase | batch | wastage | correction
  batch_id           uuid references batches(id) on delete set null,
  ledger_id          uuid references ledger(id) on delete set null,
  occurred_at        timestamptz not null default now(),
  source_event_id    uuid references events(id) on delete set null
);
create index stock_moves_material on stock_moves (seller_id, material_entity_id, occurred_at desc);

-- ===========================================================================
-- Time: promises, closed days, scheduled work.
-- ===========================================================================
create table commitments (
  id                    uuid primary key default gen_random_uuid(),
  seller_id             uuid not null references sellers(id) on delete cascade,
  kind                  text not null,                   -- free: reminder | todo | collect | pay | deliver | follow_up | call | ...
  title                 text not null,
  details               text,
  about_entity_id       uuid references entities(id) on delete set null,
  about_order_id        uuid references orders(id) on delete set null,
  due_at                timestamptz,
  remind_at             timestamptz,
  recurrence            text,                            -- RFC 5545 RRULE, null for one-off
  status                text not null default 'open',    -- open | done | snoozed | cancelled
  snoozed_until         timestamptz,
  created_from_event_id uuid references events(id) on delete set null,
  completed_event_id    uuid references events(id) on delete set null,
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now()
);
create index commitments_due    on commitments (seller_id, status, coalesce(remind_at, due_at));
create index commitments_entity on commitments (seller_id, about_entity_id) where status = 'open';
create trigger commitments_touch before update on commitments
  for each row execute function app.touch_updated_at();

create table calendar_days (
  seller_id       uuid not null references sellers(id) on delete cascade,
  day             date not null,
  status          text not null default 'open',          -- open | closed | limited
  note            text,
  capacity        jsonb,                                  -- {"orders":20} or {"kg":{"mango":10}}
  source_event_id uuid references events(id) on delete set null,
  primary key (seller_id, day)
);

create table scheduled_jobs (
  id            uuid primary key default gen_random_uuid(),
  seller_id     uuid not null references sellers(id) on delete cascade,
  run_at        timestamptz not null,
  job_type      text not null,                           -- send_reminder | nightly_episode | ...
  payload       jsonb not null default '{}'::jsonb,
  commitment_id uuid references commitments(id) on delete cascade,
  status        text not null default 'queued',          -- queued | running | done | failed | cancelled
  attempts      integer not null default 0,
  last_error    text,
  locked_at     timestamptz,
  created_at    timestamptz not null default now()
);
create index scheduled_jobs_due on scheduled_jobs (run_at) where status = 'queued';

-- ===========================================================================
-- Episodic memory: the time axis of the graph.
-- ===========================================================================
create table episodes (
  id           uuid primary key default gen_random_uuid(),
  seller_id    uuid not null references sellers(id) on delete cascade,
  period_start timestamptz not null,
  period_end   timestamptz not null,
  summary      text not null,                            -- a few sentences, in the seller's language
  highlights   jsonb not null default '[]'::jsonb,       -- [{"type":"promise","text":"...","entity_id":"..."}]
  entity_ids   uuid[] not null default '{}',
  embedding    vector(768),
  created_at   timestamptz not null default now()
);
create index episodes_seller_time on episodes (seller_id, period_start desc);
create index episodes_entities    on episodes using gin (entity_ids);
create index episodes_embedding   on episodes using hnsw (embedding vector_cosine_ops);

-- ===========================================================================
-- Agent bookkeeping
-- ===========================================================================
create table proposals (
  id         uuid primary key default gen_random_uuid(),
  seller_id  uuid not null references sellers(id) on delete cascade,
  event_id   uuid not null references events(id) on delete cascade,   -- the turn that produced it
  tool_name  text not null,
  args       jsonb not null,
  confidence numeric(3,2),
  risk       text not null,                              -- read | low | money | destructive
  validation jsonb not null default '{}'::jsonb,         -- resolved refs, computed totals, errors
  decision   text not null,                              -- auto | ask | rejected
  outcome    text,                                       -- executed | approved | edited | declined | expired
  result     jsonb,                                      -- ids created, etc.
  decided_at timestamptz,
  created_at timestamptz not null default now()
);
create index proposals_event on proposals (event_id);

create table pending_questions (
  id             uuid primary key default gen_random_uuid(),
  seller_id      uuid not null references sellers(id) on delete cascade,
  proposal_id    uuid references proposals(id) on delete cascade,
  thread_key     text not null,
  question       text not null,
  options        jsonb not null default '[]'::jsonb,     -- [{"id":"yes","label":"Avunu"},{"id":"edit","label":"Marchu"}]
  asked_event_id uuid references events(id) on delete set null,
  asked_at       timestamptz not null default now(),
  expires_at     timestamptz not null default now() + interval '48 hours',
  answered_at    timestamptz,
  answer         jsonb
);
create index pending_questions_open on pending_questions (seller_id, thread_key) where answered_at is null;

create table capability_requests (
  id                 uuid primary key default gen_random_uuid(),
  seller_id          uuid not null references sellers(id) on delete cascade,
  event_id           uuid references events(id) on delete set null,
  owner_said         text not null,
  interpretation     text,
  what_it_would_take text,
  status             text not null default 'new',        -- new | planned | shipped | wont_do
  created_at         timestamptz not null default now()
);

create table usage_monthly (
  seller_id   uuid not null references sellers(id) on delete cascade,
  month       date not null,                             -- first day of the month
  turns       integer not null default 0,
  tokens_in   bigint not null default 0,
  tokens_out  bigint not null default 0,
  stt_seconds numeric(12,1) not null default 0,
  cost_inr    numeric(12,4) not null default 0,
  budget_inr  numeric(12,2),
  primary key (seller_id, month)
);

-- Real utterances plus accepted outcomes. seller_id null = global case.
create table eval_cases (
  id               uuid primary key default gen_random_uuid(),
  seller_id        uuid references sellers(id) on delete set null,
  utterance        text not null,
  language         text,
  context_snapshot jsonb,
  expected         jsonb not null,                        -- expected tool calls / outcome
  source_event_id  uuid,
  created_at       timestamptz not null default now()
);

-- ===========================================================================
-- Derived money views (security_invoker so RLS applies to the caller)
-- ===========================================================================
create view order_balances with (security_invoker = true) as
select o.id as order_id,
       o.seller_id,
       o.customer_entity_id,
       o.status,
       o.total_inr,
       coalesce(sum(case when l.direction = 'in' then l.amount_inr else -l.amount_inr end), 0)::numeric(12,2) as paid_inr,
       (o.total_inr - coalesce(sum(case when l.direction = 'in' then l.amount_inr else -l.amount_inr end), 0))::numeric(12,2) as balance_inr
from orders o
left join ledger l on l.order_id = o.id
where o.status <> 'cancelled'
group by o.id;

create view pending_by_person with (security_invoker = true) as
select seller_id,
       customer_entity_id as entity_id,
       sum(balance_inr)::numeric(12,2) as pending_inr,
       count(*) as open_orders,
       (array_agg(order_id order by balance_inr desc))[1] as largest_open_order_id
from order_balances
where balance_inr > 0 and customer_entity_id is not null
group by seller_id, customer_entity_id;

-- ===========================================================================
-- compute(): the arithmetic the model is not allowed to do
-- ===========================================================================

-- What to make between two dates: ordered minus already planned, per item.
create or replace function app.week_plan(p_seller uuid, p_from date, p_to date)
returns table(item_id uuid, item_name text, unit text, ordered_qty numeric, planned_qty numeric, to_plan_qty numeric)
language sql stable as $$
  with demand as (
    select ol.item_id, sum(ol.qty) as ordered_qty
    from orders o
    join order_lines ol on ol.order_id = o.id
    join sellers s on s.id = o.seller_id
    where o.seller_id = p_seller
      and ol.item_id is not null
      and o.status not in ('packed','shipped','delivered','cancelled')
      and (coalesce(o.due_at, o.placed_at) at time zone s.timezone)::date between p_from and p_to
    group by ol.item_id
  ),
  planned as (
    select b.item_id, sum(b.planned_qty) as planned_qty
    from batches b
    where b.seller_id = p_seller
      and b.status in ('planned','in_progress','done')
      and b.planned_for between p_from and p_to
    group by b.item_id
  )
  select i.id, i.name, i.unit,
         coalesce(d.ordered_qty, 0),
         coalesce(p.planned_qty, 0),
         greatest(coalesce(d.ordered_qty, 0) - coalesce(p.planned_qty, 0), 0)
  from items i
  left join demand  d on d.item_id = i.id
  left join planned p on p.item_id = i.id
  where i.seller_id = p_seller
    and (d.item_id is not null or p.item_id is not null)
  order by i.name;
$$;

-- Raw material needed for open orders due between two dates, via current recipes.
-- Assumes order line unit matches the item unit used by the recipe yield.
create or replace function app.material_needed(p_seller uuid, p_from date, p_to date)
returns table(material_entity_id uuid, material_name text, qty numeric, unit text)
language sql stable as $$
  select rl.material_entity_id,
         e.name,
         round(sum(ol.qty * rl.qty / r.yield_qty), 3),
         rl.unit
  from orders o
  join sellers s       on s.id = o.seller_id
  join order_lines ol  on ol.order_id = o.id
  join recipes r       on r.item_id = ol.item_id and r.effective_to is null
  join recipe_lines rl on rl.recipe_id = r.id
  join entities e      on e.id = rl.material_entity_id
  where o.seller_id = p_seller
    and o.status not in ('packed','shipped','delivered','cancelled')
    and (coalesce(o.due_at, o.placed_at) at time zone s.timezone)::date between p_from and p_to
  group by rl.material_entity_id, e.name, rl.unit
  order by e.name;
$$;

create or replace function app.stock_on_hand(p_seller uuid)
returns table(material_entity_id uuid, material_name text, qty numeric, unit text)
language sql stable as $$
  select sm.material_entity_id, e.name,
         sum(case when sm.direction = 'in' then sm.qty else -sm.qty end),
         sm.unit
  from stock_moves sm
  join entities e on e.id = sm.material_entity_id
  where sm.seller_id = p_seller
  group by sm.material_entity_id, e.name, sm.unit
  order by e.name;
$$;

-- ===========================================================================
-- Graph and semantic retrieval API (the only graph API the application calls)
-- ===========================================================================

-- Candidate nodes mentioned in an utterance: name, aliases and confirmed vocabulary,
-- matched as substrings by trigram word similarity.
create or replace function app.resolve_mentions(p_seller uuid, p_text text, p_threshold real default 0.45)
returns table(entity_id uuid, kind text, name text, matched text, score real)
language sql stable as $$
  select m.id, m.kind, m.name, m.matched, m.score
  from (
    -- one row per node: its best-matching name, alias or vocabulary phrase
    select distinct on (x.id) x.id, x.kind, x.name, x.matched, x.score
    from (
      select e.id, e.kind, e.name, e.name as matched, word_similarity(e.name, p_text) as score
      from entities e
      where e.seller_id = p_seller and e.status = 'active'
      union all
      select e.id, e.kind, e.name, a as matched, word_similarity(a, p_text) as score
      from entities e, unnest(e.aliases) a
      where e.seller_id = p_seller and e.status = 'active'
      union all
      select e.id, e.kind, e.name, v.phrase as matched, word_similarity(v.phrase, p_text) as score
      from vocabulary v
      join entities e on e.id = v.target_entity_id
      where v.seller_id = p_seller and v.confirmed and e.status = 'active'
    ) x
    where x.score >= p_threshold
    order by x.id, x.score desc
  ) m
  order by m.score desc, m.name;
$$;

-- Nodes within p_depth hops of the seed nodes, following open edges in both directions.
create or replace function app.neighbourhood(p_seller uuid, p_seeds uuid[], p_depth int default 2, p_limit int default 200)
returns table(entity_id uuid, depth int, via_edge_id uuid, via_relation text, from_entity_id uuid)
language sql stable as $$
  with recursive walk as (
    select s as entity_id, 0 as depth,
           null::uuid as via_edge_id, null::text as via_relation, null::uuid as from_entity_id,
           array[s] as path
    from unnest(p_seeds) s
    union all
    select case when e.from_entity_id = w.entity_id then e.to_entity_id else e.from_entity_id end,
           w.depth + 1, e.id, e.relation, w.entity_id,
           w.path || case when e.from_entity_id = w.entity_id then e.to_entity_id else e.from_entity_id end
    from walk w
    join edges e
      on e.seller_id = p_seller
     and e.valid_to is null
     and (e.from_entity_id = w.entity_id or e.to_entity_id = w.entity_id)
    where w.depth < p_depth
      and not ((case when e.from_entity_id = w.entity_id then e.to_entity_id else e.from_entity_id end) = any(w.path))
  )
  select distinct on (w.entity_id) w.entity_id, w.depth, w.via_edge_id, w.via_relation, w.from_entity_id
  from walk w
  order by w.entity_id, w.depth
  limit p_limit;
$$;

-- Top semantic hits across nodes, current facts and episodes for a query embedding.
create or replace function app.semantic_recall(p_seller uuid, p_query vector(768), p_k int default 10)
returns table(source text, id uuid, entity_id uuid, content text, score double precision)
language sql stable as $$
  select * from (
    (select 'entity'::text as source, e.id, e.id as entity_id,
            e.kind || ': ' || e.name as content,
            1 - (e.embedding <=> p_query) as score
     from entities e
     where e.seller_id = p_seller and e.status = 'active' and e.embedding is not null
     order by e.embedding <=> p_query
     limit p_k)
    union all
    (select 'fact'::text, f.id, f.subject_entity_id,
            f.predicate || ' = ' || f.object_value::text,
            1 - (f.embedding <=> p_query)
     from facts f
     where f.seller_id = p_seller and f.valid_to is null and f.embedding is not null
     order by f.embedding <=> p_query
     limit p_k)
    union all
    (select 'episode'::text, ep.id, null::uuid,
            ep.summary,
            1 - (ep.embedding <=> p_query)
     from episodes ep
     where ep.seller_id = p_seller and ep.embedding is not null
     order by ep.embedding <=> p_query
     limit p_k)
  ) hits
  order by hits.score desc
  limit p_k;
$$;

-- ===========================================================================
-- Housekeeping
-- ===========================================================================
create or replace function app.purge_expired() returns void
language sql as $$
  delete from thread_turns where expires_at < now();
  delete from pending_questions where answered_at is null and expires_at < now() - interval '7 days';
$$;

-- Onboarding: seller + the node that represents their business + base consent.
create or replace function app.create_seller(p_phone text, p_display_name text, p_business_name text, p_language text default 'te')
returns uuid
language plpgsql security definer as $$
declare
  v_seller uuid := gen_random_uuid();
  v_entity uuid;
begin
  perform set_config('app.seller_id', v_seller::text, true);
  insert into sellers (id, phone, display_name, business_name, primary_language)
  values (v_seller, p_phone, p_display_name, p_business_name, p_language);
  insert into entities (seller_id, kind, name, aliases)
  values (v_seller, 'business', coalesce(p_business_name, p_display_name, p_phone), array['my business', 'naa business', 'mana business'])
  returning id into v_entity;
  update sellers set business_entity_id = v_entity where id = v_seller;
  insert into consents (seller_id, subject_kind, purpose) values (v_seller, 'seller', 'assistant_operation');
  return v_seller;
end;
$$;

-- ===========================================================================
-- Row-level security: one seller can never see another seller's rows.
-- ===========================================================================
do $$
declare
  t text;
begin
  foreach t in array array[
    'sellers','seller_users','consents','events','thread_turns',
    'entities','edges','facts','event_entities','vocabulary',
    'items','item_prices','recipes','recipe_lines',
    'orders','order_lines','order_status_history','batches','batch_orders','ledger','stock_moves',
    'commitments','calendar_days','scheduled_jobs','episodes',
    'proposals','pending_questions','capability_requests','usage_monthly'
  ]
  loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    if t = 'sellers' then
      execute 'create policy seller_isolation on sellers using (id = app.current_seller_id()) with check (id = app.current_seller_id())';
    else
      execute format('create policy seller_isolation on %I using (seller_id = app.current_seller_id()) with check (seller_id = app.current_seller_id())', t);
    end if;
  end loop;
end
$$;

alter table eval_cases enable row level security;
alter table eval_cases force row level security;
create policy eval_visibility on eval_cases
  using (seller_id is null or seller_id = app.current_seller_id())
  with check (seller_id = app.current_seller_id());

-- Application role without BYPASSRLS. Grant it to your API's login role
-- (in Supabase: `grant app_worker to authenticated;` for the web, and a dedicated
-- login role for the worker). Do not run per-seller work as postgres/service_role.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'app_worker') then
    create role app_worker nologin;
  end if;
end
$$;
grant usage on schema public, app to app_worker;
grant select, insert, update, delete on all tables in schema public to app_worker;
grant execute on all functions in schema app to app_worker;
alter default privileges in schema public grant select, insert, update, delete on tables to app_worker;
alter default privileges in schema app grant execute on functions to app_worker;
