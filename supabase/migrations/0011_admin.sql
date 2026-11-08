-- 0011_admin.sql
-- The operator console's own sign-in. One operator account, named in the environment, with a long
-- password and a time-based code. Sessions are cookies whose hash is kept here; every action taken
-- while signed in leaves an audit line. None of this is per business, so no row-level security:
-- only the service role reaches these tables.

create table admin_sessions (
  id           uuid primary key default gen_random_uuid(),
  user_name    text not null,
  token_hash   text not null unique,                     -- SHA-256 of the cookie; the cookie itself is never stored
  created_at   timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  expires_at   timestamptz not null,
  user_agent   text,
  ip           text
);

create table admin_logins (
  user_name       text primary key,
  failed_attempts integer not null default 0,
  locked_until    timestamptz,
  last_counter    bigint,                                -- the last time-step whose code was accepted; a code is never taken twice
  updated_at      timestamptz not null default now()
);

create table admin_audit (
  id          bigserial primary key,
  occurred_at timestamptz not null default now(),
  user_name   text,
  method      text not null,
  path        text not null,
  status      integer,
  ip          text,
  detail      jsonb not null default '{}'::jsonb
);
create index admin_audit_time on admin_audit (occurred_at desc);

grant select, insert, update, delete on admin_sessions, admin_logins, admin_audit to app_worker;
grant usage, select on sequence admin_audit_id_seq to app_worker;
