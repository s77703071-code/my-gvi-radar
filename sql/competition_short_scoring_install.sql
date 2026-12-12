begin;

create table gvi_competition_private.short_market_sessions (
    event_id uuid primary key references gvi_competition_private.short_policies(event_id),
    sessions date[] not null check (cardinality(sessions)>0),
    observation jsonb not null check (jsonb_typeof(observation)='object'),
    recorded_at timestamptz not null default clock_timestamp()
);
alter table gvi_competition_private.short_market_sessions enable row level security;
revoke all on gvi_competition_private.short_market_sessions from public, anon, authenticated, service_role;

create function gvi_competition_private.validated_short_sessions(
    p_evidence jsonb,first_day date,last_day date,p_allow_empty boolean default false
)
returns date[] language plpgsql immutable security invoker set search_path=''
as $$
declare report jsonb;
declare reported_day text;
declare month date;
declare covered_months date[] := '{}';
declare market_dates date[] := '{}';
declare calculated date[];
declare provided date[];
begin
    if first_day is null or last_day is null or first_day>last_day or p_allow_empty is null
       or jsonb_typeof(p_evidence) is distinct from 'object'
       or jsonb_typeof(p_evidence->'reports') is distinct from 'array'
       or jsonb_typeof(p_evidence->'sessions') is distinct from 'array' then
        raise exception using errcode='22023',message='未取得可核對的空單賽事交易日清單';
    end if;
    if p_evidence->>'day_from' is distinct from first_day::text
       or p_evidence->>'day_through' is distinct from last_day::text then
        raise exception using errcode='22023',message='市場成交資料日期未涵蓋賽期';
    end if;
    for report in select value from jsonb_array_elements(p_evidence->'reports') loop
        if (report->>'month') !~ '^[0-9]{4}-[0-9]{2}-01$'
            or nullif(report->>'sha256','') is null or (report->>'sha256') !~ '^[0-9a-f]{64}$'
            or jsonb_typeof(report->'days') is distinct from 'array'
            or nullif(report->>'month','') is null then
            raise exception using errcode='22023',message='市場月份、來源或摘要不符';
        end if;
        month := (report->>'month')::date;
        if month=any(covered_months) or report->>'source' is distinct from
            ('https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date='||to_char(month,'YYYYMMDD')||'&response=html')
            or not jsonb_array_length(report->'days') between 1 and 31 then
            raise exception using errcode='22023',message='市場月份重複或資料不完整';
        end if;
        covered_months := array_append(covered_months,month);
        for reported_day in select value from jsonb_array_elements_text(report->'days') loop
            if reported_day is null or reported_day !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                or date_trunc('month',reported_day::date)::date<>month or reported_day::date=any(market_dates) then
                raise exception using errcode='22023',message='市場成交日跨月、重複或格式不符';
            end if;
            market_dates := array_append(market_dates,reported_day::date);
        end loop;
    end loop;
    if (select array_agg(m order by m) from unnest(covered_months) m) is distinct from
       (select array_agg(m::date order by m) from generate_series(date_trunc('month',first_day),
                date_trunc('month',last_day),interval '1 month') m) then
        raise exception using errcode='22023',message='缺少完整賽期的月份成交證據';
    end if;
    select coalesce(array_agg(day order by day),array[]::date[]) into calculated
        from unnest(market_dates) day where day between first_day and last_day;
    select coalesce(array_agg(value::date order by number),array[]::date[]) into provided
        from jsonb_array_elements_text(p_evidence->'sessions') with ordinality as s(value,number);
    if (not p_allow_empty and cardinality(calculated)=0) or provided is distinct from calculated then
        raise exception using errcode='22023',message='市場交易日未和原月份資料逐日對上';
    end if;
    return calculated;
end;
$$;

