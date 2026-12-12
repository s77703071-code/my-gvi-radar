begin;

create schema gvi_portfolio_risk_private;
revoke all on schema gvi_portfolio_risk_private from public,anon,authenticated,service_role;

create table gvi_portfolio_risk_private.settings (
    singleton boolean primary key default true check(singleton),
    enabled boolean not null default false
);
insert into gvi_portfolio_risk_private.settings default values;
create table gvi_portfolio_risk_private.subscriptions (
    user_id uuid primary key references auth.users(id) on delete cascade,
    next_check timestamptz not null default clock_timestamp(),
    active_shortfall boolean not null default false,
    active_drift boolean not null default false,
    drawdown_level smallint not null default 0 check(drawdown_level between 0 and 3)
);
create index portfolio_risk_due on gvi_portfolio_risk_private.subscriptions(next_check,user_id);
create table gvi_portfolio_risk_private.alerts (
    user_id uuid not null references gvi_portfolio_risk_private.subscriptions on delete cascade,
    id uuid not null default gen_random_uuid(),
    kind text not null check(kind in ('cash_shortfall','allocation_drift','snapshot_drawdown')),
    risk_level smallint check(risk_level between 1 and 3),
    checked_at timestamptz not null,
    configuration_saved_at timestamptz not null,
    primary key(user_id,id),
    check ((kind='snapshot_drawdown') = (risk_level is not null))
);
create index portfolio_risk_recent on gvi_portfolio_risk_private.alerts(user_id,checked_at desc);
alter table gvi_portfolio_risk_private.settings enable row level security;
alter table gvi_portfolio_risk_private.subscriptions enable row level security;
alter table gvi_portfolio_risk_private.alerts enable row level security;
revoke all on all tables in schema gvi_portfolio_risk_private from public,anon,authenticated,service_role;

create function gvi_portfolio_risk_private.watch_status()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    return jsonb_build_object(
        'available', exists(select 1 from gvi_portfolio_risk_private.settings where singleton and enabled)
            and exists(select 1 from gvi_portfolio_pilot_private.pilot_accounts where owner_uid=owner_id),
        'subscribed', exists(select 1 from gvi_portfolio_risk_private.subscriptions where user_id=owner_id)
    );
end;
$$;

create function gvi_portfolio_risk_private.set_watch(p_subscribed boolean)
returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    if p_subscribed is null then
        raise invalid_parameter_value;
    end if;
    if p_subscribed then
        if not coalesce((gvi_portfolio_risk_private.watch_status()->>'available')::boolean,false) then
            raise insufficient_privilege;
        end if;
        insert into gvi_portfolio_risk_private.subscriptions(user_id) values(owner_id)
        on conflict do nothing;
    else
        delete from gvi_notification_private.receipts where user_id=owner_id and starts_with(event_key,'portfolio-watch:');
        delete from gvi_portfolio_risk_private.subscriptions where user_id=owner_id;
    end if;
    return p_subscribed;
end;
$$;

create function gvi_portfolio_risk_private.observed_snapshot_time(p_value text)
returns timestamptz language sql stable security invoker set search_path=''
as $$
    select case
        when p_value !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}([T ]([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9]([.][0-9]{1,6})?)?(Z|[+-][0-9]{2}:[0-5][0-9])?)?$'
            then null
        when p_value ~ '(Z|[+-][0-9]{2}:[0-5][0-9])$' then
            case when pg_input_is_valid(p_value,'timestamp with time zone') then p_value::timestamptz end
        when pg_input_is_valid(p_value,'timestamp without time zone')
            then p_value::timestamp at time zone 'Asia/Taipei'
    end;
$$;

