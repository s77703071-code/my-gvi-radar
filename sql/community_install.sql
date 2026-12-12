begin;

create schema gvi_community_private;
revoke all on schema gvi_community_private from public,anon,authenticated,service_role;

create table gvi_community_private.aliases (
    user_id uuid primary key,
    display_name text not null unique default ('會員-' || left(replace(gen_random_uuid()::text,'-',''),16))
);
create table gvi_community_private.posts (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references gvi_community_private.aliases(user_id),
    event_id uuid references gvi_competition_private.events(id),
    parent_id uuid references gvi_community_private.posts(id),
    operation_id uuid not null,
    title text,
    body text not null check (char_length(btrim(body)) between 1 and 4000),
    state text not null default 'visible' check (state in ('visible','hidden','withdrawn')),
    posted_at timestamptz not null default clock_timestamp(),
    unique(user_id,operation_id),
    check ((parent_id is null and title is not null and char_length(btrim(title)) between 1 and 160)
        or (parent_id is not null and title is null))
);
create index community_threads on gvi_community_private.posts(event_id,posted_at desc,id) where parent_id is null;
create index community_replies on gvi_community_private.posts(parent_id,posted_at,id) where parent_id is not null;

create table gvi_community_private.post_audit (
    post_id uuid not null references gvi_community_private.posts(id),
    operator_id uuid not null,
    operation_id uuid not null,
    before_state text not null,
    after_state text not null,
    reason text not null,
    checked_at timestamptz not null default clock_timestamp(),
    primary key(operator_id,operation_id)
);

create table gvi_community_private.announcements (
    id uuid primary key,
    event_id uuid references gvi_competition_private.events(id),
    published_by uuid not null,
    title text not null check (char_length(btrim(title)) between 1 and 160),
    body text not null check (char_length(btrim(body)) between 1 and 8000),
    rule_version text not null check (char_length(btrim(rule_version)) between 1 and 80),
    kind text not null default 'general' check (kind in ('general','maintenance')),
    published_at timestamptz not null default clock_timestamp(),
    visible_from timestamptz not null default clock_timestamp(),
    expires_at timestamptz,
    check (kind <> 'maintenance' or (event_id is null and expires_at is not null)),
    check (isfinite(visible_from)),
    check (expires_at is null or (isfinite(expires_at) and expires_at > greatest(published_at,visible_from)))
);
create index community_announcements_by_visibility on gvi_community_private.announcements(visible_from desc,id);
create table gvi_community_private.read_marks (
    user_id uuid not null,
    announcement_id uuid not null references gvi_community_private.announcements(id),
    read_at timestamptz not null default clock_timestamp(),
    primary key(user_id,announcement_id)
);

alter table gvi_community_private.aliases enable row level security;
alter table gvi_community_private.posts enable row level security;
alter table gvi_community_private.post_audit enable row level security;
alter table gvi_community_private.announcements enable row level security;
alter table gvi_community_private.read_marks enable row level security;
revoke all on all tables in schema gvi_community_private from public,anon,authenticated,service_role;

create function gvi_community_private.own_event(p_owner uuid,p_event uuid)
returns boolean language sql stable security invoker set search_path = ''
as $$
    select p_event is null or exists (
        select 1 from gvi_competition_private.entrants where event_id=p_event and user_id=p_owner
    );
$$;

create function gvi_community_private.read_board(p_event uuid,p_parent uuid)
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare moderator boolean := gvi_competition_private.can_publish()
    and gvi_platform_access_private.verified_mfa(owner_id);
declare archived boolean := false;
begin
    perform gvi_platform_access_private.require_access('community',owner_id);
    if p_event is not null then
        select discussion_archive_at <= statement_timestamp() into archived
            from gvi_competition_private.events where id=p_event;
        if not found or (not moderator and not gvi_community_private.own_event(owner_id,p_event)) then
            raise exception using errcode='42501',message='此討論區僅供本場參賽者';
        end if;
        if archived and not moderator then
            return jsonb_build_object('archived',true,'posts','[]'::jsonb);
        end if;
    end if;
    if p_parent is not null and not exists(
        select 1 from gvi_community_private.posts where id=p_parent and parent_id is null
            and event_id is not distinct from p_event and (state='visible' or moderator)
    ) then
        raise exception using errcode='42501',message='查無可將回覆列出的討論串';
    end if;
    return jsonb_build_object('archived',coalesce(archived,false),'can_moderate',moderator,
        'posts',(select coalesce(jsonb_agg(jsonb_build_object(
            'id',p.id,'title',p.title,'body',p.body,'author',a.display_name,
            'mine',p.user_id=owner_id,'posted_at',p.posted_at,'state',p.state
        ) order by p.posted_at desc,p.id),'[]')
        from (select * from gvi_community_private.posts
            where event_id is not distinct from p_event and parent_id is not distinct from p_parent
                and (state='visible' or moderator) order by posted_at desc,id limit 50) p
        join gvi_community_private.aliases a on a.user_id=p.user_id));
