begin;

grant usage on schema gvi_competition_export_private to authenticated;
grant execute on function public.gvi_export_own_competition_short_activity(text,timestamptz,timestamptz,integer),
    gvi_competition_export_private.export_own_short_activity(text,timestamptz,timestamptz,integer)
to authenticated;

commit;
