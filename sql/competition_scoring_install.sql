begin;

alter table gvi_competition_private.settings
    add column settlement_scheduler_enabled boolean not null default false;

create table gvi_competition_private.settlements (
    event_id uuid primary key references gvi_competition_private.events(id),
    rule_version text not null,
    policy jsonb not null,
    ranks jsonb not null,
    entrant_evidence jsonb not null,
    recorded_at timestamptz not null default clock_timestamp()
);
alter table gvi_competition_private.settlements enable row level security;
revoke all on gvi_competition_private.settlements from public, anon, authenticated, service_role;

create table gvi_competition_private.settlement_attempts (
    id bigint generated always as identity primary key,
    event_id uuid not null references gvi_competition_private.events(id),
    detail jsonb not null,
    attempted_at timestamptz not null default clock_timestamp()
);
create index competition_settlement_attempts_by_event
    on gvi_competition_private.settlement_attempts(event_id, attempted_at desc);
alter table gvi_competition_private.settlement_attempts enable row level security;
revoke all on gvi_competition_private.settlement_attempts from public, anon, authenticated, service_role;

create function gvi_competition_private.valid_scoring_policy(
    p_policy jsonb, p_kind text, p_starts_at timestamptz, p_ends_at timestamptz
)
returns boolean language plpgsql immutable security invoker set search_path = ''
as $$
declare metric text;
declare weight numeric;
declare weight_sum numeric := 0;
declare item text;
declare day date;
declare last_day date;
declare weights jsonb := p_policy->'weights';
begin
    if jsonb_typeof(p_policy) is distinct from 'object'
        or not (p_policy ?& array['valuation_days','team_aggregation','weights'])
        or p_policy->>'team_aggregation' is distinct from 'mean'
        or jsonb_typeof(p_policy->'valuation_days') is distinct from 'array'
        or jsonb_typeof(weights) is distinct from 'object'
        or (weights - array['return','drawdown','volatility','cost']) <> '{}'
        or (p_policy - array['valuation_days','weights','team_aggregation','pick_allocation']) <> '{}' then
        return false;
    end if;
    if jsonb_array_length(p_policy->'valuation_days') < 2
        or (p_kind = 'stock_pick' and (p_policy->>'pick_allocation' is distinct from 'equal_weight'
            or coalesce((weights->>'cost')::numeric, 0) <> 0))
        or (p_kind = 'trading' and p_policy ? 'pick_allocation') then
        return false;
    end if;
    for metric in select jsonb_object_keys(weights) loop
        if jsonb_typeof(weights->metric) is distinct from 'number' then
            return false;
        end if;
        weight := (weights->>metric)::numeric;
        if weight < 0 or weight > 100 then
            return false;
        end if;
        weight_sum := weight_sum + weight;
    end loop;
    if weight_sum <> 100 or coalesce((weights->>'return')::numeric, 0) = 100 then
        return false;
    end if;
    for item in select value from jsonb_array_elements_text(p_policy->'valuation_days') loop
        day := item::date;
        if item is null or item !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            or (last_day is not null and day <= last_day)
            or ((day + time '13:33') at time zone 'Asia/Taipei') < p_starts_at
            or ((day + time '13:33') at time zone 'Asia/Taipei') > p_ends_at then
            return false;
        end if;
        last_day := day;
    end loop;
    return true;
exception when data_exception then
    return false;
end;
$$;

