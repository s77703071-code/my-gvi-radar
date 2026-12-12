begin;

alter table gvi_competition_private.settings
    add column short_market_worker_enabled boolean not null default false;

create function gvi_competition_private.short_distribution_symbols(p_day date)
returns table(symbol text) language sql stable security invoker set search_path=''
as $$
    select distinct f.symbol
    from gvi_competition_private.short_fills f
    join gvi_simulation_private.accounts a on a.id=f.account_id and a.venue='competition'
    join gvi_competition_private.events e on e.id=a.competition_id and e.state='running'
    join gvi_competition_private.short_policies policy on policy.event_id=e.id and policy.policy->'symbols' ? f.symbol
    where p_day=(statement_timestamp() at time zone 'Asia/Taipei')::date
        and statement_timestamp() >= ((p_day+time '13:33') at time zone 'Asia/Taipei')
        and ((p_day+time '09:00') at time zone 'Asia/Taipei')>=e.starts_at
        and statement_timestamp()<e.ends_at and f.trading_day<p_day and f.executed_at>=e.starts_at
        and f.executed_at<((p_day+time '09:00') at time zone 'Asia/Taipei')
        and exists(select 1 from gvi_simulation_private.close_observations q
                   where q.symbol=f.symbol and q.trading_day=p_day and q.source='TWSE'
                       and q.observed_at>=((p_day+time '13:33') at time zone 'Asia/Taipei')
                       and q.observed_at<=statement_timestamp())
    group by a.id,f.symbol
    having sum(case when f.side='short' then f.shares else -f.shares end)>0;
$$;

create function gvi_competition_private.pending_short_distributions(p_limit integer)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare today date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
declare symbols jsonb;
begin
    if p_limit is null or not p_limit between 1 and 50 then raise invalid_parameter_value; end if;
    perform 1 from gvi_competition_private.settings where singleton and short_market_worker_enabled for share;
    if not found then return jsonb_build_object('day',today,'symbols','[]'::jsonb); end if;
    select coalesce(jsonb_agg(symbol order by symbol),'[]'::jsonb) into symbols from (
        select targets.symbol from gvi_competition_private.short_distribution_symbols(today) targets
        where not exists(select 1 from gvi_competition_private.short_cash_distributions d
                         where d.symbol=targets.symbol and d.ex_day=today)
        order by targets.symbol limit p_limit
    ) offered;
    return jsonb_build_object('day',today,'symbols',symbols);
end;
$$;

create function gvi_competition_private.submit_short_distributions(p_day date,p_sha256 text,p_items jsonb)
returns integer language plpgsql security definer set search_path=''
as $$
declare input gvi_competition_private.short_cash_distributions;
declare current_item jsonb;
declare saved gvi_competition_private.short_cash_distributions;
declare eligible text[];
declare visited text[] := '{}';
declare inserted integer := 0;
begin
    perform 1 from gvi_competition_private.settings where singleton and short_market_worker_enabled for share;
    if not found then raise insufficient_privilege; end if;
    if p_day is distinct from (statement_timestamp() at time zone 'Asia/Taipei')::date
        or p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$'
        or jsonb_typeof(p_items) is distinct from 'array'
        or not jsonb_array_length(p_items) between 1 and 50
        or octet_length(p_items::text)>12000 then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('short market evidence '||p_day,0));
    select coalesce(array_agg(symbol),array[]::text[]) into eligible
    from gvi_competition_private.short_distribution_symbols(p_day);
    input.ex_day := p_day;
    input.observed_at := statement_timestamp();
    input.evidence_sha256 := p_sha256;
    for current_item in select value from jsonb_array_elements(p_items) loop
        input.symbol := current_item->>'symbol';
        input.kind := current_item->>'kind';
        if jsonb_typeof(current_item) is distinct from 'object'
           or not current_item ?& array['symbol','kind','per_share']
           or (current_item-array['symbol','kind','per_share'])<>'{}'::jsonb
           or input.symbol is null or input.symbol !~ '^[1-9][0-9]{3}\.TW$'
           or input.symbol=any(visited) or not input.symbol=any(eligible)
           or input.kind is null or input.kind not in ('cash','none','other')
           or (input.kind='other' and current_item->>'per_share' is not null)
           or (input.kind<>'other' and (
               jsonb_typeof(current_item->'per_share') is distinct from 'string'
               or (current_item->>'per_share') !~ '^(0|[1-9][0-9]{0,8})(\.[0-9]{1,8})?$'
           )) then
            raise invalid_parameter_value;
        end if;
        input.per_share := (current_item->>'per_share')::numeric;
        if (input.kind='cash' and input.per_share<=0) or (input.kind='none' and input.per_share<>0) then
            raise invalid_parameter_value;
        end if;
        visited := array_append(visited,input.symbol);
        select * into saved from gvi_competition_private.short_cash_distributions
            where (symbol,ex_day)=(input.symbol,input.ex_day) order by observed_at desc limit 1;
        if found then
            if (saved.kind,saved.per_share) is distinct from (input.kind,input.per_share) then
                raise exception using errcode='22023',message='已封存的除權息資料與新來源不一致，需要獨立查核';
            end if;
            continue;
        end if;
        if gvi_competition_private.record_short_distribution(input) then
            inserted := inserted+1;
        end if;
    end loop;
    return inserted;
end;
$$;

revoke all on function gvi_competition_private.short_distribution_symbols(date),
    gvi_competition_private.pending_short_distributions(integer),
    gvi_competition_private.submit_short_distributions(date,text,jsonb)
from public,anon,authenticated,service_role;
commit;
