begin;
grant usage on schema gvi_worker_telemetry_private to authenticated;
grant execute on function gvi_worker_telemetry_private.read_ticks(),public.gvi_worker_telemetry() to authenticated;
do $$
declare worker name;
begin
    for worker in select w.worker_role from gvi_worker_telemetry_private.workers w
                  join pg_roles r on r.rolname=w.worker_role
                  where not (r.rolcanlogin or r.rolsuper or r.rolbypassrls or r.rolcreaterole
                    or r.rolcreatedb or r.rolreplication)
    loop
        execute format('GRANT USAGE ON SCHEMA gvi_worker_telemetry_private TO %I',worker);
        execute format('GRANT EXECUTE ON FUNCTION gvi_worker_telemetry_private.record_tick(text,integer) TO %I',worker);
    end loop;
end;
$$;
notify pgrst, 'reload schema';
commit;