create function gvi_portfolio_risk_private.drawdown_level(p_user uuid, p_settings jsonb, p_checked_at timestamptz)
returns smallint language sql stable security invoker set search_path=''
as $$
    with thresholds as (
        select case when jsonb_typeof(p_settings->'drawdown_warning_pct')='number'
                then (p_settings->>'drawdown_warning_pct')::numeric end as warning,
            case when jsonb_typeof(p_settings->'drawdown_review_pct')='number'
                then (p_settings->>'drawdown_review_pct')::numeric end as review,
            case when jsonb_typeof(p_settings->'drawdown_limit_pct')='number'
                then (p_settings->>'drawdown_limit_pct')::numeric end as limit_level
    ), snapshots as materialized (
        select gvi_portfolio_risk_private.observed_snapshot_time(s.snapshot_date) as observed_at,
            s.total_value_twd as total
        from gvi_portfolio_pilot_private.imported_snapshots s
        where s.owner_uid=p_user
    ), summary as (
        select max(total) as peak,
            (select s.total from snapshots s order by s.observed_at desc nulls last limit 1) as latest
        from snapshots
        having count(*)>=2 and count(distinct observed_at)=count(*)
            and bool_and(observed_at<=p_checked_at and total>=0
                and total::text not in ('NaN','Infinity','-Infinity'))
    )
    select case
        when (s.peak-s.latest)*100>=t.limit_level*s.peak then 3
        when (s.peak-s.latest)*100>=t.review*s.peak then 2
        when (s.peak-s.latest)*100>=t.warning*s.peak then 1
        else 0 end::smallint
    from summary s cross join thresholds t
    where s.peak>0 and 0<t.warning and t.warning<t.review and t.review<t.limit_level and t.limit_level<=100;
$$;

create function gvi_portfolio_risk_private.evaluate_batch(p_limit integer)
returns integer language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := statement_timestamp();
declare members integer;
begin
    if p_limit is null or p_limit not between 1 and 100 then
        raise invalid_parameter_value;
    end if;
    if not exists(select 1 from gvi_portfolio_risk_private.settings where singleton and enabled for share) then
        return 0;
    end if;
    with due as materialized (
        select q.user_id,q.active_shortfall,q.active_drift,q.drawdown_level
        from gvi_portfolio_risk_private.subscriptions q
        where q.next_check<=checked_at
        order by q.next_check,q.user_id limit p_limit for update skip locked
    ), configuration as (
        select d.user_id,d.active_shortfall,d.active_drift,d.drawdown_level,s.saved_at,s.settings,
            case when jsonb_typeof(s.settings->'minimum_cash_twd')='number'
                 then (s.settings->>'minimum_cash_twd')::numeric end as cash_floor,
            case when jsonb_typeof(s.settings->'target_stock_pct')='number'
                 then (s.settings->>'target_stock_pct')::numeric end as stock_target,
            case when jsonb_typeof(s.settings->'target_bond_pct')='number'
                 then (s.settings->>'target_bond_pct')::numeric end as bond_target,
            case when jsonb_typeof(s.settings->'target_cash_pct')='number'
                 then (s.settings->>'target_cash_pct')::numeric end as cash_target,
            case when jsonb_typeof(s.settings->'rebalance_threshold_pct')='number'
                 then (s.settings->>'rebalance_threshold_pct')::numeric end as drift_threshold
        from due d join gvi_portfolio_pilot_private.account_settings s on s.owner_uid=d.user_id
        join gvi_portfolio_pilot_private.pilot_accounts p on p.owner_uid=d.user_id
        join auth.users u on u.id=d.user_id and u.deleted_at is null
          and (u.banned_until is null or u.banned_until<=checked_at)
        where gvi_platform_access_private.allowed('notifications',d.user_id) and s.saved_at<=checked_at
    ), valuations as (
        select c.user_id, h.asset_type,
            case when h.quantity>=0 and h.price>0 and h.fx_to_twd>0
                    and h.quantity::text not in ('NaN','Infinity','-Infinity')
                    and h.price::text not in ('NaN','Infinity','-Infinity')
                    and h.fx_to_twd::text not in ('NaN','Infinity','-Infinity')
                    and btrim(h.currency)<>''
                then h.quantity*h.price*h.fx_to_twd end as amount
        from configuration c join gvi_portfolio_pilot_private.imported_positions h on h.owner_uid=c.user_id
    ), observed as (
        select v.user_id,
            case when bool_and(v.amount is not null) then sum(v.amount) end as total,
            case when bool_and(v.amount is not null) filter (where v.asset_type='現金')
                then sum(v.amount) filter (where v.asset_type='現金') end as cash_total,
            coalesce(sum(v.amount) filter (where v.asset_type='股票'),0) as stock_total,
            coalesce(sum(v.amount) filter (where v.asset_type='債券'),0) as bond_total
        from valuations v group by v.user_id
    ), outcomes as materialized (
        select c.*,
            case when c.cash_floor>=0 then o.cash_total<c.cash_floor end as shortfall,
            case when o.total>0 and c.drift_threshold>0 and c.drift_threshold<=100
                and c.stock_target between 0 and 100 and c.bond_target between 0 and 100
                and c.cash_target between 0 and 100
                and abs(c.stock_target+c.bond_target+c.cash_target-100)<=0.01 then
                greatest(abs(o.stock_total*100-c.stock_target*o.total),
                    abs(o.bond_total*100-c.bond_target*o.total),
                    abs(coalesce(o.cash_total,0)*100-c.cash_target*o.total))>=c.drift_threshold*o.total
            end as drift,
            gvi_portfolio_risk_private.drawdown_level(c.user_id,c.settings,checked_at) as snapshot_level
        from configuration c left join observed o using(user_id)
    ), published as (
        insert into gvi_portfolio_risk_private.alerts(user_id,kind,risk_level,checked_at,configuration_saved_at)
        select o.user_id,event.kind,event.level,checked_at,o.saved_at
        from outcomes o
        cross join lateral (values ('cash_shortfall',o.shortfall and not o.active_shortfall,null::smallint),
                                   ('allocation_drift',o.drift and not o.active_drift,null::smallint),
                                   ('snapshot_drawdown',o.snapshot_level>o.drawdown_level,o.snapshot_level))
            event(kind,reached,level)
        where event.reached
    )
    update gvi_portfolio_risk_private.subscriptions q
    set next_check=checked_at+interval '15 minutes',
        active_shortfall=coalesce(o.shortfall,q.active_shortfall),active_drift=coalesce(o.drift,q.active_drift),
        drawdown_level=coalesce(o.snapshot_level,q.drawdown_level)
    from due d left join outcomes o on o.user_id=d.user_id
    where q.user_id=d.user_id;
    get diagnostics members = row_count;
    return members;