create function gvi_competition_private.score_metrics(p_marks numeric[], p_initial numeric, p_costs numeric, p_weights jsonb)
returns jsonb language plpgsql immutable security invoker set search_path = ''
as $$
declare val numeric;
declare previous numeric := p_initial;
declare peak numeric := p_initial;
declare drawdown numeric := 0;
declare changes numeric[] := '{}';
declare gain numeric;
declare volatility numeric;
declare costs numeric := p_costs / p_initial * 100;
declare score numeric;
begin
    foreach val in array p_marks loop
        drawdown := greatest(drawdown, (peak - val) / peak * 100);
        peak := greatest(peak, val);
        if previous > 0 then
            changes := array_append(changes, (val / previous - 1) * 100);
        elsif val <> 0 then
            return jsonb_build_object('status', 'missing', 'reason', 'invalid_equity_path');
        end if;
        previous := val;
    end loop;
    gain := (previous / p_initial - 1) * 100;
    select coalesce(stddev_pop(value), 0) into volatility from unnest(changes) as observation(value);
    score := (gain * coalesce((p_weights->>'return')::numeric, 0)
        - drawdown * coalesce((p_weights->>'drawdown')::numeric, 0)
        - volatility * coalesce((p_weights->>'volatility')::numeric, 0)
        - costs * coalesce((p_weights->>'cost')::numeric, 0)) / 100;
    return jsonb_build_object('status', 'scored', 'score', round(score, 8), 'return_pct', round(gain, 8),
        'max_drawdown_pct', round(drawdown, 8), 'volatility_pct', round(volatility, 8),
        'cost_pct', round(costs, 8), 'cost_total', p_costs);
end;
$$;

create function gvi_competition_private.score_entrant(
    p_event gvi_competition_private.events, p_entrant gvi_competition_private.entrants, p_policy jsonb
)
returns jsonb language plpgsql stable security invoker set search_path = ''
as $$
declare ledger gvi_simulation_private.accounts;
declare holdings record;
declare close_price gvi_simulation_private.official_closes;
declare picks text[];
declare ticker text;
declare first_day date;
declare day date;
declare day_text text;
declare last_day date;
declare initial numeric;
declare valuation numeric;
declare total_cost numeric := 0;
declare marks numeric[] := '{}';
declare day_marks jsonb := '[]';
declare sources jsonb;
declare starts jsonb := '{}';
declare first_price numeric;
declare result jsonb;
begin
    if p_event.kind = 'trading' then
        select * into ledger from gvi_simulation_private.accounts
            where venue = 'competition' and competition_id = p_event.id and user_id = coalesce(p_entrant.user_id, p_entrant.id);
        if not found then
            return jsonb_build_object('status', 'missing', 'reason', 'missing_ledger');
        end if;
        initial := ledger.initial_capital;
        last_day := (p_policy->'valuation_days'->> (-1))::date;
        if exists (select 1 from gvi_simulation_private.fills where account_id = ledger.id and trading_day > last_day) then
            return jsonb_build_object('status', 'missing', 'reason', 'calendar_excludes_fills');
        end if;
        select coalesce(sum(commission + tax + abs(execution_price - quoted_close) * shares), 0)
            into total_cost from gvi_simulation_private.fills where account_id = ledger.id;
    else
        select symbols into picks from gvi_competition_private.pick_entries entry
            where entry.event_id = p_event.id and entry.entrant_id = p_entrant.id;
        if not found then
            return jsonb_build_object('status', 'not_submitted', 'reason', 'no_picks');
        end if;
        initial := 100;
        first_day := (p_policy->'valuation_days'->>0)::date;
    end if;

    for day_text in select value from jsonb_array_elements_text(p_policy->'valuation_days') loop
        day := day_text::date;
        sources := '[]';
        if p_event.kind = 'trading' then
            select initial + coalesce(sum(
                (case when side = 'sell' then 1 else -1 end) * execution_price * shares - commission - tax
            ), 0) into valuation from gvi_simulation_private.fills
                where account_id = ledger.id and trading_day <= day;
            for holdings in select f.symbol as ticker, sum(case when f.side = 'buy' then f.shares else -f.shares end) as quantity
                from gvi_simulation_private.fills f where f.account_id = ledger.id and f.trading_day <= day
                group by f.symbol having sum(case when f.side = 'buy' then f.shares else -f.shares end) <> 0
                order by f.symbol
            loop
                select c.symbol, c.trading_day, c.price, c.source, c.observed_at into close_price
                    from gvi_simulation_private.close_observations c
                    where c.symbol = holdings.ticker and c.trading_day = day and c.observed_at <= p_event.ends_at
                    order by c.observed_at desc limit 1;
                if not found then
                    return jsonb_build_object('status','missing','reason','missing_quote','symbol',holdings.ticker,
                        'day',day,'marks',day_marks);
                end if;
                valuation := valuation + holdings.quantity * close_price.price;
                sources := sources || jsonb_build_object('symbol', holdings.ticker, 'shares', holdings.quantity,
                    'source', close_price.source, 'observed_at', close_price.observed_at, 'price', close_price.price::text);
            end loop;
        else
            valuation := 0;
            foreach ticker in array picks loop
                select c.symbol, c.trading_day, c.price, c.source, c.observed_at into close_price
                    from gvi_simulation_private.close_observations c
                    where c.symbol = ticker and c.trading_day = day and c.observed_at <= p_event.ends_at
                    order by c.observed_at desc limit 1;
                if not found then
                    return jsonb_build_object('status','missing','reason','missing_quote','symbol',ticker,
                        'day',day,'marks',day_marks);
                end if;
                if day = first_day then
                    starts := starts || jsonb_build_object(ticker, close_price.price::text);
                end if;
                first_price := (starts->>ticker)::numeric;
                valuation := valuation + initial / cardinality(picks) * (close_price.price / first_price);
                sources := sources || jsonb_build_object('symbol', ticker, 'source', close_price.source,
                    'observed_at', close_price.observed_at, 'price', close_price.price::text,
                    'first_price', first_price::text);
            end loop;
        end if;
        marks := array_append(marks, valuation);
        day_marks := day_marks || jsonb_build_object('day', day, 'equity', valuation::text, 'quotes', sources);
    end loop;
    result := gvi_competition_private.score_metrics(marks, initial, total_cost, p_policy->'weights');
    return result || jsonb_build_object('marks', day_marks);
