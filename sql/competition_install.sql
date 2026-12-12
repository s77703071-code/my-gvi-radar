begin;

create schema gvi_competition_private;
revoke all on schema gvi_competition_private from public, anon, authenticated, service_role;

create table gvi_competition_private.settings (
    singleton boolean primary key check (singleton),
    scheduler_enabled boolean not null default false,
    ai_worker_enabled boolean not null default false
);
insert into gvi_competition_private.settings (singleton) values (true);

create table gvi_competition_private.events (
    id uuid primary key default gen_random_uuid(),
    name text not null check (char_length(btrim(name)) between 1 and 120),
    kind text not null check (kind in ('trading', 'stock_pick')),
    state text not null default 'registration'
        check (state in ('registration', 'locked', 'running', 'cancelled', 'ended')),
    registration_at timestamptz not null,
    deadline timestamptz not null,
    starts_at timestamptz not null,
    ends_at timestamptz not null,
    discussion_archive_at timestamptz check (discussion_archive_at is null or discussion_archive_at >= ends_at),
    rule_version text not null check (char_length(btrim(rule_version)) between 1 and 80),
    rule_snapshot jsonb not null check (jsonb_typeof(rule_snapshot) = 'object' and rule_snapshot <> '{}'),
    min_entrants integer not null check (min_entrants >= 1),
    min_humans integer not null check (min_humans >= 0),
    min_teams integer not null check (min_teams >= 1),
    team_size integer not null check (team_size >= 1),
    ai_slots integer not null check (ai_slots >= 0),
    ai_model text check (ai_model ~ '^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$'),
    requires_event_access boolean not null default false,
    allowed_ai_modes text[] not null check (cardinality(allowed_ai_modes) > 0
        and array_position(allowed_ai_modes, null) is null
        and allowed_ai_modes <@ array['analysis', 'approval', 'autonomous']),
    starting_capital numeric(18,2),
    pick_deadline timestamptz,
    pick_count integer,
    locked_at timestamptz,
    cancellation_counts jsonb,
    check (registration_at < deadline and deadline <= starts_at and starts_at < ends_at),
    check ((kind = 'trading' and starting_capital is not null and
            starting_capital > 0 and starting_capital < 'Infinity'::numeric
            and pick_count is null and pick_deadline is null) or
           (kind = 'stock_pick' and starting_capital is null and pick_count is not null
            and pick_count > 0 and pick_deadline is not null
            and deadline < pick_deadline and pick_deadline <= starts_at)),
    check ((state = 'cancelled') = (cancellation_counts is not null))
);
create index competition_deadlines on gvi_competition_private.events (state, deadline, starts_at, ends_at);

create table gvi_competition_private.teams (
    event_id uuid not null references gvi_competition_private.events(id),
    id uuid not null default gen_random_uuid(),
    name text not null check (char_length(btrim(name)) between 1 and 60),
    qualified boolean,
    primary key(event_id, id)
);

create table gvi_competition_private.entrants (
    event_id uuid not null,
    id uuid not null default gen_random_uuid(),
    team_id uuid not null,
    user_id uuid,
    bot_key uuid,
    ai_mode text not null check (ai_mode in ('analysis', 'approval', 'autonomous')),
    qualified boolean not null default false,
    participated_at timestamptz not null default clock_timestamp(),
    primary key(event_id, id),
    unique(event_id, user_id),
    unique(event_id, bot_key),
    foreign key(event_id, team_id) references gvi_competition_private.teams(event_id, id),
    check ((user_id is null) <> (bot_key is null)),
    check (bot_key is null or ai_mode = 'autonomous')
);
create index competition_roster on gvi_competition_private.entrants (event_id, team_id);

create table gvi_competition_private.roster_events (
    id bigint generated always as identity primary key,
    event_id uuid not null references gvi_competition_private.events(id),
    entrant_id uuid not null,
    team_id uuid not null,
    user_id uuid,
    bot_key uuid,
    ai_mode text not null,
    action text not null check (action in ('join', 'withdraw')),
    recorded_at timestamptz not null default clock_timestamp()
);

create table gvi_competition_private.lifecycle_events (
    event_id uuid not null references gvi_competition_private.events(id),
    transition text not null check (transition in ('locked', 'running', 'cancelled', 'ended')),
    rule_version text not null,
    recorded_at timestamptz not null,
    details jsonb not null,
    primary key(event_id, transition)
);

