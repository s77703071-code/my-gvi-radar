begin;
grant usage on schema gvi_simulation_private to authenticated;
grant execute on function gvi_simulation_private.open_paper(),
    gvi_simulation_private.read_ledger(uuid),
    gvi_simulation_private.read_paper_quotes(),
    gvi_simulation_private.place_paper_trade(uuid, uuid, text, text, integer, date)
    to authenticated;
grant execute on function public.gvi_open_paper(),
    public.gvi_read_simulation_ledger(uuid),
    public.gvi_read_paper_quotes(),
    public.gvi_place_paper_trade(uuid, uuid, text, text, integer, date)
    to authenticated;
update gvi_simulation_private.settings set enabled = true where singleton;
commit;