create function gvi_competition_private.record_short_market_sessions(p_event uuid,p_evidence jsonb)
returns boolean language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare saved jsonb;
declare calculated date[];
begin
    select e.* into event from gvi_competition_private.events e
        join gvi_competition_private.short_policies p on p.event_id=e.id
        where e.id=p_event and e.state='ended' for update of e;
    if not found then raise invalid_parameter_value; end if;
    calculated := gvi_competition_private.validated_short_sessions(p_evidence,
        (event.starts_at at time zone 'Asia/Taipei')::date,(event.ends_at at time zone 'Asia/Taipei')::date);
    select observation into saved from gvi_competition_private.short_market_sessions where event_id=p_event;
    if found then
        if saved is distinct from p_evidence then
            raise exception using errcode='22023',message='本場市場交易日已封存，需另行核對修訂';
        end if;
        return false;
    end if;
    insert into gvi_competition_private.short_market_sessions(event_id,sessions,observation)
        values(p_event,calculated,p_evidence);
    return true;
end;
$$;

revoke all on function gvi_competition_private.validated_short_sessions(jsonb,date,date,boolean)
from public,anon,authenticated,service_role;

create function gvi_competition_private.finalize_expired_short_covers(p_event uuid)
returns integer language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare days date[];
declare case_row record;
declare mark gvi_simulation_private.close_observations;
declare terminal_day date;
declare resolved integer := 0;
begin
    select * into event from gvi_competition_private.events where id=p_event and state='ended' for update;
    if not found or event.ends_at>=statement_timestamp() then
        raise exception using errcode='22023',message='競賽未結束，無法確認到期回補';
    end if;
    select sessions into days from gvi_competition_private.short_market_sessions where event_id=p_event;
    if not found then
        raise exception using errcode='22023',message='缺少完整市場交易日證據';
    end if;
    select max(d) into terminal_day from unnest(days) d
        where ((d+time '13:33') at time zone 'Asia/Taipei')>=event.starts_at
          and ((d+time '13:33') at time zone 'Asia/Taipei')<event.ends_at;
    for case_row in
        select request.id,request.symbol,request.triggered_on,position.shares
        from gvi_competition_private.short_forced_covers request
        join gvi_simulation_private.accounts a on a.id=request.account_id and a.competition_id=p_event
        left join gvi_competition_private.short_positions position
            on position.account_id=request.account_id and position.symbol=request.symbol
        where request.status='pending' order by request.id for update of request
    loop
        if case_row.shares is null then
            update gvi_competition_private.short_forced_covers set status='already_closed',resolved_at=event.ends_at
                where id=case_row.id;
            resolved := resolved+1;
        elsif case_row.triggered_on=terminal_day then
            select * into mark from gvi_simulation_private.close_observations
                where source='TWSE' and symbol=case_row.symbol and trading_day=terminal_day
                    and observed_at>=((terminal_day+time '13:33') at time zone 'Asia/Taipei')
                    and observed_at<event.ends_at
                order by observed_at desc limit 1;
            if found then
                update gvi_competition_private.short_forced_covers
                    set status='expired_at_end',resolved_at=event.ends_at,
                        terminal_evidence=jsonb_build_object(
                            'reason','no_later_session','day',terminal_day,'shares',case_row.shares,
                            'price',mark.price::text,'source',mark.source,'observed_at',mark.observed_at)
                    where id=case_row.id;
                resolved := resolved+1;
            end if;
        end if;
    end loop;
    return resolved;
end;
$$;

alter function gvi_competition_private.score_entrant(
    gvi_competition_private.events,gvi_competition_private.entrants,jsonb
) rename to score_long_or_pick_entrant;

