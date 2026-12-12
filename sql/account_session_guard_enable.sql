begin;

do $$
begin
    if exists (
        select 1 from pg_db_role_setting settings
        cross join lateral unnest(settings.setconfig) setting
        where settings.setrole in (0, 'authenticator'::regrole::oid)
          and settings.setdatabase in (0, (select oid from pg_database where datname = current_database()))
          and split_part(setting, '=', 1) = 'pgrst.db_pre_request'
          and (settings.setdatabase <> 0 or settings.setrole <> 'authenticator'::regrole::oid
               or substr(setting, length('pgrst.db_pre_request=') + 1) <> 'gvi_account_private.require_live_session')
    ) then
        raise exception using errcode = '55000', message = 'Existing PostgREST pre-request configuration requires review';
    end if;
end;
$$;

grant usage on schema gvi_account_private to anon, authenticated, service_role;
grant execute on function gvi_account_private.require_live_session() to anon, authenticated, service_role;
grant execute on function public.gvi_account_session_check() to authenticated;
alter role authenticator set pgrst.db_pre_request = 'gvi_account_private.require_live_session';
notify pgrst, 'reload config';
notify pgrst, 'reload schema';

commit;
