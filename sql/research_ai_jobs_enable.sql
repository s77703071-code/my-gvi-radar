begin;
do $$
begin
    if to_regrole('gvi_research_ai_worker') is null then
        create role gvi_research_ai_worker nologin noinherit;
    end if;
    if exists(select 1 from pg_roles where rolname='gvi_research_ai_worker'
              and (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)) then
        raise insufficient_privilege;
    end if;
end;
$$;
grant usage on schema gvi_research_ai_private to authenticated,gvi_research_ai_worker;
grant execute on function gvi_research_ai_private.claim(),
    gvi_research_ai_private.finish(uuid,uuid,text,jsonb) to gvi_research_ai_worker;
grant execute on function gvi_research_ai_private.submit(uuid),gvi_research_ai_private.member_jobs(uuid),
    gvi_research_ai_private.cancel(uuid),public.gvi_submit_research_ai_job(uuid),public.gvi_research_ai_jobs(uuid),
    public.gvi_cancel_research_ai_job(uuid) to authenticated;
update gvi_research_ai_private.settings set enabled=true where singleton;
notify pgrst, 'reload schema';
commit;
