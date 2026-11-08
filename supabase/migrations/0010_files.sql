-- 0010_files.sql
-- Photos the owner keeps on purpose: a product's picture for the catalogue. A photo sent in
-- chat is still read and dropped; only one the owner asks to put on a product is stored here,
-- under the same row-level security as everything else of theirs. A file never changes: a new
-- photo is a new row, and the old one goes when nothing points at it.

create table files (
  id          uuid primary key default gen_random_uuid(),
  seller_id   uuid not null references sellers(id) on delete cascade,
  kind        text not null default 'product',        -- product | business
  mime        text not null,
  bytes       bytea not null,
  size        integer not null,
  created_at  timestamptz not null default now()
);
create index files_seller on files (seller_id, created_at desc);

alter table files enable row level security;
alter table files force row level security;
create policy seller_isolation on files
  using (seller_id = app.current_seller_id())
  with check (seller_id = app.current_seller_id());
grant select, insert, update, delete on files to app_worker;

alter table items add column image_file_id uuid references files(id) on delete set null;
