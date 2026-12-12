begin;

create schema gvi_trade_journal_private;
revoke all on schema gvi_trade_journal_private from public,anon,authenticated,service_role;

create table gvi_trade_journal_private.notes (
    user_id uuid not null references auth.users(id) on delete cascade,
    id uuid not null,
    venue text not null check (venue in ('real','paper','competition')),
    ledger_id uuid,
    trade_id uuid not null,
    strategy text,
    strategy_version text,
    risk text,
    decision text not null,
    review text,
    research_id uuid,
    research_relation text check (research_relation in ('before_fill','retrospective')),
    saved_at timestamptz not null default clock_timestamp(),
    primary key(user_id,id),
    check ((ledger_id is null) = (venue='real')),
    check ((research_id is null) = (research_relation is null))
);
create index trade_journal_note_lookup on gvi_trade_journal_private.notes(user_id,venue,trade_id,ledger_id,saved_at desc);
alter table gvi_trade_journal_private.notes enable row level security;
revoke all on gvi_trade_journal_private.notes from public,anon,authenticated,service_role;

create function gvi_trade_journal_private.real_available(p_owner uuid)
returns boolean language plpgsql stable security invoker set search_path=''
as $$
begin
    if to_regclass('gvi_portfolio_pilot_private.pilot_accounts') is null
       or to_regclass('gvi_portfolio_pilot_private.trade_entries') is null then
        return false;
    end if;
    return exists(select 1 from gvi_portfolio_pilot_private.pilot_accounts where owner_uid=p_owner);
end;
$$;

create function gvi_trade_journal_private.real_replaced(p_owner uuid,p_trade uuid)
returns boolean language plpgsql stable security invoker set search_path=''
as $$
begin
    if to_regclass('gvi_portfolio_pilot_private.trade_corrections') is null then
        return false;
    end if;
    return exists(select 1 from gvi_portfolio_pilot_private.trade_corrections
                  where owner_uid=p_owner and previous_operation_id=p_trade);
end;
$$;

create function gvi_trade_journal_private.trade_sources(
    p_owner uuid,p_venue text,p_ledger uuid,p_trade uuid
)
returns table(ledger_id uuid,trade_id uuid,recorded_at timestamptz,detail jsonb)
language plpgsql stable security invoker set search_path=''
as $$
begin
    if p_venue='real' then
        if not gvi_trade_journal_private.real_available(p_owner) or p_ledger is not null then
            return;
        end if;
        return query select null::uuid,e.operation_id,e.recorded_at,jsonb_build_object(
            'symbol',e.symbol,'side',e.side,'trade_day',e.executed_on,'currency',e.currency,
            'quantity',e.quantity::text,'price',e.unit_price::text,'fee',e.fee::text,'tax',e.tax::text,
            'original_note',e.note,'origin','manual',
            'replaced',gvi_trade_journal_private.real_replaced(p_owner,e.operation_id)
        ) from gvi_portfolio_pilot_private.trade_entries e
        where e.owner_uid=p_owner and (p_trade is null or e.operation_id=p_trade)
        order by e.executed_on desc,e.recorded_at desc,e.operation_id desc limit 50;
        return;
    end if;
    return query select a.id,f.operation_id,f.executed_at,jsonb_build_object(
        'symbol',f.symbol,'side',f.side,'trade_day',f.trading_day,'executed_at',f.executed_at,
        'currency','TWD','quantity',f.shares::text,'price',f.execution_price::text,
        'fee',f.commission::text,'tax',f.tax::text,'quote_source',f.source,
        'quote_at',f.quote_observed_at,'quote_price',f.quoted_close::text,'event_id',a.competition_id,
        'origin',case when j.id is not null then 'ai' else 'manual' end,
        'model',j.model,'rule_version',coalesce(j.rule_version,e.rule_version),
        'ai_basis',case when j.id is not null then jsonb_build_object(
            'mode',j.ai_mode,'approved',j.approved,'action',j.action,'shares',j.shares
        ) end
    )
    from gvi_simulation_private.accounts a join gvi_simulation_private.fills f on f.account_id=a.id
    left join gvi_competition_private.events e on e.id=a.competition_id
    left join gvi_competition_private.ai_jobs j on j.event_id=a.competition_id and j.id=f.operation_id
        and j.status='executed' and exists(select 1 from gvi_competition_private.entrants r
            where r.event_id=j.event_id and r.id=j.entrant_id and r.user_id=p_owner)
    where a.user_id=p_owner and a.venue=p_venue and (p_ledger is null or a.id=p_ledger)
      and (p_trade is null or f.operation_id=p_trade)
    order by f.executed_at desc,f.operation_id desc,a.id limit 50;
end;
$$;

create function gvi_trade_journal_private.list_trades(p_venue text)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('trade_journal',owner_id);
    if p_venue in ('paper','competition') then
        perform gvi_platform_access_private.require_access(p_venue,owner_id);
    end if;
    if p_venue is null or p_venue not in ('real','paper','competition') then
        raise invalid_parameter_value;
    end if;
    return (with trades as materialized (
        select * from gvi_trade_journal_private.trade_sources(owner_id,p_venue,null,null)
    ) select jsonb_build_object(
        'available',p_venue<>'real' or gvi_trade_journal_private.real_available(owner_id),
        'trades',(select coalesce(jsonb_agg(t.detail || jsonb_build_object(
            'ledger_id',t.ledger_id,'trade_id',t.trade_id,'recorded_at',t.recorded_at
        ) order by t.recorded_at desc,t.trade_id desc,t.ledger_id),'[]')
        from trades t),
        'discipline',(select jsonb_build_object(
            'sample',count(*),
            'risk',count(*) filter (where evidence.has_risk),
            'review',count(*) filter (where evidence.has_review),
            'before_fill',count(*) filter (where evidence.has_prior),
            'retrospective',count(*) filter (where evidence.has_later)
        ) from trades t cross join lateral (
            select bool_or(nullif(btrim(n.risk),'') is not null) has_risk,
                   bool_or(nullif(btrim(n.review),'') is not null) has_review,
                   bool_or(n.research_relation='before_fill') has_prior,
                   bool_or(n.research_relation='retrospective') has_later
            from gvi_trade_journal_private.notes n
            where n.user_id=owner_id and n.venue=p_venue and n.trade_id=t.trade_id
              and n.ledger_id is not distinct from t.ledger_id
        ) evidence)
    ));
