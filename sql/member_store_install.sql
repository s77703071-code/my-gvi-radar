begin;

create table gvi_member_private.store_programs (
    id uuid primary key,
    kind text not null check (kind in ('voucher','catalog')),
    title text not null check (char_length(btrim(title)) between 1 and 100),
    code_hash bytea unique,
    price_points bigint,
    max_uses integer,
    designated_user uuid,
    required_event uuid references gvi_competition_private.events(id),
    starts_at timestamptz not null,
    expires_at timestamptz,
    state text not null default 'active' check (state in ('active','paused','revoked')),
    benefits jsonb not null,
    rule_version text not null check (char_length(btrim(rule_version)) between 1 and 80),
    config jsonb not null,
    published_by uuid not null,
    published_at timestamptz not null default clock_timestamp(),
    check (expires_at is null or expires_at > starts_at),
    check ((kind = 'voucher' and code_hash is not null and price_points is null
            and max_uses is not null and max_uses > 0 and expires_at is not null)
        or (kind = 'catalog' and code_hash is null and price_points is not null and price_points >= 0
            and max_uses is null and designated_user is null))
);
create index store_program_catalog on gvi_member_private.store_programs (kind, state, starts_at) where kind = 'catalog';

create table gvi_member_private.store_redemptions (
    id uuid primary key default gen_random_uuid(),
    program_id uuid not null references gvi_member_private.store_programs(id),
    user_id uuid not null,
    operation_id uuid not null,
    one_per_member boolean not null,
    receipt jsonb not null,
    redeemed_at timestamptz not null default clock_timestamp(),
    unique(user_id, operation_id)
);
create index store_redemptions_by_program on gvi_member_private.store_redemptions (program_id);
create unique index store_one_redemption_per_member
    on gvi_member_private.store_redemptions(program_id,user_id) where one_per_member;

create table gvi_member_private.store_audit (
    id bigint generated always as identity primary key,
    program_id uuid not null references gvi_member_private.store_programs(id),
    actor_id uuid not null,
    action text not null check (action in ('published','paused','resumed','revoked')),
    recorded_at timestamptz not null default clock_timestamp()
);
alter table gvi_member_private.store_programs enable row level security;
alter table gvi_member_private.store_redemptions enable row level security;
alter table gvi_member_private.store_audit enable row level security;
revoke all on gvi_member_private.store_programs, gvi_member_private.store_redemptions,
    gvi_member_private.store_audit from public, anon, authenticated, service_role;

create function gvi_member_private.publish_program(p_id uuid,p_config jsonb)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare actor uuid := gvi_simulation_private.verified_owner();
declare program gvi_member_private.store_programs;
declare serial text;
declare item_kind text;
declare field text;
declare target_user uuid;
begin
    perform gvi_platform_access_private.require_access('member_store',actor);
    if not gvi_competition_private.can_publish() then
        raise exception using errcode = '42501', message = '只有 Super Admin 可發布商城商品及序號';
    end if;
    if p_id is null or jsonb_typeof(p_config) is distinct from 'object'
        or (p_config - array['kind','title','rule_version','benefits','starts_at','expires_at',
            'price_points','max_uses','designated_user','required_event']) <> '{}' then
        raise exception using errcode = '22023', message = '商城設定格式無效';
    end if;
    perform pg_advisory_xact_lock(hashtextextended('store:' || p_id::text,0));
    select * into program from gvi_member_private.store_programs where id = p_id;
    if found then
        if (program.published_by, program.config) is distinct from (actor,p_config) then
            raise exception using errcode = '22023', message = '此商品識別已對應另一份規則';
        end if;
        return jsonb_build_object('id',p_id,'code',null,'created',false);
    end if;
    foreach field in array array['starts_at','expires_at'] loop
        if (field = 'starts_at' or p_config->>field is not null)
            and coalesce(p_config->>field,'') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$' then
            raise exception using errcode = '22023', message = '商品生效與到期時間須標註時區';
        end if;
    end loop;
    if p_config->>'expires_at' is not null and (p_config->>'expires_at')::timestamptz <= clock_timestamp() then
        raise exception using errcode = '22023', message = '到期時間須晚於發布時間';
    end if;
    if not gvi_competition_private.valid_reward_policy(jsonb_build_array(
        jsonb_build_object('rank',1,'benefits',p_config->'benefits'))) then
        raise exception using errcode = '22023', message = '商品權益設定無效';
    end if;
    item_kind := p_config->>'kind';
    target_user := (p_config->>'designated_user')::uuid;
    if target_user is not null and not exists (select 1 from auth.users where id = target_user) then
        raise exception using errcode = '22023', message = '指定帳號不存在';
    end if;
    if item_kind = 'catalog' and exists(select 1 from jsonb_array_elements(p_config->'benefits') item
        where item->>'kind' = 'points') then
        raise exception using errcode = '22023', message = '商城兌換項目不可直接換回點數';
    end if;
    if item_kind = 'voucher' then
        serial := 'ZXR-' || upper(replace(gen_random_uuid()::text,'-','') || replace(gen_random_uuid()::text,'-',''));
    end if;
    insert into gvi_member_private.store_programs(
        id,kind,title,code_hash,price_points,max_uses,designated_user,required_event,
        starts_at,expires_at,benefits,rule_version,config,published_by
    ) values (p_id,item_kind,p_config->>'title',sha256(convert_to(serial,'UTF8')),
        (p_config->>'price_points')::bigint,(p_config->>'max_uses')::integer,target_user,(p_config->>'required_event')::uuid,
        (p_config->>'starts_at')::timestamptz,(p_config->>'expires_at')::timestamptz,p_config->'benefits',
        p_config->>'rule_version',p_config,actor);
    insert into gvi_member_private.store_audit(program_id,actor_id,action) values (p_id,actor,'published');
    return jsonb_build_object('id',p_id,'code',serial,'created',true);
