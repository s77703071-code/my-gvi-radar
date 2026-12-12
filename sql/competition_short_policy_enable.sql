begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.publish_with_short_policy(uuid,jsonb,jsonb),
    public.gvi_publish_competition_with_short_policy(uuid,jsonb,jsonb) to authenticated;
commit;
