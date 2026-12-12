begin;

create schema gvi_radar_watch_private;
revoke all on schema gvi_radar_watch_private from public,anon,authenticated,service_role;

create table gvi_radar_watch_private.settings (
    singleton boolean primary key default true check(singleton),
    enabled boolean not null default false
);
insert into gvi_radar_watch_private.settings default values;

create table gvi_radar_watch_private.symbols (
    symbol text primary key check(symbol ~ '^([0-9][0-9A-Z]{3,7}\.(TW|TWO)|[A-Z]{1,6}(-[A-Z])?)$'),
    next_check timestamptz not null default clock_timestamp(),
    lease uuid,
    lease_until timestamptz,
    check ((lease is null)=(lease_until is null))
);
create index radar_symbols_due on gvi_radar_watch_private.symbols(next_check,symbol);
create table gvi_radar_watch_private.subscriptions (
    user_id uuid not null references auth.users(id) on delete cascade,
    symbol text not null references gvi_radar_watch_private.symbols,
    revision uuid not null default gen_random_uuid(),
    criteria text[] not null,
    active_match boolean not null default false,
    primary key(user_id,symbol),
    check (cardinality(criteria) between 1 and 3 and criteria <@ array['gvi','momentum','qarp'])
);
create index radar_symbol_subscribers on gvi_radar_watch_private.subscriptions(symbol,user_id);
create table gvi_radar_watch_private.strategy_subscriptions (
    user_id uuid not null references auth.users(id) on delete cascade,
    symbol text not null references gvi_radar_watch_private.symbols,
    fast smallint not null check(fast>=1),
    slow smallint not null check(slow>fast and slow<=240),
    direction text not null check(direction in ('golden','death')),
    primary key(user_id,symbol,fast,slow,direction)
);
create index strategy_watch_symbol_subscribers on gvi_radar_watch_private.strategy_subscriptions(symbol);

create table gvi_radar_watch_private.observations (
    symbol text not null references gvi_radar_watch_private.symbols,
    trading_day date not null,
    observed_at timestamptz not null,
    closed_at timestamptz not null,
    evidence jsonb not null,
    primary key(symbol,trading_day),
    check (closed_at<=observed_at)
);
create table gvi_radar_watch_private.alerts (
    user_id uuid not null references auth.users(id) on delete cascade,
    id uuid not null default gen_random_uuid(),
    symbol text not null,
    trading_day date not null,
    revision uuid not null,
    criteria text[] not null,
    primary key(user_id,id),
    unique(user_id,symbol,trading_day,revision),
    foreign key(symbol,trading_day) references gvi_radar_watch_private.observations
);
create table gvi_radar_watch_private.strategy_alerts (
    user_id uuid not null references auth.users(id) on delete cascade,
    id uuid not null default gen_random_uuid(),
    symbol text not null,
    trading_day date not null,
    fast smallint not null,
    slow smallint not null,
    direction text not null,
    evidence jsonb not null,
    primary key(user_id,id),
    unique(user_id,symbol,trading_day,fast,slow,direction),
    foreign key(symbol,trading_day) references gvi_radar_watch_private.observations
);
alter table gvi_radar_watch_private.settings enable row level security;
alter table gvi_radar_watch_private.symbols enable row level security;
alter table gvi_radar_watch_private.subscriptions enable row level security;
alter table gvi_radar_watch_private.observations enable row level security;
alter table gvi_radar_watch_private.alerts enable row level security;
alter table gvi_radar_watch_private.strategy_subscriptions enable row level security;
alter table gvi_radar_watch_private.strategy_alerts enable row level security;
revoke all on all tables in schema gvi_radar_watch_private from public,anon,authenticated,service_role;

