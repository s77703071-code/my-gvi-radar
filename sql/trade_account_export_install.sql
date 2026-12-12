begin;

create function gvi_simulation_private.export_own_activity(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb
language plpgsql stable security definer
set search_path = ''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    page_size constant integer := 100;
    records jsonb;
    paper_snapshot jsonb;
    include_notes boolean;
begin
    if p_section is null or p_section not in ('paper', 'competition', 'real-journal')
        or p_from is null or p_before is null or not isfinite(p_from) or not isfinite(p_before)
        or p_before <= p_from or p_before - p_from > interval '370 days'
        or p_page is null or p_page not between 1 and 10000 then
        raise invalid_parameter_value;
    end if;

    if p_section = 'real-journal' then
        perform gvi_platform_access_private.require_access('trade_journal', owner_id);
    else
        perform gvi_platform_access_private.require_access(p_section, owner_id);
    end if;
    include_notes := gvi_platform_access_private.allowed('trade_journal', owner_id);
    if p_section = 'paper' then
        select jsonb_build_object(
            'ledger_id', a.id, 'currency', 'TWD', 'initial_capital', a.initial_capital::text,
            'cash', a.cash::text, 'positions', coalesce((
                select jsonb_agg(jsonb_build_object('symbol', p.symbol, 'shares', p.shares::text) order by p.symbol)
                from gvi_simulation_private.positions p where p.account_id = a.id
            ), '[]'::jsonb))
        into paper_snapshot
        from gvi_simulation_private.accounts a
        where a.user_id = owner_id and a.venue = 'paper';
    end if;

    with owned_ledgers as (
        select a.id, a.competition_id, a.initial_capital, a.cash
        from gvi_simulation_private.accounts a where a.user_id = owner_id and a.venue = p_section
    ), my_entries as (
        select r.event_id, r.id, r.qualified, r.ai_mode, r.participated_at
        from gvi_competition_private.entrants r
        where p_section = 'competition' and r.user_id = owner_id
    ), items (occurred_at, record_type, record_key, detail) as (
        select f.executed_at, 'fill', a.id::text || '/' || f.operation_id::text, jsonb_build_object(
            'ledger_id', a.id, 'event_id', a.competition_id, 'operation_id', f.operation_id,
            'symbol', f.symbol, 'side', f.side, 'shares', f.shares,
            'trading_day', f.trading_day, 'quote_source', f.source, 'quote_observed_at', f.quote_observed_at,
            'quoted_close', f.quoted_close::text, 'execution_price', f.execution_price::text,
            'commission', f.commission::text, 'tax', f.tax::text)
        from owned_ledgers a join gvi_simulation_private.fills f on f.account_id = a.id
        where f.executed_at >= p_from and f.executed_at < p_before
        union all
        select c.granted_at, 'reward_capital', c.reward_id::text,
            jsonb_build_object('ledger_id', a.id, 'event_id', a.competition_id,
                'reward_id', c.reward_id, 'amount', c.amount::text)
        from owned_ledgers a join gvi_simulation_private.credits c on c.account_id = a.id
        where c.granted_at >= p_from and c.granted_at < p_before
        union all
        select n.saved_at, 'trade_note', n.id::text, jsonb_build_object(
            'id', n.id, 'ledger_id', n.ledger_id, 'trade_id', n.trade_id,
            'strategy', n.strategy, 'strategy_version', n.strategy_version, 'risk', n.risk,
            'decision', n.decision, 'review', n.review, 'research_id', n.research_id,
            'research_relation', n.research_relation)
        from gvi_trade_journal_private.notes n
        where include_notes and n.user_id = owner_id and n.saved_at >= p_from and n.saved_at < p_before
            and ((p_section = 'real-journal' and n.venue = 'real') or
                (n.venue = p_section and exists (select 1 from owned_ledgers a where a.id = n.ledger_id)))
        union all
        select e.starts_at, 'contest_ledger_at_export', a.id::text, jsonb_build_object(
            'ledger_id', a.id, 'event_id', e.id, 'event_name', e.name, 'currency', 'TWD',
            'initial_capital', a.initial_capital::text, 'cash', a.cash::text,
            'positions', coalesce((
                select jsonb_agg(jsonb_build_object('symbol', p.symbol, 'shares', p.shares::text) order by p.symbol)
                from gvi_simulation_private.positions p where p.account_id = a.id
            ), '[]'::jsonb))
        from owned_ledgers a join gvi_competition_private.events e on e.id = a.competition_id
        where p_section = 'competition' and e.starts_at >= p_from and e.starts_at < p_before
        union all
        select r.recorded_at, 'contest_registration', r.id::text, jsonb_build_object(
            'event_id', e.id, 'event_name', e.name, 'kind', e.kind,
            'rule_version', e.rule_version, 'entrant_id', r.entrant_id, 'action', r.action, 'ai_mode', r.ai_mode)
        from gvi_competition_private.roster_events r join gvi_competition_private.events e on e.id = r.event_id
        where p_section = 'competition' and r.user_id = owner_id
            and r.recorded_at >= p_from and r.recorded_at < p_before
        union all
        select p.submitted_at, 'contest_picks', r.event_id::text, jsonb_build_object(
            'event_id', r.event_id, 'entrant_id', r.id, 'symbols', p.symbols)
        from my_entries r join gvi_competition_private.pick_entries p
            on p.event_id = r.event_id and p.entrant_id = r.id
        where p.submitted_at >= p_from and p.submitted_at < p_before
        union all
        select s.recorded_at, 'contest_result', r.event_id::text,
            jsonb_build_object('event_id', r.event_id, 'rule_version', s.rule_version, 'qualified', r.qualified,
                'result', item - array['entrant_id','team_id'])
        from my_entries r join gvi_competition_private.settlements s on s.event_id = r.event_id
        cross join lateral jsonb_array_elements(s.entrant_evidence) item
        where item->>'entrant_id' = r.id::text and s.recorded_at >= p_from and s.recorded_at < p_before
        union all
        select j.created_at, 'contest_ai_trade', j.id::text, jsonb_build_object(
            'id', j.id, 'event_id', r.event_id, 'symbol', j.symbol, 'trading_day', j.trading_day,
            'quote_observed_at', j.quote_observed_at, 'mode', j.ai_mode, 'model', j.model,
            'rule_version', j.rule_version, 'status', j.status, 'action', j.action, 'shares', j.shares,
            'reviewed_at', j.reviewed_at, 'approved', j.approved)
        from my_entries r join gvi_competition_private.ai_jobs j on j.event_id = r.event_id and j.entrant_id = r.id
        where j.created_at >= p_from and j.created_at < p_before
        union all
        select j.cutoff, 'contest_ai_pick', j.id::text, jsonb_build_object(
            'id', j.id, 'event_id', r.event_id, 'mode', j.mode, 'model', j.model, 'rule_version', j.rule_version,
            'status', j.status, 'symbols', j.symbols, 'reviewed_at', j.reviewed_at, 'approved', j.approved)
        from my_entries r join gvi_competition_private.pick_ai_jobs j
            on j.event_id = r.event_id and j.entrant_id = r.id
        where j.cutoff >= p_from and j.cutoff < p_before
    ), requested as (
        select occurred_at, record_type, record_key, detail from items
        order by occurred_at, record_type, record_key
        offset (p_page - 1) * page_size limit page_size + 1
    )
    select coalesce(jsonb_agg(jsonb_build_object(
        'occurred_at', occurred_at, 'type', record_type, 'record', detail
    ) order by occurred_at, record_type, record_key), '[]'::jsonb)
    into records from requested;

    return jsonb_build_object(
        'account_id', owner_id, 'section', p_section, 'from', p_from, 'before', p_before,
        'page', p_page, 'read_at', statement_timestamp(), 'paper_snapshot', paper_snapshot,
        'includes_trade_notes', include_notes, 'has_next', jsonb_array_length(records) > page_size,
        'records', records - page_size);
end;
$$;

create function public.gvi_export_own_trade_activity(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb language sql stable security invoker
set search_path = ''
as $$
    select gvi_simulation_private.export_own_activity(p_section, p_from, p_before, p_page);
$$;

revoke all on function
    public.gvi_export_own_trade_activity(text, timestamptz, timestamptz, integer),
    gvi_simulation_private.export_own_activity(text, timestamptz, timestamptz, integer)
from public, anon, authenticated, service_role;

commit;
