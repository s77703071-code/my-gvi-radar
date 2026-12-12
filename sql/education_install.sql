begin;

create table gvi_member_private.education_lessons (
    id uuid primary key default gen_random_uuid(),
    lesson_key text not null check (lesson_key ~ '^[a-z0-9_-]+$'),
    version text not null,
    position integer not null,
    title text not null,
    module_link text,
    content jsonb not null check (jsonb_typeof(content) = 'object'),
    prompt text not null,
    choices text[] not null check (cardinality(choices) >= 2 and array_position(choices,null) is null),
    answer_index integer not null,
    explanation text not null,
    published boolean not null default true,
    unique(lesson_key, version),
    check (answer_index between 0 and cardinality(choices)-1)
);
create unique index education_current_lesson on gvi_member_private.education_lessons(lesson_key) where published;

create table gvi_member_private.education_progress (
    user_id uuid not null,
    lesson_id uuid not null references gvi_member_private.education_lessons(id),
    opened_at timestamptz not null default clock_timestamp(),
    completed_at timestamptz,
    primary key(user_id, lesson_id)
);

create table gvi_member_private.education_attempts (
    user_id uuid not null,
    operation_id uuid not null,
    lesson_id uuid not null,
    answer_index integer not null,
    correct boolean not null,
    receipt jsonb not null,
    answered_at timestamptz not null default clock_timestamp(),
    primary key(user_id, operation_id),
    foreign key(user_id, lesson_id) references gvi_member_private.education_progress(user_id, lesson_id)
);

create table gvi_member_private.education_reward_rules (
    lesson_id uuid primary key references gvi_member_private.education_lessons(id),
    points integer not null check (points > 0),
    expiry_days integer check (expiry_days > 0),
    rule_version text not null,
    set_by uuid,
    set_at timestamptz not null default clock_timestamp()
);

create table gvi_member_private.education_reward_claims (
    user_id uuid not null,
    lesson_key text not null,
    grant_id uuid not null references gvi_member_private.benefit_grants(id),
    primary key(user_id, lesson_key)
);

alter table gvi_member_private.education_lessons enable row level security;
alter table gvi_member_private.education_progress enable row level security;
alter table gvi_member_private.education_attempts enable row level security;
alter table gvi_member_private.education_reward_rules enable row level security;
alter table gvi_member_private.education_reward_claims enable row level security;
revoke all on gvi_member_private.education_lessons, gvi_member_private.education_progress,
    gvi_member_private.education_attempts, gvi_member_private.education_reward_rules,
    gvi_member_private.education_reward_claims from public, anon, authenticated, service_role;

create function gvi_member_private.education_catalog()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('education',owner_id);
    return (select coalesce(jsonb_agg(jsonb_build_object(
        'id', l.id, 'lesson_key', l.lesson_key, 'title', l.title, 'version', l.version, 'module_link', l.module_link,
        'content', l.content, 'prompt', l.prompt, 'choices', to_jsonb(l.choices),
        'opened_at', p.opened_at, 'completed_at', p.completed_at,
        'reward_configured', r.lesson_id is not null, 'reward_points', r.points,
        'reward_claimed', exists (select 1 from gvi_member_private.education_reward_claims c
            where c.user_id = owner_id and c.lesson_key = l.lesson_key)
    ) order by l.position, l.lesson_key),'[]')
    from gvi_member_private.education_lessons l
    left join gvi_member_private.education_progress p on p.user_id = owner_id and p.lesson_id = l.id
    left join gvi_member_private.education_reward_rules r on r.lesson_id = l.id
    where l.published);
end;
$$;

create function gvi_member_private.education_summary()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('education',owner_id);
    return (select jsonb_build_object('total',count(*),'completed',count(p.completed_at))
        from gvi_member_private.education_lessons l left join gvi_member_private.education_progress p
            on p.lesson_id = l.id and p.user_id = owner_id
        where l.published);
end;
$$;

create function gvi_member_private.set_lesson_reward(p_lesson uuid,p_points integer,p_expiry integer,p_version text)
returns boolean language plpgsql security definer set search_path = ''
as $$
declare operator_id uuid := gvi_simulation_private.verified_owner();
declare policy gvi_member_private.education_reward_rules;
begin
    perform gvi_platform_access_private.require_access('education',operator_id);
    if to_regprocedure('gvi_competition_private.can_publish()') is null then
        raise exception using errcode = '42501', message = '管理員驗證尚未啟用';
    end if;
    if not gvi_competition_private.can_publish() then
        raise exception using errcode = '42501', message = '只有 Super Admin 可核准學習獎勵';
    end if;
    if p_points is null or p_points <= 0 or (p_expiry is not null and p_expiry < 1)
        or char_length(btrim(coalesce(p_version,''))) not between 1 and 80 then
        raise exception using errcode = '22023', message = '學習獎勵的點數、效期或版本無效';
    end if;
    perform 1 from gvi_member_private.education_lessons where id = p_lesson and published for share;
    if not found then
        raise exception using errcode = '22023', message = '課程未發布';
    end if;
    insert into gvi_member_private.education_reward_rules(lesson_id,points,expiry_days,rule_version,set_by)
        values (p_lesson,p_points,p_expiry,btrim(p_version),operator_id) on conflict do nothing;
    select * into strict policy from gvi_member_private.education_reward_rules where lesson_id = p_lesson;
    if (policy.points,policy.expiry_days,policy.rule_version) is distinct from (p_points,p_expiry,btrim(p_version)) then
        raise exception using errcode = '22023', message = '已有經核准的獎勵，修改須使用新版課程';
    end if;
    return true;
