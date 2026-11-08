-- 0003_eval_cases_privacy.sql
-- A deleted seller's evaluation examples used to be kept with seller_id = null, which the
-- visibility policy treats as "global": their utterances became readable by every seller.
-- Deleting a seller must delete their examples. A global example is only ever one that
-- was written as global on purpose.

delete from eval_cases where seller_id is null;

alter table eval_cases drop constraint eval_cases_seller_id_fkey;
alter table eval_cases
  add constraint eval_cases_seller_id_fkey
  foreign key (seller_id) references sellers(id) on delete cascade;

create index eval_cases_seller on eval_cases (seller_id);
