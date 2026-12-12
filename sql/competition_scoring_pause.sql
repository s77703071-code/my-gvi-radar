begin;
update gvi_competition_private.settings set settlement_scheduler_enabled=false where singleton;
revoke execute on function gvi_competition_private.settle_as_admin(uuid),
    gvi_competition_private.read_settlement(uuid), public.gvi_competition_settlement(uuid),
    public.gvi_settle_competition_event(uuid) from authenticated;
commit;
