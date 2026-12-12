begin;
grant usage on schema gvi_background_private to authenticated;
grant execute on function gvi_background_private.job_status(),gvi_background_private.cancel_job(uuid),
    gvi_background_private.queue_competition_rewards(uuid),
    public.gvi_background_job_status(),public.gvi_background_cancel_job(uuid),
    public.gvi_background_queue_competition_rewards(uuid) to authenticated;
commit;
