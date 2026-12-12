begin;

create schema gvi_competition_export_private;
revoke all on schema gvi_competition_export_private from public,anon,authenticated,service_role;

create function gvi_competition_export_private.export_own_short_activity(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    page_size constant integer := 100;
    include_notes boolean;
    records jsonb;
begin
    if p_section is distinct from 'competition-short'
        or p_from is null or p_before is null or not isfinite(p_from) or not isfinite(p_before)
        or p_before <= p_from or p_before - p_from > interval '370 days'
        or p_page is null or p_page not between 1 and 10000 then
        raise invalid_parameter_value;
    end if;
    perform gvi_platform_access_private.require_access('competition', owner_id);
    include_notes := gvi_platform_access_private.allowed('trade_journal', owner_id);

    with ledgers as (
        select a.id, a.competition_id as event_id, e.name, e.starts_at,
               e.rule_version, p.policy->>'version' as short_rule_version
        from gvi_simulation_private.accounts a
        join gvi_competition_private.short_policies p on p.event_id = a.competition_id
        join gvi_competition_private.events e on e.id = a.competition_id
        where a.user_id = owner_id and a.venue = 'competition'
    ), items (ledger_id, event_id, occurred_at, record_type, record_key, detail) as (
        select a.id, a.event_id, a.starts_at, 'short_positions_at_export', a.id::text, jsonb_build_object(
            'event_name', a.name, 'currency', 'TWD', 'rule_version', a.rule_version,
            'short_rule_version', a.short_rule_version, 'positions', coalesce((
                select jsonb_agg(jsonb_build_object(
                    'symbol', p.symbol, 'shares', p.shares, 'average_entry_price', p.average_entry_price::text
                ) order by p.symbol)
                from gvi_competition_private.short_positions p where p.account_id = a.id
            ), '[]'::jsonb))
        from ledgers a
        where a.starts_at >= p_from and a.starts_at < p_before
        union all
        select a.id, a.event_id, f.executed_at, 'short_fill', f.operation_id::text, jsonb_build_object(
            'operation_id', f.operation_id, 'symbol', f.symbol, 'side', f.side, 'shares', f.shares,
            'trading_day', f.trading_day, 'quote_observed_at', f.quote_observed_at,
            'quote_source', q.source, 'quoted_close', q.price::text,
            'borrow_observed_at', f.borrow_observed_at, 'annual_borrow_pct', b.annual_rate_pct::text,
            'borrow_evidence_sha256', b.evidence_sha256, 'execution_price', f.execution_price::text,
            'commission', f.commission::text, 'tax', f.tax::text, 'rule_version', a.rule_version,
            'short_rule_version', a.short_rule_version,
            'origin', case when c.id is not null then 'risk_closeout' when j.id is not null then 'ai' else 'manual' end,
            'forced_cover_id', c.id, 'ai_job_id', j.id)
        from ledgers a join gvi_competition_private.short_fills f on f.account_id = a.id
        join gvi_simulation_private.close_observations q
            on (q.symbol,q.trading_day,q.observed_at) = (f.symbol,f.trading_day,f.quote_observed_at)
        left join gvi_competition_private.short_borrow_observations b
            on (b.event_id,b.symbol,b.trading_day,b.observed_at)
                = (a.event_id,f.symbol,f.trading_day,f.borrow_observed_at)
        left join gvi_competition_private.short_forced_covers c on (c.account_id,c.id)=(a.id,f.operation_id)
            and f.side='cover' and c.status='executed'
        left join gvi_competition_private.ai_jobs j on j.event_id=a.event_id and j.id=f.operation_id
            and j.status='executed' and j.action=f.side and exists (
                select 1 from gvi_competition_private.entrants r
                where r.event_id=j.event_id and r.id=j.entrant_id and r.user_id=owner_id
            )
        where f.executed_at >= p_from and f.executed_at < p_before
        union all
        select a.id,a.event_id,n.saved_at,'trade_note',n.id::text,jsonb_build_object(
            'id',n.id,'trade_id',n.trade_id,'strategy',n.strategy,'strategy_version',n.strategy_version,
            'risk',n.risk,'decision',n.decision,'review',n.review,'research_id',n.research_id,
            'research_relation',n.research_relation)
        from ledgers a join gvi_trade_journal_private.notes n on n.ledger_id=a.id
        join gvi_competition_private.short_fills f on (f.account_id,f.operation_id)=(a.id,n.trade_id)
        where include_notes and n.user_id=owner_id and n.venue='competition'
            and n.saved_at>=p_from and n.saved_at<p_before
        union all
        select a.id, a.event_id, f.recorded_at, 'short_borrow_fee', f.trading_day::text, jsonb_build_object(
            'trading_day', f.trading_day, 'cutoff', f.cutoff, 'amount', f.amount::text,
            'initial_paid', f.initial_paid::text, 'amount_paid_at_export', f.amount_paid::text,
            'balance_at_export', (f.amount - f.amount_paid)::text)
        from ledgers a join gvi_competition_private.short_fee_charges f on f.account_id = a.id
        where f.recorded_at >= p_from and f.recorded_at < p_before
        union all
        select a.id, a.event_id, p.paid_at, 'short_borrow_payment', p.operation_id::text, jsonb_build_object(
            'operation_id', p.operation_id, 'trading_day', p.trading_day, 'paid', p.paid::text)
        from ledgers a join gvi_competition_private.short_fee_payments p on p.account_id = a.id
        where p.paid_at >= p_from and p.paid_at < p_before
        union all
        select a.id, a.event_id, d.recorded_at, 'short_cash_distribution', d.symbol || '/' || d.ex_day::text,
            jsonb_build_object('symbol', d.symbol, 'ex_day', d.ex_day, 'observed_at', d.observed_at,
                'eligible_shares', d.eligible_shares, 'per_share', s.per_share::text,
                'amount', d.amount::text, 'amount_paid_at_export', d.amount_paid::text,
                'balance_at_export', (d.amount - d.amount_paid)::text, 'evidence_sha256', s.evidence_sha256)
        from ledgers a join gvi_competition_private.short_dividend_charges d on d.account_id = a.id
        join gvi_competition_private.short_cash_distributions s
            on (s.symbol,s.ex_day,s.observed_at) = (d.symbol,d.ex_day,d.observed_at)
        where d.recorded_at >= p_from and d.recorded_at < p_before
        union all
        select a.id,a.event_id,p.paid_at,'short_cash_distribution_payment',p.operation_id::text,
            jsonb_build_object('operation_id',p.operation_id,'symbol',p.symbol,'ex_day',p.ex_day,'paid',p.paid::text)
        from ledgers a join gvi_competition_private.short_dividend_payments p on p.account_id=a.id
        where p.paid_at>=p_from and p.paid_at<p_before
        union all
        select a.id, a.event_id, c.mark_cutoff, 'short_forced_cover', c.id::text, jsonb_build_object(
            'id', c.id, 'symbol', c.symbol, 'triggered_on', c.triggered_on, 'reason', c.reason,
            'status_at_export', c.status, 'resolved_at', c.resolved_at)
        from ledgers a join gvi_competition_private.short_forced_covers c on c.account_id = a.id
        where c.mark_cutoff >= p_from and c.mark_cutoff < p_before
        union all
        select a.id, a.event_id, f.executed_at, 'short_cover_deficit', c.operation_id::text, jsonb_build_object(
            'operation_id', c.operation_id, 'trading_day', f.trading_day, 'amount', c.amount::text,
            'amount_paid_at_export',c.amount_paid::text,'balance_at_export',(c.amount-c.amount_paid)::text)
        from ledgers a join gvi_competition_private.short_cover_deficits c on c.account_id = a.id
        join gvi_competition_private.short_fills f on (f.account_id,f.operation_id) = (c.account_id,c.operation_id)
        where f.executed_at >= p_from and f.executed_at < p_before
        union all
        select a.id,a.event_id,p.paid_at,'short_cover_deficit_payment',p.operation_id::text,
            jsonb_build_object('operation_id',p.operation_id,'cover_id',p.cover_id,'paid',p.paid::text)
        from ledgers a join gvi_competition_private.short_cover_payments p on p.account_id=a.id
        where p.paid_at>=p_from and p.paid_at<p_before
    ), requested as (
        select * from items
        order by occurred_at, record_type, ledger_id, record_key
        offset (p_page - 1) * page_size limit page_size + 1
    )
    select coalesce(jsonb_agg(jsonb_build_object(
        'occurred_at', occurred_at, 'type', record_type,
        'record', jsonb_build_object('ledger_id',ledger_id,'event_id',event_id) || detail
    ) order by occurred_at, record_type, ledger_id, record_key), '[]'::jsonb)
    into records from requested;

    return jsonb_build_object(
        'account_id', owner_id, 'section', p_section, 'from', p_from, 'before', p_before,
        'page', p_page, 'read_at', statement_timestamp(), 'paper_snapshot', null, 'includes_trade_notes', include_notes,
        'has_next', jsonb_array_length(records) > page_size, 'records', records - page_size);
end;
$$;

create function public.gvi_export_own_competition_short_activity(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb language sql stable security invoker set search_path = ''
as $$
    select gvi_competition_export_private.export_own_short_activity(p_section,p_from,p_before,p_page);
$$;

revoke all on function public.gvi_export_own_competition_short_activity(text,timestamptz,timestamptz,integer),
    gvi_competition_export_private.export_own_short_activity(text,timestamptz,timestamptz,integer)
from public, anon, authenticated, service_role;

commit;
