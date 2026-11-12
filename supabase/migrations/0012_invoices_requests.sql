-- 0012_invoices_requests.sql
-- Numbered invoices (a tax invoice once the business has a GSTIN), and exports of the books kept
-- as files for a week. Orders that customers place from a shared price list need no table of
-- their own: they wait as proposals with a pending question, like anything else the owner has
-- to say yes to.
create table invoices (
  id          uuid primary key default gen_random_uuid(),
  seller_id   uuid not null references sellers(id) on delete cascade,
  order_id    uuid not null references orders(id) on delete cascade,
  fy          text not null,                           -- the financial year the number belongs to: 26-27
  number      integer not null,                        -- consecutive within that year
  issued_at   timestamptz not null default now(),
  snapshot    jsonb not null default '{}'::jsonb,      -- the bill as last drawn: lines, tax, totals
  unique (seller_id, order_id),
  unique (seller_id, fy, number)
);
create index invoices_seller on invoices (seller_id, issued_at desc);
alter table invoices enable row level security;
alter table invoices force row level security;
create policy seller_isolation on invoices
  using (seller_id = app.current_seller_id())
  with check (seller_id = app.current_seller_id());
grant select, insert, update, delete on invoices to app_worker;

-- A file the owner downloads has a name; an export is gone after a week, a picture stays.
alter table files add column name text;
alter table files add column expires_at timestamptz;
