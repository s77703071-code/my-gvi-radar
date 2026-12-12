begin;
update gvi_competition_private.settings set scheduler_enabled = false, ai_worker_enabled = false where singleton;
revoke execute on function public.gvi_competition_events(),
    public.gvi_join_competition(uuid, uuid, text, text),
    public.gvi_withdraw_competition(uuid),
    public.gvi_submit_competition_picks(uuid, text[]),
    public.gvi_competition_portfolio(uuid),
    public.gvi_place_competition_trade(uuid, uuid, text, text, integer, date) from authenticated;
revoke execute on function gvi_competition_private.visible_events(),
    gvi_competition_private.join_event(uuid, uuid, text, text),
    gvi_competition_private.withdraw_event(uuid),
    gvi_competition_private.submit_picks(uuid, text[]),
    gvi_competition_private.competition_portfolio(uuid),
    gvi_competition_private.place_trade(uuid, uuid, text, text, integer, date) from authenticated;
revoke usage on schema gvi_competition_private from authenticated;
commit;
