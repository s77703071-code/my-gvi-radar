begin;

-- Expire captured capabilities after the release pause on the isolated restore.
update gvi_background_private.jobs
set lease_until=statement_timestamp()
where state='running' and lease_until>statement_timestamp();
update gvi_competition_private.ai_jobs
set lease_until=statement_timestamp()
where status='working' and lease_until>statement_timestamp();
update gvi_competition_private.pick_ai_jobs
set lease_until=statement_timestamp()
where lease_until>statement_timestamp();

do $$
declare field text;
begin
    if to_regclass('gvi_competition_private.short_closeout_attempts') is not null then
        update gvi_competition_private.short_closeout_attempts
        set lease=gen_random_uuid()
        where attempted_at>statement_timestamp()-interval '10 minutes';
    end if;
    -- Password hashes and account status persist. One-time actions must be requested again.
    foreach field in array array['confirmation_token','recovery_token','email_change_token_new',
                                'email_change_token_current','phone_change_token','reauthentication_token'] loop
        if exists(select 1 from pg_attribute where attrelid=to_regclass('auth.users')
                  and attname=field and not attisdropped) then
            execute format('update auth.users set %1$I=%2$L where %1$I<>%2$L',field,'');
        end if;
    end loop;
end;
$$;

commit;
