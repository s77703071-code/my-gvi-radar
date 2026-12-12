begin;

alter table gvi_competition_private.settings add column short_journal_enabled boolean not null default false;

-- Keep the existing source function's identity so journal RPCs retain their dependencies.
-- The copy preserves the original permissions and never calls this wrapper.
do $$
declare definition text := pg_get_functiondef(
    'gvi_trade_journal_private.trade_sources(uuid,text,uuid,uuid)'::regprocedure);
declare original_header text := 'CREATE OR REPLACE FUNCTION gvi_trade_journal_private.trade_sources(';
begin
    if not starts_with(definition,original_header) then
        raise exception 'Unexpected trade journal source definition';
    end if;
    execute 'CREATE FUNCTION gvi_trade_journal_private.base_trade_sources('
        ||substr(definition,length(original_header)+1);
end;
$$;
revoke all on function gvi_trade_journal_private.base_trade_sources(uuid,text,uuid,uuid)
from public,anon,authenticated,service_role;

create or replace function gvi_trade_journal_private.trade_sources(
    p_owner uuid,p_venue text,p_ledger uuid,p_trade uuid
) returns table(ledger_id uuid,trade_id uuid,recorded_at timestamptz,detail jsonb)
language plpgsql stable security invoker set search_path=''
as $$
begin
    if p_venue is distinct from 'competition' or not exists(
        select 1 from gvi_competition_private.settings where singleton and short_journal_enabled
    ) then
        return query select * from gvi_trade_journal_private.base_trade_sources(p_owner,p_venue,p_ledger,p_trade);
        return;
    end if;

    return query
    select t.ledger_id,t.trade_id,t.recorded_at,t.detail from (
        select * from gvi_trade_journal_private.base_trade_sources(p_owner,p_venue,p_ledger,p_trade)
        union all
        select a.id,f.operation_id,f.executed_at,jsonb_build_object(
            'symbol',f.symbol,'side',f.side,'trade_day',f.trading_day,'executed_at',f.executed_at,
            'currency','TWD','quantity',f.shares::text,'price',f.execution_price::text,
            'fee',f.commission::text,'tax',f.tax::text,'quote_source',q.source,
            'quote_at',f.quote_observed_at,'quote_price',q.price::text,'event_id',a.competition_id,
            'borrow_at',f.borrow_observed_at,'forced_trigger_day',c.triggered_on,
            'short_rule_version',p.policy->>'version',
            'origin',case when c.id is not null then 'risk_closeout' when j.id is not null then 'ai' else 'manual' end,
            'model',j.model,'rule_version',coalesce(j.rule_version,e.rule_version),
            'ai_basis',case when j.id is not null then jsonb_build_object(
                'mode',j.ai_mode,'approved',j.approved,'action',j.action,'shares',j.shares
            ) end
        )
        from gvi_simulation_private.accounts a
        join gvi_competition_private.short_fills f on f.account_id=a.id
        join gvi_competition_private.events e on e.id=a.competition_id
        join gvi_competition_private.short_policies p on p.event_id=e.id
        join gvi_simulation_private.close_observations q
          on (q.symbol,q.trading_day,q.observed_at)=(f.symbol,f.trading_day,f.quote_observed_at)
        left join gvi_competition_private.short_forced_covers c on (c.account_id,c.id)=(a.id,f.operation_id)
          and f.side='cover' and c.status='executed'
        left join gvi_competition_private.ai_jobs j on j.event_id=a.competition_id and j.id=f.operation_id
            and j.status='executed' and j.action=f.side and exists (
                select 1 from gvi_competition_private.entrants r
                where r.event_id=j.event_id and r.id=j.entrant_id and r.user_id=p_owner
            )
        where a.user_id=p_owner and a.venue=p_venue and (p_ledger is null or a.id=p_ledger)
          and (p_trade is null or f.operation_id=p_trade)
    ) t order by t.recorded_at desc,t.trade_id desc,t.ledger_id limit 50;
end;
$$;
commit;