create table gvi_competition_private.notifications (
    event_id uuid not null,
    transition text not null,
    user_id uuid not null,
    primary key(event_id, transition, user_id),
    foreign key(event_id, transition) references gvi_competition_private.lifecycle_events(event_id, transition)
);

create table gvi_competition_private.pick_universe (
    event_id uuid not null references gvi_competition_private.events(id),
    symbol text not null check (symbol ~ '^[A-Z0-9][A-Z0-9.\-]{0,23}$'),
    primary key(event_id, symbol)
);

create table gvi_competition_private.pick_entries (
    event_id uuid not null,
    entrant_id uuid not null,
    symbols text[] not null,
    submitted_at timestamptz not null default clock_timestamp(),
    primary key(event_id, entrant_id),
    foreign key(event_id, entrant_id) references gvi_competition_private.entrants(event_id, id)
);

create table gvi_competition_private.trade_rules (
    event_id uuid not null references gvi_competition_private.events(id),
    symbol text not null,
    commission_rate numeric(9,8) not null check (commission_rate >= 0 and commission_rate < 1),
    sell_tax_rate numeric(9,8) not null check (sell_tax_rate >= 0 and sell_tax_rate < 1),
    slippage_rate numeric(9,8) not null check (slippage_rate >= 0 and slippage_rate < 1),
    max_order_shares integer not null check (max_order_shares > 0),
    max_position_shares integer not null check (max_position_shares >= max_order_shares),
    primary key(event_id, symbol),
    check (commission_rate + sell_tax_rate < 1)
);
create table gvi_competition_private.locked_trade_rules (
    like gvi_competition_private.trade_rules including all
);
create index competition_my_notifications
    on gvi_competition_private.notifications (user_id, event_id, transition);

alter table gvi_competition_private.events enable row level security;
alter table gvi_competition_private.settings enable row level security;
alter table gvi_competition_private.teams enable row level security;
alter table gvi_competition_private.entrants enable row level security;
alter table gvi_competition_private.roster_events enable row level security;
alter table gvi_competition_private.lifecycle_events enable row level security;
alter table gvi_competition_private.notifications enable row level security;
alter table gvi_competition_private.pick_universe enable row level security;
alter table gvi_competition_private.pick_entries enable row level security;
alter table gvi_competition_private.trade_rules enable row level security;
alter table gvi_competition_private.locked_trade_rules enable row level security;
revoke all on all tables in schema gvi_competition_private from public, anon, authenticated, service_role;

create function gvi_competition_private.open_registration(p_event uuid)
returns gvi_competition_private.events language plpgsql security invoker set search_path = ''
as $$
declare event gvi_competition_private.events;
declare checked_at timestamptz;
begin
    select * into event from gvi_competition_private.events where id = p_event for update;
    checked_at := clock_timestamp();
    if not found or event.state <> 'registration'
        or checked_at < event.registration_at or checked_at >= event.deadline then
        raise exception using errcode = '22023', message = '賽事目前不接受報名或更改名單';
    end if;
    return event;
end;
$$;

