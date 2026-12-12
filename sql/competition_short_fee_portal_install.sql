begin;

create function gvi_competition_private.own_short_fee_balance(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare response jsonb;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    select jsonb_build_object(
        'event_id',e.id,'cash',a.cash::text,
        'open',e.state='running' and statement_timestamp()>=e.starts_at and statement_timestamp()<e.ends_at
            and not exists(select 1 from gvi_competition_private.settlements s where s.event_id=e.id),
        'charges',(select coalesce(jsonb_agg(jsonb_build_object('trading_day',c.trading_day,
            'balance',(c.amount-c.amount_paid)::text) order by c.trading_day),'[]'::jsonb)
            from (select trading_day,amount,amount_paid from gvi_competition_private.short_fee_charges
                  where account_id=a.id and amount_paid<amount order by trading_day limit 100) c)
    ) into response
    from gvi_competition_private.events e
    join gvi_competition_private.short_policies p on p.event_id=e.id
    join gvi_simulation_private.accounts a on a.competition_id=e.id and a.venue='competition'
    where e.id=p_event and e.kind='trading' and e.state in ('running','ended') and a.user_id=owner_id
      and exists(select 1 from gvi_competition_private.entrants r
                 where r.event_id=e.id and r.user_id=owner_id and r.qualified);
    if not found then raise insufficient_privilege; end if;
    return response;
end;
$$;

create function gvi_competition_private.pay_own_short_fee(p_event uuid,p_operation uuid,p_day date)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare event gvi_competition_private.events;
declare ledger gvi_simulation_private.accounts;
declare prior gvi_competition_private.short_fee_payments;
declare receipt jsonb;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if p_operation is null or p_day is null or not isfinite(p_day) then raise invalid_parameter_value; end if;
    select e.* into event from gvi_competition_private.events e
    join gvi_competition_private.short_policies p on p.event_id=e.id
    where e.id=p_event and e.kind='trading' and e.state in ('running','ended')
      and exists(select 1 from gvi_competition_private.entrants r
                 where r.event_id=e.id and r.user_id=owner_id and r.qualified)
    for share of e;
    if not found then raise insufficient_privilege; end if;
    select a.* into ledger from gvi_simulation_private.accounts a
    where a.competition_id=p_event and a.venue='competition' and a.user_id=owner_id for update;
    if not found then raise insufficient_privilege; end if;

    select * into prior from gvi_competition_private.short_fee_payments
    where account_id=ledger.id and operation_id=p_operation;
    if found then
        if prior.trading_day<>p_day then raise invalid_parameter_value; end if;
        receipt := to_jsonb(prior);
    else
        if event.state<>'running' or clock_timestamp()<event.starts_at or clock_timestamp()>=event.ends_at
            or exists(select 1 from gvi_competition_private.settlements where event_id=p_event)
            or ledger.cash<=0 or not exists(select 1 from gvi_competition_private.short_fee_charges
                where account_id=ledger.id and trading_day=p_day and amount_paid<amount) then
            raise invalid_parameter_value;
        end if;
        receipt := gvi_competition_private.pay_short_borrow_fee(p_event,ledger.id,p_day,p_operation);
    end if;
    return jsonb_build_object('event_id',p_event,'operation_id',p_operation,'trading_day',p_day,
        'paid',receipt->>'paid','paid_at',receipt->'paid_at');
end;
$$;

create function public.gvi_own_competition_short_fees(p_event uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_competition_private.own_short_fee_balance(p_event); $$;

create function public.gvi_pay_competition_short_fee(p_event uuid,p_operation uuid,p_day date)
returns jsonb language sql security invoker set search_path=''
as $$ select gvi_competition_private.pay_own_short_fee(p_event,p_operation,p_day); $$;

revoke all on function gvi_competition_private.own_short_fee_balance(uuid),
    gvi_competition_private.pay_own_short_fee(uuid,uuid,date),public.gvi_own_competition_short_fees(uuid),
    public.gvi_pay_competition_short_fee(uuid,uuid,date) from public,anon,authenticated,service_role;
commit;
