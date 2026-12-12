begin;

create function gvi_competition_private.short_borrow_fee_mark(
    p_event uuid,p_account uuid,p_day date,p_cutoff timestamptz
)
returns jsonb language sql stable security invoker set search_path=''
as $$
    with account_basis as (
        select a.id,e.starts_at,e.ends_at
        from gvi_simulation_private.accounts a
        join gvi_competition_private.events e on e.id=a.competition_id
        join gvi_competition_private.short_policies p on p.event_id=e.id
        where a.id=p_account and a.venue='competition' and e.id=p_event
          and e.kind='trading' and e.state in ('running','ended')
          and p_cutoff<=statement_timestamp()
          and (p_cutoff at time zone 'Asia/Taipei')::date=p_day
          and ((p_day+time '13:33') at time zone 'Asia/Taipei') between e.starts_at and e.ends_at
          and p_cutoff>=((p_day+time '13:33') at time zone 'Asia/Taipei')
    ), historical_fills as (
        select f.* from gvi_competition_private.short_fills f join account_basis a on a.id=f.account_id
        where f.trading_day<=p_day and f.executed_at between a.starts_at and least(a.ends_at,p_cutoff)
    ), covered as (
        select symbol,sum(shares) as shares
        from historical_fills where side='cover' group by symbol
    ), opened as (
        select f.*,
               sum(f.shares) over(partition by f.symbol order by f.executed_at,f.operation_id rows unbounded preceding) as borrowed
        from historical_fills f
        where f.side='short'
    ), priced_lots as (
        select f.operation_id,f.symbol,f.trading_day,f.borrow_observed_at,b.annual_rate_pct,
               q.price,q.observed_at,least(f.shares,f.borrowed-coalesce(c.shares,0)) as shares
        from opened f cross join account_basis a
        left join covered c on c.symbol=f.symbol
        left join gvi_competition_private.short_borrow_observations b
            on (b.event_id,b.symbol,b.trading_day,b.observed_at)=(p_event,f.symbol,f.trading_day,f.borrow_observed_at)
            and b.received_at<=f.executed_at
        left join lateral (
            select close.price,close.observed_at
            from gvi_simulation_private.close_observations close
            where close.symbol=f.symbol and close.trading_day=p_day and close.observed_at>=a.starts_at
                and close.observed_at<a.ends_at and close.observed_at<=p_cutoff and close.source='TWSE'
            order by close.observed_at desc limit 1
        ) q on true
        where f.borrowed>coalesce(c.shares,0)
    ), fees as (
        select lot.*,round(shares*price*annual_rate_pct/36500,12) as fee
        from priced_lots lot
    ), summary as (
        select count(*) filter(where fee is null) as missing,coalesce(sum(fee),0) as total,
               coalesce(jsonb_agg(jsonb_build_object(
                   'operation',operation_id,'symbol',symbol,'opened_on',trading_day,'shares',shares,
                   'annual_rate_pct',annual_rate_pct::text,'price',price::text,'price_observed_at',observed_at,
                   'borrow_observed_at',borrow_observed_at,'fee',fee::text
               ) order by symbol,trading_day,operation_id),'[]'::jsonb) as lots
        from fees
    )
    select jsonb_build_object(
        'day',p_day,'status',case when missing=0 then 'complete' else 'missing' end,
        'fee',case when missing=0 then total::text end,'missing',missing,'lots',lots
    )
    from summary cross join account_basis;
$$;

create table gvi_competition_private.short_fee_payments (
    account_id uuid not null,
    operation_id uuid not null,
    trading_day date not null,
    paid numeric(32,12) not null check (paid>=0 and paid<'Infinity'::numeric),
    paid_at timestamptz not null default clock_timestamp(),
    primary key (account_id,operation_id),
    foreign key (account_id,trading_day) references gvi_competition_private.short_fee_charges(account_id,trading_day)
);
alter table gvi_competition_private.short_fee_payments enable row level security;
revoke all on gvi_competition_private.short_fee_payments from public, anon, authenticated, service_role;

