begin;

create schema gvi_simulation_private;
revoke all on schema gvi_simulation_private from public, anon, authenticated, service_role;

create table gvi_simulation_private.settings (
    singleton boolean primary key check (singleton),
    enabled boolean not null default false
);
insert into gvi_simulation_private.settings (singleton) values (true);

create table gvi_simulation_private.pilot_users (
    user_id uuid primary key references auth.users(id) on delete cascade
);

create table gvi_simulation_private.accounts (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null,
    venue text not null check (venue in ('paper', 'competition')),
    competition_id uuid,
    initial_capital numeric(18,2) not null check (initial_capital > 0 and initial_capital < 'Infinity'::numeric),
    cash numeric(32,12) not null check (cash >= 0 and cash < 'Infinity'::numeric),
    unique nulls not distinct (user_id, venue, competition_id),
    check ((venue = 'paper' and competition_id is null and initial_capital = 1000000)
        or (venue = 'competition' and competition_id is not null))
);

create table gvi_simulation_private.positions (
    account_id uuid not null references gvi_simulation_private.accounts(id),
    symbol text not null,
    shares bigint not null check (shares > 0),
    primary key (account_id, symbol)
);

create table gvi_simulation_private.official_closes (
    symbol text not null check (symbol ~ '^[0-9]{4,6}[A-Z]?\.TW(O)?$'),
    trading_day date not null,
    price numeric(16,4) not null check (price > 0 and price < 'Infinity'::numeric),
    source text not null check (source in ('TWSE', 'TPEx')),
    observed_at timestamptz not null,
    primary key (symbol, trading_day),
    check ((symbol like '%.TW' and source = 'TWSE') or (symbol like '%.TWO' and source = 'TPEx')),
    check ((observed_at at time zone 'Asia/Taipei')::date >= trading_day)
);

create table gvi_simulation_private.costs (
    symbol text primary key,
    commission_rate numeric(9,8) not null check (commission_rate >= 0 and commission_rate < 1),
    sell_tax_rate numeric(9,8) not null check (sell_tax_rate >= 0 and sell_tax_rate < 1),
    slippage_rate numeric(9,8) not null check (slippage_rate >= 0 and slippage_rate < 1),
    check (commission_rate + sell_tax_rate < 1)
);

create table gvi_simulation_private.close_observations (
    like gvi_simulation_private.official_closes including constraints,
    primary key (symbol, trading_day, observed_at)
);
alter table gvi_simulation_private.close_observations enable row level security;

create function gvi_simulation_private.archive_close_observation()
returns trigger language plpgsql security invoker set search_path = ''
as $$
begin
    insert into gvi_simulation_private.close_observations values (new.*)
        on conflict (symbol, trading_day, observed_at) do nothing;
    return new;
end;
$$;
create trigger simulation_close_observed after insert or update of price, observed_at
    on gvi_simulation_private.official_closes
    for each row execute function gvi_simulation_private.archive_close_observation();

create table gvi_simulation_private.fills (
    account_id uuid not null references gvi_simulation_private.accounts(id),
    operation_id uuid not null,
    symbol text not null,
    side text not null check (side in ('buy', 'sell')),
    shares integer not null check (shares > 0),
    trading_day date not null,
    source text not null,
    quote_observed_at timestamptz not null,
    quoted_close numeric(16,4) not null,
    execution_price numeric(28,12) not null,
    commission numeric(32,12) not null,
    tax numeric(32,12) not null,
    executed_at timestamptz not null default clock_timestamp(),
    primary key (account_id, operation_id)
);
create index simulation_recent_fills on gvi_simulation_private.fills (account_id, executed_at desc, operation_id desc);

create table gvi_simulation_private.credits (
    reward_id uuid primary key,
    account_id uuid not null references gvi_simulation_private.accounts(id),
    amount numeric(18,2) not null check (amount > 0 and amount < 'Infinity'::numeric),
    granted_at timestamptz not null default clock_timestamp()
);
create index simulation_credits_by_account on gvi_simulation_private.credits (account_id);

alter table gvi_simulation_private.settings enable row level security;
alter table gvi_simulation_private.pilot_users enable row level security;
alter table gvi_simulation_private.accounts enable row level security;
alter table gvi_simulation_private.positions enable row level security;
alter table gvi_simulation_private.official_closes enable row level security;
alter table gvi_simulation_private.costs enable row level security;
alter table gvi_simulation_private.fills enable row level security;
alter table gvi_simulation_private.credits enable row level security;
revoke all on all tables in schema gvi_simulation_private from public, anon, authenticated, service_role;

