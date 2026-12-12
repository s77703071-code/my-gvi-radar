begin;

do $$
begin
    if to_regprocedure('public.gvi_research_save_hedge_grid(uuid,jsonb,jsonb)') is not null then
        revoke all on function public.gvi_research_save_hedge_grid(uuid,jsonb,jsonb) from public,anon,authenticated,service_role;
    end if;
    if to_regprocedure('gvi_research_archive_private.save_hedge_grid(uuid,jsonb,jsonb)') is not null then
        revoke all on function gvi_research_archive_private.save_hedge_grid(uuid,jsonb,jsonb) from public,anon,authenticated,service_role;
    end if;
    if to_regnamespace('gvi_research_archive_private') is not null and not exists (
        select 1 from pg_proc p
        where p.pronamespace=to_regnamespace('gvi_research_archive_private')
            and has_function_privilege('authenticated',p.oid,'EXECUTE')
    ) then
        revoke usage on schema gvi_research_archive_private from authenticated;
    end if;
end;
$$;
commit;
