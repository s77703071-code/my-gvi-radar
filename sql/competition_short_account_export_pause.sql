begin;

do $$
begin
    if to_regprocedure('public.gvi_export_own_competition_short_activity(text,timestamptz,timestamptz,integer)') is not null then
        revoke all on function public.gvi_export_own_competition_short_activity(text,timestamptz,timestamptz,integer)
        from public, anon, authenticated, service_role;
    end if;
    if to_regnamespace('gvi_competition_export_private') is not null then
        revoke all on function gvi_competition_export_private.export_own_short_activity(text,timestamptz,timestamptz,integer)
            from public, anon, authenticated, service_role;
        revoke usage on schema gvi_competition_export_private from authenticated;
    end if;
end;
$$;

commit;
