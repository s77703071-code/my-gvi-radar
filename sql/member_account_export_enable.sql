begin;

grant usage on schema gvi_member_private to authenticated;
grant execute on function
    public.gvi_export_own_membership_records(text, timestamptz, timestamptz, integer),
    gvi_member_private.export_own_records(text, timestamptz, timestamptz, integer)
to authenticated;

commit;
