begin;

grant usage on schema gvi_simulation_private to authenticated;
grant execute on function
    public.gvi_export_own_trade_activity(text, timestamptz, timestamptz, integer),
    gvi_simulation_private.export_own_activity(text, timestamptz, timestamptz, integer)
to authenticated;

commit;