create function gvi_radar_watch_private.set_watch(p_symbol text, p_criteria text[])
returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare criteria_normalized text[];
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    if not exists(select 1 from gvi_radar_watch_private.settings where singleton and enabled for share) then
        raise insufficient_privilege;
    end if;
    if p_symbol is null or p_symbol !~ '^([0-9][0-9A-Z]{3,7}\.(TW|TWO)|[A-Z]{1,6}(-[A-Z])?)$'
        or p_criteria is null or cardinality(p_criteria)>3
        or array_position(p_criteria,null) is not null
        or not p_criteria <@ array['gvi','momentum','qarp'] then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('gvi radar watch:' || owner_id::text,0));
    if cardinality(p_criteria)=0 then
        delete from gvi_radar_watch_private.subscriptions where user_id=owner_id and symbol=p_symbol;
        return false;
    end if;
    if not exists(select 1 from gvi_radar_watch_private.subscriptions where user_id=owner_id and symbol=p_symbol)
        and (select count(*) from gvi_radar_watch_private.subscriptions where user_id=owner_id)>=10 then
        raise invalid_parameter_value using message='每個帳號最多可觀察 10 檔標的';
    end if;
    select array_agg(distinct name order by name) into criteria_normalized from unnest(p_criteria) c(name);
    insert into gvi_radar_watch_private.symbols(symbol) values(p_symbol) on conflict do nothing;
    insert into gvi_radar_watch_private.subscriptions(user_id,symbol,criteria)
        values(owner_id,p_symbol,criteria_normalized)
    on conflict(user_id,symbol) do update
        set criteria=excluded.criteria,revision=gen_random_uuid(),active_match=false
        where subscriptions.criteria is distinct from excluded.criteria;
    return true;
end;
$$;

create function gvi_radar_watch_private.member_watches()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    return (select coalesce(jsonb_agg(jsonb_build_object('symbol',s.symbol,'criteria',s.criteria)
                                     order by s.symbol),'[]')
            from gvi_radar_watch_private.subscriptions s where s.user_id=owner_id);
end;
$$;

create function gvi_radar_watch_private.member_alert(p_alert uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    return (select jsonb_build_object('symbol',a.symbol,'trading_day',a.trading_day,'criteria',a.criteria,
                'observed_at',o.observed_at,'closed_at',o.closed_at,'evidence',o.evidence)
            from gvi_radar_watch_private.alerts a join gvi_radar_watch_private.observations o using(symbol,trading_day)
            where a.user_id=owner_id and a.id=p_alert);
end;
$$;

create function gvi_radar_watch_private.set_strategy_watch(
    p_symbol text,p_fast integer,p_slow integer,p_direction text,p_subscribed boolean
) returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    if not exists(select 1 from gvi_radar_watch_private.settings where singleton and enabled for share) then
        raise insufficient_privilege;
    end if;
    if p_symbol is null or p_symbol !~ '^([0-9][0-9A-Z]{3,7}\.(TW|TWO)|[A-Z]{1,6}(-[A-Z])?)$'
        or p_fast is null or p_slow is null or p_fast<1 or p_fast>=p_slow or p_slow>240
        or p_direction is null or p_direction not in ('golden','death') or p_subscribed is null then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('gvi strategy watch:' || owner_id::text,0));
    if p_subscribed then
        if not exists(select 1 from gvi_radar_watch_private.strategy_subscriptions
                      where user_id=owner_id and symbol=p_symbol and fast=p_fast and slow=p_slow and direction=p_direction)
            and (select count(*) from gvi_radar_watch_private.strategy_subscriptions where user_id=owner_id)>=10 then
            raise invalid_parameter_value using message='每個帳號最多可建立 10 組策略提醒';
        end if;
        insert into gvi_radar_watch_private.symbols(symbol) values(p_symbol) on conflict do nothing;
        insert into gvi_radar_watch_private.strategy_subscriptions(user_id,symbol,fast,slow,direction)
        values(owner_id,p_symbol,p_fast,p_slow,p_direction) on conflict do nothing;
    else
        delete from gvi_radar_watch_private.strategy_subscriptions
        where user_id=owner_id and symbol=p_symbol and fast=p_fast and slow=p_slow and direction=p_direction;
    end if;
    return p_subscribed;
end;
$$;

create function gvi_radar_watch_private.member_strategy_watches()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    return (select coalesce(jsonb_agg(to_jsonb(w)-'user_id' order by w.symbol,w.fast,w.slow,w.direction),'[]')
            from gvi_radar_watch_private.strategy_subscriptions w where w.user_id=owner_id);
