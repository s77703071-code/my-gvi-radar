begin;
do $$
begin
    if to_regprocedure('public.gvi_export_own_research_jobs(text,timestamptz,timestamptz,integer)') is not null then
        revoke all on function gvi_research_export_private.export_own_jobs(text,timestamptz,timestamptz,integer),
            public.gvi_export_own_research_jobs(text,timestamptz,timestamptz,integer)
        from public,anon,authenticated,service_role;
        revoke usage on schema gvi_research_export_private from authenticated;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
