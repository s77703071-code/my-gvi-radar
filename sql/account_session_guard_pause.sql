begin;

do $$
begin
    perform pg_advisory_xact_lock(hashtextextended('gvi session guard operations',0));
    if to_regclass('gvi_account_private.reauthentication') is not null then
        if exists(select 1 from gvi_account_private.reauthentication r
                  where to_jsonb(r)->>'erasure_request' is not null) then
            raise exception using errcode='55000', message='Complete pending Auth erasures before disabling the session guard';
        end if;
    end if;
    if to_regprocedure('public.gvi_account_session_check()') is not null then
        revoke all on function public.gvi_account_session_check()
        from public, anon, authenticated, service_role;
    end if;

    if exists (
        select 1 from pg_db_role_setting settings
        where settings.setrole = to_regrole('authenticator')::oid and settings.setdatabase = 0
          and 'pgrst.db_pre_request=gvi_account_private.require_live_session' = any(settings.setconfig)
    ) then
        alter role authenticator reset pgrst.db_pre_request;
    end if;
end;
$$;

notify pgrst, 'reload config';
notify pgrst, 'reload schema';

commit;
