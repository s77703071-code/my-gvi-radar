begin;
grant usage on schema gvi_competition_private to authenticated;
grant execute on function gvi_competition_private.issue_competition_rewards(uuid),
    gvi_competition_private.reward_status(uuid), public.gvi_issue_competition_rewards(uuid),
    public.gvi_competition_reward_status(uuid) to authenticated;
commit;
