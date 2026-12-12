begin;
update gvi_competition_private.settings set rewards_background_enabled=false where singleton;
revoke execute on function gvi_competition_private.issue_competition_rewards(uuid),
    gvi_competition_private.reward_status(uuid), public.gvi_issue_competition_rewards(uuid),
    public.gvi_competition_reward_status(uuid) from authenticated;
commit;
