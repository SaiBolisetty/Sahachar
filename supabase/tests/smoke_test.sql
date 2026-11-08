\set ON_ERROR_STOP on
\pset footer off

\echo === onboarding two sellers
select app.create_seller('+919000000001', 'Sai', 'Sai Pickles', 'te') as s1 \gset
select app.create_seller('+919000000002', 'Lakshmi', 'Lakshmi Sweets', 'te') as s2 \gset
select set_config('test.s1', :'s1', false);
select set_config('test.s2', :'s2', false);

\echo === working as app_worker for seller 1 (RLS enforced)
set role app_worker;
select set_config('app.seller_id', :'s1', false);
select business_name, (select name from entities where id = business_entity_id) as business_node from sellers;

\echo === nodes
insert into entities (seller_id, kind, name, aliases, phone) values (:'s1', 'person', 'Sunitha', array['sunitha akka'], '+919111111111') returning id as sunitha \gset
insert into entities (seller_id, kind, name, aliases) values (:'s1', 'person', 'Sai Kumar', array['sai']) returning id as saik \gset
insert into entities (seller_id, kind, name, aliases) values (:'s1', 'person', 'Sai Priya', array['sai']) returning id as saip \gset
insert into entities (seller_id, kind, name, aliases) values (:'s1', 'material', 'Raw mango', array['mamidikaya']) returning id as mango \gset
insert into entities (seller_id, kind, name) values (:'s1', 'place', 'Kukatpally') returning id as kphb \gset
insert into entities (seller_id, kind, name, aliases) values (:'s1', 'item', 'Mango pickle 500g', array['pedda dabba mango', 'avakaya 500']) returning id as mp500e \gset

\echo === edges and facts
insert into edges (seller_id, from_entity_id, relation, to_entity_id, attributes) values
  (:'s1', :'saik', 'supplies', :'mango', '{"price_per_kg": 60}'),
  (:'s1', :'sunitha', 'lives_in', :'kphb', '{}'),
  (:'s1', (select business_entity_id from sellers), 'buys_from', :'saik', '{}');
insert into facts (seller_id, subject_entity_id, predicate, object_value, confirmed) values
  (:'s1', :'sunitha', 'prefers_spice', '"low"', true),
  (:'s1', (select business_entity_id from sellers), 'delivery_rule', '"no COD outside Telangana"', true);

\echo === item with a price change (old orders must keep old price)
insert into items (seller_id, entity_id, name, unit) values (:'s1', :'mp500e', 'Mango pickle 500g', 'pc') returning id as mp500 \gset
insert into item_prices (seller_id, item_id, price_inr, effective_from, effective_to) values (:'s1', :'mp500', 350, now() - interval '30 days', now() - interval '1 day');
insert into item_prices (seller_id, item_id, price_inr, effective_from) values (:'s1', :'mp500', 380, now() - interval '1 day');
select app.price_at(:'mp500') as price_now, app.price_at(:'mp500', now() - interval '10 days') as price_10_days_ago;

\echo === recipe: one 500g jar needs 0.6 kg raw mango
insert into recipes (seller_id, item_id, yield_qty) values (:'s1', :'mp500', 1) returning id as rec \gset
insert into recipe_lines (seller_id, recipe_id, material_entity_id, qty, unit) values (:'s1', :'rec', :'mango', 0.6, 'kg');

\echo === orders: Sunitha 2 jars (expect 760), Sai Kumar 3 jars + 60 delivery (expect 1200)
insert into orders (seller_id, customer_entity_id, due_at) values (:'s1', :'sunitha', now() + interval '3 days') returning id as o1 \gset
insert into order_lines (seller_id, order_id, item_id, description, qty) values (:'s1', :'o1', :'mp500', 'Mango pickle 500g', 2);
insert into orders (seller_id, customer_entity_id, due_at) values (:'s1', :'saik', now() + interval '2 days') returning id as o2 \gset
insert into order_lines (seller_id, order_id, item_id, description, qty) values (:'s1', :'o2', :'mp500', 'Mango pickle 500g', 3);
update orders set delivery_inr = 60 where id = :'o2';
select (select name from entities where id = customer_entity_id) as customer, subtotal_inr, delivery_inr, total_inr from orders order by total_inr;

\echo === Sunitha pays in full; balances and pending_by_person (expect only Sai Kumar 1200)
insert into ledger (seller_id, direction, amount_inr, counterparty_entity_id, order_id, category, method) values (:'s1', 'in', 760, :'sunitha', :'o1', 'payment', 'upi');
select (select name from entities where id = customer_entity_id) as customer, total_inr, paid_inr, balance_inr from order_balances order by balance_inr;
select e.name, p.pending_inr, p.open_orders from pending_by_person p join entities e on e.id = p.entity_id;

