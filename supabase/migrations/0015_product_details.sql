-- 0015_product_details.sql
-- A product can carry a few photos and a description for its customers. `photos` is the ordered list
-- (up to six); the first is the cover, and image_file_id stays equal to it so everything that already
-- shows one picture keeps working. Both are optional: a product with neither looks as it always did.

alter table items add column description text;
alter table items add column photos uuid[] not null default '{}';
update items set photos = array[image_file_id] where image_file_id is not null;
