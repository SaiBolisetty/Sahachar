-- 0005_owner_login.sql
-- The owner's own app: sign-in with their phone number and a PIN, sessions, and the browser
-- subscriptions that reminders are pushed to.
--
-- These tables are read before it is known which business is asking, so the core reaches
-- them only through its admin connection. Row-level security is on with no policy at all:
-- the application role can see none of it, even by mistake.

create table owner_logins (
  seller_id       uuid primary key references sellers(id) on delete cascade,
  pin_hash        text,                                  -- salt$hash, PBKDF2 with a server-side secret mixed in
  invite_nonce    text,                                  -- set when an invite is made, cleared when it is used
  failed_attempts integer not null default 0,
  locked_until    timestamptz,
  updated_at      timestamptz not null default now()
);

create table owner_sessions (
  id           uuid primary key default gen_random_uuid(),
  seller_id    uuid not null references sellers(id) on delete cascade,
  token_hash   text not null unique,                     -- SHA-256 of the cookie; the cookie itself is never stored
  created_at   timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  expires_at   timestamptz not null,
  user_agent   text
);
create index owner_sessions_seller on owner_sessions (seller_id);

create table push_subscriptions (
  id         uuid primary key default gen_random_uuid(),
  seller_id  uuid not null references sellers(id) on delete cascade,
  endpoint   text not null unique,
  p256dh     text not null,
  auth       text not null,
  created_at timestamptz not null default now(),
  last_ok_at timestamptz,
  failures   integer not null default 0
);
create index push_subscriptions_seller on push_subscriptions (seller_id);

alter table owner_logins enable row level security;
alter table owner_logins force row level security;
alter table owner_sessions enable row level security;
alter table owner_sessions force row level security;
alter table push_subscriptions enable row level security;
alter table push_subscriptions force row level security;
revoke all on owner_logins, owner_sessions, push_subscriptions from app_worker;