create function gvi_simulation_private.verified_owner()
returns uuid language plpgsql stable security invoker set search_path = ''
as $$
declare owner_id uuid := auth.uid();
begin
    if owner_id is null or (auth.jwt()->>'is_anonymous') is distinct from 'false' then
        raise exception using errcode = '42501', message = '已驗證的帳號才可操作模擬帳本';
    end if;
    if not exists (select 1 from auth.users where id = owner_id) then
        raise exception using errcode = '42501', message = '帳號已失效';
    end if;
    return owner_id;
end;
$$;

create function gvi_simulation_private.open_paper()
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare ledger gvi_simulation_private.accounts;
begin
    perform gvi_platform_access_private.require_access('paper',owner_id);
    perform 1 from gvi_simulation_private.settings where singleton and enabled for share;
    if not found then
        raise exception using errcode = '42501', message = '模擬帳本目前停用';
    end if;
    perform 1 from gvi_simulation_private.pilot_users where user_id = owner_id for share;
    if not found then
        raise exception using errcode = '42501', message = '帳號未列入常駐模擬試行';
    end if;
    insert into gvi_simulation_private.accounts(user_id, venue, initial_capital, cash)
        values (owner_id, 'paper', 1000000, 1000000)
        on conflict (user_id, venue, competition_id) do nothing;
    select * into strict ledger from gvi_simulation_private.accounts
        where user_id = owner_id and venue = 'paper';
    return jsonb_build_object('account_id', ledger.id, 'venue', ledger.venue, 'currency', 'TWD');
end;
$$;

