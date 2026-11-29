-- ============================================================
-- Watchlist v2 — run this in Supabase SQL Editor
-- Additive only: adds columns needed for "Track" button + auto price fetch
-- ============================================================

-- Marks which scan rows have already been converted into a tracked watchlist item
alter table scan_results add column if not exists tracked boolean default false;

-- Where a watchlist item came from: 'VCP' / 'Swing Screener' / 'Manual'
alter table watchlist_items add column if not exists source_strategy text default 'Manual';

-- Traceability back to the original scan row, if tracked from a scan (nullable for manual adds)
alter table watchlist_items add column if not exists source_scan_id uuid references scan_results(id);

create index if not exists idx_scan_tracked on scan_results (tracked);
create index if not exists idx_watchlist_source on watchlist_items (source_strategy);

-- User-created strategy pages and risk levels. Additive only: existing
-- watchlist records remain intact and are assigned to the default page.
alter table watchlist_items add column if not exists page_name text not null default 'My Watchlist';
alter table watchlist_items add column if not exists stop_loss numeric;
create index if not exists idx_watchlist_page_status on watchlist_items (page_name, status);
update watchlist_items
set page_name = coalesce(nullif(source_strategy, ''), 'My Watchlist')
where page_name = 'My Watchlist' and source_strategy is not null and source_strategy <> '' and source_strategy <> 'Manual';

create table if not exists watchlist_pages (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  created_at timestamptz not null default now()
);
alter table watchlist_pages enable row level security;
drop policy if exists "authenticated read watchlist pages" on watchlist_pages;
drop policy if exists "authenticated insert watchlist pages" on watchlist_pages;
drop policy if exists "authenticated update watchlist pages" on watchlist_pages;
drop policy if exists "authenticated delete watchlist pages" on watchlist_pages;
create policy "authenticated read watchlist pages" on watchlist_pages
  for select using (auth.role() = 'authenticated');
create policy "authenticated insert watchlist pages" on watchlist_pages
  for insert with check (auth.role() = 'authenticated');
create policy "authenticated update watchlist pages" on watchlist_pages
  for update using (auth.role() = 'authenticated');
create policy "authenticated delete watchlist pages" on watchlist_pages
  for delete using (auth.role() = 'authenticated');

insert into watchlist_pages (name) values ('My Watchlist') on conflict (name) do nothing;
insert into watchlist_pages (name)
  select distinct coalesce(nullif(page_name, ''), nullif(source_strategy, ''), 'My Watchlist')
  from watchlist_items on conflict (name) do nothing;
