begin;
do $$
begin
    if not exists(select 1 from pg_roles where rolname='gvi_background_worker') then
        create role gvi_background_worker nologin noinherit;
    end if;
end;
$$;
grant usage on schema gvi_background_private to gvi_background_worker;
grant execute on function gvi_background_private.enqueue_due(),gvi_background_private.claim_job(),
    gvi_background_private.run_job(uuid,uuid) to gvi_background_worker;
commit;
