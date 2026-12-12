begin;
revoke execute on function gvi_research_archive_private.save_study(uuid,jsonb,jsonb),
    gvi_research_archive_private.read_study(uuid),public.gvi_research_save_strategy_archive(uuid,jsonb,jsonb),
    public.gvi_research_read_strategy_archive(uuid) from authenticated;
do $$
begin
    if not exists (
        select 1 from pg_proc p
        where p.pronamespace=to_regnamespace('gvi_research_archive_private')
            and has_function_privilege('authenticated',p.oid,'EXECUTE')
    ) then
        revoke usage on schema gvi_research_archive_private from authenticated;
    end if;
end;
$$;
commit;