end;
$$;

create function gvi_radar_watch_private.member_strategy_alert(p_alert uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    return (select (to_jsonb(a)-array['user_id','id']) ||
                jsonb_build_object('source',o.evidence->>'source','observed_at',o.observed_at,'closed_at',o.closed_at)
            from gvi_radar_watch_private.strategy_alerts a join gvi_radar_watch_private.observations o
                using(symbol,trading_day)
            where a.user_id=owner_id and a.id=p_alert);
end;
$$;

create function gvi_radar_watch_private.publish_strategy_signals(p_symbol text,p_day date,p_closes jsonb)
returns void language sql security invoker set search_path=''
as $$
    with prefix as (
        select array_prepend(0::numeric,array_agg(q.running order by q.idx)) as sums,
               count(*)::integer as bars
        from (
            select idx,sum(value::text::numeric) over(order by idx) as running
            from jsonb_array_elements(p_closes) with ordinality p(value,idx)
        ) q
    ), available as (
        select s.*,p.sums[p.bars]-p.sums[p.bars-s.fast] as fast_before,
            p.sums[p.bars]-p.sums[p.bars-s.slow] as slow_before,
            p.sums[p.bars+1]-p.sums[p.bars+1-s.fast] as fast_now,
            p.sums[p.bars+1]-p.sums[p.bars+1-s.slow] as slow_now
        from gvi_radar_watch_private.strategy_subscriptions s
        join auth.users u on u.id=s.user_id cross join prefix p
        where s.symbol=p_symbol and p.bars>s.slow
            and u.deleted_at is null and (u.banned_until is null or u.banned_until<=statement_timestamp())
            and gvi_platform_access_private.allowed('notifications',s.user_id)
        for key share of s
    )
    insert into gvi_radar_watch_private.strategy_alerts(user_id,symbol,trading_day,fast,slow,direction,evidence)
    select a.user_id,a.symbol,p_day,a.fast,a.slow,a.direction,
        jsonb_build_object('version','1','fast_before',a.fast_before/a.fast,'slow_before',a.slow_before/a.slow,
                            'fast_now',a.fast_now/a.fast,'slow_now',a.slow_now/a.slow)
    from available a
    where (a.direction='golden' and a.fast_before*a.slow<=a.slow_before*a.fast and a.fast_now*a.slow>a.slow_now*a.fast)
        or (a.direction='death' and a.fast_before*a.slow>=a.slow_before*a.fast and a.fast_now*a.slow<a.slow_now*a.fast)
    on conflict do nothing;
$$;

create function gvi_radar_watch_private.claim_symbol()
returns jsonb language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare job gvi_radar_watch_private.symbols;
begin
    if not exists(select 1 from gvi_radar_watch_private.settings where singleton and enabled for share) then
        return null;
    end if;
    select s.* into job from gvi_radar_watch_private.symbols s
    where s.next_check<=checked_at and (s.lease is null or s.lease_until<=checked_at)
      and (exists(select 1 from gvi_radar_watch_private.subscriptions q where q.symbol=s.symbol)
           or exists(select 1 from gvi_radar_watch_private.strategy_subscriptions q where q.symbol=s.symbol))
    order by s.next_check,s.symbol limit 1 for update skip locked;
    if not found then
        return null;
    end if;
    update gvi_radar_watch_private.symbols set lease=gen_random_uuid(),lease_until=checked_at+interval '2 minutes'
    where symbol=job.symbol returning * into job;
    return jsonb_build_object('symbol',job.symbol,'lease',job.lease);
end;
$$;

create function gvi_radar_watch_private.finish_symbol(
    p_symbol text,p_lease uuid,p_day date,p_closed_at timestamptz,p_observed_at timestamptz,p_evidence jsonb,
    p_closes jsonb default null
) returns text language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare factor text;
begin
    if not exists(select 1 from gvi_radar_watch_private.settings where singleton and enabled for share) then
        return 'paused';
    end if;
    perform 1 from gvi_radar_watch_private.symbols
        where symbol=p_symbol and lease=p_lease and lease_until>checked_at for update;
    if not found then
        return 'stale';
    end if;
    if p_evidence is null and p_day is null and p_closed_at is null and p_observed_at is null and p_closes is null then
        update gvi_radar_watch_private.symbols
        set next_check=checked_at+interval '30 minutes',lease=null,lease_until=null where symbol=p_symbol;
        return 'unavailable';
    end if;
    if p_day is null or p_closed_at is null or p_observed_at is null
        or p_closed_at>p_observed_at or p_observed_at>checked_at
        or p_day<>(p_closed_at at time zone case when right(p_symbol,3)='.TW' or right(p_symbol,4)='.TWO'
                                               then 'Asia/Taipei' else 'America/New_York' end)::date
        or p_evidence is null or jsonb_typeof(p_evidence) is distinct from 'object'
        or p_evidence->>'version' is distinct from '1'
        or p_evidence->>'source' is distinct from 'Yahoo Finance 研究日線'
        or jsonb_typeof(p_evidence->'findings') is distinct from 'array'
        or jsonb_typeof(p_evidence->'sources') is distinct from 'object'
        or octet_length(p_evidence::text)>12000 then
        raise invalid_parameter_value;
    end if;
    foreach factor in array array['gvi','momentum','fcf','peg'] loop
        if coalesce(jsonb_typeof(p_evidence->factor),'missing') not in ('number','null') then
            raise invalid_parameter_value;
        end if;
    end loop;
    if exists (
        select 1 from jsonb_array_elements(p_evidence->'findings') f(item)
        where jsonb_typeof(item) is distinct from 'object'
            or coalesce(item->>'category','') not in ('風險提醒','資料不足')
            or jsonb_typeof(item->'reason') is distinct from 'string'
            or jsonb_typeof(item->'source') is distinct from 'string'
    ) or exists (
        select 1 from jsonb_each(p_evidence->'sources') s(name,value)
        where name not in ('book_value','roe','free_cash_flow','peg')
            or jsonb_typeof(value) is distinct from 'string'
    ) then
        raise invalid_parameter_value;
    end if;
    if p_closes is not null then
        if jsonb_typeof(p_closes)<>'array' or jsonb_array_length(p_closes) not between 50 and 253 then
            raise invalid_parameter_value;
        end if;
        if exists (select 1 from jsonb_array_elements(p_closes) p(value)
                   where jsonb_typeof(value)<>'number' or
                       case when jsonb_typeof(value)='number' then value::text::numeric<=0 else true end) then
            raise invalid_parameter_value;
        end if;
    end if;
    if exists(select 1 from gvi_radar_watch_private.observations where symbol=p_symbol and trading_day>=p_day) then
        update gvi_radar_watch_private.symbols
        set next_check=checked_at+interval '30 minutes',lease=null,lease_until=null where symbol=p_symbol;
        return 'already_observed';
    end if;
    update gvi_radar_watch_private.symbols
    set next_check=checked_at+interval '2 hours',lease=null,lease_until=null where symbol=p_symbol;
    insert into gvi_radar_watch_private.observations values(p_symbol,p_day,p_observed_at,p_closed_at,p_evidence);
    with checks as (
        select (p_evidence->>'gvi')::numeric>=0.20 as gvi,
            (p_evidence->>'momentum')::numeric>=80 as momentum,
            case when p_evidence->>'fcf' is not null and p_evidence->>'peg' is not null
                then (p_evidence->>'fcf')::numeric>=2.5 and (p_evidence->>'peg')::numeric<=1.5 end as qarp
    ), selected as materialized (
        select s.user_id,s.revision,s.criteria,s.active_match,
            case when ('gvi'=any(s.criteria) and c.gvi is null)
                or ('momentum'=any(s.criteria) and c.momentum is null)
                or ('qarp'=any(s.criteria) and c.qarp is null) then null
            else ('gvi'<>all(s.criteria) or c.gvi) and ('momentum'<>all(s.criteria) or c.momentum)
                and ('qarp'<>all(s.criteria) or c.qarp) end as qualifies
        from gvi_radar_watch_private.subscriptions s cross join checks c join auth.users u on u.id=s.user_id
        where s.symbol=p_symbol and u.deleted_at is null
          and (u.banned_until is null or u.banned_until<=checked_at)
          and gvi_platform_access_private.allowed('notifications',s.user_id)
        for update of s
    ), emitted as (
        insert into gvi_radar_watch_private.alerts(user_id,symbol,trading_day,revision,criteria)
        select a.user_id,p_symbol,p_day,a.revision,a.criteria from selected a
        where a.qualifies and not a.active_match
    )
    update gvi_radar_watch_private.subscriptions s set active_match=a.qualifies
    from selected a where s.user_id=a.user_id and s.symbol=p_symbol and a.qualifies is not null;
    if p_closes is not null then
        perform gvi_radar_watch_private.publish_strategy_signals(p_symbol,p_day,p_closes);
    end if;
    return 'observed';
end;
$$;

alter function gvi_notification_private.inbox_events(uuid) rename to inbox_events_before_radar_watch;
create function gvi_notification_private.inbox_events(p_owner uuid)
returns table(event_key text,kind text,title text,detail text,occurred_at timestamptz,destination text)
language sql stable security invoker set search_path=''
as $$
    select * from gvi_notification_private.inbox_events_before_radar_watch(p_owner)
    union all
    select 'radar-watch:' || a.id,'opportunity','三雷達達觀察條件',
        a.symbol || ' · 研究日 ' || a.trading_day ||
        case when jsonb_array_length(o.evidence->'findings')>0 then ' · 風險待查' else '' end,
        o.observed_at,'radar_watch'
    from gvi_radar_watch_private.alerts a join gvi_radar_watch_private.observations o using(symbol,trading_day)
    where a.user_id=p_owner
      and exists(select 1 from gvi_radar_watch_private.settings where singleton and enabled)
    union all
    select 'strategy-watch:' || a.id,'strategy','已確認日線均線交叉',
        a.symbol || ' · MA' || a.fast || '／MA' || a.slow ||
        case when a.direction='golden' then ' 向上交叉' else ' 向下交叉' end || ' · ' || a.trading_day,
        o.observed_at,'strategy_watch'
    from gvi_radar_watch_private.strategy_alerts a join gvi_radar_watch_private.observations o using(symbol,trading_day)
    where a.user_id=p_owner
      and exists(select 1 from gvi_radar_watch_private.settings where singleton and enabled);
$$;

create function public.gvi_radar_watches() returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_radar_watch_private.member_watches(); $$;
create function public.gvi_set_radar_watch(p_symbol text,p_criteria text[]) returns boolean
language sql security invoker set search_path=''
as $$ select gvi_radar_watch_private.set_watch(p_symbol,p_criteria); $$;
create function public.gvi_radar_watch_alert(p_alert uuid) returns jsonb
language sql stable security invoker set search_path=''
as $$ select gvi_radar_watch_private.member_alert(p_alert); $$;
create function public.gvi_strategy_watches() returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_radar_watch_private.member_strategy_watches(); $$;
create function public.gvi_set_strategy_watch(p_symbol text,p_fast integer,p_slow integer,p_direction text,p_subscribed boolean)
returns boolean language sql security invoker set search_path=''
as $$ select gvi_radar_watch_private.set_strategy_watch(p_symbol,p_fast,p_slow,p_direction,p_subscribed); $$;
create function public.gvi_strategy_watch_alert(p_alert uuid) returns jsonb
language sql stable security invoker set search_path=''
as $$ select gvi_radar_watch_private.member_strategy_alert(p_alert); $$;

revoke all on all functions in schema gvi_radar_watch_private from public,anon,authenticated,service_role;
revoke all on function gvi_notification_private.inbox_events(uuid),public.gvi_radar_watches(),
    public.gvi_set_radar_watch(text,text[]),public.gvi_radar_watch_alert(uuid),
    public.gvi_strategy_watches(),public.gvi_set_strategy_watch(text,integer,integer,text,boolean),
    public.gvi_strategy_watch_alert(uuid)
from public,anon,authenticated,service_role;

commit;
