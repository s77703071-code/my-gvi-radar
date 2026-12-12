begin;

create function gvi_community_private.export_own_participation(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb
language plpgsql stable security definer
set search_path = ''
as $$
declare
    owner_id uuid := gvi_simulation_private.verified_owner();
    page_size constant integer := 100;
    alias_name text;
    records jsonb;
begin
    if p_section is null or p_section not in ('community', 'notifications')
        or p_page is null or p_page not between 1 and 10000
        or p_from is null or p_before is null or not isfinite(p_from) or not isfinite(p_before)
        or p_before <= p_from or p_before - p_from > interval '370 days' then
        raise invalid_parameter_value;
    end if;
    perform gvi_platform_access_private.require_access(p_section, owner_id);
    if p_section = 'community' then
        select a.display_name into alias_name
        from gvi_community_private.aliases a where a.user_id = owner_id;
    end if;

    with items (occurred_at, record_type, record_key, detail) as (
        select p.posted_at, 'post', p.id::text, jsonb_build_object(
            'id', p.id, 'event_id', p.event_id, 'parent_id', p.parent_id, 'operation_id', p.operation_id,
            'title', p.title, 'body', p.body, 'state_at_export', p.state)
        from gvi_community_private.posts p
        where p_section = 'community' and p.user_id = owner_id
            and p.posted_at >= p_from and p.posted_at < p_before
        union all
        select a.checked_at, 'post_state', a.operator_id::text || '/' || a.operation_id::text, jsonb_build_object(
            'post_id', p.id, 'before_state', a.before_state, 'after_state', a.after_state)
        from gvi_community_private.posts p
        join gvi_community_private.post_audit a on a.post_id = p.id
        where p_section = 'community' and p.user_id = owner_id
            and a.checked_at >= p_from and a.checked_at < p_before
        union all
        select a.published_at, 'announcement', a.id::text, jsonb_build_object(
            'id', a.id, 'event_id', a.event_id, 'title', a.title, 'body', a.body, 'kind', a.kind,
            'rule_version', a.rule_version, 'visible_from', a.visible_from, 'expires_at', a.expires_at)
        from gvi_community_private.announcements a
        where p_section = 'community' and a.published_by = owner_id
            and a.published_at >= p_from and a.published_at < p_before
        union all
        select r.read_at, 'announcement_read', r.announcement_id::text,
            jsonb_build_object('announcement_id', r.announcement_id)
        from gvi_community_private.read_marks r
        where p_section = 'notifications' and r.user_id = owner_id
            and r.read_at >= p_from and r.read_at < p_before
        union all
        select r.read_at, 'notification_read', r.event_key, jsonb_build_object('event_key', r.event_key)
        from gvi_notification_private.receipts r
        where p_section = 'notifications' and r.user_id = owner_id
            and r.read_at >= p_from and r.read_at < p_before
    ), requested as (
        select occurred_at, record_type, record_key, detail from items
        order by occurred_at, record_type, record_key
        offset (p_page - 1) * page_size limit page_size + 1
    )
    select coalesce(jsonb_agg(jsonb_build_object(
        'occurred_at', occurred_at, 'type', record_type, 'record', detail
    ) order by occurred_at, record_type, record_key), '[]'::jsonb)
    into records from requested;

    return jsonb_build_object(
        'account_id', owner_id, 'section', p_section, 'from', p_from, 'before', p_before,
        'page', p_page, 'read_at', statement_timestamp(), 'community_alias', alias_name,
        'has_next', jsonb_array_length(records) > page_size, 'records', records - page_size);
end;
$$;

create function public.gvi_export_own_community_activity(
    p_section text, p_from timestamptz, p_before timestamptz, p_page integer
)
returns jsonb
language sql stable security invoker
set search_path = ''
as $$
    select gvi_community_private.export_own_participation(p_section, p_from, p_before, p_page);
$$;

revoke all on function
    public.gvi_export_own_community_activity(text, timestamptz, timestamptz, integer),
    gvi_community_private.export_own_participation(text, timestamptz, timestamptz, integer)
from public, anon, authenticated, service_role;

commit;
