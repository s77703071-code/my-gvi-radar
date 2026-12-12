begin;

create function gvi_competition_private.recap_evidence(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare principal uuid := gvi_simulation_private.verified_owner();
declare result jsonb;
declare source gvi_competition_private.settlements;
declare event_kind text;
declare entrant uuid;
declare trades jsonb;
declare issues jsonb;
begin
    perform gvi_platform_access_private.require_access('competition',principal);
    select e.kind,r.id into event_kind,entrant from gvi_competition_private.entrants r
    join gvi_competition_private.events e on e.id=r.event_id
    where r.event_id=p_event and r.user_id=principal and r.qualified;
    if not found then
        raise insufficient_privilege;
    end if;
    select * into source from gvi_competition_private.settlements where event_id=p_event;
    if not found then
        return '{"status":"pending"}';
    end if;
    select item-array['entrant_id','team_id'] into result from jsonb_array_elements(source.entrant_evidence) item
        where (item->>'entrant_id')::uuid=entrant;
    if result is null then
        return '{"status":"unavailable"}';
    end if;
    select jsonb_build_object(
        'total',count(*),'buys',count(*) filter(where f.side='buy'),'sells',count(*) filter(where f.side='sell'),
        'last_at',max(f.executed_at),'first_at',min(f.executed_at),
        'symbols',coalesce(jsonb_agg(distinct f.symbol),'[]')
    ) into trades from gvi_simulation_private.accounts a join gvi_simulation_private.fills f on f.account_id=a.id
        where a.user_id=principal and a.venue='competition' and a.competition_id=p_event;
    select jsonb_build_object(
        'total',count(*),'provider_failures',count(*) filter(where j.error_code='provider_failure'),
        'rejected',count(*) filter(where j.status='rejected'),
        'executed',count(*) filter(where j.status='executed')
    ) into issues from gvi_competition_private.ai_jobs j where j.event_id=p_event and j.entrant_id=entrant;
    if event_kind='stock_pick' and to_regclass('gvi_competition_private.pick_ai_jobs') is not null then
        select jsonb_build_object(
          'total',count(*),'provider_failures',count(*) filter(where j.error_code='provider_failure'),
          'rejected',count(*) filter(where j.status='rejected'),
          'executed',count(*) filter(where j.status='submitted')
        ) into issues from gvi_competition_private.pick_ai_jobs j
        where j.event_id=p_event and j.entrant_id=entrant;
    end if;
    return jsonb_build_object('status','ready','kind',event_kind,'rule_version',source.rule_version,
        'settled_at',source.recorded_at,'scoring_result',result,'trades',trades,'ai_jobs',issues,
        'valuation_count',jsonb_array_length(source.policy->'valuation_days'));
end;
$$;

create function public.gvi_competition_recap_evidence(p_event uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_competition_private.recap_evidence(p_event); $$;

revoke all on function gvi_competition_private.recap_evidence(uuid),public.gvi_competition_recap_evidence(uuid)
    from public,anon,authenticated,service_role;
commit;
