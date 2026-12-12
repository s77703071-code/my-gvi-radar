begin;

grant usage on schema gvi_research_archive_private to authenticated;
grant execute on function public.gvi_research_save_hedge_grid(uuid,jsonb,jsonb),
    gvi_research_archive_private.save_hedge_grid(uuid,jsonb,jsonb) to authenticated;
commit;
