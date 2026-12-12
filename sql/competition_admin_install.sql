begin;

create table gvi_competition_private.publications (
    event_id uuid primary key references gvi_competition_private.events(id),
    published_by uuid not null,
    config jsonb not null,
    published_at timestamptz not null default clock_timestamp()
);
alter table gvi_competition_private.publications enable row level security;
revoke all on gvi_competition_private.publications from public, anon, authenticated, service_role;

create function gvi_competition_private.is_super_admin(p_owner uuid)
returns boolean language plpgsql stable security definer set search_path = ''
as $$
begin
    if to_regclass('gvi_access_private.super_admins') is null then
        return false;
    end if;
    return exists (select 1 from gvi_access_private.super_admins where user_id = p_owner);
end;
$$;

create function gvi_competition_private.can_publish()
returns boolean language sql stable security definer set search_path = ''
as $$ select gvi_competition_private.is_super_admin(gvi_simulation_private.verified_owner()); $$;

create function gvi_competition_private.publish_event(p_event uuid, p_config jsonb)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare existing gvi_competition_private.publications;
declare event gvi_competition_private.events;
declare mode text;
declare field text;
declare modes text[];
declare universe text[];
declare asset jsonb;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if not gvi_competition_private.can_publish() then
        raise exception using errcode = '42501', message = '只有 Super Admin 可以發布賽事';
    end if;
    if p_event is null or jsonb_typeof(p_config) is distinct from 'object' then
        raise exception using errcode = '22023', message = '賽事設定格式無效';
    end if;
    perform pg_advisory_xact_lock(hashtextextended(p_event::text, 0));
    select * into existing from gvi_competition_private.publications where event_id = p_event;
    if found then
        if (existing.published_by, existing.config) is distinct from (owner_id, p_config) then
            raise exception using errcode = '22023', message = '賽事識別已對應另一份發布規則';
        end if;
        return jsonb_build_object('event_id', p_event);
    end if;
    if (p_config - array['name','kind','registration_at','deadline','starts_at','ends_at','rule_version',
        'rule_snapshot','min_entrants','min_humans','min_teams','team_size','ai_slots','allowed_ai_modes',
        'starting_capital','pick_deadline','pick_count','pick_universe','trade_rules','ai_model',
        'scoring_policy','reward_policy','requires_event_access','discussion_archive_at']) <> '{}' then
        raise exception using errcode = '22023', message = '賽事設定包含未支援的欄位';
    end if;
    foreach field in array array['registration_at','deadline','starts_at','ends_at'] loop
        if coalesce(p_config->>field, '') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' then
            raise exception using errcode = '22023', message = '賽程須明確指定時區';
        end if;
    end loop;
    if (p_config->>'deadline')::timestamptz <= clock_timestamp() then
        raise exception using errcode = '22023', message = '報名截止必須晚於發布時間';
    end if;
    if p_config->>'discussion_archive_at' is not null
        and (p_config->>'discussion_archive_at') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' then
        raise exception using errcode = '22023',message = '討論區封存時間須標註時區';
    end if;
    if jsonb_typeof(p_config->'allowed_ai_modes') is distinct from 'array'
        or jsonb_typeof(p_config->'rule_snapshot') is distinct from 'object'
        or not ((p_config->'rule_snapshot') ?& array['risk','scoring','rewards'])
        or ((p_config->'rule_snapshot') - array['risk','scoring','rewards']) <> '{}' then
        raise exception using errcode = '22023', message = '請提供 AI 授權、風控、評分與獎勵規則';
    end if;
    foreach field in array array['risk','scoring','rewards'] loop
        if jsonb_typeof(p_config->'rule_snapshot'->field) is distinct from 'string'
            or btrim(p_config->'rule_snapshot'->>field) = '' then
            raise exception using errcode = '22023', message = '請填寫公開的風控、評分及獎勵說明';
        end if;
    end loop;
    select array_agg(distinct item order by item) into modes
        from jsonb_array_elements_text(p_config->'allowed_ai_modes') as choice(item);
    mode := p_config->>'kind';
    if p_config ? 'scoring_policy' then
        if to_regprocedure('gvi_competition_private.valid_scoring_policy(jsonb,text,timestamptz,timestamptz)') is null then
            raise exception using errcode = '22023', message = '結算政策模組尚未啟用';
        end if;
        if not gvi_competition_private.valid_scoring_policy(p_config->'scoring_policy', mode,
            (p_config->>'starts_at')::timestamptz, (p_config->>'ends_at')::timestamptz) then
            raise exception using errcode = '22023', message = '請核對估值日期及計分權重';
        end if;
    end if;
    if p_config ? 'reward_policy' then
        if not (p_config ? 'scoring_policy') or
            to_regprocedure('gvi_competition_private.valid_reward_policy(jsonb)') is null then
            raise exception using errcode = '22023', message = '賽事獎勵須與可執行的評分規則一起鎖定';
        end if;
        if not gvi_competition_private.valid_reward_policy(p_config->'reward_policy') then
            raise exception using errcode = '22023', message = '請核對獎勵名次、類型和數量';
        end if;
    end if;
    if coalesce((p_config->>'requires_event_access')::boolean,false)
        and to_regprocedure('gvi_member_private.has_event_access(uuid,uuid)') is null then
        raise exception using errcode = '22023', message = '活動資格帳本尚未啟用';
    end if;
    if mode = 'stock_pick' then
        if coalesce(p_config->>'pick_deadline', '') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
            or jsonb_typeof(p_config->'pick_universe') is distinct from 'array'
            or p_config ?| array['starting_capital','trade_rules'] then
            raise exception using errcode = '22023', message = '請核對選股截止、標的清單與賽事類型';
        end if;
        select array_agg(distinct item order by item) into universe
            from jsonb_array_elements_text(p_config->'pick_universe') as choice(item);
        if coalesce(cardinality(universe), 0) < (p_config->>'pick_count')::integer
            or array_position(universe, null) is not null
            or cardinality(universe) <> jsonb_array_length(p_config->'pick_universe') then
            raise exception using errcode = '22023', message = '標的清單不足或重複';
        end if;
        if nullif(p_config->>'ai_model','') is not null and cardinality(universe)>40 then
            raise exception using errcode='22023',message='有 AI 模型的選股池最多四十檔';
        end if;
        if p_config ? 'scoring_policy' and exists (
            select symbol from unnest(universe) as candidate(symbol) except
            select symbol from gvi_simulation_private.costs
        ) then
            raise exception using errcode = '22023', message = '自動結算標的尚缺已驗證的正式收盤服務';
        end if;
    elsif mode = 'trading' then
        if jsonb_typeof(p_config->'trade_rules') is distinct from 'array'
            or jsonb_array_length(p_config->'trade_rules') = 0
            or p_config ?| array['pick_universe','pick_count','pick_deadline'] then
            raise exception using errcode = '22023', message = '請核對交易標的與成本設定';
        end if;
        if (p_config->>'starting_capital')::numeric <> round((p_config->>'starting_capital')::numeric, 2) then
            raise exception using errcode = '22023', message = '虛擬起始本金最多可保留小數兩位';
        end if;
    else
        raise exception using errcode = '22023', message = '賽事類型無效';
    end if;

    insert into gvi_competition_private.events(
        id, name, kind, registration_at, deadline, starts_at, ends_at, rule_version, rule_snapshot,
        min_entrants, min_humans, min_teams, team_size, ai_slots, allowed_ai_modes, ai_model,
        starting_capital, pick_deadline, pick_count, requires_event_access, discussion_archive_at
    ) values (
        p_event, p_config->>'name', mode, (p_config->>'registration_at')::timestamptz,
        (p_config->>'deadline')::timestamptz, (p_config->>'starts_at')::timestamptz,
        (p_config->>'ends_at')::timestamptz, p_config->>'rule_version', p_config->'rule_snapshot',
        (p_config->>'min_entrants')::integer, (p_config->>'min_humans')::integer, (p_config->>'min_teams')::integer,
        (p_config->>'team_size')::integer, (p_config->>'ai_slots')::integer, modes, nullif(p_config->>'ai_model',''),
        (p_config->>'starting_capital')::numeric, (p_config->>'pick_deadline')::timestamptz,
        (p_config->>'pick_count')::integer, coalesce((p_config->>'requires_event_access')::boolean,false),
        (p_config->>'discussion_archive_at')::timestamptz
    ) returning * into event;
    if mode = 'trading' then
        for asset in select value from jsonb_array_elements(p_config->'trade_rules') loop
            if jsonb_typeof(asset) is distinct from 'object' or (asset - array['symbol','commission_rate',
                'sell_tax_rate','slippage_rate','max_order_shares','max_position_shares']) <> '{}'
                or not exists (select 1 from gvi_simulation_private.costs where symbol = asset->>'symbol') then
                raise exception using errcode = '22023', message = '交易標的未完成官方行情與試行成本設定';
            end if;
            foreach field in array array['commission_rate','sell_tax_rate','slippage_rate'] loop
                if (asset->>field)::numeric <> round((asset->>field)::numeric, 8) then
                    raise exception using errcode = '22023', message = '成本比率最多可保留小數八位';
                end if;
            end loop;
            insert into gvi_competition_private.trade_rules values (
                event.id, asset->>'symbol', (asset->>'commission_rate')::numeric, (asset->>'sell_tax_rate')::numeric,
                (asset->>'slippage_rate')::numeric, (asset->>'max_order_shares')::integer,
                (asset->>'max_position_shares')::integer
            );
        end loop;
    else
        insert into gvi_competition_private.pick_universe
            select event.id, symbol from unnest(universe) as choice(symbol);
    end if;
    insert into gvi_competition_private.publications(event_id, published_by, config)
        values (event.id, owner_id, p_config);
    return jsonb_build_object('event_id', event.id);
exception
    when invalid_text_representation or invalid_datetime_format or datetime_field_overflow
        or numeric_value_out_of_range or integrity_constraint_violation then
        raise exception using errcode = '22023', message = '賽事設定不完整或不符合數值、時間與名單規則';
end;
$$;

create function public.gvi_can_publish_competition()
returns boolean language sql stable security invoker set search_path = ''
as $$ select gvi_competition_private.can_publish(); $$;

create function public.gvi_publish_competition(p_event uuid, p_config jsonb)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_competition_private.publish_event(p_event, p_config); $$;

revoke execute on function gvi_competition_private.is_super_admin(uuid),gvi_competition_private.can_publish(),
    gvi_competition_private.publish_event(uuid, jsonb),
    public.gvi_can_publish_competition(), public.gvi_publish_competition(uuid, jsonb)
    from public, anon, authenticated, service_role;

commit;
