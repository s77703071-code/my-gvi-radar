begin;

-- Existing role and MFA helpers must already be installed. Default-deny on fresh setup.
create schema gvi_guest_chart_private;
revoke all on schema gvi_guest_chart_private from public,anon,authenticated,service_role;
create table gvi_guest_chart_private.guest_chart_modes (
    module text primary key check (module = 'market'),
    guest_allowed boolean not null default false
);
insert into gvi_guest_chart_private.guest_chart_modes(module)
values ('market');
alter table gvi_guest_chart_private.guest_chart_modes enable row level security;
revoke all on gvi_guest_chart_private.guest_chart_modes from public,anon,authenticated,service_role;

create function gvi_guest_chart_private.read_guest_chart_modes()
returns jsonb language sql stable security definer set search_path=''
as $$
    select coalesce(jsonb_object_agg(module,guest_allowed),'{}'::jsonb)
    from gvi_guest_chart_private.guest_chart_modes;
$$;

create function gvi_guest_chart_private.set_guest_chart_mode(
    p_operation uuid,p_module text,p_guest boolean,p_reason text
)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare actor uuid := gvi_simulation_private.verified_owner();
declare old_mode boolean;
declare recorded gvi_platform_access_private.audit;
begin
    if actor is null or not coalesce(gvi_competition_private.is_super_admin(actor),false)
        or not coalesce(gvi_platform_access_private.verified_mfa(actor),false) then
        raise insufficient_privilege;
    end if;
    p_reason := btrim(p_reason);
    if p_operation is null or p_module is null or p_guest is null
        or p_reason is null or length(p_reason) not between 1 and 500 then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtext(actor::text),hashtext(p_operation::text));
    select * into recorded from gvi_platform_access_private.audit
        where actor_id=actor and operation_id=p_operation;
    if found then
        if (recorded.action,recorded.module,recorded.requested,recorded.reason)
          is distinct from ('guest'::text,p_module,p_guest,p_reason) then
            raise invalid_parameter_value;
        end if;
        return jsonb_build_object('accepted',true,'operation',p_operation);
    end if;
    select guest_allowed into old_mode from gvi_guest_chart_private.guest_chart_modes
        where module=p_module for update;
    if not found then
        raise invalid_parameter_value; -- Never make arbitrary/private modules public.
    end if;
    update gvi_guest_chart_private.guest_chart_modes set guest_allowed=p_guest where module=p_module;
    insert into gvi_platform_access_private.audit
        (actor_id,operation_id,module,action,before_value,requested,reason,result)
        values (actor,p_operation,p_module,'guest',old_mode,p_guest,p_reason,'super_admin');
    return jsonb_build_object('accepted',true,'operation',p_operation);
end;
$$;

create function public.gvi_guest_chart_modes()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_guest_chart_private.read_guest_chart_modes(); $$;
create function public.gvi_set_guest_chart_mode(p_operation uuid,p_module text,p_guest boolean,p_reason text)
returns jsonb language sql security invoker set search_path=''
as $$ select gvi_guest_chart_private.set_guest_chart_mode(p_operation,p_module,p_guest,p_reason); $$;

revoke all on function gvi_guest_chart_private.read_guest_chart_modes(),
    gvi_guest_chart_private.set_guest_chart_mode(uuid,text,boolean,text),
    public.gvi_guest_chart_modes(),public.gvi_set_guest_chart_mode(uuid,text,boolean,text)
    from public,anon,authenticated,service_role;
grant usage on schema gvi_guest_chart_private to anon,authenticated;
grant execute on function gvi_guest_chart_private.read_guest_chart_modes(),public.gvi_guest_chart_modes()
    to anon,authenticated;
grant execute on function gvi_guest_chart_private.set_guest_chart_mode(uuid,text,boolean,text),
    public.gvi_set_guest_chart_mode(uuid,text,boolean,text) to authenticated;

commit;
