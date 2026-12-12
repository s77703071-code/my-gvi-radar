begin;
grant select on public.gvi_research_journal to authenticated;
grant insert (run_id, snapshot) on public.gvi_research_journal to authenticated;
commit;
