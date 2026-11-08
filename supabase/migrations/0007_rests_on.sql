-- A reminder can say what its time was worked out from.
--
-- "25 kg rice feeds 10 people for 5 days, remind me when it runs low" is a reminder five days
-- out that rests on a number: ten people. When four more join, the reminder is wrong. So the
-- reminder keeps the line it was worked out from (shown to the assistant and the owner), and,
-- when its time scales with a count kept as a fact about the business, the name of that fact
-- and the value it was worked out for. A change to the fact moves the reminder in code.

alter table commitments add column rests_on    text;
alter table commitments add column scale_of    text;       -- a predicate on the business node, e.g. people_eating
alter table commitments add column scale_count numeric;    -- the value of that fact this time was worked out for

create index commitments_scale on commitments (seller_id, scale_of)
  where scale_of is not null and status in ('open', 'snoozed');
