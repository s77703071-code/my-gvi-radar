begin;
grant select, delete, insert (kind, item, note, target, grid_low, grid_high), update (note, target, grid_low, grid_high)
on public.gvi_account_research_notes to authenticated;
grant execute on function public.gvi_read_account_research_note(text,text),
public.gvi_save_account_research_note(text,text,text,numeric,numeric,numeric) to authenticated;
grant execute on function gvi_portfolio_api.gvi_read_account_research_note(text, text),
    gvi_portfolio_api.gvi_save_account_research_note(text, text, text, numeric, numeric, numeric)
    to authenticated;
notify pgrst, 'reload schema';
commit;
