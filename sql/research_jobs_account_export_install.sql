begin;

create schema gvi_research_export_private;
revoke all on schema gvi_research_export_private from public,anon,authenticated,service_role;
create function gvi_research_export_private.export_own_jobs(
    p_section text,p_from timestamptz,p_before timestamptz,p_page integer
)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare records jsonb;
begin
    if p_section is null or p_section not in ('backtest','research-ai')
        or p_from is null or p_before is null or not isfinite(p_from) or not isfinite(p_before)
        or p_before<=p_from or p_before-p_from>interval '370 days'
        or p_page is null or p_page not between 1 and 10000 then
        raise invalid_parameter_value;
    end if;
    with items(occurred_at,kind,record_key,detail) as (
        select j.queued_at,'strategy_job',j.id::text,
            jsonb_build_object('job_id',j.id,'run_id',j.run_id,'status',j.status,'priority',j.priority,
                'attempts',j.attempts,'outcome',j.outcome,'finished_at',j.finished_at)
        from gvi_backtest_private.jobs j
        where p_section='backtest' and j.user_id=owner_id and j.queued_at>=p_from and j.queued_at<p_before
        union all
        select f.recorded_at,'strategy_failure',f.event_id::text,
            jsonb_build_object('job_id',j.id,'run_id',j.run_id,'attempt',f.attempt,'reason',f.reason)
        from gvi_backtest_private.jobs j join gvi_backtest_private.failures f on f.job_id=j.id
        where p_section='backtest' and j.user_id=owner_id and f.recorded_at>=p_from and f.recorded_at<p_before
        union all
        select j.requested_at,'explanation_job',j.id::text,
            jsonb_build_object('job_id',j.id,'run_id',j.run_id,'status',j.state,'attempts',j.attempts,
                'finished_at',j.completed_at,'quote',j.quote,'result',j.result)
        from gvi_research_ai_private.jobs j
        where p_section='research-ai' and j.user_id=owner_id and j.requested_at>=p_from and j.requested_at<p_before
    ), selected as (
        select * from items order by occurred_at desc,kind,record_key offset (p_page-1)*100 limit 101
    )
    select coalesce(jsonb_agg(jsonb_build_object('occurred_at',occurred_at,'type',kind,'record',detail)
               order by occurred_at desc,kind,record_key),'[]') into records from selected;
    return jsonb_build_object('account_id',owner_id,'section',p_section,'from',p_from,'before',p_before,
        'page',p_page,'read_at',statement_timestamp(),'has_next',jsonb_array_length(records)>100,
        'records',records-100);
end;
$$;

create function public.gvi_export_own_research_jobs(
    p_section text,p_from timestamptz,p_before timestamptz,p_page integer
)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_research_export_private.export_own_jobs(p_section,p_from,p_before,p_page); $$;

revoke all on function gvi_research_export_private.export_own_jobs(text,timestamptz,timestamptz,integer),
    public.gvi_export_own_research_jobs(text,timestamptz,timestamptz,integer) from public,anon,authenticated,service_role;
commit;