end;
$$;

create function gvi_member_private.start_lesson(p_lesson uuid)
returns boolean language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('education',owner_id);
    if not exists (select 1 from gvi_member_private.education_lessons where id = p_lesson and published) then
        raise exception using errcode = '22023', message = '課程版本已下架或不可用';
    end if;
    insert into gvi_member_private.education_progress(user_id,lesson_id)
        values (owner_id,p_lesson) on conflict do nothing;
    return true;
end;
$$;

create function gvi_member_private.answer_lesson(p_lesson uuid,p_operation uuid,p_answer integer)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare lesson gvi_member_private.education_lessons;
declare progress gvi_member_private.education_progress;
declare prior gvi_member_private.education_attempts;
declare policy gvi_member_private.education_reward_rules;
declare correct boolean;
declare gained integer := 0;
declare reward_id uuid;
declare receipt jsonb;
begin
    perform gvi_platform_access_private.require_access('education',owner_id);
    if p_operation is null or p_answer is null then
        raise exception using errcode = '22023', message = '缺少答題選項或識別';
    end if;
    select * into progress from gvi_member_private.education_progress
        where user_id = owner_id and lesson_id = p_lesson for update;
    if not found then
        raise exception using errcode = '22023', message = '請先開始課程';
    end if;
    select * into prior from gvi_member_private.education_attempts where user_id = owner_id and operation_id = p_operation;
    if found then
        if (prior.lesson_id,prior.answer_index) is distinct from (p_lesson,p_answer) then
            raise exception using errcode = '22023', message = '此答題識別已對應其他選項';
        end if;
        return prior.receipt;
    end if;
    select * into lesson from gvi_member_private.education_lessons where id = p_lesson and published for share;
    if not found or p_answer not between 0 and cardinality(lesson.choices)-1 then
        raise exception using errcode = '22023', message = '課程版本或答題選項無效';
    end if;
    correct := p_answer = lesson.answer_index;
    if correct and progress.completed_at is null then
        update gvi_member_private.education_progress set completed_at = clock_timestamp()
            where user_id = owner_id and lesson_id = p_lesson returning * into progress;
        select * into policy from gvi_member_private.education_reward_rules where lesson_id = p_lesson for share;
        if found then
            -- Serialize the reward across editions of the same lesson.
            perform pg_advisory_xact_lock(hashtextextended(owner_id::text||':lesson:'||lesson.lesson_key,0));
            if not exists (select 1 from gvi_member_private.education_reward_claims c
                where c.user_id = owner_id and c.lesson_key = lesson.lesson_key) then
                reward_id := gvi_member_private.deliver_benefit(owner_id, 'points', policy.points, null, policy.expiry_days,
                    'education', lesson.id, policy.rule_version, jsonb_build_object('lesson_key',lesson.lesson_key,'edition',lesson.version));
                insert into gvi_member_private.education_reward_claims values(owner_id,lesson.lesson_key,reward_id);
                gained := policy.points;
            end if;
        end if;
    end if;
    receipt := jsonb_build_object('lesson_id',p_lesson,'correct',correct,'completed_at',progress.completed_at,
        'explanation',case when correct then lesson.explanation else '請重讀案例與指標限制，再試一次。' end,
        'points_earned',gained);
    insert into gvi_member_private.education_attempts(user_id,operation_id,lesson_id,answer_index,correct,receipt)
        values (owner_id,p_operation,p_lesson,p_answer,correct,receipt);
    return receipt;
end;
$$;

create function public.gvi_education_catalog()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_member_private.education_catalog(); $$;

create function public.gvi_start_lesson(p_lesson uuid)
returns boolean language sql security invoker set search_path = ''
as $$ select gvi_member_private.start_lesson(p_lesson); $$;

create function public.gvi_education_summary()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_member_private.education_summary(); $$;

create function public.gvi_set_lesson_reward(p_lesson uuid,p_points integer,p_expiry integer,p_version text)
returns boolean language sql security invoker set search_path = ''
as $$ select gvi_member_private.set_lesson_reward(p_lesson,p_points,p_expiry,p_version); $$;

create function public.gvi_answer_lesson(p_lesson uuid,p_operation uuid,p_answer integer)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_member_private.answer_lesson(p_lesson,p_operation,p_answer); $$;

revoke execute on function gvi_member_private.education_catalog(), gvi_member_private.start_lesson(uuid),
    gvi_member_private.answer_lesson(uuid,uuid,integer), public.gvi_education_catalog(), public.gvi_start_lesson(uuid),
    public.gvi_answer_lesson(uuid,uuid,integer), gvi_member_private.education_summary(),
    public.gvi_education_summary(),gvi_member_private.set_lesson_reward(uuid,integer,integer,text),
    public.gvi_set_lesson_reward(uuid,integer,integer,text) from public, anon, authenticated, service_role;

commit;
