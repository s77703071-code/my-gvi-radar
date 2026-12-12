begin;

-- Operator-only audit. No account, team, entrant, symbol or free-text fields
-- are copied, and the table does not identify which account was erased.
create table gvi_account_private.retained_competition_audit (
    event_id uuid primary key references gvi_competition_private.events(id),
    kind text not null check (kind in ('trading','stock_pick')),
    result text not null check (result in ('cancelled','settled')),
    entrants integer not null check (entrants >= 0),
    ranked_teams integer not null check (ranked_teams >= 0),
    scored_entries integer not null check (scored_entries >= 0 and scored_entries <= entrants),
    issued_count integer not null check (issued_count >= 0),
    rule_fingerprint text not null check (rule_fingerprint ~ '^[a-f0-9]{64}$')
);
create table gvi_account_private.retained_reward_totals (
    event_id uuid not null references gvi_account_private.retained_competition_audit(event_id),
    kind text not null check (kind in (
        'points','membership_days','ai_credits','research_credits','paper_capital','event_access'
    )),
    grants integer not null check (grants > 0),
    units numeric not null check (units > 0 and units < 'Infinity'::numeric),
    primary key (event_id, kind)
);
alter table gvi_account_private.retained_competition_audit enable row level security;
alter table gvi_account_private.retained_reward_totals enable row level security;
revoke all on gvi_account_private.retained_competition_audit, gvi_account_private.retained_reward_totals
from public, anon, authenticated, service_role;

create function gvi_account_private.seal_competition_audit(p_event uuid)
returns text
language plpgsql security invoker
set search_path = ''
as $$
declare
    source gvi_competition_private.events;
    settlement gvi_competition_private.settlements;
    reward gvi_competition_private.reward_batches;
    totals integer;
    entries integer;
    ranked integer := 0;
    scored integer := 0;
    competition_state text;
    fingerprint text;
begin
    select e.* into source from gvi_competition_private.events e where e.id = p_event for update;
    if not found or source.state not in ('ended','cancelled') then
        raise invalid_parameter_value using message = 'Competition has no final outcome';
    end if;
    select a.rule_fingerprint into fingerprint
    from gvi_account_private.retained_competition_audit a where a.event_id = p_event;
    if found then
        return fingerprint;
    end if;

    if source.state = 'cancelled' then
        competition_state := 'cancelled';
        entries := (source.cancellation_counts->>'entrants')::integer;
    else
        competition_state := 'settled';
        select s.* into settlement from gvi_competition_private.settlements s
        where s.event_id = p_event for update;
        if not found then
            raise invalid_parameter_value using message = 'Competition must be settled before preserving audit';
        end if;
        if not gvi_competition_private.valid_scoring_policy(
            settlement.policy, source.kind, source.starts_at, source.ends_at
        ) then
            raise invalid_parameter_value using message = 'Competition scoring rules cannot be verified';
        end if;
        entries := jsonb_array_length(settlement.entrant_evidence);
        ranked := jsonb_array_length(settlement.ranks);
        select count(*) into scored from jsonb_array_elements(settlement.entrant_evidence) item
        where item->>'status' = 'scored';

        select b.* into reward from gvi_competition_private.reward_batches b where b.event_id = p_event;
        if not found and exists (
            select 1 from gvi_competition_private.publications p where p.event_id = p_event
            and p.config ? 'reward_policy'
        ) then
            raise invalid_parameter_value using message = 'Competition rewards are still pending';
        end if;
    end if;

    select count(*) into totals from gvi_member_private.benefit_grants
    where source_kind = 'competition' and source_id = p_event;
    if reward.event_id is not null and not gvi_competition_private.valid_reward_policy(reward.policy) then
        raise invalid_parameter_value using message = 'Competition reward rules cannot be verified';
    end if;
    if totals <> coalesce(reward.issued_count, 0) then
        raise invalid_parameter_value using message = 'Competition reward counts do not reconcile';
    end if;

    fingerprint := encode(sha256(convert_to(jsonb_build_object(
        'min_entrants', source.min_entrants, 'min_humans', source.min_humans,
        'min_teams', source.min_teams, 'team_size', source.team_size,
        'scoring', settlement.policy, 'rewards', reward.policy
    )::text, 'UTF8')), 'hex');

    insert into gvi_account_private.retained_competition_audit
    values (p_event, source.kind, competition_state, entries, ranked, scored, totals, fingerprint);

    insert into gvi_account_private.retained_reward_totals
    select p_event, g.kind, count(*), sum(g.amount)
    from gvi_member_private.benefit_grants g
    where g.source_kind = 'competition' and g.source_id = p_event
    group by g.kind;
    return fingerprint;
end;
$$;

create function gvi_account_private.inspect_deletion_request(p_owner uuid, p_request uuid)
returns jsonb
language plpgsql stable security invoker
set search_path = ''
as $$
declare
    user_state auth.users;
    unsealed jsonb;
begin
    select u.* into user_state from auth.users u where u.id = p_owner;
    if not found or user_state.deleted_at is not null or not exists (
        select 1 from gvi_account_private.deletion_requests r
        where r.user_id = p_owner and r.request_id = p_request and r.state = 'pending'
    ) then
        return jsonb_build_object('status','no_pending_request');
    end if;
    if gvi_competition_private.is_super_admin(p_owner) then
        return jsonb_build_object('status','admin_handover_required');
    end if;
    if user_state.banned_until is null or user_state.banned_until <= statement_timestamp()
        or not exists (
            select 1 from gvi_account_private.reauthentication r
            join gvi_account_private.deletion_requests request
              on request.user_id = r.user_id and request.request_id = p_request
            where r.user_id = p_owner and r.required_after >= request.requested_at
        ) then
        return jsonb_build_object('status','suspend_and_record_session_cutoff');
    end if;

    with associated as (
        select event_id from gvi_competition_private.entrants where user_id = p_owner
        union
        select event_id from gvi_competition_private.roster_events where user_id = p_owner
        union
        select event_id from gvi_competition_private.notifications where user_id = p_owner
        union
        select competition_id from gvi_simulation_private.accounts
        where user_id = p_owner and venue = 'competition'
        union
        select source_id from gvi_member_private.benefit_grants
        where user_id = p_owner and source_kind = 'competition'
    )
    select coalesce(jsonb_agg(owned.event_id order by owned.event_id),'[]'::jsonb)
    into unsealed
    from associated owned
    where not exists (select 1 from gvi_account_private.retained_competition_audit a
        where a.event_id = owned.event_id);
    if jsonb_array_length(unsealed) > 0 then
        return jsonb_build_object('status','competition_audit_required','events',unsealed);
    end if;
    return jsonb_build_object('status','eligible_for_data_review');
end;
$$;

revoke all on function gvi_account_private.seal_competition_audit(uuid),
    gvi_account_private.inspect_deletion_request(uuid,uuid) from public, anon, authenticated, service_role;

commit;
