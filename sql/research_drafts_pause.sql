begin;
revoke select, delete on public.gvi_research_drafts from authenticated;
revoke insert (user_id, draft_id, title, symbol, note), update (title, symbol, note)
on public.gvi_research_drafts from authenticated;
commit;
