begin;

grant usage on schema gvi_community_private to authenticated;
grant execute on function
    public.gvi_export_own_community_activity(text, timestamptz, timestamptz, integer),
    gvi_community_private.export_own_participation(text, timestamptz, timestamptz, integer)
to authenticated;

commit;