end;
$$;

create function public.gvi_portfolio_risk_watch()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_portfolio_risk_private.watch_status(); $$;
create function public.gvi_set_portfolio_risk_watch(p_subscribed boolean)
returns boolean language sql security invoker set search_path=''
as $$ select gvi_portfolio_risk_private.set_watch(p_subscribed); $$;

alter function gvi_notification_private.inbox_events(uuid) rename to inbox_events_before_portfolio_watch;
create function gvi_notification_private.inbox_events(p_owner uuid)
returns table(event_key text, kind text, title text, detail text, occurred_at timestamptz, destination text)
language sql stable security invoker set search_path=''
as $$
    select * from gvi_notification_private.inbox_events_before_portfolio_watch(p_owner)
    union all
    select 'portfolio-watch:' || a.id, 'risk',
        case a.kind
            when 'cash_shortfall' then '雲端投資組合現金低於保留額'
            when 'allocation_drift' then '雲端投資組合達配置偏離門檻'
            else '雲端投資組合快照回撤達' ||
                case a.risk_level when 1 then '提醒門檻' when 2 then '檢視門檻' else '風險審查門檻' end
        end,
        case a.kind
            when 'cash_shortfall' then '依雲端帳本現金估值及已存保留額判定。到投資組合理財核對原始配置與持倉。'
            when 'allocation_drift' then '依雲端帳本估值及已存配置目標判定。到投資組合理財檢視各資產類別比重。'
            else '依雲端帳本已存的資產快照估算，尚未校正快照期間的入出金。到投資組合理財檢視快照與回撤。'
        end,
        a.checked_at, 'portfolio'
    from gvi_portfolio_risk_private.alerts a
    where a.user_id=p_owner
      and exists(select 1 from gvi_portfolio_risk_private.settings where singleton and enabled)
      and exists(select 1 from gvi_portfolio_pilot_private.pilot_accounts where owner_uid=p_owner);
$$;

revoke all on function gvi_portfolio_risk_private.watch_status(),
    gvi_portfolio_risk_private.observed_snapshot_time(text),
    gvi_portfolio_risk_private.drawdown_level(uuid,jsonb,timestamptz),
    gvi_portfolio_risk_private.set_watch(boolean),gvi_portfolio_risk_private.evaluate_batch(integer),
    public.gvi_portfolio_risk_watch(),public.gvi_set_portfolio_risk_watch(boolean)
from public,anon,authenticated,service_role;
revoke all on function gvi_notification_private.inbox_events(uuid)
from public,anon,authenticated,service_role;

commit;
