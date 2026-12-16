-- Install disabled; grant only after account-isolation acceptance in a separate project.
begin;
create table public.gvi_grid_trade_records (
    user_id uuid not null references auth.users(id) on delete cascade,
    record_id uuid not null,
    trade_day date not null check (trade_day >= date '1900-01-01'),
    symbol text not null check (symbol ~ '^[A-Z0-9][A-Z0-9.-]{0,23}$' and symbol !~ '^[0-9]+$'),
    mode text not null check (mode in ('manual', 'simulation')),
    side text not null check (side in ('buy','sell')),
    currency text not null check (currency in ('TWD','USD') and (symbol !~ '\.(TW|TWO)$' or currency = 'TWD')),
    grid_level numeric check (grid_level > 0 and grid_level < 1000000000 and scale(grid_level) <= 4),
    shares integer not null check (shares between 1 and 100000000),
    price numeric not null check (price > 0 and price < 1000000000 and scale(price) <= 4),
    fee_tax numeric not null check (fee_tax >= 0 and fee_tax < 1000000000 and scale(fee_tax) <= 2),
    note text not null check (char_length(note) <= 1000),
    primary key (user_id, record_id)
);
create index gvi_grid_trade_records_timeline
    on public.gvi_grid_trade_records (user_id, trade_day desc, record_id desc);
alter table public.gvi_grid_trade_records enable row level security;
revoke all on public.gvi_grid_trade_records from public, anon, authenticated, service_role;
create policy grid_trade_records_read_owner on public.gvi_grid_trade_records
for select to authenticated
using (user_id = (select auth.uid()) and (select auth.jwt()->>'is_anonymous') = 'false');
create policy grid_trade_records_insert_owner on public.gvi_grid_trade_records
for insert to authenticated
with check (user_id = (select auth.uid()) and (select auth.jwt()->>'is_anonymous') = 'false'
            and trade_day <= (now() at time zone 'Asia/Taipei')::date);
commit;
