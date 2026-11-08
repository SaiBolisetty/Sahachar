-- A reminder about something running out keeps the sum it came from.
--
-- For each material it rests on: how much goes in a day and when it is expected to be gone.
-- With that, code can move the reminder when more is bought, some is lost, the stock is
-- counted again, or the number of people changes. The model reports what happened; it does
-- not do the sum.
--
--   uses         [{"material_id", "name", "unit", "per_day", "until"}]
--   lead_seconds how long before the first material runs out the owner wants to be told

alter table commitments add column uses         jsonb;
alter table commitments add column lead_seconds integer;

create index commitments_uses on commitments using gin (uses jsonb_path_ops)
  where uses is not null and status in ('open', 'snoozed');
