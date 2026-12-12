begin;

alter table gvi_competition_private.settings add column taiwan_close_sync_enabled boolean not null default false;

create function gvi_market_close_private.promote_competition_taiwan_closes(p_at timestamptz,p_limit integer)
returns integer language plpgsql security invoker set search_path=''
as $$
declare item record;
declare promoted integer := 0;
declare day date := (p_at at time zone 'Asia/Taipei')::date;
begin
    if p_at is null or not isfinite(p_at) or p_at>statement_timestamp()
        or p_limit is null or p_limit not between 1 and 100 then
        raise invalid_parameter_value;
    end if;
    if not exists(select 1 from gvi_competition_private.settings where singleton and taiwan_close_sync_enabled for share)
        or not gvi_platform_access_private.allowed('competition',null)
        or (p_at at time zone 'Asia/Taipei')::time<time '13:33' then return 0; end if;
    perform pg_advisory_xact_lock(hashtext('competition-taiwan-close-sync'),day-date '2020-01-01');
    for item in
        with active as (
            select rules.symbol,e.starts_at as earliest
            from gvi_competition_private.locked_trade_rules rules join gvi_competition_private.events e
              on e.id=rules.event_id and e.kind='trading' and e.state='running'
            where e.starts_at<=p_at and e.ends_at>p_at
            union all
            select universe.symbol,e.registration_at as earliest
            from gvi_competition_private.pick_universe universe join gvi_competition_private.events e
              on e.id=universe.event_id and e.kind='stock_pick' and e.state in ('locked','running')
            where e.registration_at<=p_at and e.ends_at>p_at
        ), authorized as (
            select a.symbol,min(a.earliest) as earliest
            from active a join gvi_simulation_private.costs c using(symbol)
            where gvi_market_close_private.valid_taiwan_symbol(a.symbol)
            group by a.symbol
        )
        select q.symbol,q.price,q.observed_at from authorized a
        join lateral (
            select m.symbol,m.price,m.observed_at from gvi_market_close_private.closes m
            where m.symbol=a.symbol and m.trading_day=day and m.observed_at between a.earliest and p_at
              and m.observed_at>=((day+time '13:33') at time zone 'Asia/Taipei')
              and (m.observed_at at time zone 'Asia/Taipei')::date=day
            order by m.observed_at desc limit 1
        ) q on true
        left join gvi_simulation_private.official_closes existing
          on existing.symbol=q.symbol and existing.trading_day=day
        where (existing.observed_at is null or q.observed_at>existing.observed_at)
          and q.price<1000000000000 and q.price=round(q.price,4)
        order by q.symbol limit p_limit
    loop
        if gvi_simulation_private.ingest_official_close(item.symbol,day,item.price,item.observed_at) then
            promoted := promoted+1;
        end if;
    end loop;
    return promoted;
end;
$$;

create function gvi_market_close_private.sync_competition_taiwan_closes(p_limit integer)
returns integer language sql security definer set search_path=''
as $$ select gvi_market_close_private.promote_competition_taiwan_closes(statement_timestamp(),p_limit); $$;

create function gvi_market_close_private.competition_taiwan_symbols()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if not gvi_competition_private.can_publish() then raise insufficient_privilege; end if;
    return (select coalesce(jsonb_agg(c.symbol order by c.symbol),'[]')
        from gvi_simulation_private.costs c
        where gvi_market_close_private.valid_taiwan_symbol(c.symbol)
          and exists(select 1 from gvi_competition_private.settings where singleton and taiwan_close_sync_enabled)
          and exists(select 1 from gvi_market_close_private.closes m where m.symbol=c.symbol
                     and m.observed_at<=statement_timestamp()
                     and (m.observed_at at time zone 'Asia/Taipei')::date=m.trading_day
                     and (m.observed_at at time zone 'Asia/Taipei')::time>=time '13:33'
                     and m.price<1000000000000 and m.price=round(m.price,4)));
end;
$$;
create function public.gvi_competition_taiwan_symbols()
returns jsonb language sql stable security definer set search_path=''
as $$ select gvi_market_close_private.competition_taiwan_symbols(); $$;

revoke all on function gvi_market_close_private.promote_competition_taiwan_closes(timestamptz,integer),
    gvi_market_close_private.sync_competition_taiwan_closes(integer),
    gvi_market_close_private.competition_taiwan_symbols(),public.gvi_competition_taiwan_symbols()
from public,anon,authenticated,service_role;
commit;
