-- 0014_interest.sql
-- People who asked to join from the front page. The operator reads them in the console, approves one,
-- and that creates the business and its invite. None of this belongs to a business yet, so there is
-- no row-level security: only the service role reaches the table.

create table interest_requests (
  id            uuid primary key default gen_random_uuid(),
  created_at    timestamptz not null default now(),
  name          text not null,
  business_name text not null,
  trade         text not null default 'other',          -- pickles, sweets, tailor, tiffin, hostel, kirana, other
  phone         text not null,                          -- ten digits, Indian mobile
  city          text,
  language      text not null default 'te',             -- te, hi or en: how they want to be spoken to
  note          text,                                   -- what they would like help with, in their words
  page_lang     text,                                   -- the language the page was in when they wrote
  consent       boolean not null,                       -- they agreed to be contacted on this number
  ip_hash       text,                                   -- a keyed hash, only to slow down floods; never the address
  status        text not null default 'new' check (status in ('new', 'approved', 'declined')),
  seller_id     uuid references sellers (id) on delete set null,
  decided_at    timestamptz,
  invited_at    timestamptz
);
create index interest_requests_status on interest_requests (status, created_at desc);
create index interest_requests_phone on interest_requests (phone);
create index interest_requests_ip on interest_requests (ip_hash, created_at desc);

grant select, insert, update, delete on interest_requests to app_worker;