create function gvi_competition_private.post_short_borrow_fee(p_event uuid,p_account uuid,p_day date)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare ledger gvi_simulation_private.accounts;
declare charge gvi_competition_private.short_fee_charges;
declare selected_cutoff timestamptz;
declare evidence jsonb;
declare due numeric;
declare paid numeric;
begin
    select e.* into event from gvi_competition_private.events e
      join gvi_competition_private.short_policies p on p.event_id=e.id
      where e.id=p_event and e.state in ('running','ended') for share of e;
    select * into ledger from gvi_simulation_private.accounts
      where id=p_account and competition_id=p_event and venue='competition' for update;
    if ledger.id is null or event.id is null or p_day is null then
        raise exception using errcode='22023',message='無法核對需列帳的競賽與借券費日期';
    end if;
    select * into charge from gvi_competition_private.short_fee_charges where account_id=p_account and trading_day=p_day;
    if found then return to_jsonb(charge)-'account_id'; end if;
    selected_cutoff := least((p_day+1)::timestamp at time zone 'Asia/Taipei',event.ends_at)-interval '1 microsecond';
    if (selected_cutoff at time zone 'Asia/Taipei')::date<>p_day or selected_cutoff>=statement_timestamp() then
        raise exception using errcode='22023',message='借券費計算時段尚未結束或不在賽期';
    end if;
    evidence := gvi_competition_private.short_borrow_fee_mark(p_event,p_account,p_day,selected_cutoff);
    if evidence->>'status' is distinct from 'complete' then
        raise exception using errcode='22023',message='仍缺借券費證據，未列帳';
    end if;
    due := (evidence->>'fee')::numeric;
    paid := least(due,ledger.cash);
    insert into gvi_competition_private.short_fee_charges
        (account_id,trading_day,cutoff,amount,initial_paid,amount_paid,evidence)
        values (p_account,p_day,selected_cutoff,due,paid,paid,evidence)
        returning * into charge;
    update gvi_simulation_private.accounts set cash=cash-paid where id=p_account;
    return to_jsonb(charge)-'account_id';
end;
$$;

create function gvi_competition_private.pay_short_borrow_fee(p_event uuid,p_account uuid,p_day date,p_operation uuid)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare ledger gvi_simulation_private.accounts;
declare charge gvi_competition_private.short_fee_charges;
declare receipt gvi_competition_private.short_fee_payments;
declare payment numeric;
begin
    select * into ledger from gvi_simulation_private.accounts
        where id=p_account and competition_id=p_event and venue='competition' for update;
    if not found or p_operation is null or p_day is null then
        raise exception using errcode='22023',message='無法核對應付借券費的競賽帳本';
    end if;
    select * into receipt from gvi_competition_private.short_fee_payments
        where account_id=p_account and operation_id=p_operation;
    if found then
        if receipt.trading_day<>p_day then
            raise exception using errcode='22023',message='借券費付款識別已對應其他日期';
        end if;
        return to_jsonb(receipt)-'account_id';
    end if;
    select * into charge from gvi_competition_private.short_fee_charges
        where account_id=p_account and trading_day=p_day;
    if not found then
        raise exception using errcode='22023',message='無可付款的借券費紀錄';
    end if;
    payment := least(charge.amount-charge.amount_paid,ledger.cash);
    update gvi_simulation_private.accounts set cash=cash-payment where id=p_account;
    update gvi_competition_private.short_fee_charges set amount_paid=amount_paid+payment
        where account_id=p_account and trading_day=p_day;
    insert into gvi_competition_private.short_fee_payments (account_id,operation_id,trading_day,paid)
        values (p_account,p_operation,p_day,payment) returning * into receipt;
    return to_jsonb(receipt)-'account_id';
end;
$$;

revoke all on function gvi_competition_private.short_borrow_fee_mark(uuid,uuid,date,timestamptz),
    gvi_competition_private.post_short_borrow_fee(uuid,uuid,date),
    gvi_competition_private.pay_short_borrow_fee(uuid,uuid,date,uuid)
    from public, anon, authenticated, service_role;
commit;
