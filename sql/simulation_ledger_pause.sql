begin;
update gvi_simulation_private.settings set enabled = false where singleton;
revoke execute on function public.gvi_open_paper(),
    public.gvi_read_simulation_ledger(uuid),
    public.gvi_read_paper_quotes(),
    public.gvi_place_paper_trade(uuid, uuid, text, text, integer, date)
    from authenticated;
revoke execute on function gvi_simulation_private.open_paper(),
    gvi_simulation_private.read_ledger(uuid),
    gvi_simulation_private.read_paper_quotes(),
    gvi_simulation_private.place_paper_trade(uuid, uuid, text, text, integer, date)
    from authenticated;
do $$
begin
    if not exists (
        select 1 from pg_proc p
        where p.pronamespace=to_regnamespace('gvi_simulation_private')
            and has_function_privilege('authenticated',p.oid,'EXECUTE')
    ) then
        revoke usage on schema gvi_simulation_private from authenticated;
    end if;
end;
$$;
commit;
