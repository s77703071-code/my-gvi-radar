begin;
do $$
begin
    if exists(select 1 from pg_roles where rolname='gvi_background_quote_worker') then
        revoke execute on function gvi_background_private.claim_quote_job(),
            gvi_background_private.complete_quote_job(uuid,uuid,text,date,numeric,timestamptz)
            from gvi_background_quote_worker;
        revoke usage on schema gvi_background_private from gvi_background_quote_worker;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_simulation_quote_worker') then
        revoke execute on function gvi_simulation_private.ingest_official_close(text,date,numeric,timestamptz)
            from gvi_simulation_quote_worker;
        revoke usage on schema gvi_simulation_private from gvi_simulation_quote_worker;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_competition_scheduler') then
        revoke execute on function gvi_competition_private.advance_due(integer) from gvi_competition_scheduler;
        revoke usage on schema gvi_competition_private from gvi_competition_scheduler;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_competition_ai_worker') then
        revoke execute on function gvi_competition_private.claim_ai_jobs(integer),
            gvi_competition_private.finish_ai_job(uuid,uuid,text,text,integer,boolean) from gvi_competition_ai_worker;
        revoke usage on schema gvi_competition_private from gvi_competition_ai_worker;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_member_points_scheduler') then
        revoke execute on function gvi_member_private.expire_points(integer) from gvi_member_points_scheduler;
        revoke usage on schema gvi_member_private from gvi_member_points_scheduler;
    end if;
end;
$$;
commit;
