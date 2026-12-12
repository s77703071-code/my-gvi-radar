begin;

do $$
begin
    if to_regprocedure('public.gvi_export_own_membership_records(text,timestamptz,timestamptz,integer)') is not null then
        revoke all on function public.gvi_export_own_membership_records(text, timestamptz, timestamptz, integer)
        from public, anon, authenticated, service_role;
    end if;
    if to_regprocedure('gvi_member_private.export_own_records(text,timestamptz,timestamptz,integer)') is not null then
        revoke all on function gvi_member_private.export_own_records(text, timestamptz, timestamptz, integer)
        from public, anon, authenticated, service_role;
    end if;
    if to_regnamespace('gvi_member_private') is not null and not exists (
        select 1 from pg_proc p
        where p.pronamespace=to_regnamespace('gvi_member_private')
            and has_function_privilege('authenticated',p.oid,'EXECUTE')
    ) then
        revoke usage on schema gvi_member_private from authenticated;
    end if;
end;
$$;

commit;
