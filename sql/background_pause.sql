begin;
update gvi_background_private.settings set quote_jobs_enabled=false where singleton;
revoke execute on function gvi_background_private.enqueue_due(),gvi_background_private.claim_job(),
    gvi_background_private.run_job(uuid,uuid) from authenticated;
do $$
begin
    if exists(select 1 from pg_roles where rolname='gvi_background_worker') then
        revoke execute on function gvi_background_private.enqueue_due(),gvi_background_private.claim_job(),
            gvi_background_private.run_job(uuid,uuid) from gvi_background_worker;
        revoke usage on schema gvi_background_private from gvi_background_worker;
    end if;
end;
$$;
revoke execute on function gvi_background_private.job_status(),gvi_background_private.cancel_job(uuid),
    gvi_background_private.queue_competition_rewards(uuid),
    public.gvi_background_job_status(),public.gvi_background_cancel_job(uuid),
    public.gvi_background_queue_competition_rewards(uuid) from authenticated;
revoke usage on schema gvi_background_private from authenticated;
commit;
