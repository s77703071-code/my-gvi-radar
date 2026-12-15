begin;
grant select, insert (codes, revision), update (codes, revision)
on public.gvi_account_watchlists to authenticated;
grant execute on function public.gvi_read_account_watchlist(),
    public.gvi_save_account_watchlist(text[], bigint) to authenticated;
grant execute on function gvi_portfolio_api.gvi_read_account_watchlist(),
    gvi_portfolio_api.gvi_save_account_watchlist(text[], bigint)
    to authenticated;
notify pgrst, 'reload schema';
commit;
