begin;

create function gvi_competition_private.short_order_services_enabled()
returns boolean language sql stable security invoker set search_path=''
as $$
    select exists (
        select 1 from gvi_competition_private.settings s where s.singleton
          and to_jsonb(s) @> '{"short_market_worker_enabled":true,"short_intraday_compensation_enabled":true,
              "short_live_expense_worker_enabled":true,"short_live_fee_guard_enabled":true,
              "short_live_risk_worker_enabled":true,"short_closeout_enabled":true}'::jsonb
    ) and coalesce(has_function_privilege('authenticated',to_regprocedure(
        'public.gvi_save_short_borrow_import(uuid,uuid,text,jsonb,boolean)'),'EXECUTE'),false);
$$;

create function gvi_competition_private.short_portal(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare ledger gvi_simulation_private.accounts;
declare event gvi_competition_private.events;
declare selected_policy jsonb;
declare today date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    select e.* into event from gvi_competition_private.events e
        where e.id=p_event and e.kind='trading' and e.state in ('running','ended')
          and exists(select 1 from gvi_competition_private.entrants
                      where event_id=p_event and user_id=owner_id and qualified);
    select * into ledger from gvi_simulation_private.accounts
        where user_id=owner_id and competition_id=p_event and venue='competition';
    if ledger.id is null or event.id is null then
        raise exception using errcode='42501',message='查無可讀取的競賽空單帳本';
    end if;
    select policy into selected_policy from gvi_competition_private.short_policies where event_id=p_event;
    if not found then
        return jsonb_build_object('event_id',p_event,'status','not_applicable');
    end if;
    return jsonb_build_object('event_id',p_event,'status','ready','state',event.state,'policy',selected_policy,
        'trading_day',today,
        'positions',(select coalesce(jsonb_agg(to_jsonb(p)-'account_id' order by p.symbol),'[]'::jsonb)
                     from gvi_competition_private.short_positions p where p.account_id=ledger.id),
        'fills',(select coalesce(jsonb_agg(to_jsonb(f)-'account_id' order by f.executed_at desc,f.operation_id),'[]'::jsonb)
                 from (select * from gvi_competition_private.short_fills
                       where account_id=ledger.id order by executed_at desc,operation_id limit 50) f),
        'pending_covers',(select coalesce(jsonb_agg(jsonb_build_object(
                        'symbol',symbol,'triggered_on',triggered_on,'reason',reason) order by symbol),'[]'::jsonb)
                        from gvi_competition_private.short_forced_covers where account_id=ledger.id and status='pending'),
        'marks',gvi_competition_private.short_portfolio_mark(p_event,ledger.id,today,statement_timestamp()),
        'quotes',(select coalesce(jsonb_agg(jsonb_build_object(
                     'symbol',r.symbol,'max_order_shares',r.max_order_shares,
                     'price',q.price::text,'observed_at',q.observed_at
                 ) order by r.symbol),'[]'::jsonb)
                 from gvi_competition_private.locked_trade_rules r
                 join lateral (
                     select price,observed_at from gvi_simulation_private.close_observations
                     where symbol=r.symbol and trading_day=today and source='TWSE'
                       and observed_at>=greatest(event.starts_at,(today+time '13:33') at time zone 'Asia/Taipei')
                       and observed_at<=statement_timestamp()
                     order by observed_at desc limit 1
                 ) q on true
                 where r.event_id=p_event and selected_policy->'symbols' ? r.symbol and event.state='running'
                   and statement_timestamp()>=event.starts_at and statement_timestamp()<event.ends_at)
    );
end;
$$;

create function gvi_competition_private.place_short(
    p_event uuid,p_operation uuid,p_symbol text,p_side text,p_shares integer,p_expected_day date,p_observed_at timestamptz
)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if p_observed_at is null or p_observed_at>statement_timestamp() then
        raise exception using errcode='22023',message='委託的收盤價版本無法核對';
    end if;
    if p_side='short' and not gvi_competition_private.short_order_services_enabled() and not exists (
        select 1 from gvi_simulation_private.accounts a
        join gvi_competition_private.short_fills f on f.account_id=a.id and f.operation_id=p_operation
        where a.user_id=owner_id and a.competition_id=p_event and a.venue='competition'
    ) then
        raise exception using errcode='22023',message='賽事券源或風控服務暫停，暫不接受新增空單';
    end if;
    return gvi_competition_private.place_short_for_owner(owner_id,
        p_event,p_operation,p_symbol,p_side,p_shares,p_expected_day,statement_timestamp(),null,p_observed_at);
end;
$$;

create function public.gvi_competition_short_portfolio(p_event uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_competition_private.short_portal(p_event); $$;

create function public.gvi_place_competition_short(
    p_event uuid,p_operation uuid,p_symbol text,p_side text,p_shares integer,p_expected_day date,p_observed_at timestamptz
)
returns jsonb language sql security invoker set search_path=''
as $$
    select gvi_competition_private.place_short(p_event,p_operation,p_symbol,p_side,p_shares,p_expected_day,p_observed_at);
$$;

revoke all on function gvi_competition_private.short_order_services_enabled(),
    gvi_competition_private.short_portal(uuid),
    public.gvi_competition_short_portfolio(uuid),
    gvi_competition_private.place_short(uuid,uuid,text,text,integer,date,timestamptz),
    public.gvi_place_competition_short(uuid,uuid,text,text,integer,date,timestamptz)
    from public, anon, authenticated, service_role;
commit;