end;
$$;

create function gvi_community_private.write_post(p_event uuid,p_parent uuid,p_operation uuid,p_title text,p_body text)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare prior gvi_community_private.posts;
declare event_record gvi_competition_private.events;
declare clean_title text := nullif(btrim(p_title),'');
declare clean_body text := btrim(p_body);
begin
    perform gvi_platform_access_private.require_access('community',owner_id);
    if p_operation is null or char_length(coalesce(clean_body,'')) not between 1 and 4000
        or (p_parent is null and char_length(coalesce(clean_title,'')) not between 1 and 160)
        or (p_parent is not null and clean_title is not null) then
        raise exception using errcode='22023',message='標題、正文或討論識別格式無效';
    end if;
    insert into gvi_community_private.aliases(user_id) values(owner_id) on conflict(user_id) do nothing;
    perform 1 from gvi_community_private.aliases where user_id=owner_id for update;
    select * into prior from gvi_community_private.posts where user_id=owner_id and operation_id=p_operation;
    if found then
        if (prior.event_id,prior.parent_id,prior.title,prior.body)
            is distinct from (p_event,p_parent,clean_title,clean_body) then
            raise exception using errcode='22023',message='討論識別已對應另一則內容';
        end if;
        return jsonb_build_object('id',prior.id,'posted_at',prior.posted_at);
    end if;
    if p_event is not null then
        select * into event_record from gvi_competition_private.events where id=p_event for share;
        if not found or not gvi_community_private.own_event(owner_id,p_event)
            or event_record.state='cancelled'
            or (event_record.discussion_archive_at is not null and event_record.discussion_archive_at<=clock_timestamp()) then
            raise exception using errcode='42501',message='此討論區不可發文';
        end if;
    end if;
    if p_parent is not null and not exists (
        select 1 from gvi_community_private.posts where id=p_parent and parent_id is null and state='visible'
            and event_id is not distinct from p_event for share
    ) then
        raise exception using errcode='22023',message='討論串不可回覆';
    end if;
    insert into gvi_community_private.posts(user_id,event_id,parent_id,operation_id,title,body)
        values(owner_id,p_event,p_parent,p_operation,clean_title,clean_body) returning * into prior;
    return jsonb_build_object('id',prior.id,'posted_at',prior.posted_at);
end;
$$;

create function gvi_community_private.change_post(p_post uuid,p_operation uuid,p_state text,p_reason text)
returns text language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare moderator boolean := gvi_competition_private.can_publish()
    and gvi_platform_access_private.verified_mfa(owner_id);
declare post gvi_community_private.posts;
declare history gvi_community_private.post_audit;
begin
    perform gvi_platform_access_private.require_access('community',owner_id);
    if p_operation is null or char_length(btrim(coalesce(p_reason,''))) not between 1 and 500 then
        raise exception using errcode='22023',message='請提供操作識別與原因';
    end if;
    perform pg_advisory_xact_lock(hashtextextended(owner_id::text||':post:'||p_operation::text,0));
    select * into history from gvi_community_private.post_audit where operator_id=owner_id and operation_id=p_operation;
    if found then
        if (history.post_id,history.after_state,history.reason) is distinct from (p_post,p_state,btrim(p_reason)) then
            raise exception using errcode='22023',message='該識別已對應其他管理操作';
        end if;
        return history.after_state;
    end if;
    select * into post from gvi_community_private.posts where id=p_post for update;
    if not found or p_state is null or not ((post.user_id=owner_id and p_state='withdrawn')
        or (moderator and p_state in ('visible','hidden'))) then
        raise exception using errcode='42501',message='無權操作此討論內容';
    end if;
    if post.state='withdrawn' and p_state <> 'withdrawn' then
        raise exception using errcode='22023',message='已撤回內容不再公開';
    end if;
    if post.state <> p_state then
        update gvi_community_private.posts set state=p_state where id=p_post;
    end if;
    insert into gvi_community_private.post_audit values(p_post,owner_id,p_operation,post.state,p_state,btrim(p_reason));
    return p_state;
end;
$$;