create function gvi_competition_private.score_short_entrant(
    p_event gvi_competition_private.events,p_entrant gvi_competition_private.entrants,p_policy jsonb
)
returns jsonb language plpgsql stable security invoker set search_path=''
as $$
declare ledger gvi_simulation_private.accounts;
declare day date;
declare last_day date;
declare checked_at timestamptz;
declare holding record;
declare quote gvi_simulation_private.close_observations;
declare short_cost numeric;
declare long_cost numeric;
declare loan_cost numeric;
declare compensation numeric;
declare equity numeric;
declare cash_basis numeric;
declare final_cash numeric;
declare daily_prices jsonb;
declare marks numeric[] := '{}';
declare day_marks jsonb := '[]';
declare result jsonb;
declare market_days date[];
declare terminal_evidence jsonb;
begin
    select * into ledger from gvi_simulation_private.accounts
        where venue='competition' and competition_id=p_event.id
          and user_id=coalesce(p_entrant.user_id,p_entrant.id);
    if not found then return '{"status":"missing","reason":"missing_ledger"}'; end if;
    select sessions into market_days from gvi_competition_private.short_market_sessions where event_id=p_event.id;
    last_day := (p_policy->'valuation_days'->>-1)::date;
    if market_days is null or exists(select 1 from jsonb_array_elements_text(p_policy->'valuation_days') v
                                       where not v.value::date=any(market_days))
        or last_day is distinct from (
            select max(s) from unnest(market_days) s
                where ((s+time '13:33') at time zone 'Asia/Taipei')>=p_event.starts_at
                  and ((s+time '13:33') at time zone 'Asia/Taipei')<p_event.ends_at
        ) then
        return '{"status":"missing","reason":"missing_market_sessions"}';
    end if;
    if exists(select 1 from gvi_simulation_private.fills where account_id=ledger.id and trading_day>last_day)
        or exists(select 1 from gvi_competition_private.short_fills where account_id=ledger.id and trading_day>last_day) then
        return '{"status":"missing","reason":"calendar_excludes_fills"}';
    end if;
    if exists(select 1 from gvi_competition_private.short_forced_covers where account_id=ledger.id and status='pending') then
        return '{"status":"missing","reason":"pending_forced_cover"}';
    end if;

    -- Every open lot with an observed market session needs its recorded daily fees.
    if exists (
        select 1 from unnest(market_days) sessions(trading_day)
        cross join lateral (select least(((sessions.trading_day+1)::timestamp at time zone 'Asia/Taipei'),p_event.ends_at)
                            - interval '1 microsecond' as at) boundary
        cross join lateral (
            select symbol,
                sum(case when side='short' then shares else -shares end) as balance,
                sum(case when trading_day<sessions.trading_day then
                    case when side='short' then shares else -shares end else 0 end) as prior_balance
            from gvi_competition_private.short_fills
            where account_id=ledger.id and trading_day<=sessions.trading_day and executed_at<=boundary.at
            group by symbol
        ) lot
        where sessions.trading_day<=last_day and (
          (lot.balance>0 and not exists(select 1 from gvi_competition_private.short_fee_charges
            where account_id=ledger.id and trading_day=sessions.trading_day and cutoff=boundary.at))
        or (lot.prior_balance>0 and not exists(select 1 from gvi_competition_private.short_dividend_charges
            where account_id=ledger.id and symbol=lot.symbol and ex_day=sessions.trading_day)))
    ) then
        return '{"status":"missing","reason":"unposted_short_cost"}';
    end if;

    for day in select value::date from jsonb_array_elements_text(p_policy->'valuation_days') loop
        checked_at := least(((day+1)::timestamp at time zone 'Asia/Taipei'),p_event.ends_at)-interval '1 microsecond';
        select ledger.initial_capital + coalesce(sum(
            (case when side='sell' then 1 else -1 end)*execution_price*shares-commission-tax),0)
        into cash_basis from gvi_simulation_private.fills
            where account_id=ledger.id and trading_day<=day and executed_at<=checked_at;
        select cash_basis + coalesce(sum(
            (case when side='short' then 1 else -1 end)*execution_price*shares-commission-tax),0)
        into cash_basis from gvi_competition_private.short_fills
            where account_id=ledger.id and trading_day<=day and executed_at<=checked_at;
        select coalesce(sum(amount),0) into loan_cost from gvi_competition_private.short_fee_charges
            where account_id=ledger.id and trading_day<=day;
        select coalesce(sum(amount),0) into compensation from gvi_competition_private.short_dividend_charges
            where account_id=ledger.id and ex_day<=day;
        cash_basis := cash_basis-loan_cost-compensation;
        equity := cash_basis;
        daily_prices := '[]';
        for holding in select symbol,sum(shares) as shares from (
            select symbol,case when side='buy' then shares else -shares end as shares
            from gvi_simulation_private.fills where account_id=ledger.id and trading_day<=day and executed_at<=checked_at
            union all
            select symbol,case when side='cover' then shares else -shares end as shares
            from gvi_competition_private.short_fills where account_id=ledger.id and trading_day<=day and executed_at<=checked_at
        ) signed group by symbol having sum(shares)<>0 order by symbol loop
            select * into quote from gvi_simulation_private.close_observations
                where symbol=holding.symbol and trading_day=day and observed_at<=checked_at
                order by observed_at desc limit 1;
            if not found then
                return jsonb_build_object('status','missing','reason','missing_quote','day',day,'symbol',holding.symbol);
            end if;
            equity := equity + holding.shares*quote.price;
            daily_prices := daily_prices || jsonb_build_object('symbol',holding.symbol,'shares',holding.shares,
                'price',quote.price::text,'source',quote.source,'observed_at',quote.observed_at);
        end loop;
        marks := array_append(marks,equity);
        day_marks := day_marks || jsonb_build_object('day',day,'equity',equity::text,'quotes',daily_prices,
            'borrow_cost_to_date',loan_cost::text,'dividend_compensation_to_date',compensation::text);
    end loop;
    final_cash := ledger.cash
        - coalesce((select sum(amount-amount_paid) from gvi_competition_private.short_fee_charges where account_id=ledger.id),0)
        - coalesce((select sum(amount-amount_paid) from gvi_competition_private.short_dividend_charges where account_id=ledger.id),0)
        - coalesce((select sum(amount-amount_paid) from gvi_competition_private.short_cover_deficits where account_id=ledger.id),0);
    if final_cash<>cash_basis then
        return '{"status":"missing","reason":"cash_reconciliation"}';
    end if;
    select coalesce(sum(commission+tax+abs(execution_price-quoted_close)*shares),0)
       into long_cost from gvi_simulation_private.fills where account_id=ledger.id;
    select coalesce(sum(f.commission+f.tax+abs(f.execution_price-q.price)*f.shares),0)
       into short_cost from gvi_competition_private.short_fills f join gvi_simulation_private.close_observations q
         on (q.symbol,q.trading_day,q.observed_at)=(f.symbol,f.trading_day,f.quote_observed_at)
       where account_id=ledger.id;
    select coalesce(jsonb_agg(terminal.terminal_evidence || jsonb_build_object('symbol',terminal.symbol)
                             order by terminal.symbol),'[]'::jsonb)
      into terminal_evidence from gvi_competition_private.short_forced_covers terminal
      where account_id=ledger.id and status='expired_at_end';
    result := gvi_competition_private.score_metrics(marks,ledger.initial_capital,
        long_cost+short_cost+loan_cost+compensation,p_policy->'weights');
    return result || jsonb_build_object('marks',day_marks,'short_book_version','twse-close-borrow-v1',
                                       'terminal_short_covers',terminal_evidence);
end;
$$;

create function gvi_competition_private.score_entrant(
    p_event gvi_competition_private.events,p_entrant gvi_competition_private.entrants,p_policy jsonb
)
returns jsonb language plpgsql stable security invoker set search_path=''
as $$
begin
    if exists(select 1 from gvi_competition_private.short_policies where event_id=p_event.id) then
        return gvi_competition_private.score_short_entrant(p_event,p_entrant,p_policy);
    end if;
    return gvi_competition_private.score_long_or_pick_entrant(p_event,p_entrant,p_policy);
end;
$$;

revoke all on function gvi_competition_private.score_short_entrant(
    gvi_competition_private.events,gvi_competition_private.entrants,jsonb
), gvi_competition_private.score_entrant(
    gvi_competition_private.events,gvi_competition_private.entrants,jsonb
),gvi_competition_private.record_short_market_sessions(uuid,jsonb),
    gvi_competition_private.finalize_expired_short_covers(uuid) from public, anon, authenticated, service_role;
commit;