end;
$$;

create function gvi_competition_private.settle_event(p_event uuid)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare event gvi_competition_private.events;
declare policy jsonb;
declare participant gvi_competition_private.entrants;
declare scores jsonb := '[]';
declare evidence jsonb;
declare ranks jsonb;
begin
    select * into event from gvi_competition_private.events where id = p_event for update;
    if not found or event.state <> 'ended' then
        raise exception using errcode = '22023', message = '僅已結束的賽事可結算';
    end if;
    select s.ranks into ranks from gvi_competition_private.settlements s where event_id = p_event;
    if found then
        return jsonb_build_object('status', 'settled', 'ranks', ranks);
    end if;
    select config->'scoring_policy' into policy from gvi_competition_private.publications where event_id = p_event;
    if not gvi_competition_private.valid_scoring_policy(policy, event.kind, event.starts_at, event.ends_at) then
        return jsonb_build_object('status', 'pending', 'reason', 'no_locked_scoring_policy');
    end if;
    if exists (select 1 from gvi_competition_private.lifecycle_events where event_id = event.id and transition = 'ended'
        and details->>'execution_window_missed' = 'true') then
        return jsonb_build_object('status','pending','reason','no_execution_window');
    end if;
    for participant in select * from gvi_competition_private.entrants where event_id = event.id and qualified order by id loop
        evidence := gvi_competition_private.score_entrant(event, participant, policy);
        scores := scores || (evidence || jsonb_build_object('entrant_id', participant.id, 'team_id', participant.team_id));
    end loop;
    if exists (select 1 from jsonb_array_elements(scores) item where item->>'status' = 'missing') then
        insert into gvi_competition_private.settlement_attempts(event_id, detail)
            values (event.id, scores);
        return jsonb_build_object('status', 'pending', 'reason', 'missing_evidence');
    end if;
    select coalesce(jsonb_agg(to_jsonb(ranked) order by ranked.rank, ranked.team_id), '[]') into ranks
    from (
        select ranked_teams.*, rank() over(order by score desc) as rank
        from (
            select t.id as team_id, t.name as team, round(avg((entry->>'score')::numeric), 8) as score
            from jsonb_array_elements(scores) entry join gvi_competition_private.teams t
                on t.event_id = event.id and t.id = (entry->>'team_id')::uuid
            group by t.id, t.name
            having count(*) = event.team_size and bool_and(entry->>'status' = 'scored')
        ) ranked_teams
    ) ranked;
    insert into gvi_competition_private.settlements(event_id, rule_version, policy, ranks, entrant_evidence)
        values (event.id, event.rule_version, policy, ranks, scores);
    return jsonb_build_object('status','settled','ranks',ranks);
