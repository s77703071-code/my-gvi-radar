begin;

create schema gvi_platform_access_private;
revoke all on schema gvi_platform_access_private from public,anon,authenticated,service_role;

create table gvi_platform_access_private.modules (
    module text primary key,
    enabled boolean not null default true
);
insert into gvi_platform_access_private.modules(module) values
    ('paper'),('competition'),('replay'),('trade_journal'),('education'),('community'),('member_store'),('notifications');

create table gvi_platform_access_private.member_access (
    module text references gvi_platform_access_private.modules,
    member_id uuid references auth.users on delete cascade,
    enabled boolean not null,
    primary key (module,member_id)
);
create table gvi_platform_access_private.delegations (
    module text references gvi_platform_access_private.modules,
    admin_id uuid references auth.users on delete cascade,
    member_id uuid references auth.users on delete cascade,
    check (admin_id<>member_id),
    primary key (module,admin_id,member_id)
);
create table gvi_platform_access_private.audit (
    actor_id uuid not null,
    operation_id uuid not null,
    recorded_at timestamptz not null default clock_timestamp(),
    module text not null,
    action text not null,
    member_id uuid,
    delegate_id uuid,
    before_value boolean,
    requested boolean not null,
    reason text not null,
    result text not null check (result in ('super_admin','delegated','denied')),
    primary key (actor_id,operation_id)
);
alter table gvi_platform_access_private.modules enable row level security;
alter table gvi_platform_access_private.member_access enable row level security;
alter table gvi_platform_access_private.delegations enable row level security;
alter table gvi_platform_access_private.audit enable row level security;
revoke all on all tables in schema gvi_platform_access_private from public,anon,authenticated,service_role;

create function gvi_platform_access_private.allowed(p_module text,p_owner uuid)
returns boolean language sql stable security definer set search_path=''
as $$
    select coalesce((select m.enabled and coalesce(a.enabled,true)
        from gvi_platform_access_private.modules m
        left join gvi_platform_access_private.member_access a
          on a.module=m.module and a.member_id=p_owner
        where m.module=p_module),false);
$$;

create function gvi_platform_access_private.require_access(p_module text,p_owner uuid)
returns void language plpgsql stable security definer set search_path=''
as $$
begin
    if p_owner is null or not gvi_platform_access_private.allowed(p_module,p_owner) then
        raise insufficient_privilege;
    end if;
end;
$$;

create function gvi_platform_access_private.verified_mfa(p_owner uuid)
returns boolean language sql stable security definer set search_path=''
as $$
    select coalesce((auth.jwt()->>'aal')='aal2',false) and exists (
        select 1 from auth.sessions s
        join auth.mfa_factors f on f.id=s.factor_id and f.user_id=s.user_id
        where s.id=(auth.jwt()->>'session_id')::uuid and s.user_id=p_owner
          and s.aal::text='aal2' and (s.not_after is null or s.not_after>statement_timestamp())
          and f.status::text='verified' and f.factor_type::text='totp'
    );
$$;

create function gvi_platform_access_private.read_access()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare actor uuid := gvi_simulation_private.verified_owner();
declare is_super boolean := gvi_competition_private.is_super_admin(actor);
begin
    return jsonb_build_object(
        'modules',(select jsonb_object_agg(module,gvi_platform_access_private.allowed(module,actor))
            from gvi_platform_access_private.modules),
        'global',case when is_super then
            (select jsonb_object_agg(module,enabled) from gvi_platform_access_private.modules) end,
        'delegated',coalesce((select jsonb_agg(jsonb_build_object('module',module,'member_id',member_id)
              order by module,member_id) from gvi_platform_access_private.delegations where admin_id=actor),'[]'),
        'mfa',gvi_platform_access_private.verified_mfa(actor)
    );
end;
$$;