create function gvi_competition_private.join_event(
    p_event uuid, p_invite uuid, p_team_name text, p_ai_mode text
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare event gvi_competition_private.events;
declare entry gvi_competition_private.entrants;
declare team gvi_competition_private.teams;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    event := gvi_competition_private.open_registration(p_event);
    if event.requires_event_access then
        if to_regprocedure('gvi_member_private.has_event_access(uuid,uuid)') is null then
            raise exception using errcode = '42501', message = '尚無可核對的活動資格';
        end if;
        if not gvi_member_private.has_event_access(owner_id, p_event) then
            raise exception using errcode = '42501', message = '此活動需要額外資格';
        end if;
    end if;
    if p_ai_mode is null or not (p_ai_mode = any(event.allowed_ai_modes)) then
        raise exception using errcode = '22023', message = '請明確選擇 AI 授權';
    end if;
    select * into entry from gvi_competition_private.entrants where event_id = p_event and user_id = owner_id;
    if found then
        if entry.ai_mode <> p_ai_mode or (p_invite is not null and entry.team_id <> p_invite)
            or (p_invite is null and p_team_name is not null and not exists (
                select 1 from gvi_competition_private.teams
                where event_id = p_event and id = entry.team_id and name = btrim(p_team_name)
            )) then
            raise exception using errcode = '22023', message = '已完成報名，原隊伍與授權已保留';
        end if;
    else
        if p_invite is null then
            if char_length(btrim(coalesce(p_team_name, ''))) not between 1 and 60 then
                raise exception using errcode = '22023', message = '請提供 1 至 60 字的隊伍名稱';
            end if;
            insert into gvi_competition_private.teams(event_id, name)
                values (p_event, btrim(p_team_name)) returning * into team;
        else
            if nullif(btrim(p_team_name), '') is not null then
                raise exception using errcode = '22023', message = '請擇一輸入隊伍名稱或邀請碼';
            end if;
            select * into team from gvi_competition_private.teams where event_id = p_event and id = p_invite;
            if not found or (select count(*) from gvi_competition_private.entrants
                where event_id = p_event and team_id = p_invite) >= event.team_size then
                raise exception using errcode = '22023', message = '邀請碼無效或隊伍已滿';
            end if;
        end if;
        insert into gvi_competition_private.entrants(event_id, team_id, user_id, ai_mode)
            values (p_event, team.id, owner_id, p_ai_mode) returning * into entry;
        insert into gvi_competition_private.roster_events
            (event_id, entrant_id, team_id, user_id, ai_mode, action)
            values (p_event, entry.id, entry.team_id, owner_id, entry.ai_mode, 'join');
    end if;
    return jsonb_build_object('event_id', entry.event_id, 'team_id', entry.team_id,
                              'entrant_id', entry.id, 'ai_mode', entry.ai_mode);
end;
$$;

create function gvi_competition_private.withdraw_event(p_event uuid)
returns boolean language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare entry gvi_competition_private.entrants;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    perform gvi_competition_private.open_registration(p_event);
    delete from gvi_competition_private.entrants where event_id = p_event and user_id = owner_id
        returning * into entry;
    if not found then
        return false;
    end if;
    insert into gvi_competition_private.roster_events
        (event_id, entrant_id, team_id, user_id, ai_mode, action)
        values (p_event, entry.id, entry.team_id, owner_id, entry.ai_mode, 'withdraw');
    return true;
end;
$$;

create function gvi_competition_private.register_bot(p_event uuid, p_team uuid, p_bot_key uuid, p_team_name text)
returns uuid language plpgsql security definer set search_path = ''
as $$
declare event gvi_competition_private.events;
declare entry gvi_competition_private.entrants;
declare team_key uuid := p_team;
begin
    event := gvi_competition_private.open_registration(p_event);
    select * into entry from gvi_competition_private.entrants where event_id = p_event and bot_key = p_bot_key;
    if found then
        if p_team is not null and entry.team_id is distinct from p_team then
            raise exception using errcode = '22023', message = 'AI 參賽者已在另一隊報名';
        end if;
        return entry.id;
    end if;
    if p_bot_key is null or (select count(*) from gvi_competition_private.entrants
        where event_id = p_event and bot_key is not null) >= event.ai_slots then
        raise exception using errcode = '22023', message = 'AI 名額不足或識別無效';
    end if;
    if p_team is null then
        if char_length(btrim(coalesce(p_team_name, ''))) not between 1 and 60 then
            raise exception using errcode = '22023', message = '請指定 AI 隊伍名稱';
        end if;
        insert into gvi_competition_private.teams(event_id, name) values (p_event, btrim(p_team_name))
            returning id into team_key;
    elsif not exists (select 1 from gvi_competition_private.teams where event_id = p_event and id = p_team)
        or (select count(*) from gvi_competition_private.entrants
            where event_id = p_event and team_id = p_team) >= event.team_size then
        raise exception using errcode = '22023', message = 'AI 隊伍不存在或人數已滿';
    end if;
    insert into gvi_competition_private.entrants(event_id, team_id, bot_key, ai_mode)
        values (p_event, team_key, p_bot_key, 'autonomous') returning * into entry;
    insert into gvi_competition_private.roster_events
        (event_id, entrant_id, team_id, bot_key, ai_mode, action)
        values (p_event, entry.id, entry.team_id, p_bot_key, entry.ai_mode, 'join');
    return entry.id;
end;
$$;

create function gvi_competition_private.log_transition(
    p_event uuid, p_transition text, p_version text, p_at timestamptz, p_details jsonb
)
returns void language plpgsql security invoker set search_path = ''
as $$
begin
    insert into gvi_competition_private.lifecycle_events values (p_event, p_transition, p_version, p_at, p_details);
    insert into gvi_competition_private.notifications
        select p_event, p_transition, user_id from gvi_competition_private.entrants
        where event_id = p_event and user_id is not null;
end;
$$;

create function gvi_competition_private.advance_event(p_event uuid)
returns text language plpgsql security definer set search_path = ''
as $$
declare event gvi_competition_private.events;
declare checked_at timestamptz;
declare actual_entries integer;
declare actual_humans integer;
declare actual_teams integer;
declare counts jsonb;
begin
    select * into strict event from gvi_competition_private.events where id = p_event for update;
    checked_at := clock_timestamp();
    if event.state = 'registration' and checked_at >= event.deadline then
        update gvi_competition_private.teams t set qualified = (
            select count(*) from gvi_competition_private.entrants e
            where e.event_id = t.event_id and e.team_id = t.id
                and (e.bot_key is not null or exists (select 1 from auth.users u where u.id = e.user_id))
        ) = event.team_size where t.event_id = event.id;
        update gvi_competition_private.entrants e set qualified = true
            from gvi_competition_private.teams t
            where e.event_id = t.event_id and e.team_id = t.id and t.event_id = event.id and t.qualified
                and (e.bot_key is not null or exists (select 1 from auth.users u where u.id = e.user_id));
        select count(*), count(user_id), count(distinct team_id)
            into actual_entries, actual_humans, actual_teams
            from gvi_competition_private.entrants where event_id = event.id and qualified;
        counts := jsonb_build_object(
            'entrants', actual_entries, 'humans', actual_humans, 'teams', actual_teams,
            'min_entrants', event.min_entrants, 'min_humans', event.min_humans, 'min_teams', event.min_teams
        );
        if actual_entries < event.min_entrants or actual_humans < event.min_humans
            or actual_teams < event.min_teams then
            update gvi_competition_private.events set state = 'cancelled', locked_at = checked_at,
                cancellation_counts = counts where id = event.id;
            perform gvi_competition_private.log_transition(event.id, 'cancelled', event.rule_version, checked_at, counts);
            return 'cancelled';
        end if;
        event.state := 'locked';
        if event.kind = 'trading' then
            insert into gvi_competition_private.locked_trade_rules
                select * from gvi_competition_private.trade_rules where event_id = event.id;
        end if;
        update gvi_competition_private.events set state = 'locked', locked_at = checked_at where id = event.id;
        perform gvi_competition_private.log_transition(event.id, 'locked', event.rule_version, checked_at, counts);
    end if;
    if event.state = 'locked' and checked_at >= event.starts_at then
        if checked_at >= event.ends_at then
            -- A late scheduler must not create a playable window after the contest closes.
            update gvi_competition_private.events set state = 'ended' where id = event.id;
            perform gvi_competition_private.log_transition(event.id, 'ended', event.rule_version, checked_at,
                jsonb_build_object('execution_window_missed', true));
            return 'ended';
        end if;
        if event.kind = 'trading' then
            insert into gvi_simulation_private.accounts(user_id, venue, competition_id, initial_capital, cash)
                select coalesce(user_id, id), 'competition', event.id, event.starting_capital, event.starting_capital
                from gvi_competition_private.entrants where event_id = event.id and qualified;
        end if;
        event.state := 'running';
        update gvi_competition_private.events set state = 'running' where id = event.id;
        perform gvi_competition_private.log_transition(event.id, 'running', event.rule_version, checked_at, '{}');
    end if;
    if event.state = 'running' and checked_at >= event.ends_at then
        event.state := 'ended';
        update gvi_competition_private.events set state = 'ended' where id = event.id;
        perform gvi_competition_private.log_transition(event.id, 'ended', event.rule_version, checked_at, '{}');
    end if;
    return event.state;
end;
$$;

create function gvi_competition_private.advance_due(p_limit integer)
returns integer language plpgsql security definer set search_path = ''
as $$
declare item uuid;
declare processed integer := 0;
begin
    if p_limit is null or p_limit not between 1 and 100 then
        raise exception using errcode = '22023', message = '每批處理上限為 1 至 100 場';
    end if;
    perform 1 from gvi_competition_private.settings where singleton and scheduler_enabled for share;
    if not found then
        return 0;
    end if;
    for item in
        select id from gvi_competition_private.events
        where (state = 'registration' and deadline <= statement_timestamp())
           or (state = 'locked' and starts_at <= statement_timestamp())
           or (state = 'running' and ends_at <= statement_timestamp())
        order by case state when 'registration' then deadline when 'locked' then starts_at else ends_at end, id
        limit p_limit for update skip locked
    loop
        perform gvi_competition_private.advance_event(item);
        processed := processed + 1;
    end loop;
    return processed;
end;
$$;

create function gvi_competition_private.visible_events()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    return (select coalesce(jsonb_agg(jsonb_build_object(
        'id', e.id, 'name', e.name, 'kind', e.kind, 'state', e.state,
        'registration_at', e.registration_at, 'deadline', e.deadline,
        'starts_at', e.starts_at, 'ends_at', e.ends_at, 'rule_version', e.rule_version,
        'rule_snapshot', e.rule_snapshot, 'min_entrants', e.min_entrants,
        'min_humans', e.min_humans, 'min_teams', e.min_teams, 'team_size', e.team_size,
        'allowed_ai_modes', to_jsonb(e.allowed_ai_modes), 'cancellation_counts', e.cancellation_counts,
        'ai_model', e.ai_model, 'requires_event_access', e.requires_event_access,
        'discussion_archive_at', e.discussion_archive_at,
        'pick_deadline', e.pick_deadline, 'pick_count', e.pick_count,
        'can_pick', e.kind = 'stock_pick' and e.state = 'locked' and coalesce(r.qualified, false)
            and statement_timestamp() < e.pick_deadline,
        'pick_universe', case when e.kind = 'stock_pick' and r.qualified and e.state = 'locked'
            and statement_timestamp() < e.pick_deadline then (
                select coalesce(jsonb_agg(symbol order by symbol), '[]')
                from gvi_competition_private.pick_universe where event_id = e.id
            ) else '[]'::jsonb end,
        'my_picks', (select to_jsonb(p.symbols) from gvi_competition_private.pick_entries p
            where p.event_id = e.id and p.entrant_id = r.id),
        'can_join', e.state = 'registration' and statement_timestamp() >= e.registration_at
            and statement_timestamp() < e.deadline,
        'my_entry', case when r.id is null then null else jsonb_build_object(
            'ai_mode', r.ai_mode, 'qualified', r.qualified, 'team_name', t.name,
            'invite', case when e.team_size > 1 and e.state = 'registration'
                and statement_timestamp() < e.deadline then t.id else null end
        ) end,
        'my_notices', (select coalesce(jsonb_agg(n.transition order by l.recorded_at,
            case n.transition when 'locked' then 1 when 'running' then 2 else 3 end), '[]')
            from gvi_competition_private.notifications n
            join gvi_competition_private.lifecycle_events l using(event_id, transition)
            where n.event_id = e.id and n.user_id = owner_id)
    ) order by e.starts_at desc, e.id), '[]')
    from (select * from gvi_competition_private.events order by starts_at desc, id limit 50) e
    left join gvi_competition_private.entrants r on r.event_id = e.id and r.user_id = owner_id
    left join gvi_competition_private.teams t on t.event_id = e.id and t.id = r.team_id);
end;
$$;

create function gvi_competition_private.submit_picks_for_entrant(p_event uuid,p_entrant uuid,p_symbols text[])
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare event gvi_competition_private.events;
declare entry gvi_competition_private.entrants;
declare submitted gvi_competition_private.pick_entries;
declare ordered text[];
begin
    select * into event from gvi_competition_private.events where id = p_event for update;
    if not found or event.kind <> 'stock_pick' then
        raise exception using errcode = '22023', message = '此賽事不接受選股名單';
    end if;
    select * into entry from gvi_competition_private.entrants
        where event_id = p_event and id = p_entrant and qualified;
    if not found then
        raise exception using errcode = '42501', message = '未取得此場選股賽資格';
    end if;
    if not gvi_platform_access_private.allowed('competition',entry.user_id) then
        raise insufficient_privilege;
    end if;
    if p_symbols is null or cardinality(p_symbols) <> event.pick_count
        or array_ndims(p_symbols) is distinct from 1
        or (select count(distinct symbol) from unnest(p_symbols) as pick(symbol)) <> event.pick_count then
        raise exception using errcode = '22023', message = '請依賽規選擇足量且不重複的標的';
    end if;
    select array_agg(symbol order by symbol) into ordered from unnest(p_symbols) as pick(symbol);
    select * into submitted from gvi_competition_private.pick_entries
        where event_id = p_event and entrant_id = entry.id;
    if found then
        if submitted.symbols is distinct from ordered then
            raise exception using errcode = '22023', message = '本場選股名單已鎖定';
        end if;
    else
        if event.state <> 'locked' or clock_timestamp() >= event.pick_deadline then
            raise exception using errcode = '22023', message = '選股提交期間已結束或尚未開放';
        end if;
        if exists (select symbol from unnest(ordered) as pick(symbol) except
            select symbol from gvi_competition_private.pick_universe where event_id = p_event) then
            raise exception using errcode = '22023', message = '名單包含未列入賽事的標的';
        end if;
        insert into gvi_competition_private.pick_entries(event_id, entrant_id, symbols)
            values (p_event, entry.id, ordered) returning * into submitted;
    end if;
    return jsonb_build_object('event_id', submitted.event_id, 'symbols', to_jsonb(submitted.symbols),
                              'submitted_at', submitted.submitted_at);
end;
$$;

create function gvi_competition_private.submit_picks(p_event uuid,p_symbols text[])
returns jsonb language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare entry_id uuid;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    select id into entry_id from gvi_competition_private.entrants
    where event_id=p_event and user_id=owner_id and qualified;
    return gvi_competition_private.submit_picks_for_entrant(p_event,entry_id,p_symbols);
end;
$$;

create function gvi_competition_private.competition_portfolio(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare event gvi_competition_private.events;
declare account_id uuid;
declare today date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    select * into event from gvi_competition_private.events
        where id = p_event and kind = 'trading' and state in ('running', 'ended');
    select id into account_id from gvi_simulation_private.accounts
        where user_id = owner_id and venue = 'competition' and competition_id = p_event;
    if event.id is null or account_id is null then
        raise exception using errcode = '42501', message = '查無可讀取的競賽帳本';
    end if;
    return jsonb_build_object(
        'ledger', gvi_simulation_private.read_ledger(account_id),
        'trading_day', today,
        'quotes', (select coalesce(jsonb_agg(jsonb_build_object(
            'symbol', q.symbol, 'price', q.price::text, 'source', q.source,
            'observed_at', q.observed_at, 'max_order_shares', r.max_order_shares,
            'max_position_shares', r.max_position_shares, 'commission_rate', r.commission_rate::text,
            'sell_tax_rate', r.sell_tax_rate::text, 'slippage_rate', r.slippage_rate::text
        ) order by q.symbol), '[]')
            from gvi_competition_private.locked_trade_rules r
            join gvi_simulation_private.official_closes q using (symbol)
            where r.event_id = p_event and event.state = 'running' and q.trading_day = today
                and statement_timestamp() >= event.starts_at and statement_timestamp() < event.ends_at
                and q.observed_at >= event.starts_at and q.observed_at < event.ends_at
                and ((q.trading_day + time '13:33') at time zone 'Asia/Taipei') >= event.starts_at
                and q.observed_at <= statement_timestamp())
    );
end;
$$;

create function gvi_competition_private.place_trade_for_owner(
    p_owner uuid, p_event uuid, p_operation uuid, p_symbol text, p_side text, p_shares integer,
    p_expected_day date, p_quote_observed_at timestamptz default null
)
returns jsonb language plpgsql security invoker set search_path = ''
as $$
declare event gvi_competition_private.events;
declare ledger gvi_simulation_private.accounts;
declare close_record gvi_simulation_private.official_closes;
declare rule gvi_competition_private.locked_trade_rules;
declare receipt gvi_simulation_private.fills;
declare accepted_at timestamptz;
begin
    perform gvi_platform_access_private.require_access('competition',p_owner);
    if p_operation is null or p_symbol is null or p_expected_day is null
        or p_side is null or p_side not in ('buy', 'sell') or p_shares is null or p_shares < 1 then
        raise exception using errcode = '22023', message = '競賽委託參數錯誤';
    end if;
    select * into event from gvi_competition_private.events where id = p_event and kind = 'trading' for share;
    select * into ledger from gvi_simulation_private.accounts
        where venue = 'competition' and competition_id = p_event and user_id = p_owner for update;
    if event.id is null or ledger.id is null then
        raise exception using errcode = '42501', message = '查無可交易的該場競賽帳本';
    end if;
    select * into receipt from gvi_simulation_private.fills where account_id = ledger.id and operation_id = p_operation;
    if found then
        if (receipt.symbol, receipt.side, receipt.shares, receipt.trading_day)
            is distinct from (p_symbol, p_side, p_shares, p_expected_day) then
            raise exception using errcode = '22023', message = '交易識別已對應另一筆競賽委託';
        end if;
        return to_jsonb(receipt) - 'account_id';
    end if;
    accepted_at := clock_timestamp();
    if event.state <> 'running' or accepted_at < event.starts_at or accepted_at >= event.ends_at
        or p_expected_day <> (accepted_at at time zone 'Asia/Taipei')::date then
        raise exception using errcode = '22023', message = '目前不在有效競賽交易期間';
    end if;
    select * into rule from gvi_competition_private.locked_trade_rules
        where event_id = p_event and symbol = p_symbol;
    if not found or p_shares > rule.max_order_shares then
        raise exception using errcode = '22023', message = '標的未列入賽規或超過單筆股數限制';
    end if;
    if p_side = 'buy' and coalesce((select shares from gvi_simulation_private.positions
        where account_id = ledger.id and symbol = p_symbol), 0) + p_shares > rule.max_position_shares then
        raise exception using errcode = '22023', message = '超過賽規的部位上限';
    end if;
    select * into close_record from gvi_simulation_private.official_closes
        where symbol = p_symbol and trading_day = p_expected_day and observed_at <= accepted_at
            and ((trading_day + time '13:33') at time zone 'Asia/Taipei') >= event.starts_at
            and observed_at >= event.starts_at and observed_at < event.ends_at;
    if not found or (p_quote_observed_at is not null and close_record.observed_at <> p_quote_observed_at) then
        raise exception using errcode = '22023', message = '暫無賽期內的正式收盤價';
    end if;
    return gvi_simulation_private.apply_fill(ledger, p_operation, p_symbol, p_side, p_shares,
        close_record, rule.commission_rate, rule.sell_tax_rate, rule.slippage_rate);
end;
$$;

create function gvi_competition_private.place_trade(
    p_event uuid, p_operation uuid, p_symbol text, p_side text, p_shares integer, p_expected_day date
)
returns jsonb language sql security definer set search_path = ''
as $$
    select gvi_competition_private.place_trade_for_owner(
        gvi_simulation_private.verified_owner(), p_event, p_operation, p_symbol, p_side, p_shares, p_expected_day);
$$;

create function public.gvi_competition_portfolio(p_event uuid)
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_competition_private.competition_portfolio(p_event); $$;

create function public.gvi_place_competition_trade(
    p_event uuid, p_operation uuid, p_symbol text, p_side text, p_shares integer, p_expected_day date
)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_competition_private.place_trade(p_event, p_operation, p_symbol, p_side, p_shares, p_expected_day); $$;

create function public.gvi_competition_events()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_competition_private.visible_events(); $$;

create function public.gvi_join_competition(p_event uuid, p_invite uuid, p_team_name text, p_ai_mode text)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_competition_private.join_event(p_event, p_invite, p_team_name, p_ai_mode); $$;

create function public.gvi_withdraw_competition(p_event uuid)
returns boolean language sql security invoker set search_path = ''
as $$ select gvi_competition_private.withdraw_event(p_event); $$;

create function public.gvi_submit_competition_picks(p_event uuid, p_symbols text[])
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_competition_private.submit_picks(p_event, p_symbols); $$;

revoke execute on all functions in schema gvi_competition_private from public, anon, authenticated, service_role;
revoke execute on function public.gvi_competition_events() from public, anon, authenticated, service_role;
revoke execute on function public.gvi_join_competition(uuid, uuid, text, text) from public, anon, authenticated, service_role;
revoke execute on function public.gvi_withdraw_competition(uuid) from public, anon, authenticated, service_role;
revoke execute on function public.gvi_submit_competition_picks(uuid, text[]) from public, anon, authenticated, service_role;
revoke execute on function public.gvi_competition_portfolio(uuid) from public, anon, authenticated, service_role;
revoke execute on function public.gvi_place_competition_trade(uuid, uuid, text, text, integer, date)
    from public, anon, authenticated, service_role;

commit;
