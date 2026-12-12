begin;

create table gvi_competition_private.short_policies (
    event_id uuid primary key references gvi_competition_private.publications(event_id),
    policy jsonb not null check (jsonb_typeof(policy) = 'object'),
    recorded_at timestamptz not null default clock_timestamp()
);
alter table gvi_competition_private.short_policies enable row level security;
revoke all on gvi_competition_private.short_policies from public, anon, authenticated, service_role;

create function gvi_competition_private.valid_short_policy(p_policy jsonb, p_config jsonb)
returns boolean language plpgsql immutable security invoker set search_path = ''
as $$
declare field text;
declare requested jsonb;
declare code text;
declare assets jsonb := p_config->'trade_rules';
begin
    if jsonb_typeof(p_policy) is distinct from 'object' or p_config->>'kind' is distinct from 'trading'
        or not (p_policy ?& array['version','symbols','initial_margin_pct','maintenance_margin_pct',
                                  'max_exposure_pct','stop_loss_pct','max_annual_borrow_pct'])
        or (p_policy - array['version','symbols','initial_margin_pct','maintenance_margin_pct',
                             'max_exposure_pct','stop_loss_pct','max_annual_borrow_pct']) <> '{}'
        or p_policy->>'version' is distinct from 'twse-close-borrow-v1'
        or jsonb_typeof(p_policy->'symbols') is distinct from 'array'
        or jsonb_typeof(assets) is distinct from 'array' then
        return false;
    end if;
    if jsonb_array_length(p_policy->'symbols') = 0
        or jsonb_array_length(p_policy->'symbols') > jsonb_array_length(assets) then
        return false;
    end if;
    foreach field in array array['initial_margin_pct','maintenance_margin_pct','max_exposure_pct',
                                 'stop_loss_pct','max_annual_borrow_pct'] loop
        if jsonb_typeof(p_policy->field) is distinct from 'number'
            or (p_policy->>field) !~ '^(0|[1-9][0-9]{0,2})(\.[0-9]{1,6})?$' then
            return false;
        end if;
    end loop;
    if (p_policy->>'maintenance_margin_pct')::numeric <= 0
        or (p_policy->>'maintenance_margin_pct')::numeric > (p_policy->>'initial_margin_pct')::numeric
        or (p_policy->>'initial_margin_pct')::numeric > 100
        or (p_policy->>'max_exposure_pct')::numeric not between 0.000001 and 500
        or (p_policy->>'stop_loss_pct')::numeric not between 0.000001 and 100
        or (p_policy->>'max_annual_borrow_pct')::numeric >= 100 then
        return false;
    end if;
    if (select count(distinct item) from jsonb_array_elements(p_policy->'symbols') item)
        <> jsonb_array_length(p_policy->'symbols') then
        return false;
    end if;
    for requested in select value from jsonb_array_elements(p_policy->'symbols') loop
        if jsonb_typeof(requested) <> 'string' then
            return false;
        end if;
        code := requested #>> '{}';
        if code !~ '^[1-9][0-9]{3}\.TW$' or not exists (
            select 1 from jsonb_array_elements(assets) asset
            where asset->>'symbol' = code
                and jsonb_typeof(asset->'max_order_shares') = 'number'
                and jsonb_typeof(asset->'max_position_shares') = 'number'
                and asset->'max_order_shares' >= '1000'::jsonb
                and asset->'max_position_shares' >= '1000'::jsonb
        ) then
            return false;
        end if;
    end loop;
    return true;
end;
$$;

create function gvi_competition_private.publish_with_short_policy(p_event uuid, p_config jsonb, p_policy jsonb)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare existing jsonb;
declare result jsonb;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if not gvi_competition_private.is_super_admin(owner_id)
        or not has_function_privilege('authenticated','public.gvi_publish_competition(uuid,jsonb)','EXECUTE') then
        raise exception using errcode='42501',message='只有 Super Admin 可以鎖定賽事做空規則';
    end if;
    if p_event is null or not gvi_competition_private.valid_short_policy(p_policy,p_config) then
        raise exception using errcode='22023',message='做空標的或賽規設定無效';
    end if;
    perform pg_advisory_xact_lock(hashtextextended(p_event::text,0));
    select policy into existing from gvi_competition_private.short_policies where event_id=p_event;
    if found then
        if existing is distinct from p_policy then
            raise exception using errcode='22023',message='競賽做空規則已鎖定';
        end if;
        return gvi_competition_private.publish_event(p_event,p_config);
    end if;
    if exists(select 1 from gvi_competition_private.publications where event_id=p_event) then
        raise exception using errcode='22023',message='已發布的賽事不能追加做空規則';
    end if;
    result := gvi_competition_private.publish_event(p_event,p_config);
    insert into gvi_competition_private.short_policies(event_id,policy) values (p_event,p_policy);
    return result;
end;
$$;

create function public.gvi_publish_competition_with_short_policy(p_event uuid, p_config jsonb, p_policy jsonb)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_competition_private.publish_with_short_policy(p_event,p_config,p_policy); $$;

revoke all on function gvi_competition_private.valid_short_policy(jsonb,jsonb),
    gvi_competition_private.publish_with_short_policy(uuid,jsonb,jsonb),
    public.gvi_publish_competition_with_short_policy(uuid,jsonb,jsonb) from public, anon, authenticated, service_role;
commit;