end;
$$;

create function gvi_trade_journal_private.trade_notes(p_venue text,p_ledger uuid,p_trade uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('trade_journal',owner_id);
    if p_venue in ('paper','competition') then
        perform gvi_platform_access_private.require_access(p_venue,owner_id);
    end if;
    if p_venue is null or p_venue not in ('real','paper','competition') or p_trade is null
        or ((p_ledger is null) <> (p_venue='real'))
        or not exists(select 1 from gvi_trade_journal_private.trade_sources(owner_id,p_venue,p_ledger,p_trade)) then
        raise insufficient_privilege;
    end if;
    return (select coalesce(jsonb_agg(to_jsonb(n)-array['user_id','venue','ledger_id','trade_id']
        order by n.saved_at desc,n.id),'[]')
        from (select * from gvi_trade_journal_private.notes
            where user_id=owner_id and venue=p_venue and ledger_id is not distinct from p_ledger and trade_id=p_trade
            order by saved_at desc,id limit 50) n);
end;
$$;

create function gvi_trade_journal_private.save_note(p_venue text,p_ledger uuid,p_trade uuid,p_id uuid,
    p_strategy text,p_version text,p_risk text,p_decision text,p_review text,p_research uuid)
returns uuid language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare receipt jsonb;
declare research_time timestamptz;
declare relation text;
declare saved gvi_trade_journal_private.notes;
begin
    perform gvi_platform_access_private.require_access('trade_journal',owner_id);
    if p_venue in ('paper','competition') then
        perform gvi_platform_access_private.require_access(p_venue,owner_id);
    end if;
    if p_venue is null or p_venue not in ('real','paper','competition') or p_trade is null
        or ((p_ledger is null) <> (p_venue='real')) then
        raise insufficient_privilege;
    end if;
    select detail into receipt from gvi_trade_journal_private.trade_sources(owner_id,p_venue,p_ledger,p_trade);
    if not found then
        raise insufficient_privilege;
    end if;
    p_strategy := nullif(btrim(p_strategy),''); p_version := nullif(btrim(p_version),'');
    p_risk := nullif(btrim(p_risk),''); p_decision := nullif(btrim(p_decision),''); p_review := nullif(btrim(p_review),'');
    if p_id is null or p_decision is null or char_length(p_decision)>1000 or char_length(p_strategy)>100
        or char_length(p_version)>60 or char_length(p_risk)>1000 or char_length(p_review)>1500 then
        raise invalid_parameter_value;
    end if;
    if p_research is not null then
        select saved_at into research_time from public.gvi_research_journal
        where user_id=owner_id and run_id=p_research;
        if not found then
            raise insufficient_privilege;
        end if;
        relation := case when p_venue='real' and (research_time at time zone 'Asia/Taipei')::date < (receipt->>'trade_day')::date
                            then 'before_fill'
                         when p_venue<>'real' and research_time < (receipt->>'executed_at')::timestamptz then 'before_fill'
                         else 'retrospective' end;
    end if;
    insert into gvi_trade_journal_private.notes(user_id,id,venue,ledger_id,trade_id,strategy,strategy_version,
        risk,decision,review,research_id,research_relation)
    values(owner_id,p_id,p_venue,p_ledger,p_trade,p_strategy,p_version,p_risk,p_decision,p_review,p_research,relation)
    on conflict(user_id,id) do nothing;
    select * into strict saved from gvi_trade_journal_private.notes where user_id=owner_id and id=p_id;
    if (saved.venue,saved.ledger_id,saved.trade_id,saved.strategy,saved.strategy_version,saved.risk,saved.decision,
        saved.review,saved.research_id) is distinct from
       (p_venue,p_ledger,p_trade,p_strategy,p_version,p_risk,p_decision,p_review,p_research) then
        raise invalid_parameter_value;
    end if;
    return p_id;
end;
$$;

create function public.gvi_trade_journal_list(p_venue text)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_trade_journal_private.list_trades(p_venue); $$;

create function public.gvi_trade_journal_notes(p_venue text,p_ledger uuid,p_trade uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_trade_journal_private.trade_notes(p_venue,p_ledger,p_trade); $$;

create function public.gvi_trade_journal_add_note(p_venue text,p_ledger uuid,p_trade uuid,p_id uuid,
    p_strategy text,p_version text,p_risk text,p_decision text,p_review text,p_research uuid)
returns uuid language sql security invoker set search_path=''
as $$ select gvi_trade_journal_private.save_note(
    p_venue,p_ledger,p_trade,p_id,p_strategy,p_version,p_risk,p_decision,p_review,p_research); $$;

revoke all on all functions in schema gvi_trade_journal_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_trade_journal_list(text),public.gvi_trade_journal_notes(text,uuid,uuid),
    public.gvi_trade_journal_add_note(text,uuid,uuid,uuid,text,text,text,text,text,uuid)
    from public,anon,authenticated,service_role;
commit;