exception when invalid_text_representation or invalid_datetime_format or datetime_field_overflow
    or numeric_value_out_of_range or integrity_constraint_violation then
    raise exception using errcode = '22023', message = '無法發布商城規則，請核對效期、權益與數值';
end;
$$;

create function gvi_member_private.change_program_state(p_id uuid,p_state text)
returns text language plpgsql security definer set search_path = ''
as $$
declare actor uuid := gvi_simulation_private.verified_owner();
declare program gvi_member_private.store_programs;
begin
    perform gvi_platform_access_private.require_access('member_store',actor);
    if not gvi_competition_private.can_publish() then
        raise exception using errcode = '42501', message = '只有 Super Admin 可變更商城狀態';
    end if;
    select * into program from gvi_member_private.store_programs where id = p_id for update;
    if not found or p_state is null or p_state not in ('active','paused','revoked') then
        raise exception using errcode = '22023', message = '商店規則或狀態無效';
    end if;
    if program.state = p_state then
        return program.state;
    end if;
    if program.state = 'revoked' then
        raise exception using errcode = '22023', message = '已撤銷的規則不可重啟';
    end if;
    update gvi_member_private.store_programs set state = p_state where id = p_id;
    insert into gvi_member_private.store_audit(program_id,actor_id,action)
        values (p_id,actor,case when p_state = 'active' then 'resumed' else p_state end);
    return p_state;
end;
$$;

create function gvi_member_private.redeem_program(
    p_program uuid, p_code text, p_operation uuid
)
returns jsonb language plpgsql security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare program gvi_member_private.store_programs;
declare prior gvi_member_private.store_redemptions;
declare checkout_id uuid := gen_random_uuid();
declare benefit jsonb;
declare response jsonb;
declare one_only boolean;
declare method text;
declare current_time_at timestamptz;
begin
    perform gvi_platform_access_private.require_access('member_store',owner_id);
    if p_operation is null or ((p_program is null) = (p_code is null)) then
        raise exception using errcode = '22023', message = '請指定單一兌換品項或序號';
    end if;
    if p_code is not null then
        if upper(btrim(p_code)) !~ '^ZXR-[0-9A-F]{64}$' then
            raise exception using errcode = '22023', message = '無法使用此序號或兌換品項';
        end if;
        select * into program from gvi_member_private.store_programs
            where kind = 'voucher' and code_hash = sha256(convert_to(upper(btrim(p_code)),'UTF8')) for update;
    else
        select * into program from gvi_member_private.store_programs where kind = 'catalog' and id = p_program for share;
    end if;
    if program.id is null then
        raise exception using errcode = '22023', message = '無法使用此序號或兌換品項';
    end if;

    insert into gvi_member_private.member_accounts(user_id) values (owner_id) on conflict do nothing;
    perform 1 from gvi_member_private.member_accounts where user_id = owner_id for update;
    select * into prior from gvi_member_private.store_redemptions
        where user_id = owner_id and operation_id = p_operation;
    if found then
        if prior.program_id <> program.id then
            raise exception using errcode = '22023', message = '此兌換操作已對應另一個品項';
        end if;
        return prior.receipt;
    end if;
    one_only := program.kind = 'voucher' or program.price_points = 0;
    if one_only then
        select * into prior from gvi_member_private.store_redemptions
            where user_id = owner_id and program_id = program.id and one_per_member;
        if found then
            return prior.receipt;
        end if;
    end if;
    current_time_at := clock_timestamp();
    if program.state <> 'active' or current_time_at < program.starts_at
        or (program.expires_at is not null and current_time_at >= program.expires_at)
        or (program.designated_user is not null and program.designated_user <> owner_id)
        or (program.required_event is not null
            and not gvi_member_private.has_event_access(owner_id,program.required_event))
        or (program.max_uses is not null and (
            select count(*) from gvi_member_private.store_redemptions where program_id = program.id) >= program.max_uses) then
        raise exception using errcode = '22023', message = '無法使用此序號或兌換品項';
    end if;
    method := case when program.kind = 'voucher' then 'voucher'
        when program.price_points = 0 then 'free_event' else 'points_store' end;
    if program.price_points > 0 then
        perform gvi_member_private.spend_points(owner_id,checkout_id,program.price_points,'redeemed');
    end if;
    for benefit in select item from jsonb_array_elements(program.benefits) as perks(item) loop
        perform gvi_member_private.deliver_benefit(
            owner_id, benefit->>'kind',(benefit->>'amount')::numeric,(benefit->>'event_id')::uuid,
            (benefit->>'expiry_days')::integer,method,checkout_id,program.rule_version,
            jsonb_build_object('program_id',program.id)
        );
    end loop;
    response := jsonb_build_object('id',checkout_id,'title',program.title,'kind',method,
        'price_points',coalesce(program.price_points,0),'benefits',program.benefits,'redeemed_at',current_time_at,
        'rule_version',program.rule_version);
    insert into gvi_member_private.store_redemptions(id,program_id,user_id,operation_id,one_per_member,receipt)
        values (checkout_id,program.id,owner_id,p_operation,one_only,response);
    return response;
