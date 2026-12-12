begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.can_publish(),
    gvi_competition_private.publish_event(uuid, jsonb),
    public.gvi_can_publish_competition(), public.gvi_publish_competition(uuid, jsonb)
    to authenticated;
commit;
