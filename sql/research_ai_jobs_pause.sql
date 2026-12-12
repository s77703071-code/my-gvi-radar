begin;
do $$
begin
    if to_regclass('gvi_research_ai_private.settings') is not null then
        update gvi_research_ai_private.settings set enabled=false where singleton;
        update gvi_research_ai_private.jobs set state='queued',lease=null,lease_until=null
            where state='running' and attempts<3;
        update gvi_research_ai_private.jobs set state='failed',lease=null,lease_until=null,completed_at=clock_timestamp()
            where state='running';
        if to_regrole('gvi_research_ai_worker') is not null then
            revoke all on function gvi_research_ai_private.claim(),
                gvi_research_ai_private.finish(uuid,uuid,text,jsonb) from gvi_research_ai_worker;
            revoke usage on schema gvi_research_ai_private from gvi_research_ai_worker;
        end if;
        revoke all on function gvi_research_ai_private.submit(uuid),gvi_research_ai_private.member_jobs(uuid),
            gvi_research_ai_private.cancel(uuid),public.gvi_submit_research_ai_job(uuid),public.gvi_research_ai_jobs(uuid),
            public.gvi_cancel_research_ai_job(uuid) from public,anon,authenticated,service_role;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