\echo === status history (expect 2 rows for o2)
update orders set status = 'confirmed' where id = :'o2';
select from_status, to_status from order_status_history where order_id = :'o2' order by changed_at;

\echo === compute: week_plan (expect 5 pc to plan) and material_needed (expect 3.000 kg)
select item_name, unit, ordered_qty, planned_qty, to_plan_qty from app.week_plan(:'s1', current_date, current_date + 7);
select material_name, qty, unit from app.material_needed(:'s1', current_date, current_date + 7);
insert into batches (seller_id, item_id, planned_qty, planned_for) values (:'s1', :'mp500', 2, current_date + 1);
select item_name, ordered_qty, planned_qty, to_plan_qty from app.week_plan(:'s1', current_date, current_date + 7);

\echo === graph: resolve mentions in a Telugu utterance (expect both Sais)
select kind, name, matched, round(score::numeric, 2) as score from app.resolve_mentions(:'s1', 'repu sai ki naaku dabbulu ivvalsinavi okasari gurthu chey');
\echo === graph: 2-hop neighbourhood of Sunitha
select n.depth, e.kind, e.name, n.via_relation from app.neighbourhood(:'s1', array[:'sunitha'::uuid], 2) n join entities e on e.id = n.entity_id order by n.depth, e.name;
\echo === graph: 2-hop neighbourhood of the business (reaches Sai Kumar, then raw mango)
select n.depth, e.kind, e.name, n.via_relation from app.neighbourhood(:'s1', array[(select business_entity_id from sellers)], 2) n join entities e on e.id = n.entity_id order by n.depth, e.name;

\echo === semantic recall with a dummy embedding
update entities set embedding = (select array_agg(random())::vector(768) from generate_series(1, 768)) where id = :'saik';
update facts set embedding = (select array_agg(random())::vector(768) from generate_series(1, 768)) where subject_entity_id = :'sunitha';
select source, content, round(score::numeric, 3) as score from app.semantic_recall(:'s1', (select array_agg(0.5)::vector(768) from generate_series(1, 768)), 5);

\echo === time: reminder for tomorrow 9am and a closed day
insert into commitments (seller_id, kind, title, about_entity_id, about_order_id, remind_at)
  values (:'s1', 'collect', 'Sai Kumar nunchi 1200', :'saik', :'o2', date_trunc('day', now() + interval '1 day') + interval '9 hours');
insert into calendar_days (seller_id, day, status, note) values (:'s1', current_date + 1, 'closed', 'owner said no orders');
select kind, title, remind_at from commitments;
select day, status from calendar_days;

\echo === events are append-only
insert into events (seller_id, channel, kind, actor, payload) values (:'s1', 'whatsapp', 'message_in', 'owner', '{"text": "test"}');
do $$
begin
  update events set payload = '{}' where seller_id = current_setting('test.s1')::uuid;
  raise exception 'append-only guard did not fire';
exception when others then
  if sqlerrm like '%append-only guard did not fire%' then raise; end if;
  raise notice 'append-only guard OK: %', sqlerrm;
end
$$;

\echo === tenant isolation: seller 2 sees nothing of seller 1 and cannot write into it
select set_config('app.seller_id', :'s2', false);
select (select count(*) from entities) as entities_visible, (select count(*) from orders) as orders_visible, (select count(*) from events) as events_visible;
insert into events (seller_id, channel, kind, actor, payload) values (:'s2', 'web', 'message_in', 'owner', '{"text": "seller 2 turn"}');
do $$
begin
  insert into calendar_days (seller_id, day, status) values (current_setting('test.s1')::uuid, current_date, 'closed');
  raise exception 'RLS did not block cross-tenant insert';
exception when others then
  if sqlerrm like '%RLS did not block%' then raise; end if;
  raise notice 'RLS insert guard OK: %', sqlerrm;
end
$$;

\echo === DPDP purge: deleting a seller cascades only inside a purge transaction
reset role;
do $$
begin
  delete from sellers where id = current_setting('test.s2')::uuid;
  raise exception 'purge without flag should have failed';
exception when others then
  if sqlerrm like '%purge without flag%' then raise; end if;
  raise notice 'purge guard OK: %', sqlerrm;
end
$$;
begin;
select set_config('app.allow_purge', 'on', true);
delete from sellers where id = :'s2';
commit;
select count(*) as sellers_left from sellers;

\echo === table inventory
select count(*) as tables from information_schema.tables where table_schema = 'public' and table_type = 'BASE TABLE';
select count(*) as rls_forced from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relkind = 'r' and c.relforcerowsecurity;
\echo === smoke test finished
