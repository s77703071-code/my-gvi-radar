begin;
grant usage on schema gvi_member_private to authenticated;
grant execute on function gvi_member_private.education_catalog(), gvi_member_private.education_summary(),
    gvi_member_private.start_lesson(uuid), gvi_member_private.answer_lesson(uuid,uuid,integer),
    public.gvi_education_catalog(), public.gvi_education_summary(),
    public.gvi_start_lesson(uuid), public.gvi_answer_lesson(uuid,uuid,integer) to authenticated;
commit;
