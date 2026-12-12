begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.settle_as_admin(uuid),
    gvi_competition_private.read_settlement(uuid), public.gvi_competition_settlement(uuid),
    public.gvi_settle_competition_event(uuid) to authenticated;
commit;
