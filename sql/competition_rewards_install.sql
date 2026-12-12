begin;

alter table gvi_competition_private.settings add column rewards_background_enabled boolean not null default false;

create table gvi_competition_private.reward_batches (
    event_id uuid primary key references gvi_competition_private.settlements(event_id),
    issued_by uuid not null,
    issued_count integer not null,
    policy jsonb not null,
    rule_version text not null,
    issued_at timestamptz not null default clock_timestamp()
);
alter table gvi_competition_private.reward_batches enable row level security;
revoke all on gvi_competition_private.reward_batches from public, anon, authenticated, service_role;

create function gvi_competition_private.valid_reward_policy(p_policy jsonb)
returns boolean language plpgsql stable security invoker set search_path = ''
as $$
declare rank_entry jsonb;
declare entry jsonb;
declare award_kind text;
declare value numeric;
declare target uuid;
declare seen_ranks integer[] := '{}';
declare seen_benefits text[];
declare rank_number integer;
declare identity text;
begin
    if jsonb_typeof(p_policy) is distinct from 'array' or jsonb_array_length(p_policy) = 0 then
        return false;
    end if;
    for rank_entry in select item from jsonb_array_elements(p_policy) as items(item) loop
        if jsonb_typeof(rank_entry) <> 'object' or (rank_entry - array['rank','benefits']) <> '{}'
            or jsonb_typeof(rank_entry->'rank') is distinct from 'number'
            or jsonb_typeof(rank_entry->'benefits') is distinct from 'array'
            or jsonb_array_length(rank_entry->'benefits') = 0 then
            return false;
        end if;
        rank_number := (rank_entry->>'rank')::integer;
        if rank_number < 1 or rank_number = any(seen_ranks) then
            return false;
        end if;
        seen_ranks := array_append(seen_ranks, rank_number);
        seen_benefits := '{}';
        for entry in select item from jsonb_array_elements(rank_entry->'benefits') as items(item) loop
            if jsonb_typeof(entry) <> 'object' or (entry - array['kind','amount','event_id','expiry_days']) <> '{}'
                or jsonb_typeof(entry->'kind') is distinct from 'string'
                or jsonb_typeof(entry->'amount') is distinct from 'number' then
                return false;
            end if;
            award_kind := entry->>'kind';
            value := (entry->>'amount')::numeric;
            target := (entry->>'event_id')::uuid;
            if award_kind not in ('points','membership_days','ai_credits','research_credits','paper_capital','event_access')
                or value <= 0 or value >= 10000000000000000 or value <> round(value, 2)
                or (award_kind <> 'paper_capital' and value <> trunc(value))
                or (award_kind = 'event_access' and (value <> 1 or target is null or not exists (
                    select 1 from gvi_competition_private.events where id = target
                ))) or (award_kind <> 'event_access' and target is not null)
                or (entry ? 'expiry_days' and (award_kind <> 'points'
                    or jsonb_typeof(entry->'expiry_days') is distinct from 'number'
                    or (entry->>'expiry_days')::integer <= 0)) then
                return false;
            end if;
            identity := award_kind || ':' || coalesce(target::text, '');
            if identity = any(seen_benefits) then
                return false;
            end if;
            seen_benefits := array_append(seen_benefits, identity);
        end loop;
    end loop;
    return true;
exception when data_exception then
    return false;
end;
$$;

create function gvi_competition_private.deliver_competition_rewards(p_event uuid,p_approved_by uuid)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare settled gvi_competition_private.settlements;
declare existing gvi_competition_private.reward_batches;
declare policy jsonb;
declare recipient record;
declare benefits jsonb;
declare award jsonb;
declare issued integer := 0;
begin
    if not gvi_competition_private.is_super_admin(p_approved_by) then
        raise exception using errcode = '42501', message = '只有 Super Admin 可以執行已定案的競賽獎勵';
    end if;
    select * into settled from gvi_competition_private.settlements where event_id = p_event for update;
    if not found then
        raise exception using errcode = '22023', message = '須先完成競賽結算';
    end if;
    select * into existing from gvi_competition_private.reward_batches where event_id = p_event;
    if found then
        return jsonb_build_object('issued_count', existing.issued_count, 'issued_at', existing.issued_at);
    end if;
    select p.config->'reward_policy' into policy from gvi_competition_private.publications p where p.event_id = p_event;
    if not gvi_competition_private.valid_reward_policy(policy) then
        raise exception using errcode = '22023', message = '此場未鎖定可執行的競賽獎勵規則';
    end if;

    for recipient in
        select e.user_id, e.team_id, (r.item->>'rank')::integer as rank
        from jsonb_array_elements(settled.ranks) as r(item)
        join gvi_competition_private.entrants e on e.event_id = p_event
            and e.team_id = (r.item->>'team_id')::uuid and e.qualified
        join auth.users u on u.id = e.user_id
        order by e.user_id
    loop
        select rank_entry->'benefits' into benefits
            from jsonb_array_elements(policy) rank_entry where (rank_entry->>'rank')::integer = recipient.rank;
        for award in select item from jsonb_array_elements(benefits) as records(item) loop
            perform gvi_member_private.deliver_benefit(
                recipient.user_id, award->>'kind', (award->>'amount')::numeric, (award->>'event_id')::uuid,
                (award->>'expiry_days')::integer, 'competition', p_event, settled.rule_version,
                jsonb_build_object('rank',recipient.rank,'team_id',recipient.team_id)
            );
            issued := issued + 1;
        end loop;
    end loop;
    insert into gvi_competition_private.reward_batches(event_id, issued_by, issued_count, policy, rule_version)
        values (p_event, p_approved_by, issued, policy, settled.rule_version) returning * into existing;
    return jsonb_build_object('issued_count', existing.issued_count, 'issued_at', existing.issued_at);
end;
$$;

create function gvi_competition_private.issue_competition_rewards(p_event uuid)
returns jsonb language sql security definer set search_path=''
as $$ select gvi_competition_private.deliver_competition_rewards(p_event,gvi_simulation_private.verified_owner()); $$;

create function gvi_competition_private.reward_status(p_event uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
begin
    perform gvi_simulation_private.verified_owner();
    return coalesce((select jsonb_build_object('status','issued','issued_count', b.issued_count,'issued_at',b.issued_at)
        from gvi_competition_private.reward_batches b where b.event_id = p_event),
        (select jsonb_build_object('status','available') from gvi_competition_private.publications p
         where p.event_id = p_event and p.config ? 'reward_policy'
         and exists (select 1 from gvi_competition_private.settlements s where s.event_id = p_event)),
        '{"status":"unavailable"}');
end;
$$;

create function public.gvi_issue_competition_rewards(p_event uuid)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_competition_private.issue_competition_rewards(p_event); $$;

create function public.gvi_competition_reward_status(p_event uuid)
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_competition_private.reward_status(p_event); $$;

revoke execute on function gvi_competition_private.valid_reward_policy(jsonb),
    gvi_competition_private.deliver_competition_rewards(uuid,uuid),
    gvi_competition_private.issue_competition_rewards(uuid), gvi_competition_private.reward_status(uuid),
    public.gvi_issue_competition_rewards(uuid), public.gvi_competition_reward_status(uuid)
    from public, anon, authenticated, service_role;

commit;