end;
$$;

create function gvi_competition_private.settle_due(p_limit integer)
returns integer language plpgsql security definer set search_path=''
as $$
declare item uuid;
declare settled integer := 0;
begin
    if p_limit is null or p_limit not between 1 and 20 then
        raise exception using errcode='22023',message='每批結算上限須為 1 至 20 場';
    end if;
    perform 1 from gvi_competition_private.settings where singleton and settlement_scheduler_enabled for share;
    if not found then
        return 0;
    end if;
    for item in
        select e.id
        from gvi_competition_private.events e
        join gvi_competition_private.publications p on p.event_id=e.id
        where e.state='ended'
          and gvi_competition_private.valid_scoring_policy(p.config->'scoring_policy',e.kind,e.starts_at,e.ends_at)
          and not exists(select 1 from gvi_competition_private.settlements s where s.event_id=e.id)
          and not exists(select 1 from gvi_competition_private.lifecycle_events l
              where l.event_id=e.id and l.transition='ended' and l.details->>'execution_window_missed'='true')
          and not exists(select 1 from gvi_competition_private.settlement_attempts a
              where a.event_id=e.id and a.attempted_at > statement_timestamp() - interval '1 hour')
        order by e.ends_at,e.id limit p_limit for update of e skip locked
    loop
        if gvi_competition_private.settle_event(item)->>'status' = 'settled' then
            settled := settled + 1;
        end if;
    end loop;
    return settled;
end;
$$;

create function gvi_competition_private.read_settlement(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare result jsonb;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    select jsonb_build_object('status', 'settled', 'rule_version', s.rule_version, 'recorded_at', s.recorded_at,
        'policy', s.policy, 'ranks', (select coalesce(jsonb_agg(ranked - 'team_id'), '[]')
            from jsonb_array_elements(s.ranks) ranked),
        'my_result', (select item - array['entrant_id','team_id'] from jsonb_array_elements(s.entrant_evidence) item
            join gvi_competition_private.entrants r on r.event_id = p_event
                and r.id = (item->>'entrant_id')::uuid and r.user_id = owner_id))
    into result from gvi_competition_private.settlements s where s.event_id = p_event;
    return coalesce(result, '{"status":"pending"}');
end;
$$;

create function public.gvi_competition_settlement(p_event uuid)
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_competition_private.read_settlement(p_event); $$;

create function gvi_competition_private.settle_as_admin(p_event uuid)
returns jsonb language plpgsql security definer set search_path = ''
as $$
begin
    if not gvi_competition_private.can_publish() then
        raise exception using errcode = '42501', message = '只有 Super Admin 可以確認賽後結算';
    end if;
    return gvi_competition_private.settle_event(p_event);
end;
$$;

create function public.gvi_settle_competition_event(p_event uuid)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_competition_private.settle_as_admin(p_event); $$;

revoke execute on function gvi_competition_private.valid_scoring_policy(jsonb,text,timestamptz,timestamptz),
    gvi_competition_private.score_metrics(numeric[],numeric,numeric,jsonb),
    gvi_competition_private.score_entrant(gvi_competition_private.events,gvi_competition_private.entrants,jsonb),
    gvi_competition_private.settle_event(uuid),gvi_competition_private.settle_due(integer),
    gvi_competition_private.read_settlement(uuid),
    gvi_competition_private.settle_as_admin(uuid),
    public.gvi_competition_settlement(uuid), public.gvi_settle_competition_event(uuid)
    from public, anon, authenticated, service_role;

commit;
