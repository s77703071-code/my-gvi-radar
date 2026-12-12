begin;
revoke insert (run_id, snapshot) on public.gvi_research_journal from authenticated;
revoke select on public.gvi_research_journal from authenticated;
commit;
