-- 0004_corrections.sql
-- Corrections. A wrong money entry is never deleted: it is marked void and stays in the
-- history, and whatever replaced it points back at it. Everything that adds money up reads
-- ledger_live. A proposal remembers the event its change was applied under, so the last
-- thing saved in a conversation can be found again and undone.

alter table ledger add column voided_at timestamptz;
alter table ledger add column voided_event_id uuid references events(id) on delete set null;
alter table ledger add column replaces_id uuid references ledger(id) on delete set null;
create index ledger_voided on ledger (voided_event_id) where voided_event_id is not null;

create view ledger_live with (security_invoker = true) as
select id, seller_id, direction, amount_inr, counterparty_entity_id, order_id, category, method,
       occurred_at, note, attributes, source_event_id, created_at, replaces_id
from ledger where voided_at is null;

create or replace view order_balances with (security_invoker = true) as
select o.id as order_id,
       o.seller_id,
       o.customer_entity_id,
       o.status,
       o.total_inr,
       coalesce(sum(case when l.direction = 'in' then l.amount_inr else -l.amount_inr end), 0)::numeric(12,2) as paid_inr,
       (o.total_inr - coalesce(sum(case when l.direction = 'in' then l.amount_inr else -l.amount_inr end), 0))::numeric(12,2) as balance_inr
from orders o
left join ledger_live l on l.order_id = o.id
where o.status <> 'cancelled'
group by o.id;

alter table proposals add column applied_event_id uuid references events(id) on delete set null;
create index proposals_applied on proposals (applied_event_id) where applied_event_id is not null;

grant select on ledger_live to app_worker;
