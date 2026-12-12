begin;

create function gvi_competition_private.post_verified_short_expense_days(
    event gvi_competition_private.events,market_days date[],p_limit integer,p_after_account uuid
)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare
    target record;
    symbol text;
    visited integer := 0;
    posted integer := 0;
    awaiting integer := 0;
    last_account uuid;
begin
    if event.id is null or market_days is null or p_limit is null or not p_limit between 1 and 100 then
        raise invalid_parameter_value;
    end if;

    for target in
        with days as (
            select trading_day, least((trading_day+1)::timestamp at time zone 'Asia/Taipei',event.ends_at)
                - interval '1 microsecond' as cutoff
            from unnest(market_days) d(trading_day)
            where ((trading_day+time '13:33') at time zone 'Asia/Taipei')>=event.starts_at
              and ((trading_day+time '13:33') at time zone 'Asia/Taipei')<event.ends_at
              and least((trading_day+1)::timestamp at time zone 'Asia/Taipei',event.ends_at)<=statement_timestamp()
        ), balances as (
            select a.id as account_id, d.trading_day, d.cutoff, f.symbol,
                sum(case when f.side='short' then f.shares else -f.shares end) as remaining,
                coalesce(sum(case when f.side='short' then f.shares else -f.shares end)
                    filter (where f.trading_day<d.trading_day),0) as held_before
            from gvi_simulation_private.accounts a
            join gvi_competition_private.short_fills f on f.account_id=a.id
            join days d on f.trading_day<=d.trading_day and f.executed_at<=d.cutoff
            where a.venue='competition' and a.competition_id=event.id
                and (p_after_account is null or a.id>p_after_account)
                and f.executed_at>=event.starts_at
                and exists (select 1 from gvi_competition_private.entrants r
                            where r.event_id=event.id and r.qualified and coalesce(r.user_id,r.id)=a.user_id)
            group by a.id,d.trading_day,d.cutoff,f.symbol
        ), daily as (
            select b.account_id,b.trading_day,b.cutoff,
                bool_or(b.remaining>0 and not exists(
                    select 1 from gvi_competition_private.short_fee_charges c
                    where c.account_id=b.account_id and c.trading_day=b.trading_day
                )) as needs_fee,
                array_agg(b.symbol order by b.symbol) filter (where b.held_before>0 and not exists(
                    select 1 from gvi_competition_private.short_dividend_charges c
                    where c.account_id=b.account_id and c.ex_day=b.trading_day and c.symbol=b.symbol
                )) as needs_compensation
            from balances b group by b.account_id,b.trading_day,b.cutoff
        )
        select distinct on (account_id) account_id,trading_day,cutoff,needs_fee,needs_compensation
        from daily where needs_fee or needs_compensation is not null
        order by account_id,trading_day limit p_limit
    loop
        visited := visited+1;
        last_account := target.account_id;
        begin
            foreach symbol in array coalesce(target.needs_compensation,array[]::text[]) loop
                perform gvi_competition_private.post_short_dividend_compensation(
                    event.id,target.account_id,symbol,target.trading_day,target.cutoff);
            end loop;
            if target.needs_fee then
                perform gvi_competition_private.post_short_borrow_fee(event.id,target.account_id,target.trading_day);
            end if;
            posted := posted+1;
        exception when invalid_parameter_value then
            -- An incomplete day keeps all its charges pending and won't interrupt other entrants.
            awaiting := awaiting+1;
        end;
    end loop;
    return jsonb_build_object('accounts_examined',visited,'account_days_posted',posted,
        'account_days_awaiting_evidence',awaiting,'next_after_account',case when visited=p_limit then last_account end);
end;
$$;

create function gvi_competition_private.post_closed_short_expenses(
    p_event uuid,p_limit integer,p_after_account uuid default null
)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare market_days date[];
begin
    select e.* into event from gvi_competition_private.events e
    join gvi_competition_private.short_policies policy on policy.event_id=e.id
    where e.id=p_event and e.kind='trading' and e.state='ended' and e.ends_at<=statement_timestamp()
    for update of e;
    select sessions into market_days from gvi_competition_private.short_market_sessions where event_id=p_event;
    if event.id is null or market_days is null then
        raise exception using errcode='22023',message='需等待賽事結束並封存交易日證據';
    end if;
    return gvi_competition_private.post_verified_short_expense_days(event,market_days,p_limit,p_after_account);
end;
$$;

revoke all on function gvi_competition_private.post_closed_short_expenses(uuid,integer,uuid),
    gvi_competition_private.post_verified_short_expense_days(gvi_competition_private.events,date[],integer,uuid)
from public, anon, authenticated, service_role;
commit;
