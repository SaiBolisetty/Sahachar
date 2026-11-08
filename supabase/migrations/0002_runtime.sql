-- 0002_runtime.sql
-- Things the running system needs on top of the base schema:
--   * human order numbers per seller (#1, #2, ...)
--   * per-seller access tokens for MCP clients (Claude, ChatGPT, Inspector)
--   * an index for reading one turn's trace

-- ---------------------------------------------------------------------------
-- Order numbers: owners say "order 12", not a uuid.
-- ---------------------------------------------------------------------------
alter table orders add column order_no integer;
create unique index orders_no on orders (seller_id, order_no);

create or replace function app.assign_order_no() returns trigger
language plpgsql as $$
begin
  if new.order_no is null then
    perform pg_advisory_xact_lock(hashtext('order_no:' || new.seller_id::text));
    select coalesce(max(order_no), 0) + 1 into new.order_no
    from orders where seller_id = new.seller_id;
  end if;
  return new;
end;
$$;
create trigger orders_assign_no before insert on orders
  for each row execute function app.assign_order_no();

-- ---------------------------------------------------------------------------
-- Access tokens. A token is bound to exactly one seller; the server stores
-- only its SHA-256. The lookup runs before the seller is known, so it is a
-- SECURITY DEFINER function rather than a query under row-level security.
-- ---------------------------------------------------------------------------
create table api_tokens (
  id           uuid primary key default gen_random_uuid(),
  seller_id    uuid not null references sellers(id) on delete cascade,
  token_hash   text not null unique,
  label        text,
  scopes       text[] not null default '{business,convenience}',
  created_at   timestamptz not null default now(),
  last_used_at timestamptz,
  revoked_at   timestamptz
);
alter table api_tokens enable row level security;
alter table api_tokens force row level security;
create policy seller_isolation on api_tokens
  using (seller_id = app.current_seller_id())
  with check (seller_id = app.current_seller_id());
grant select, insert, update, delete on api_tokens to app_worker;

create or replace function app.seller_for_token(p_hash text)
returns table(seller_id uuid, scopes text[])
language sql security definer as $$
  update api_tokens t
     set last_used_at = now()
   where t.token_hash = p_hash and t.revoked_at is null
  returning t.seller_id, t.scopes;
$$;
grant execute on function app.seller_for_token(text) to app_worker;

-- ---------------------------------------------------------------------------
-- Reading a turn: message_in -> tool_call -> tool_result chains by parent.
-- ---------------------------------------------------------------------------
create index events_parent on events (parent_event_id) where parent_event_id is not null;
