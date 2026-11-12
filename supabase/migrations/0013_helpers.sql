-- Family and helpers: a second phone for a son, a daughter or a worker, with fewer powers than the owner.
-- A helper has their own PIN and their own sessions; what they may change is the owner's choice.

create table helpers (
  id              uuid primary key default gen_random_uuid(),
  seller_id       uuid not null references sellers(id) on delete cascade,
  name            text not null,
  phone           text not null,                          -- digits, with the country code
  powers          text[] not null default array['orders']::text[],   -- orders | money | shop
  pin_hash        text,
  invite_nonce    text,
  failed_attempts integer not null default 0,
  locked_until    timestamptz,
  created_at      timestamptz not null default now(),
  joined_at       timestamptz,
  removed_at      timestamptz
);
create unique index helpers_one_per_phone on helpers (seller_id, phone) where removed_at is null;
create index helpers_phone on helpers (phone) where removed_at is null;

alter table helpers enable row level security;
alter table helpers force row level security;
create policy seller_isolation on helpers
  using (seller_id = app.current_seller_id())
  with check (seller_id = app.current_seller_id());
grant select, insert, update, delete on helpers to app_worker;

-- A session is the owner's, or one helper's.
alter table owner_sessions add column helper_id uuid references helpers(id) on delete cascade;
