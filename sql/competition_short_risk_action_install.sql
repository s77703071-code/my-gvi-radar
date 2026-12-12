begin;

create function gvi_competition_private.queue_short_risk_covers(
    p_event uuid,p_account uuid,p_day date,p_cutoff timestamptz
)
returns integer language plpgsql security invoker set search_path=''
as $$
declare evidence jsonb;
declare queued integer;
begin
    perform 1 from gvi_competition_private.events where id=p_event and state='running' for share;
    if not found then return 0; end if;
    perform 1 from gvi_simulation_private.accounts
        where id=p_account and venue='competition' and competition_id=p_event for update;
    if not found then return 0; end if;
    evidence := gvi_competition_private.short_portfolio_mark(p_event,p_account,p_day,p_cutoff);
    if evidence->>'status' is distinct from 'complete' then
        raise exception using errcode='22023',message='持倉估值尚未齊備，無法核對強制回補';
    end if;
    insert into gvi_competition_private.short_forced_covers(account_id,symbol,triggered_on,mark_cutoff,reason,evidence)
    select p_account,item->>'symbol',p_day,p_cutoff,
           case when evidence->>'maintenance_breached'='true' then 'maintenance' else 'stop_loss' end,
           jsonb_build_object('mark',item,'equity',evidence->>'equity',
                              'maintenance_required',evidence->>'maintenance_required')
    from jsonb_array_elements(evidence->'marks') item
    where item->>'side'='short' and (evidence->>'maintenance_breached'='true' or item->>'stop_at_mark'='true')
    on conflict (account_id,symbol) where status='pending' do nothing;
    get diagnostics queued=row_count;
    return queued;
end;
$$;

create function gvi_competition_private.run_short_risk_cover(p_case uuid,p_day date,p_accepted_at timestamptz)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare request gvi_competition_private.short_forced_covers;
declare ledger gvi_simulation_private.accounts;
declare quantity bigint;
begin
    select account.* into ledger from gvi_simulation_private.accounts account
    join gvi_competition_private.short_forced_covers recorded on recorded.account_id=account.id
    where recorded.id=p_case;
    if not found then raise exception using errcode='22023',message='查無強制回補紀錄'; end if;
    perform 1 from gvi_competition_private.events where id=ledger.competition_id for share;
    perform 1 from gvi_simulation_private.accounts where id=ledger.id for update;
    select * into request from gvi_competition_private.short_forced_covers where id=p_case for update;
    if request.status<>'pending' then
        return to_jsonb(request)-'account_id';
    end if;
    if p_day is null or p_day<=request.triggered_on or p_accepted_at is null
        or p_accepted_at>statement_timestamp() or (p_accepted_at at time zone 'Asia/Taipei')::date<>p_day then
        raise exception using errcode='22023',message='強制回補需等之後的交易日';
    end if;
    select shares into quantity from gvi_competition_private.short_positions
        where account_id=ledger.id and symbol=request.symbol;
    if not found then
        update gvi_competition_private.short_forced_covers set status='already_closed',resolved_at=p_accepted_at
            where id=p_case returning * into request;
        return to_jsonb(request)-'account_id';
    end if;
    perform gvi_competition_private.place_short_for_owner(
        ledger.user_id,ledger.competition_id,p_case,request.symbol,'cover',quantity::integer,p_day,p_accepted_at,p_case);
    select * into request from gvi_competition_private.short_forced_covers where id=p_case;
    return to_jsonb(request)-'account_id';
end;
$$;

revoke all on function gvi_competition_private.queue_short_risk_covers(uuid,uuid,date,timestamptz),
    gvi_competition_private.run_short_risk_cover(uuid,date,timestamptz) from public, anon, authenticated, service_role;
commit;
