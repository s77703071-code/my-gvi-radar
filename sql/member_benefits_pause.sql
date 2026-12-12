begin;
revoke execute on function gvi_member_private.my_benefits(), public.gvi_my_member_benefits() from authenticated;
do $$
begin
    if not exists (
        select 1 from pg_proc p
        where p.pronamespace=to_regnamespace('gvi_member_private')
            and has_function_privilege('authenticated',p.oid,'EXECUTE')
    ) then
        revoke usage on schema gvi_member_private from authenticated;
    end if;
end;
$$;
commit;
