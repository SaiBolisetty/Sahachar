-- The first minutes with a new owner: their own yes to what is kept, then getting to know the business.
--
-- Until now a "consent" row was written when a business was created, by whoever created it.
-- That is not consent. From here on the owner's yes is recorded when they give it in their own
-- app, with the wording they agreed to (its version) and the language they read it in. Rows
-- written the old way stay as history and are not counted.

alter table consents add column version  text;      -- the wording agreed to, e.g. 2026-11-pilot-1
alter table consents add column language text;      -- the language it was read in
alter table consents add column given_by text;      -- where the yes came from: owner_app

-- When the getting-to-know-you conversation finished, or the owner chose to skip it.
alter table sellers add column onboarded_at timestamptz;

-- Businesses that already exist were set up by hand and are past this.
update sellers set onboarded_at = now() where onboarded_at is null;

create or replace function app.create_seller(p_phone text, p_display_name text, p_business_name text, p_language text default 'te')
returns uuid
language plpgsql security definer as $$
declare
  v_seller uuid := gen_random_uuid();
  v_entity uuid;
begin
  perform set_config('app.seller_id', v_seller::text, true);
  insert into sellers (id, phone, display_name, business_name, primary_language)
  values (v_seller, p_phone, p_display_name, p_business_name, p_language);
  insert into entities (seller_id, kind, name, aliases)
  values (v_seller, 'business', coalesce(p_business_name, p_display_name, p_phone), array['my business', 'naa business', 'mana business'])
  returning id into v_entity;
  update sellers set business_entity_id = v_entity where id = v_seller;
  return v_seller;
end;
$$;
