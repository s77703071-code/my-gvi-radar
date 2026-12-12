begin;
do $$
declare worker name;
begin
    if to_regclass('gvi_worker_telemetry_private.workers') is not null then
        for worker in select w.worker_role from gvi_worker_telemetry_private.workers w
                      join pg_roles r on r.rolname=w.worker_role
        loop
            execute format('REVOKE EXECUTE ON FUNCTION gvi_worker_telemetry_private.record_tick(text,integer) FROM %I',worker);
            execute format('REVOKE USAGE ON SCHEMA gvi_worker_telemetry_private FROM %I',worker);
        end loop;
        revoke all on function gvi_worker_telemetry_private.read_ticks(),public.gvi_worker_telemetry()
        from public,anon,authenticated,service_role;
        revoke usage on schema gvi_worker_telemetry_private from authenticated;
    end if;
end;
$$;
notify pgrst, 'reload schema';
commit;
