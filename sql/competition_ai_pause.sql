begin;
update gvi_competition_private.settings set ai_worker_enabled = false where singleton;
revoke execute on function gvi_competition_private.my_ai_jobs(uuid),
    gvi_competition_private.review_ai_job(uuid, uuid, boolean),
    public.gvi_my_competition_ai_jobs(uuid),
    public.gvi_review_competition_ai_job(uuid, uuid, boolean) from authenticated;
commit;