end;
$$;

create function gvi_member_private.read_store()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('member_store',owner_id);
    return jsonb_build_object('catalog',(select coalesce(jsonb_agg(jsonb_build_object(
        'id',p.id,'title',p.title,'price_points',p.price_points,'expires_at',p.expires_at,'benefits',p.benefits,
        'rule_version',p.rule_version,
        'already_claimed', p.price_points = 0 and exists (
            select 1 from gvi_member_private.store_redemptions x where x.program_id = p.id and x.user_id = owner_id),
        'eligible', p.required_event is null or gvi_member_private.has_event_access(owner_id,p.required_event)
        ) order by p.title,p.id),'[]')
        from gvi_member_private.store_programs p where p.kind = 'catalog' and p.state = 'active'
            and p.starts_at <= statement_timestamp() and (p.expires_at is null or p.expires_at > statement_timestamp())),
        'recent_redemptions',(select coalesce(jsonb_agg(r.receipt order by r.redeemed_at desc,r.id),'[]')
            from (select * from gvi_member_private.store_redemptions where user_id = owner_id
                order by redeemed_at desc,id limit 50) r));
end;
$$;

create function gvi_member_private.read_store_admin()
returns jsonb language plpgsql stable security definer set search_path = ''
as $$
begin
    perform gvi_platform_access_private.require_access('member_store',gvi_simulation_private.verified_owner());
    if not gvi_competition_private.can_publish() then
        raise exception using errcode = '42501', message = '只有 Super Admin 可查看商城管理';
    end if;
    return (select coalesce(jsonb_agg(jsonb_build_object(
        'id',p.id,'kind',p.kind,'title',p.title,'state',p.state,'expires_at',p.expires_at,
        'max_uses',p.max_uses,'rule_version',p.rule_version,
        'uses',(select count(*) from gvi_member_private.store_redemptions r where r.program_id = p.id)
    ) order by published_at desc, id),'[]')
        from (select * from gvi_member_private.store_programs order by published_at desc,id limit 50) p);
end;
$$;

create function public.gvi_member_store()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_member_private.read_store(); $$;

create function public.gvi_member_store_admin()
returns jsonb language sql stable security invoker set search_path = ''
as $$ select gvi_member_private.read_store_admin(); $$;

create function public.gvi_publish_member_store_item(p_id uuid,p_config jsonb)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_member_private.publish_program(p_id,p_config); $$;

create function public.gvi_set_member_store_state(p_id uuid,p_state text)
returns text language sql security invoker set search_path = ''
as $$ select gvi_member_private.change_program_state(p_id,p_state); $$;

create function public.gvi_redeem_member_store(p_program uuid,p_code text,p_operation uuid)
returns jsonb language sql security invoker set search_path = ''
as $$ select gvi_member_private.redeem_program(p_program,p_code,p_operation); $$;

revoke execute on function gvi_member_private.publish_program(uuid,jsonb),
    gvi_member_private.change_program_state(uuid,text),gvi_member_private.redeem_program(uuid,text,uuid),
    gvi_member_private.read_store(),gvi_member_private.read_store_admin(),public.gvi_member_store(),
    public.gvi_member_store_admin(),public.gvi_publish_member_store_item(uuid,jsonb),public.gvi_set_member_store_state(uuid,text),
    public.gvi_redeem_member_store(uuid,text,uuid)
    from public, anon, authenticated, service_role;

commit;
