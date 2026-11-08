-- 0006_shared_views.sql
-- A shared view is a list the owner hands to someone else as a link: a price list for
-- customers, a statement for one customer, the day's orders for a helper, anything the
-- assistant put together. The row holds what to show, not the figures: a view built from the
-- records is drawn again from the records each time it is opened, so it is always current.
-- The owner can stop sharing at any moment, and every link runs out by itself.

create table shared_views (
  id              uuid primary key default gen_random_uuid(),
  seller_id       uuid not null references sellers(id) on delete cascade,
  kind            text not null,                         -- price_list | orders | dues | statement | to_make | stock | custom
  title           text not null,
  spec            jsonb not null default '{}'::jsonb,    -- what to show: filters, the person, or the lines of a custom list
  note            text,
  created_at      timestamptz not null default now(),
  expires_at      timestamptz not null,
  revoked_at      timestamptz,
  views           integer not null default 0,
  last_viewed_at  timestamptz,
  source_event_id uuid references events(id) on delete set null
);
create index shared_views_seller on shared_views (seller_id, created_at desc);

alter table shared_views enable row level security;
alter table shared_views force row level security;
create policy seller_isolation on shared_views
  using (seller_id = app.current_seller_id())
  with check (seller_id = app.current_seller_id());
grant select, insert, update, delete on shared_views to app_worker;
