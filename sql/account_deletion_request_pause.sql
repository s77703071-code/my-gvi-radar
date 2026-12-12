begin;

do $$
begin
    if to_regprocedure('public.gvi_account_deletion_status()') is not null then
        revoke all on function public.gvi_account_deletion_status(),
            public.gvi_request_account_deletion(uuid,boolean), public.gvi_withdraw_account_deletion(uuid),
            gvi_account_private.account_deletion_status(), gvi_account_private.request_account_deletion(uuid,boolean),
            gvi_account_private.withdraw_account_deletion(uuid)
        from public, anon, authenticated, service_role;
    end if;
end;
$$;

commit;
