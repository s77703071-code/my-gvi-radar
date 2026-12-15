begin;
do $$
begin
    if to_regclass('public.gvi_account_watchlists') is not null then
        revoke all on function public.gvi_read_account_watchlist(),
            public.gvi_save_account_watchlist(text[], bigint) from public, anon, authenticated, service_role;
        revoke all on public.gvi_account_watchlists from public, anon, authenticated, service_role;
        revoke insert (codes, revision), update (codes, revision)
        on public.gvi_account_watchlists from public, anon, authenticated, service_role;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
