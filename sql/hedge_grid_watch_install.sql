begin;

create schema gvi_hedge_grid_watch_private;
revoke all on schema gvi_hedge_grid_watch_private from public,anon,authenticated,service_role;
create table gvi_hedge_grid_watch_private.settings (
    singleton boolean primary key default true check(singleton),
    enabled boolean not null default false
);
insert into gvi_hedge_grid_watch_private.settings default values;
create table gvi_hedge_grid_watch_private.watches (
    user_id uuid not null,
    run_id uuid not null,
    id uuid not null unique default gen_random_uuid(),
    due_at timestamptz not null default clock_timestamp(),
    lease uuid,
    expires_at timestamptz,
    checked_at timestamptz,
    status text not null default 'waiting'
        check(status in ('waiting','updated','no_new_session','data_unavailable','revised_history','limit_reached')),
    latest jsonb check(latest is null or gvi_research_archive_private.hedge_grid_archive_size_ok(latest)),
    primary key(user_id,run_id),
    foreign key(user_id,run_id) references gvi_research_archive_private.evidence on delete cascade,
    check ((lease is null)=(expires_at is null))
);
create table gvi_hedge_grid_watch_private.alerts (
    id uuid not null unique default gen_random_uuid(),
    watch_id uuid not null references gvi_hedge_grid_watch_private.watches(id) on delete cascade,
    trading_day date not null,
    reported_at timestamptz not null,
    input_digest text not null check(input_digest ~ '^[0-9a-f]{64}$'),
    evidence jsonb check(jsonb_typeof(evidence)='object' and octet_length(evidence::text)<=2048),
    primary key(watch_id,trading_day)
);
create index hedge_grid_watch_due on gvi_hedge_grid_watch_private.watches(due_at,id);
alter table gvi_hedge_grid_watch_private.settings enable row level security;
alter table gvi_hedge_grid_watch_private.watches enable row level security;
alter table gvi_hedge_grid_watch_private.alerts enable row level security;
revoke all on all tables in schema gvi_hedge_grid_watch_private from public,anon,authenticated,service_role;

create function gvi_hedge_grid_watch_private.available(p_owner uuid)
returns boolean language plpgsql stable security invoker set search_path=''
as $$
begin
    if to_regclass('gvi_access_private.module_status') is null or to_regclass('gvi_access_private.member_access') is null then
        return false;
    end if;
    return exists(select 1 from gvi_hedge_grid_watch_private.settings where singleton and enabled)
      and exists(select 1 from auth.users u where u.id=p_owner and u.deleted_at is null
                    and (u.banned_until is null or u.banned_until<=statement_timestamp()))
      and exists(select 1 from gvi_access_private.module_status where singleton and enabled)
      and not exists(select 1 from gvi_access_private.member_access where user_id=p_owner and not allowed)
      and gvi_platform_access_private.allowed('notifications',p_owner);
end;
$$;

create function gvi_hedge_grid_watch_private.set_watch(p_run uuid,p_active boolean)
returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    if p_run is null or p_active is null then raise invalid_parameter_value; end if;
    perform pg_advisory_xact_lock(hashtextextended('hedge grid watch/'||owner_id::text,0));
    if p_active then
        if not gvi_hedge_grid_watch_private.available(owner_id) or not exists(
            select 1 from gvi_research_archive_private.evidence e where (e.user_id,e.run_id)=(owner_id,p_run)
              and e.record->>'kind'='hedge_grid' and e.record#>>'{input,versions,risk_history}'='1'
        ) then raise insufficient_privilege; end if;
        if not exists(select 1 from gvi_hedge_grid_watch_private.watches where (user_id,run_id)=(owner_id,p_run))
            and (select count(*) from gvi_hedge_grid_watch_private.watches where user_id=owner_id)>=5 then
            raise invalid_parameter_value;
        end if;
        insert into gvi_hedge_grid_watch_private.watches(user_id,run_id) values(owner_id,p_run) on conflict do nothing;
    else
        delete from gvi_notification_private.receipts r using gvi_hedge_grid_watch_private.watches w
            join gvi_hedge_grid_watch_private.alerts a on a.watch_id=w.id
            where (w.user_id,w.run_id)=(owner_id,p_run) and r.user_id=owner_id
              and r.event_key='hedge_grid_watch:'||a.id;
        delete from gvi_hedge_grid_watch_private.watches where (user_id,run_id)=(owner_id,p_run);
    end if;
    return p_active;
end;
$$;

