begin;
do $$
begin
    if exists(select 1 from pg_roles where rolname='gvi_competition_ai_worker') then
        revoke execute on function gvi_competition_private.claim_ai_jobs(integer),
            gvi_competition_private.finish_ai_job(uuid,uuid,text,text,integer,boolean)
            from gvi_competition_ai_worker;
        revoke usage on schema gvi_competition_private from gvi_competition_ai_worker;
    end if;
end;
$$;
commit;
