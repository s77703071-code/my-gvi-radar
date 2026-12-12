begin;

create function gvi_member_private.export_own_records(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb
language plpgsql stable security definer
set search_path = ''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    page_size constant integer := 100;
    records jsonb;
    current_membership jsonb;
begin
    if p_section is null or p_section not in ('benefits', 'store', 'education')
        or p_page is null or p_page not between 1 and 10000
        or p_from is null or p_before is null or not isfinite(p_from) or not isfinite(p_before)
        or p_before <= p_from or p_before - p_from > interval '370 days' then
        raise invalid_parameter_value;
    end if;

    if p_section = 'store' then
        perform gvi_platform_access_private.require_access('member_store', owner_id);
    elsif p_section = 'education' then
        perform gvi_platform_access_private.require_access('education', owner_id);
    else
        select jsonb_build_object('membership_until', m.membership_until)
        into current_membership
        from gvi_member_private.member_accounts m
        where m.user_id = owner_id;
    end if;

    with items (occurred_at, record_type, record_key, detail) as (
        select g.granted_at, 'grant', g.id::text, jsonb_build_object(
            'id', g.id, 'kind', g.kind, 'amount', g.amount::text, 'target_event', g.target_event,
            'expiry_days', g.expiry_days, 'source_kind', g.source_kind, 'source_id', g.source_id,
            'rule_version', g.rule_version)
        from gvi_member_private.benefit_grants g
        where p_section = 'benefits' and g.user_id = owner_id
            and g.granted_at >= p_from and g.granted_at < p_before
        union all
        select p.recorded_at, 'point_entry', p.id::text, jsonb_build_object(
            'id', p.id, 'grant_id', p.grant_id, 'operation_id', p.operation_id,
            'category', p.category, 'delta', p.delta::text, 'expires_at', p.expires_at)
        from gvi_member_private.points_ledger p
        where p_section = 'benefits' and p.user_id = owner_id
            and p.recorded_at >= p_from and p.recorded_at < p_before
        union all
        select debit.recorded_at, 'point_allocation', a.spend_id::text || '/' || a.lot_id::text,
            jsonb_build_object('spend_id', a.spend_id, 'lot_id', a.lot_id, 'units', a.units::text)
        from gvi_member_private.points_ledger debit
        join gvi_member_private.point_allocations a on a.spend_id = debit.id
        join gvi_member_private.points_ledger lot on lot.id = a.lot_id and lot.user_id = owner_id
        where p_section = 'benefits' and debit.user_id = owner_id
            and debit.recorded_at >= p_from and debit.recorded_at < p_before
        union all
        select g.granted_at, 'credit_entry', c.grant_id::text,
            jsonb_build_object('grant_id', c.grant_id, 'kind', c.kind, 'amount', c.amount::text)
        from gvi_member_private.benefit_grants g
        join gvi_member_private.credit_ledger c on c.grant_id = g.id and c.user_id = owner_id
        where p_section = 'benefits' and g.user_id = owner_id
            and g.granted_at >= p_from and g.granted_at < p_before
        union all
        select r.redeemed_at, 'redemption', r.id::text, jsonb_build_object(
            'id', r.id, 'program_id', r.program_id, 'operation_id', r.operation_id,
            'title', r.receipt->'title', 'kind', r.receipt->'kind', 'price_points', r.receipt->>'price_points',
            'rule_version', r.receipt->'rule_version')
        from gvi_member_private.store_redemptions r
        where p_section = 'store' and r.user_id = owner_id
            and r.redeemed_at >= p_from and r.redeemed_at < p_before
        union all
        select p.opened_at, 'lesson_progress', p.lesson_id::text, jsonb_build_object(
            'lesson_id', p.lesson_id, 'lesson_key', l.lesson_key, 'version', l.version,
            'title', l.title, 'completed_at', p.completed_at)
        from gvi_member_private.education_progress p
        join gvi_member_private.education_lessons l on l.id = p.lesson_id
        where p_section = 'education' and p.user_id = owner_id
            and p.opened_at >= p_from and p.opened_at < p_before
        union all
        select a.answered_at, 'lesson_attempt', a.operation_id::text, jsonb_build_object(
            'lesson_id', a.lesson_id, 'operation_id', a.operation_id, 'answer_index', a.answer_index,
            'correct', a.correct, 'points_earned', a.receipt->>'points_earned')
        from gvi_member_private.education_attempts a
        where p_section = 'education' and a.user_id = owner_id
            and a.answered_at >= p_from and a.answered_at < p_before
        union all
        select g.granted_at, 'lesson_reward', g.id::text,
            jsonb_build_object('lesson_key', c.lesson_key, 'grant_id', c.grant_id, 'points', g.amount::text)
        from gvi_member_private.education_reward_claims c
        join gvi_member_private.benefit_grants g on g.id = c.grant_id and g.user_id = owner_id
        where p_section = 'education' and c.user_id = owner_id
            and g.granted_at >= p_from and g.granted_at < p_before
    ), requested as (
        select occurred_at, record_type, record_key, detail
        from items
        order by occurred_at, record_type, record_key
        offset (p_page - 1) * page_size limit page_size + 1
    )
    select coalesce(jsonb_agg(jsonb_build_object(
        'occurred_at', occurred_at, 'type', record_type, 'record', detail
    ) order by occurred_at, record_type, record_key), '[]'::jsonb)
    into records
    from requested;

    return jsonb_build_object(
        'account_id', owner_id, 'section', p_section, 'from', p_from, 'before', p_before, 'page', p_page,
        'membership', current_membership, 'read_at', statement_timestamp(),
        'has_next', jsonb_array_length(records) > page_size, 'records', records - page_size
    );
end;
$$;

create function public.gvi_export_own_membership_records(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb
language sql stable security invoker
set search_path = ''
as $$
    select gvi_member_private.export_own_records(p_section, p_from, p_before, p_page);
$$;

revoke all on function
    public.gvi_export_own_membership_records(text, timestamptz, timestamptz, integer),
    gvi_member_private.export_own_records(text, timestamptz, timestamptz, integer)
from public, anon, authenticated, service_role;

commit;