create function gvi_platform_access_private.change_access(
    p_operation uuid,p_module text,p_action text,p_member uuid,p_delegate uuid,p_enabled boolean,p_reason text
)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare actor uuid := gvi_simulation_private.verified_owner();
declare current_global boolean;
declare is_super boolean;
declare outcome text := 'denied';
declare prior boolean;
declare saved gvi_platform_access_private.audit;
begin
    p_reason := btrim(p_reason);
    if p_operation is null or p_enabled is null or p_reason is null or length(p_reason) not between 1 and 500
        or p_action is null or p_action not in ('global','member','delegate')
        or ((p_member is null) <> (p_action='global'))
        or ((p_delegate is not null) <> (p_action='delegate'))
        or (p_member is not null and p_member=p_delegate) then
        raise invalid_parameter_value;
    end if;
    is_super := gvi_competition_private.is_super_admin(actor);
    if not is_super and not exists (select 1 from gvi_platform_access_private.delegations where admin_id=actor) then
        raise insufficient_privilege;
    end if;
    perform pg_advisory_xact_lock(hashtext(actor::text),hashtext(p_operation::text));
    select * into saved from gvi_platform_access_private.audit
        where actor_id=actor and operation_id=p_operation;
    if found then
        if (saved.module,saved.action,saved.member_id,saved.delegate_id,saved.requested,saved.reason)
            is distinct from (p_module,p_action,p_member,p_delegate,p_enabled,p_reason) then
            raise invalid_parameter_value;
        end if;
        return jsonb_build_object('accepted',saved.result<>'denied','operation',p_operation);
    end if;
    select enabled into current_global from gvi_platform_access_private.modules
        where module=p_module for update;
    if not found then raise invalid_parameter_value; end if;
    if gvi_platform_access_private.verified_mfa(actor) then
        if is_super then
            outcome := 'super_admin';
        elsif p_action='member' and p_member<>actor
            and not gvi_competition_private.is_super_admin(p_member)
            and exists (select 1 from gvi_platform_access_private.delegations
                where module=p_module and admin_id=actor and member_id=p_member) then
            outcome := 'delegated';
        end if;
    end if;
    if outcome<>'denied' then
        case p_action
        when 'global' then
            prior := current_global;
            update gvi_platform_access_private.modules set enabled=p_enabled where module=p_module;
        when 'member' then
            select enabled into prior from gvi_platform_access_private.member_access
                where module=p_module and member_id=p_member;
            insert into gvi_platform_access_private.member_access values (p_module,p_member,p_enabled)
                on conflict(module,member_id) do update set enabled=excluded.enabled;
        when 'delegate' then
            select exists (select 1 from gvi_platform_access_private.delegations
                where module=p_module and admin_id=p_delegate and member_id=p_member) into prior;
            if p_enabled then
                insert into gvi_platform_access_private.delegations values(p_module,p_delegate,p_member)
                    on conflict do nothing;
            else
                delete from gvi_platform_access_private.delegations
                    where module=p_module and admin_id=p_delegate and member_id=p_member;
            end if;
        end case;
    end if;
    insert into gvi_platform_access_private.audit
        (actor_id,operation_id,module,action,member_id,delegate_id,before_value,requested,reason,result)
    values(actor,p_operation,p_module,p_action,p_member,p_delegate,prior,p_enabled,p_reason,outcome);
    return jsonb_build_object('accepted',outcome<>'denied','operation',p_operation);
end;
$$;

create function gvi_platform_access_private.read_audit()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare actor uuid := gvi_simulation_private.verified_owner();
begin
    if not gvi_competition_private.is_super_admin(actor) or not gvi_platform_access_private.verified_mfa(actor) then
        raise insufficient_privilege;
    end if;
    return (select coalesce(jsonb_agg(to_jsonb(a) order by a.recorded_at desc,a.operation_id),'[]')
        from (select * from gvi_platform_access_private.audit order by recorded_at desc,operation_id limit 50) a);
end;
$$;

create function public.gvi_platform_module_access()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_platform_access_private.read_access(); $$;
create function public.gvi_platform_change_access(
    p_operation uuid,p_module text,p_action text,p_member uuid,p_delegate uuid,p_enabled boolean,p_reason text
)
returns jsonb language sql security invoker set search_path=''
as $$ select gvi_platform_access_private.change_access(p_operation,p_module,p_action,p_member,p_delegate,p_enabled,p_reason); $$;
create function public.gvi_platform_access_audit()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_platform_access_private.read_audit(); $$;

revoke all on all functions in schema gvi_platform_access_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_platform_module_access(),public.gvi_platform_access_audit(),
    public.gvi_platform_change_access(uuid,text,text,uuid,uuid,boolean,text) from public,anon,authenticated,service_role;

commit;