create function gvi_hedge_grid_watch_private.read_watch(p_run uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    return jsonb_build_object('available',gvi_hedge_grid_watch_private.available(owner_id),
        'watch',(select jsonb_build_object('status',status,'checked_at',checked_at,'latest',latest)
                 from gvi_hedge_grid_watch_private.watches where (user_id,run_id)=(owner_id,p_run)));
end;
$$;

create function gvi_hedge_grid_watch_private.claim()
returns jsonb language plpgsql security definer set search_path=''
as $$
declare now_at timestamptz := clock_timestamp();
declare selected gvi_hedge_grid_watch_private.watches;
declare archive jsonb;
begin
    if not exists(select 1 from gvi_hedge_grid_watch_private.settings where singleton and enabled for share) then
        return null;
    end if;
    select w.* into selected from gvi_hedge_grid_watch_private.watches w
        where w.due_at<=now_at and (w.lease is null or w.expires_at<=now_at)
          and w.status<>'limit_reached' and gvi_hedge_grid_watch_private.available(w.user_id)
        order by w.due_at,w.id limit 1 for update skip locked;
    if not found then return null; end if;
    update gvi_hedge_grid_watch_private.watches set lease=gen_random_uuid(),expires_at=now_at+interval '5 minutes'
        where id=selected.id returning * into selected;
    select coalesce(selected.latest,e.record) into strict archive from gvi_research_archive_private.evidence e
        where (e.user_id,e.run_id)=(selected.user_id,selected.run_id);
    return jsonb_build_object('watch',selected.id,'lease',selected.lease,'archive',archive);
end;
$$;

create function gvi_hedge_grid_watch_private.finish(p_watch uuid,p_lease uuid,p_status text,p_report jsonb,p_alert date)
returns boolean language plpgsql security definer set search_path=''
as $$
declare selected gvi_hedge_grid_watch_private.watches;
declare prior jsonb;
declare now_at timestamptz := clock_timestamp();
declare old_day text;
declare new_day text;
begin
    if p_status is null or p_status not in ('updated','no_new_session','data_unavailable','revised_history','limit_reached')
      or (p_status='updated')<>(p_report is not null) or (p_status<>'updated' and p_alert is not null) then
        raise invalid_parameter_value;
    end if;
    if not exists(select 1 from gvi_hedge_grid_watch_private.settings where singleton and enabled for share) then
        return false;
    end if;
    select * into selected from gvi_hedge_grid_watch_private.watches
        where id=p_watch and lease=p_lease and expires_at>now_at for update;
    if not found or not gvi_hedge_grid_watch_private.available(selected.user_id) then return false; end if;
    if p_report is not null then
        select coalesce(selected.latest,e.record) into strict prior from gvi_research_archive_private.evidence e
            where (e.user_id,e.run_id)=(selected.user_id,selected.run_id);
        old_day := prior#>>'{input,dates,-1}';
        new_day := p_report#>>'{input,dates,-1}';
        if not gvi_research_archive_private.hedge_grid_archive_size_ok(p_report)
          or p_report->>'kind' is distinct from 'hedge_grid' or p_report->>'schema' is distinct from '1'
          or coalesce(p_report->>'input_digest','') !~ '^[a-f0-9]{64}$'
          or p_report#>>'{input,preceding,input_digest}' is distinct from prior->>'input_digest'
          or p_report#>>'{input,preceding,last_session}' is distinct from old_day
          or p_report#>>'{input,primary}' is distinct from prior#>>'{input,primary}'
          or p_report#>>'{input,hedge}' is distinct from prior#>>'{input,hedge}'
          or p_report#>'{input,hedge_plan}' is distinct from prior#>'{input,hedge_plan}'
          or coalesce(new_day,'') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
          or not pg_input_is_valid(new_day,'date') or new_day::date>(now_at at time zone 'Asia/Taipei')::date
          or p_report#>'{result,risk_history}' is null or not coalesce(new_day>old_day,false)
          or (p_alert is not null and (p_alert<=old_day::date or p_alert>new_day::date)) then
            raise invalid_parameter_value;
        end if;
    end if;
    if p_alert is not null then
        insert into gvi_hedge_grid_watch_private.alerts(watch_id,trading_day,reported_at,input_digest)
            values(selected.id,p_alert,now_at,p_report->>'input_digest') on conflict do nothing;
    end if;
    update gvi_hedge_grid_watch_private.watches set status=p_status,checked_at=now_at,
        latest=coalesce(p_report,latest),lease=null,expires_at=null,
        due_at=now_at+case when p_status in ('data_unavailable','revised_history') then interval '6 hours'
                           else interval '2 hours' end
        where id=selected.id;
    return true;
end;
$$;

create function gvi_hedge_grid_watch_private.finish_alerts(
    p_watch uuid,p_lease uuid,p_status text,p_report jsonb,p_alerts jsonb
)
returns boolean language plpgsql security definer set search_path=''
as $$
declare old_day date;
declare new_day date;
declare threshold numeric;
declare risk_digest text;
declare dates text[];
declare item record;
begin
    if jsonb_typeof(p_alerts) is distinct from 'array' then raise invalid_parameter_value; end if;
    if jsonb_array_length(p_alerts)>675 or octet_length(p_alerts::text)>230000
        or (p_status is distinct from 'updated' and p_alerts<>'[]') then
        raise invalid_parameter_value;
    end if;
    if not gvi_hedge_grid_watch_private.finish(p_watch,p_lease,p_status,p_report,null) then return false; end if;
    if p_alerts='[]' then return true; end if;

    dates := array(select jsonb_array_elements_text(p_report#>'{input,dates}'));
    old_day := (p_report#>>'{input,preceding,last_session}')::date;
    new_day := (p_report#>>'{input,dates,-1}')::date;
    threshold := (p_report#>>'{input,hedge_plan,minimum_inverse_correlation}')::numeric;
    risk_digest := p_report#>>array['result','risk_history','strategies',
                'hedge_'||(p_report#>>'{input,hedge_plan,mode}'),'sha256'];
    if threshold is null or threshold not between 0 and 1 or coalesce(risk_digest,'') !~ '^[a-f0-9]{64}$' then
        raise invalid_parameter_value;
    end if;

    for item in select * from jsonb_to_recordset(p_alerts) as a(trading_day date,previous_day date,
        decision_day date,previous_correlation numeric,correlation numeric)
    loop
        if item.trading_day is null or item.previous_day is null or item.decision_day is null
            or item.trading_day<=old_day or item.trading_day>new_day or item.previous_day>=item.trading_day
            or item.decision_day<>item.previous_day
            or not coalesce(array_position(dates,item.trading_day::text)=array_position(dates,item.previous_day::text)+1,false)
            or item.previous_correlation is null or item.previous_correlation < -1
            or item.previous_correlation>=0 or -item.previous_correlation<threshold
            or item.correlation is null or item.correlation not between -1 and 1
            or (item.correlation<0 and -item.correlation>=threshold) then
            raise invalid_parameter_value;
        end if;
        insert into gvi_hedge_grid_watch_private.alerts(watch_id,trading_day,reported_at,input_digest,evidence)
        values (p_watch,item.trading_day,statement_timestamp(),p_report->>'input_digest',
            jsonb_build_object('previous_day',item.previous_day,'decision_day',item.decision_day,
                'previous_correlation',item.previous_correlation::text,'correlation',item.correlation::text,
                'threshold',threshold::text,'risk_digest',risk_digest))
        on conflict do nothing;
    end loop;
    return true;
end;
$$;

create function public.gvi_set_hedge_grid_watch(p_run uuid,p_active boolean)
returns boolean language sql security invoker set search_path=''
as $$ select gvi_hedge_grid_watch_private.set_watch(p_run,p_active); $$;
create function public.gvi_read_hedge_grid_watch(p_run uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_hedge_grid_watch_private.read_watch(p_run); $$;

alter function gvi_notification_private.inbox_events(uuid) rename to inbox_events_before_hedge_grid_watch;
create function gvi_notification_private.inbox_events(p_owner uuid)
returns table(event_key text,kind text,title text,detail text,occurred_at timestamptz,destination text)
language sql stable security invoker set search_path=''
as $$
    select * from gvi_notification_private.inbox_events_before_hedge_grid_watch(p_owner)
    union all
    select 'hedge_grid_watch:'||a.id,'risk','對沖網格反向相關性轉弱',
        a.trading_day::text || ' 的歷史模擬未達該研究的反向相關門檻。請到研究日誌檢視證據。',a.reported_at,'hedge_grid_watch'
    from gvi_hedge_grid_watch_private.watches w join gvi_hedge_grid_watch_private.alerts a on a.watch_id=w.id
    where w.user_id=p_owner and gvi_hedge_grid_watch_private.available(p_owner);
$$;

create function gvi_hedge_grid_watch_private.read_alert(p_alert uuid)
returns uuid language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    if not gvi_hedge_grid_watch_private.available(owner_id) then return null; end if;
    return (select w.run_id from gvi_hedge_grid_watch_private.watches w
            join gvi_hedge_grid_watch_private.alerts a on a.watch_id=w.id
            where w.user_id=owner_id and a.id=p_alert);
end;
$$;
create function public.gvi_hedge_grid_watch_alert(p_alert uuid)
returns uuid language sql stable security invoker set search_path=''
as $$ select gvi_hedge_grid_watch_private.read_alert(p_alert); $$;

create function gvi_hedge_grid_watch_private.alert_evidence(p_alert uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    if not gvi_hedge_grid_watch_private.available(owner_id) then return null; end if;
    return (select jsonb_build_object('run_id',w.run_id,'alert_id',a.id,'trading_day',a.trading_day,
                'input_digest',a.input_digest,'evidence',a.evidence)
            from gvi_hedge_grid_watch_private.watches w
            join gvi_hedge_grid_watch_private.alerts a on a.watch_id=w.id
            where w.user_id=owner_id and a.id=p_alert);
end;
$$;
create function public.gvi_hedge_grid_watch_alert_evidence(p_alert uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_hedge_grid_watch_private.alert_evidence(p_alert); $$;

revoke all on all functions in schema gvi_hedge_grid_watch_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_set_hedge_grid_watch(uuid,boolean),public.gvi_read_hedge_grid_watch(uuid),
    public.gvi_hedge_grid_watch_alert(uuid),public.gvi_hedge_grid_watch_alert_evidence(uuid),
    gvi_notification_private.inbox_events(uuid)
from public,anon,authenticated,service_role;
commit;