create function gvi_community_private.publish_announcement(
    p_id uuid,p_event uuid,p_title text,p_body text,p_version text,p_expires timestamptz,
    p_kind text,p_visible_from timestamptz
)
returns uuid language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare notice gvi_community_private.announcements;
declare recorded_at timestamptz;
begin
    perform gvi_platform_access_private.require_access('community',owner_id);
    if not gvi_competition_private.can_publish() or not gvi_platform_access_private.verified_mfa(owner_id) then
        raise exception using errcode='42501',message='無權發布公告';
    end if;
    if p_id is null or char_length(btrim(coalesce(p_title,''))) not between 1 and 160
        or char_length(btrim(coalesce(p_body,''))) not between 1 and 8000
        or char_length(btrim(coalesce(p_version,''))) not between 1 and 80
        or coalesce(p_kind,'') not in ('general','maintenance')
        or (p_kind='maintenance' and (p_event is not null or p_expires is null)) then
        raise exception using errcode='22023',message='請填寫公告標題、內文與版本';
    end if;
    perform pg_advisory_xact_lock(hashtextextended('bulletin:'||p_id::text,0));
    select * into notice from gvi_community_private.announcements where id=p_id;
    if found then
        if (notice.published_by,notice.event_id,notice.title,notice.body,notice.rule_version,notice.expires_at,
            notice.kind,notice.visible_from)
            is distinct from (owner_id,p_event,btrim(p_title),btrim(p_body),btrim(p_version),p_expires,
                              p_kind,coalesce(p_visible_from,notice.published_at)) then
            raise exception using errcode='22023',message='該識別已對應其他公告';
        end if;
        return notice.id;
    end if;
    recorded_at := clock_timestamp();
    if (p_visible_from is not null and not isfinite(p_visible_from))
        or (p_expires is not null and (not isfinite(p_expires) or
            p_expires <= greatest(recorded_at,p_visible_from))) then
        raise exception using errcode='22023',message='到期時間須晚於發布時間';
    end if;
    insert into gvi_community_private.announcements(
        id,event_id,published_by,title,body,rule_version,expires_at,kind,published_at,visible_from)
        values(p_id,p_event,owner_id,btrim(p_title),btrim(p_body),btrim(p_version),p_expires,
               p_kind,recorded_at,coalesce(p_visible_from,recorded_at));
    return p_id;
end;
$$;

create function gvi_community_private.visible_announcements(p_owner uuid)
returns setof gvi_community_private.announcements
language sql stable security invoker set search_path=''
as $$
    select a.* from gvi_community_private.announcements a
    where a.visible_from <= statement_timestamp()
        and (a.expires_at is null or a.expires_at > statement_timestamp())
        and gvi_community_private.own_event(p_owner,a.event_id);
$$;

create function gvi_community_private.read_announcements()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('community',owner_id);
    return (select coalesce(jsonb_agg(jsonb_build_object(
        'id',q.id,'event_id',q.event_id,'title',q.title,'body',q.body,'rule_version',q.rule_version,
        'kind',q.kind,'published_at',q.visible_from,'expires_at',q.expires_at,'read_at',m.read_at
    ) order by q.visible_from desc,q.id),'[]')
    from (select * from gvi_community_private.visible_announcements(owner_id) a
        order by a.visible_from desc,a.id limit 50) q
    left join gvi_community_private.read_marks m on m.announcement_id=q.id and m.user_id=owner_id);
end;
$$;

create function gvi_community_private.mark_read(p_notice uuid)
returns boolean language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('community',owner_id);
    if not exists(select 1 from gvi_community_private.visible_announcements(owner_id) where id=p_notice) then
        raise exception using errcode='42501',message='不存在可讀的公告';
    end if;
    insert into gvi_community_private.read_marks(user_id,announcement_id) values(owner_id,p_notice) on conflict do nothing;
    return true;
end;
$$;

create function public.gvi_community_board(p_event uuid,p_parent uuid)
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_community_private.read_board(p_event,p_parent); $$;

create function public.gvi_community_post(p_event uuid,p_parent uuid,p_operation uuid,p_title text,p_body text)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_community_private.write_post(p_event,p_parent,p_operation,p_title,p_body); $$;

create function public.gvi_community_change_post(p_post uuid,p_operation uuid,p_state text,p_reason text)
returns text language sql security invoker set search_path = ''
as $$ select gvi_community_private.change_post(p_post,p_operation,p_state,p_reason); $$;

create function public.gvi_community_publish_notice(
    p_id uuid,p_event uuid,p_title text,p_body text,p_version text,p_expires timestamptz,
    p_kind text default 'general',p_visible_from timestamptz default null
)
returns uuid language sql security invoker set search_path = ''
as $$ select gvi_community_private.publish_announcement(p_id,p_event,p_title,p_body,p_version,p_expires,p_kind,p_visible_from); $$;

create function public.gvi_community_announcements()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_community_private.read_announcements(); $$;

create function public.gvi_community_mark_read(p_notice uuid)
returns boolean language sql security invoker set search_path = ''
as $$ select gvi_community_private.mark_read(p_notice); $$;

revoke execute on all functions in schema gvi_community_private from public,anon,authenticated,service_role;
revoke execute on function public.gvi_community_board(uuid,uuid),
    public.gvi_community_post(uuid,uuid,uuid,text,text),
    public.gvi_community_change_post(uuid,uuid,text,text),
    public.gvi_community_publish_notice(uuid,uuid,text,text,text,timestamptz,text,timestamptz),
    public.gvi_community_announcements(),public.gvi_community_mark_read(uuid)
    from public,anon,authenticated,service_role;

commit;
