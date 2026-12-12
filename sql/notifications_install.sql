begin;

create schema gvi_notification_private;
revoke all on schema gvi_notification_private from public, anon, authenticated, service_role;

create table gvi_notification_private.receipts (
    user_id uuid not null,
    event_key text not null,
    read_at timestamptz not null default clock_timestamp(),
    primary key(user_id,event_key)
);
alter table gvi_notification_private.receipts enable row level security;
revoke all on gvi_notification_private.receipts from public, anon, authenticated, service_role;
create index competition_member_registration_notices on gvi_competition_private.roster_events(user_id,recorded_at desc)
    where action='join';
create index competition_member_settlement_notices on gvi_competition_private.entrants(user_id,event_id)
    where qualified and user_id is not null;
create index member_points_notices on gvi_member_private.points_ledger(user_id,recorded_at desc);

create function gvi_notification_private.research_events(p_owner uuid)
returns table(event_key text, kind text, title text, detail text, occurred_at timestamptz, destination text)
language sql stable security invoker set search_path=''
as $$
    with journal as (
        select run_id, saved_at, snapshot, coalesce(snapshot->>'symbol','未命名') as symbol
        from public.gvi_research_journal
        where user_id=p_owner
        order by saved_at desc,run_id desc
        limit 50
    )
    select 'research-risk:' || j.run_id, 'risk', '研究日誌記錄預算風險',
           left(j.symbol,24) || ' · 現金預算超出或低於保留額。請核對當時保存的證據。',
           j.saved_at, 'research'
    from journal j
    where j.snapshot->'steps' @> '[{"name":"現金預算","status":"超出預算或低於保留額"}]'::jsonb
    union all
    select 'research-strategy:' || j.run_id, 'strategy', '已保存策略驗證結果',
           left(j.symbol,24) || ' · 已保存樣本外回測結果，可回看成本及驗證期間。',
           j.saved_at, 'research'
    from journal j
    where j.snapshot->'steps' @> '[{"name":"策略樣本外驗證","status":"完成"}]'::jsonb
    union all
    select 'research-ai:' || j.run_id, 'ai', '已保存 AI 研究解讀',
           left(j.symbol,24) || ' · 研究日誌已附解讀，待人工覆核。',
           j.saved_at, 'research'
    from journal j
    where jsonb_typeof(j.snapshot->'ai_analysis')='string'
      and nullif(btrim(j.snapshot->>'ai_analysis'),'') is not null
$$;

create function gvi_notification_private.inbox_events(p_owner uuid)
returns table(event_key text, kind text, title text, detail text, occurred_at timestamptz, destination text)
language sql stable security invoker set search_path=''
as $$
    select 'notice:' || a.id, case when a.kind='maintenance' then 'maintenance' else 'announcement' end,
           a.title, a.body, a.visible_from,
           case when a.event_id is null then 'community' else 'competition' end
    from gvi_community_private.visible_announcements(p_owner) a
    where gvi_platform_access_private.allowed('community',p_owner)
      and (a.event_id is null or gvi_platform_access_private.allowed('competition',p_owner))
    union all
    select 'roster:' || r.id, 'competition', '競賽報名已登記', e.name, r.recorded_at, 'competition'
    from gvi_competition_private.roster_events r
    join gvi_competition_private.events e on e.id=r.event_id
    where r.user_id=p_owner and r.action='join' and gvi_platform_access_private.allowed('competition',p_owner)
    union all
    select 'cancellation:' || n.event_id, 'competition', '競賽已取消', e.name, l.recorded_at, 'competition'
    from gvi_competition_private.notifications n
    join gvi_competition_private.lifecycle_events l using(event_id,transition)
    join gvi_competition_private.events e on e.id=n.event_id
    where n.user_id=p_owner and n.transition='cancelled' and gvi_platform_access_private.allowed('competition',p_owner)
    union all
    select 'settlement:' || s.event_id, 'competition', '競賽已結算', e.name, s.recorded_at, 'competition'
    from gvi_competition_private.settlements s
    join gvi_competition_private.events e on e.id=s.event_id
    join gvi_competition_private.entrants r on r.event_id=e.id
    where r.user_id=p_owner and r.qualified and gvi_platform_access_private.allowed('competition',p_owner)
    union all
    select 'points:' || p.id, 'points', '點數明細已更新',
           case when p.delta > 0 then '+' || p.delta else p.delta::text end || ' 點',
           p.recorded_at, 'benefits'
    from gvi_member_private.points_ledger p
    where p.user_id=p_owner
    union all
    select (case when m.membership_until <= statement_timestamp() then 'expired:' else 'expiring:' end)
           || extract(epoch from m.membership_until), 'membership',
           case when m.membership_until <= statement_timestamp() then '會員期限已到' else '會員將到期' end,
           '到期時間 ' || to_char(m.membership_until at time zone 'Asia/Taipei','YYYY-MM-DD HH24:MI') || '（台北）',
           case when m.membership_until <= statement_timestamp() then m.membership_until
                else m.membership_until - interval '7 days' end, 'benefits'
    from gvi_member_private.member_accounts m
    where m.user_id=p_owner and m.membership_until <= statement_timestamp() + interval '7 days'
    union all
    select * from gvi_notification_private.research_events(p_owner);
$$;

create function gvi_notification_private.read_inbox()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    return (
        select coalesce(jsonb_agg(
            to_jsonb(i) || jsonb_build_object('read_at',coalesce(r.read_at,a.read_at))
            order by i.occurred_at desc,i.event_key
        ),'[]')
        from (select * from gvi_notification_private.inbox_events(owner_id)
              order by occurred_at desc,event_key limit 50) i
        left join gvi_notification_private.receipts r on r.user_id=owner_id and r.event_key=i.event_key
        left join gvi_community_private.read_marks a on a.user_id=owner_id
            and i.event_key='notice:' || a.announcement_id
    );
end;
$$;

create function gvi_notification_private.mark_event_read(p_key text)
returns boolean language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('notifications',owner_id);
    if not exists(select 1 from gvi_notification_private.inbox_events(owner_id) where event_key=p_key) then
        raise exception using errcode='42501',message='不存在可讀的通知';
    end if;
    if starts_with(p_key,'notice:') then
        return gvi_community_private.mark_read(substring(p_key from 8)::uuid);
    end if;
    insert into gvi_notification_private.receipts(user_id,event_key) values(owner_id,p_key)
    on conflict do nothing;
    return true;
end;
$$;

create function public.gvi_notification_inbox()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_notification_private.read_inbox(); $$;

create function public.gvi_notification_mark_read(p_key text)
returns boolean language sql security invoker set search_path=''
as $$ select gvi_notification_private.mark_event_read(p_key); $$;

revoke all on all functions in schema gvi_notification_private from public, anon, authenticated, service_role;
revoke all on function public.gvi_notification_inbox(), public.gvi_notification_mark_read(text)
    from public, anon, authenticated, service_role;
commit;
