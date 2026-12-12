begin;

do $$
begin
    if not exists (select 1 from pg_roles where rolname = 'gvi_competition_ai_worker') then
        create role gvi_competition_ai_worker nologin noinherit;
    end if;
end;
$$;
grant usage on schema gvi_competition_private to gvi_competition_ai_worker, authenticated;
grant execute on function gvi_competition_private.claim_ai_jobs(integer),
    gvi_competition_private.finish_ai_job(uuid, uuid, text, text, integer, boolean) to gvi_competition_ai_worker;
grant execute on function gvi_competition_private.my_ai_jobs(uuid),
    gvi_competition_private.review_ai_job(uuid, uuid, boolean),
    public.gvi_my_competition_ai_jobs(uuid),
    public.gvi_review_competition_ai_job(uuid, uuid, boolean) to authenticated;
update gvi_competition_private.settings set ai_worker_enabled = true where singleton;
commit;
