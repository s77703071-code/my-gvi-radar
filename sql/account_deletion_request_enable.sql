begin;

grant usage on schema gvi_account_private to authenticated;
grant execute on function public.gvi_account_deletion_status(),
    public.gvi_request_account_deletion(uuid,boolean), public.gvi_withdraw_account_deletion(uuid),
    gvi_account_private.account_deletion_status(), gvi_account_private.request_account_deletion(uuid,boolean),
    gvi_account_private.withdraw_account_deletion(uuid)
to authenticated;

commit;
