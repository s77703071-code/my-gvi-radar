begin;

create table gvi_competition_private.short_borrow_observations (
    event_id uuid not null references gvi_competition_private.short_policies(event_id),
    symbol text not null check (symbol ~ '^[1-9][0-9]{3}\.TW$'),
    trading_day date not null,
    observed_at timestamptz not null check (isfinite(observed_at)),
    valid_through timestamptz not null check (isfinite(valid_through)),
    cash_compensation_supported boolean not null,
    borrow_shares integer not null check (borrow_shares >= 0),
    market_limit integer not null check (market_limit >= 0),
    annual_rate_pct numeric not null check (annual_rate_pct >= 0 and annual_rate_pct < 100 and scale(annual_rate_pct) <= 6),
    min_sell_price numeric(16,4) check (min_sell_price > 0 and min_sell_price < 'Infinity'::numeric),
    evidence_sha256 text not null check (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    received_at timestamptz not null default clock_timestamp(),
    primary key (event_id,symbol,trading_day,observed_at),
    check (observed_at <= valid_through)
);

create table gvi_competition_private.short_positions (
    account_id uuid not null references gvi_simulation_private.accounts(id),
    symbol text not null check (symbol ~ '^[1-9][0-9]{3}\.TW$'),
    shares bigint not null check (shares > 0 and shares % 1000 = 0),
    average_entry_price numeric(28,12) not null check (average_entry_price > 0 and average_entry_price < 'Infinity'::numeric),
    primary key (account_id,symbol)
);

create table gvi_competition_private.short_fills (
    account_id uuid not null references gvi_simulation_private.accounts(id),
    operation_id uuid not null,
    symbol text not null check (symbol ~ '^[1-9][0-9]{3}\.TW$'),
    side text not null check (side in ('short','cover')),
    shares integer not null check (shares > 0 and shares % 1000 = 0),
    trading_day date not null,
    quote_observed_at timestamptz not null,
    borrow_observed_at timestamptz,
    execution_price numeric(28,12) not null check (execution_price > 0 and execution_price < 'Infinity'::numeric),
    commission numeric(32,12) not null check (commission >= 0 and commission < 'Infinity'::numeric),
    tax numeric(32,12) not null check (tax >= 0 and tax < 'Infinity'::numeric),
    executed_at timestamptz not null default clock_timestamp(),
    primary key (account_id,operation_id),
    foreign key (symbol,trading_day,quote_observed_at)
        references gvi_simulation_private.close_observations(symbol,trading_day,observed_at),
    check ((side='short') = (borrow_observed_at is not null)),
    check (side<>'cover' or tax=0)
);

create table gvi_competition_private.short_fee_charges (
    account_id uuid not null references gvi_simulation_private.accounts(id),
    trading_day date not null,
    cutoff timestamptz not null check (isfinite(cutoff)),
    amount numeric(32,12) not null check (amount>=0 and amount<'Infinity'::numeric),
    initial_paid numeric(32,12) not null check (initial_paid>=0 and initial_paid<=amount),
    amount_paid numeric(32,12) not null check (amount_paid>=0 and amount_paid<=amount),
    evidence jsonb not null check (jsonb_typeof(evidence)='object'),
    recorded_at timestamptz not null default clock_timestamp(),
    primary key (account_id,trading_day)
);

create table gvi_competition_private.short_cash_distributions (
    symbol text not null check (symbol ~ '^[1-9][0-9]{3}\.TW$'),
    ex_day date not null,
    observed_at timestamptz not null check (isfinite(observed_at)),
    kind text not null check (kind in ('cash','none','other')),
    per_share numeric check (per_share>=0 and per_share<'Infinity'::numeric and scale(per_share)<=8),
    evidence_sha256 text not null check (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    received_at timestamptz not null default clock_timestamp(),
    primary key (symbol,ex_day,observed_at),
    check ((kind='cash' and per_share is not null and per_share>0)
        or (kind='none' and per_share is not null and per_share=0)
        or (kind='other' and per_share is null))
);

create table gvi_competition_private.short_dividend_charges (
    account_id uuid not null references gvi_simulation_private.accounts(id),
    symbol text not null,
    ex_day date not null,
    observed_at timestamptz not null,
    eligible_shares bigint not null check (eligible_shares>0),
    amount numeric(32,12) not null check (amount>=0 and amount<'Infinity'::numeric),
    amount_paid numeric(32,12) not null check (amount_paid>=0 and amount_paid<=amount),
    recorded_at timestamptz not null default clock_timestamp(),
    primary key (account_id,symbol,ex_day),
    foreign key (symbol,ex_day,observed_at)
        references gvi_competition_private.short_cash_distributions(symbol,ex_day,observed_at)
);

create table gvi_competition_private.short_forced_covers (
    id uuid primary key default gen_random_uuid(),
    account_id uuid not null references gvi_simulation_private.accounts(id),
    symbol text not null,
    triggered_on date not null,
    mark_cutoff timestamptz not null,
    reason text not null check (reason in ('maintenance','stop_loss')),
    evidence jsonb not null check (jsonb_typeof(evidence)='object'),
    status text not null default 'pending' check (status in ('pending','executed','already_closed','expired_at_end')),
    resolved_at timestamptz,
    terminal_evidence jsonb,
    check ((status='pending')=(resolved_at is null)),
    check ((status='expired_at_end')=(terminal_evidence is not null))
);
create table gvi_competition_private.short_dividend_payments (
    account_id uuid not null,
    operation_id uuid not null,
    symbol text not null,
    ex_day date not null,
    paid numeric(32,12) not null check (paid>0 and paid<'Infinity'::numeric),
    paid_at timestamptz not null default clock_timestamp(),
    primary key (account_id,operation_id),
    foreign key (account_id,symbol,ex_day)
        references gvi_competition_private.short_dividend_charges(account_id,symbol,ex_day) on delete cascade
);
create index short_dividend_payments_charge
    on gvi_competition_private.short_dividend_payments(account_id,symbol,ex_day);
create unique index short_forced_cover_pending
    on gvi_competition_private.short_forced_covers(account_id,symbol) where status='pending';

create table gvi_competition_private.short_cover_deficits (
    account_id uuid not null,
    operation_id uuid not null,
    amount numeric(32,12) not null check (amount>0 and amount<'Infinity'::numeric),
    amount_paid numeric(32,12) not null default 0 check (amount_paid>=0 and amount_paid<=amount),
    primary key(account_id,operation_id),
    foreign key (account_id,operation_id) references gvi_competition_private.short_fills(account_id,operation_id)
);
create table gvi_competition_private.short_cover_payments (
    account_id uuid not null,
    operation_id uuid not null,
    cover_id uuid not null,
    paid numeric(32,12) not null check (paid>0 and paid<'Infinity'::numeric),
    paid_at timestamptz not null default clock_timestamp(),
    primary key (account_id,operation_id),
    foreign key (account_id,cover_id)
        references gvi_competition_private.short_cover_deficits(account_id,operation_id) on delete cascade
);
create index short_cover_payments_deficit on gvi_competition_private.short_cover_payments(account_id,cover_id);

alter table gvi_competition_private.short_borrow_observations enable row level security;
alter table gvi_competition_private.short_positions enable row level security;
alter table gvi_competition_private.short_fills enable row level security;
alter table gvi_competition_private.short_fee_charges enable row level security;
alter table gvi_competition_private.short_cash_distributions enable row level security;
alter table gvi_competition_private.short_dividend_charges enable row level security;
alter table gvi_competition_private.short_dividend_payments enable row level security;
alter table gvi_competition_private.short_forced_covers enable row level security;
alter table gvi_competition_private.short_cover_deficits enable row level security;
alter table gvi_competition_private.short_cover_payments enable row level security;
revoke all on gvi_competition_private.short_borrow_observations, gvi_competition_private.short_positions,
    gvi_competition_private.short_fills,gvi_competition_private.short_fee_charges,
    gvi_competition_private.short_cash_distributions,gvi_competition_private.short_dividend_charges,
    gvi_competition_private.short_dividend_payments,
    gvi_competition_private.short_forced_covers,gvi_competition_private.short_cover_deficits,
    gvi_competition_private.short_cover_payments
    from public, anon, authenticated, service_role;

create function gvi_competition_private.require_short_account()
returns trigger language plpgsql security invoker set search_path=''
as $$
declare competition uuid;
begin
    select account.competition_id into competition
    from gvi_simulation_private.accounts account
    join gvi_competition_private.short_policies policy on policy.event_id=account.competition_id
    where account.id=new.account_id and account.venue='competition' and policy.policy->'symbols' ? new.symbol;
    if not found then
        raise exception using errcode='23514',message='空單帳本與賽事或允許標的不符';
    end if;
    if tg_table_name='short_fills' then
        if new.side='short' and not exists(
            select 1 from gvi_competition_private.short_borrow_observations evidence
            where (event_id,symbol,trading_day,observed_at)=
                (competition,new.symbol,new.trading_day,new.borrow_observed_at)
        ) then
            raise exception using errcode='23503',message='空單成交未對應本場券源證據';
        end if;
    end if;
    return new;
end;
$$;
create trigger competition_short_position_scope before insert or update on gvi_competition_private.short_positions
    for each row execute function gvi_competition_private.require_short_account();
create trigger competition_short_fill_scope before insert or update on gvi_competition_private.short_fills
    for each row execute function gvi_competition_private.require_short_account();

create function gvi_competition_private.record_short_borrow_observation(p_input gvi_competition_private.short_borrow_observations)
returns boolean language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare declared jsonb;
declare saved gvi_competition_private.short_borrow_observations;
declare exchange_close timestamptz;
declare close_window_end timestamptz;
begin
    select e.* into event from gvi_competition_private.events e
        join gvi_competition_private.short_policies p on p.event_id=e.id
        where e.id=p_input.event_id for share of e;
    if not found or event.kind<>'trading' then
        raise exception using errcode='22023',message='沒有可核對的空單賽規';
    end if;
    select policy into declared from gvi_competition_private.short_policies where event_id=event.id;
    exchange_close := (p_input.trading_day + time '13:30') at time zone 'Asia/Taipei';
    close_window_end := (p_input.trading_day + time '13:33') at time zone 'Asia/Taipei';
    if not (declared->'symbols' ? p_input.symbol)
        or exchange_close<event.starts_at or close_window_end>=event.ends_at
        or p_input.observed_at<event.starts_at or p_input.observed_at>exchange_close
        or p_input.observed_at>clock_timestamp() or p_input.valid_through<close_window_end
        or (p_input.observed_at at time zone 'Asia/Taipei')::date<>p_input.trading_day
        or (p_input.valid_through at time zone 'Asia/Taipei')::date<>p_input.trading_day then
        raise exception using errcode='22023',message='券源證據的標的或收盤有效期間不符';
    end if;
    insert into gvi_competition_private.short_borrow_observations
        (event_id,symbol,trading_day,observed_at,valid_through,cash_compensation_supported,
         borrow_shares,market_limit,annual_rate_pct,min_sell_price,evidence_sha256)
        values (p_input.event_id,p_input.symbol,p_input.trading_day,p_input.observed_at,p_input.valid_through,
                p_input.cash_compensation_supported,p_input.borrow_shares,p_input.market_limit,p_input.annual_rate_pct,
                p_input.min_sell_price,p_input.evidence_sha256)
        on conflict (event_id,symbol,trading_day,observed_at) do nothing
        returning * into saved;
    if found then
        return true;
    end if;
    select * into saved from gvi_competition_private.short_borrow_observations
        where (event_id,symbol,trading_day,observed_at)=
              (p_input.event_id,p_input.symbol,p_input.trading_day,p_input.observed_at);
    if (to_jsonb(saved)-'received_at') is distinct from (to_jsonb(p_input)-'received_at') then
        raise exception using errcode='22023',message='同一個券源時點的內容不一致';
    end if;
    return false;
end;
$$;

create function gvi_competition_private.short_borrow_at_close(
    p_event uuid,p_symbol text,p_day date,p_quote_verified_at timestamptz,p_decided_at timestamptz default statement_timestamp()
)
returns gvi_competition_private.short_borrow_observations
language sql stable security invoker set search_path=''
as $$
    select o.* from gvi_competition_private.short_borrow_observations o
    where (o.event_id,o.symbol,o.trading_day)=(p_event,p_symbol,p_day)
        and o.observed_at <= p_quote_verified_at
        and o.received_at <= p_decided_at
    order by o.observed_at desc limit 1;
$$;

create function gvi_competition_private.short_portfolio_mark(
    p_event uuid,p_account uuid,p_day date,p_quote_cutoff timestamptz
)
returns jsonb language sql stable security invoker set search_path=''
as $$
    with account_basis as (
        select a.id,a.cash,e.starts_at,e.ends_at,p.policy,
            coalesce((select sum(amount-amount_paid) from gvi_competition_private.short_fee_charges
                      where account_id=a.id),0) as unpaid_fees,
            coalesce((select sum(amount-amount_paid) from gvi_competition_private.short_dividend_charges
                      where account_id=a.id),0) as unpaid_dividends,
            coalesce((select sum(amount-amount_paid) from gvi_competition_private.short_cover_deficits
                      where account_id=a.id),0) as cover_deficit
        from gvi_simulation_private.accounts a
        join gvi_competition_private.events e on e.id=a.competition_id
        join gvi_competition_private.short_policies p on p.event_id=e.id
        where a.id=p_account and a.venue='competition' and e.id=p_event
          and e.kind='trading' and e.state in ('running','ended')
          and p_quote_cutoff<=statement_timestamp()
          and (p_quote_cutoff at time zone 'Asia/Taipei')::date=p_day
          and ((p_day + time '13:33') at time zone 'Asia/Taipei') between e.starts_at and e.ends_at
          and p_quote_cutoff >= ((p_day + time '13:33') at time zone 'Asia/Taipei')
    ), holdings as (
        select q.symbol,q.shares,'long'::text as side,null::numeric as entry
        from gvi_simulation_private.positions q join account_basis a on a.id=q.account_id
        union all
        select q.symbol,q.shares,'short',q.average_entry_price
        from gvi_competition_private.short_positions q join account_basis a on a.id=q.account_id
    ), priced as (
        select h.*,o.price,o.source,o.observed_at,h.shares*o.price as marked_amount,
               case when h.side='short' and o.price is not null then
                   o.price >= h.entry*(1+(a.policy->>'stop_loss_pct')::numeric/100)
               end as stop_at_mark
        from holdings h cross join account_basis a
        left join lateral (
            select q.price,q.source,q.observed_at
            from gvi_simulation_private.close_observations q
            where q.symbol=h.symbol and q.trading_day=p_day and q.observed_at>=a.starts_at
              and q.observed_at<a.ends_at and q.observed_at<=p_quote_cutoff
            order by q.observed_at desc limit 1
        ) o on true
    ), totals as (
        select count(*) filter(where price is null) as missing,
               coalesce(sum(marked_amount) filter(where side='long'),0) as long_value,
               coalesce(sum(marked_amount) filter(where side='short'),0) as short_value,
               coalesce(jsonb_agg(jsonb_build_object(
                   'symbol',symbol,'side',side,'shares',shares,'price',price::text,'source',source,
                   'observed_at',observed_at,'stop_at_mark',stop_at_mark
               ) order by symbol,side),'[]'::jsonb) as marks
        from priced
    )
    select jsonb_build_object(
        'status',case when t.missing=0 then 'complete' else 'missing' end,
        'trading_day',p_day,'cash',a.cash::text,'unpaid_borrow_fees',a.unpaid_fees::text,
        'unpaid_dividend_compensation',a.unpaid_dividends::text,
        'cover_deficit',a.cover_deficit::text,
        'missing',t.missing,'marks',t.marks,
        'long_value',case when t.missing=0 then t.long_value::text end,
        'short_liability',case when t.missing=0 then t.short_value::text end,
        'equity',case when t.missing=0 then
            (a.cash+t.long_value-t.short_value-a.unpaid_fees-a.unpaid_dividends-a.cover_deficit)::text end,
        'maintenance_required',case when t.missing=0 then
            (t.short_value*(a.policy->>'maintenance_margin_pct')::numeric/100)::text end,
        'maintenance_breached',case when t.missing=0 then
            t.short_value>0 and a.cash+t.long_value-t.short_value-a.unpaid_fees-a.unpaid_dividends-a.cover_deficit
                < t.short_value*(a.policy->>'maintenance_margin_pct')::numeric/100 end
    )
    from account_basis a cross join totals t;
$$;

revoke all on function gvi_competition_private.record_short_borrow_observation(gvi_competition_private.short_borrow_observations),
    gvi_competition_private.short_borrow_at_close(uuid,text,date,timestamptz,timestamptz),
    gvi_competition_private.require_short_account(),
    gvi_competition_private.short_portfolio_mark(uuid,uuid,date,timestamptz)
    from public, anon, authenticated, service_role;
commit;
