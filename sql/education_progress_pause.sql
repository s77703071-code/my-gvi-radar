begin;
revoke execute on function gvi_member_private.education_catalog(), gvi_member_private.education_summary(),
    gvi_member_private.start_lesson(uuid), gvi_member_private.answer_lesson(uuid,uuid,integer),
    public.gvi_education_catalog(), public.gvi_education_summary(),
    public.gvi_start_lesson(uuid), public.gvi_answer_lesson(uuid,uuid,integer) from authenticated;
do $$
begin
    if not exists (
        select 1 from pg_proc p
        where p.pronamespace = 'gvi_member_private'::regnamespace
          and has_function_privilege('authenticated',p.oid,'EXECUTE')
    ) then
        revoke usage on schema gvi_member_private from authenticated;
    end if;
end;
$$;
commit;
