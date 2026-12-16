begin;
grant select, delete on public.gvi_research_drafts to authenticated;
grant insert (user_id, draft_id, title, symbol, note), update (title, symbol, note)
on public.gvi_research_drafts to authenticated;
commit;
