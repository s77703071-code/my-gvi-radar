begin;
do $$
begin
    if to_regprocedure('gvi_portfolio_api.gvi_read_account_research_note(text, text)') is not null then
        revoke all on function gvi_portfolio_api.gvi_read_account_research_note(text, text) from public, anon, authenticated, service_role;
    end if;
    if to_regprocedure('gvi_portfolio_api.gvi_save_account_research_note(text, text, text, numeric, numeric, numeric)') is not null then
        revoke all on function gvi_portfolio_api.gvi_save_account_research_note(text, text, text, numeric, numeric, numeric) from public, anon, authenticated, service_role;
    end if;
    if to_regclass('public.gvi_account_research_notes') is not null then
        revoke all on function public.gvi_read_account_research_note(text,text),
            public.gvi_save_account_research_note(text,text,text,numeric,numeric,numeric) from public, anon, authenticated, service_role;
        revoke all on public.gvi_account_research_notes from public, anon, authenticated, service_role;
        revoke insert (kind, item, note, target, grid_low, grid_high), update (note, target, grid_low, grid_high)
            on public.gvi_account_research_notes from public, anon, authenticated, service_role;
    end if;
end
$$;
notify pgrst, 'reload schema';
commit;
