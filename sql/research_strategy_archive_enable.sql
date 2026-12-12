begin;
grant usage on schema gvi_research_archive_private to authenticated;
grant execute on function gvi_research_archive_private.save_study(uuid,jsonb,jsonb),
    gvi_research_archive_private.read_study(uuid),public.gvi_research_save_strategy_archive(uuid,jsonb,jsonb),
    public.gvi_research_read_strategy_archive(uuid) to authenticated;
commit;
