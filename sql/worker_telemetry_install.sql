begin;

create schema gvi_worker_telemetry_private;
revoke all on schema gvi_worker_telemetry_private from public,anon,authenticated,service_role;
create table gvi_worker_telemetry_private.workers (
    name text primary key,
    worker_role name not null unique,
    last_check_at timestamptz,
    last_success_at timestamptz,
    status text check(status in ('succeeded','idle','waiting_data','failed')),
    items integer check(items between 0 and 100),
    success_runs bigint not null default 0,
    unavailable_runs bigint not null default 0,
    failed_runs bigint not null default 0
);
insert into gvi_worker_telemetry_private.workers(name,worker_role) values
    ('portfolio-risk','gvi_portfolio_risk_worker'),('radar-watch','gvi_radar_watch_worker'),
    ('research-ai','gvi_research_ai_worker'),('edgar-financials','gvi_financial_worker'),
    ('taiwan-financials','gvi_taiwan_financial_worker'),('backtest','gvi_backtest_worker');
alter table gvi_worker_telemetry_private.workers enable row level security;
revoke all on gvi_worker_telemetry_private.workers from public,anon,authenticated,service_role;

create function gvi_worker_telemetry_private.record_tick(p_status text,p_items integer)
returns boolean language plpgsql security definer set search_path=''
as $$
declare role_name text := current_setting('role');
declare checked_at timestamptz := clock_timestamp();
begin
    if p_status is null or p_status not in ('succeeded','idle','waiting_data','failed')
        or p_items is null or p_items not between 0 and 100 then
        raise invalid_parameter_value;
    end if;
    update gvi_worker_telemetry_private.workers set last_check_at=checked_at,status=p_status,items=p_items,
        last_success_at=case when p_status='succeeded' then checked_at else last_success_at end,
        success_runs=success_runs+(p_status='succeeded')::integer,
        unavailable_runs=unavailable_runs+(p_status='waiting_data')::integer,
        failed_runs=failed_runs+(p_status='failed')::integer
    where worker_role::text=role_name;
    if not found then
        raise insufficient_privilege;
    end if;
    return true;
end;
$$;

create function gvi_worker_telemetry_private.read_ticks()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
begin
    if not gvi_competition_private.can_publish() then
        raise insufficient_privilege;
    end if;
    return (select coalesce(jsonb_agg(to_jsonb(w)-'worker_role' order by w.name),'[]')
        from gvi_worker_telemetry_private.workers w);
end;
$$;

create function public.gvi_worker_telemetry()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_worker_telemetry_private.read_ticks(); $$;

revoke all on function gvi_worker_telemetry_private.record_tick(text,integer),
    gvi_worker_telemetry_private.read_ticks(),public.gvi_worker_telemetry()
from public,anon,authenticated,service_role;
commit;