create function gvi_simulation_private.read_ledger(p_account uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare ledger gvi_simulation_private.accounts;
begin
    select * into ledger from gvi_simulation_private.accounts where id = p_account and user_id = owner_id;
    if not found then
        raise exception using errcode = '42501', message = '查無可讀取的模擬帳本';
    end if;
    perform gvi_platform_access_private.require_access(ledger.venue,owner_id);
    return jsonb_build_object(
        'account_id', ledger.id, 'venue', ledger.venue, 'competition_id', ledger.competition_id, 'currency', 'TWD',
        'cash', ledger.cash::text, 'initial_capital', ledger.initial_capital::text,
        'reward_capital', (select coalesce(sum(amount), 0)::text from gvi_simulation_private.credits where account_id = ledger.id),
        'positions', (select coalesce(jsonb_agg(jsonb_build_object('symbol', p.symbol, 'shares', p.shares) order by p.symbol), '[]')
            from gvi_simulation_private.positions p where p.account_id = ledger.id),
        'recent_fills', (select coalesce(jsonb_agg(to_jsonb(f) - 'account_id' order by f.executed_at desc, f.operation_id desc), '[]')
            from (select * from gvi_simulation_private.fills where account_id = ledger.id
                  order by executed_at desc, operation_id desc limit 50) f)
    );
end;
$$;

create function gvi_simulation_private.apply_fill(
    p_ledger gvi_simulation_private.accounts, p_operation uuid, p_symbol text, p_side text, p_shares integer,
    p_quote gvi_simulation_private.official_closes, p_commission_rate numeric, p_sell_tax_rate numeric,
    p_slippage_rate numeric
)
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare receipt gvi_simulation_private.fills;
declare direction integer;
declare shares_after bigint;
declare cash_after numeric(32,12);
declare execution_price numeric(28,12);
declare gross numeric;
declare commission numeric(32,12);
declare tax numeric(32,12);
begin
    direction := case when p_side = 'buy' then 1 else -1 end;
    execution_price := p_quote.price * (1 + direction * p_slippage_rate);
    gross := execution_price * p_shares;
    commission := round(gross * p_commission_rate, 12);
    tax := case when p_side = 'sell' then round(gross * p_sell_tax_rate, 12) else 0 end;
    cash_after := p_ledger.cash - direction * gross - commission - tax;
    shares_after := coalesce((select shares from gvi_simulation_private.positions
                            where account_id = p_ledger.id and symbol = p_symbol), 0) + direction::bigint * p_shares;
    if shares_after < 0 or cash_after < 0 then
        raise exception using errcode = '22023', message = '模擬持倉或可用資金不足';
    end if;
    update gvi_simulation_private.accounts set cash = cash_after where id = p_ledger.id;
    if shares_after = 0 then
        delete from gvi_simulation_private.positions where account_id = p_ledger.id and symbol = p_symbol;
    else
        insert into gvi_simulation_private.positions values (p_ledger.id, p_symbol, shares_after)
            on conflict (account_id, symbol) do update set shares = excluded.shares;
    end if;
    insert into gvi_simulation_private.fills
        (account_id, operation_id, symbol, side, shares, trading_day, source, quote_observed_at,
         quoted_close, execution_price, commission, tax)
        values (p_ledger.id, p_operation, p_symbol, p_side, p_shares, p_quote.trading_day, p_quote.source,
                p_quote.observed_at, p_quote.price, execution_price, commission, tax)
        returning * into receipt;
    return to_jsonb(receipt) - 'account_id';
end;
$$;

create function gvi_simulation_private.place_paper_trade(
    p_account uuid, p_operation uuid, p_symbol text, p_side text, p_shares integer, p_expected_day date
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare ledger gvi_simulation_private.accounts;
declare close_record gvi_simulation_private.official_closes;
declare cost gvi_simulation_private.costs;
declare receipt gvi_simulation_private.fills;
declare close_day date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
begin
    perform gvi_platform_access_private.require_access('paper',owner_id);
    if p_operation is null or p_symbol is null or p_expected_day is null
        or p_side is null or p_side not in ('buy', 'sell') or p_shares is null or p_shares < 1 then
        raise exception using errcode = '22023', message = '模擬委託參數錯誤';
    end if;
    select * into ledger from gvi_simulation_private.accounts
        where id = p_account and venue = 'paper' and user_id = owner_id for update;
    if not found then
        raise exception using errcode = '42501', message = '查無可交易的常駐模擬帳本';
    end if;
    select * into receipt from gvi_simulation_private.fills where account_id = ledger.id and operation_id = p_operation;
    if found then
        if (receipt.symbol, receipt.side, receipt.shares, receipt.trading_day)
            is distinct from (p_symbol, p_side, p_shares, p_expected_day) then
            raise exception using errcode = '22023', message = '交易識別已對應另一筆委託';
        end if;
        return to_jsonb(receipt) - 'account_id';
    end if;

    perform 1 from gvi_simulation_private.settings where singleton and enabled for share;
    if not found then
        raise exception using errcode = '42501', message = '模擬帳本目前停用';
    end if;
    perform 1 from gvi_simulation_private.pilot_users where user_id = owner_id for share;
    if not found then
        raise exception using errcode = '42501', message = '帳號未列入常駐模擬試行';
    end if;
    if p_expected_day <> close_day then
        raise exception using errcode = '22023', message = '此委託僅能使用當日已公布的正式收盤價';
    end if;
    select * into close_record from gvi_simulation_private.official_closes
        where symbol = p_symbol and trading_day = close_day and observed_at <= statement_timestamp();
    if not found then
        raise exception using errcode = '22023', message = '暫無已驗證的當日正式收盤價';
    end if;
    select * into cost from gvi_simulation_private.costs where symbol = p_symbol;
    if not found then
        raise exception using errcode = '22023', message = '此標的尚未設定模擬交易成本';
    end if;
    return gvi_simulation_private.apply_fill(ledger, p_operation, p_symbol, p_side, p_shares,
        close_record, cost.commission_rate, cost.sell_tax_rate, cost.slippage_rate);
end;
$$;

create function gvi_simulation_private.credit_paper_reward(p_account uuid, p_reward uuid, p_amount numeric)
returns void language plpgsql security invoker set search_path = ''
as $$
declare ledger gvi_simulation_private.accounts;
declare entry gvi_simulation_private.credits;
begin
    if p_reward is null or p_amount is null or p_amount <= 0 or p_amount <> round(p_amount, 2)
        or p_amount > 9999999999999999.99 then
        raise exception using errcode = '22023', message = '無效的虛擬本金獎勵';
    end if;
    select * into ledger from gvi_simulation_private.accounts where id = p_account and venue = 'paper' for update;
    if not found then
        raise exception using errcode = '22023', message = '虛擬本金獎勵僅限常駐模擬';
    end if;
    insert into gvi_simulation_private.credits(reward_id, account_id, amount)
        values (p_reward, p_account, p_amount) on conflict (reward_id) do nothing;
    if found then
        update gvi_simulation_private.accounts set cash = cash + p_amount where id = p_account;
    else
        select * into strict entry from gvi_simulation_private.credits where reward_id = p_reward;
        if (entry.account_id, entry.amount) is distinct from (p_account, p_amount) then
            raise exception using errcode = '22023', message = '虛擬本金獎勵已使用';
        end if;
    end if;
end;
$$;

create function gvi_simulation_private.read_paper_quotes()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare trade_day date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
begin
    perform gvi_platform_access_private.require_access('paper',owner_id);
    if not exists (select 1 from gvi_simulation_private.settings where singleton and enabled)
        or not exists (select 1 from gvi_simulation_private.pilot_users where user_id = owner_id) then
        raise exception using errcode = '42501', message = '帳號未開放常駐模擬試行';
    end if;
    return jsonb_build_object('trading_day', trade_day, 'quotes', (
        select coalesce(jsonb_agg(jsonb_build_object(
            'symbol', q.symbol, 'price', q.price::text, 'source', q.source,
            'observed_at', q.observed_at, 'commission_rate', c.commission_rate::text,
            'sell_tax_rate', c.sell_tax_rate::text, 'slippage_rate', c.slippage_rate::text
        ) order by q.symbol), '[]')
        from gvi_simulation_private.official_closes q
        join gvi_simulation_private.costs c using (symbol)
        where q.trading_day = trade_day and q.observed_at <= statement_timestamp()
    ));
end;
$$;

create function gvi_simulation_private.ingest_official_close(
    p_symbol text, p_day date, p_price numeric, p_observed_at timestamptz
)
returns boolean language plpgsql security definer set search_path = ''
as $$
declare local_observed timestamp := p_observed_at at time zone 'Asia/Taipei';
declare stored gvi_simulation_private.official_closes;
begin
    if p_day is null or p_price is null or p_price <= 0 or p_price >= 1000000000000
        or p_price <> round(p_price, 4) or p_observed_at is null
        or p_observed_at > statement_timestamp()
        or local_observed::date <> p_day or local_observed::time < time '13:33' then
        raise exception using errcode = '22023', message = '盤後報價日期、取價時間或價格無效';
    end if;
    if not exists (select 1 from gvi_simulation_private.costs where symbol = p_symbol) then
        raise exception using errcode = '22023', message = '此標的未開放模擬行情';
    end if;
    insert into gvi_simulation_private.official_closes(symbol, trading_day, price, source, observed_at)
        values (p_symbol, p_day, p_price, case when p_symbol like '%.TWO' then 'TPEx' else 'TWSE' end, p_observed_at)
        on conflict (symbol, trading_day) do update set price = excluded.price, observed_at = excluded.observed_at
        where gvi_simulation_private.official_closes.observed_at < excluded.observed_at
        returning * into stored;
    if found then
        return true;
    end if;
    select * into strict stored from gvi_simulation_private.official_closes
        where symbol = p_symbol and trading_day = p_day;
    if stored.observed_at = p_observed_at and stored.price <> p_price then
        raise exception using errcode = '22023', message = '相同取價時間出現不一致的正式收盤價';
    end if;
    return false;
end;
$$;

create function public.gvi_open_paper()
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_simulation_private.open_paper(); $$;

create function public.gvi_read_simulation_ledger(p_account uuid)
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_simulation_private.read_ledger(p_account); $$;

create function public.gvi_read_paper_quotes()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_simulation_private.read_paper_quotes(); $$;

create function public.gvi_place_paper_trade(
    p_account uuid, p_operation uuid, p_symbol text, p_side text, p_shares integer, p_expected_day date
)
returns jsonb language sql security invoker set search_path = ''
as $$
    select gvi_simulation_private.place_paper_trade(p_account, p_operation, p_symbol, p_side, p_shares, p_expected_day);
$$;

revoke execute on all functions in schema gvi_simulation_private from public, anon, authenticated, service_role;
revoke execute on function public.gvi_open_paper() from public, anon, authenticated, service_role;
revoke execute on function public.gvi_read_simulation_ledger(uuid) from public, anon, authenticated, service_role;
revoke execute on function public.gvi_read_paper_quotes() from public, anon, authenticated, service_role;
revoke execute on function public.gvi_place_paper_trade(uuid, uuid, text, text, integer, date)
    from public, anon, authenticated, service_role;

commit;
