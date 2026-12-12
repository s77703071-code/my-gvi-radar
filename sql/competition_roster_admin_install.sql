begin;

create table gvi_competition_private.bot_admin_audit (
    operator_id uuid not null,
    operation_id uuid not null,
    event_id uuid not null references gvi_competition_private.events(id),
    action text not null check(action in ('add','remove')),
    bot_key uuid not null,
    request jsonb not null,
    recorded_at timestamptz not null default clock_timestamp(),
    primary key(operator_id,operation_id)
);
alter table gvi_competition_private.bot_admin_audit enable row level security;
revoke all on gvi_competition_private.bot_admin_audit from public,anon,authenticated,service_role;

create function gvi_competition_private.bot_admin_roster()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
begin
    if not gvi_competition_private.can_publish() then raise insufficient_privilege; end if;
    return (select coalesce(jsonb_agg(jsonb_build_object(
        'id',e.id,'name',e.name,'deadline',e.deadline,'model',e.ai_model,'slots',e.ai_slots,
        'teams',(select coalesce(jsonb_agg(jsonb_build_object(
            'id',t.id,'name',t.name,
            'size',(select count(*) from gvi_competition_private.entrants r where r.event_id=e.id and r.team_id=t.id)
        ) order by t.name,t.id),'[]') from gvi_competition_private.teams t where t.event_id=e.id),
        'team_size',e.team_size,
        'bots',(select coalesce(jsonb_agg(jsonb_build_object('key',r.bot_key,'team',t.name)
              order by t.name,r.bot_key),'[]')
            from gvi_competition_private.entrants r join gvi_competition_private.teams t
            on t.event_id=r.event_id and t.id=r.team_id where r.event_id=e.id and r.bot_key is not null)
    ) order by e.deadline,e.id),'[]') from (
        select * from gvi_competition_private.events where state='registration' and ai_slots>0
          and ai_model is not null and registration_at<=statement_timestamp() and deadline>statement_timestamp()
        order by deadline,id limit 30
    ) e);
end;
$$;

create function gvi_competition_private.manage_bot(
    p_event uuid,p_operation uuid,p_action text,p_team uuid,p_name text,p_bot uuid,p_reason text
)
returns uuid language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare event gvi_competition_private.events;
declare original gvi_competition_private.bot_admin_audit;
declare entry gvi_competition_private.entrants;
declare request jsonb;
declare bot uuid;
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if not gvi_competition_private.is_super_admin(owner_id) then raise insufficient_privilege; end if;
    p_name := nullif(btrim(p_name),'');
    p_reason := nullif(btrim(p_reason),'');
    if p_operation is null or p_event is null or p_action is null or p_action not in ('add','remove')
        or p_reason is null or char_length(p_reason)>500
        or (p_action='add' and (p_bot is not null or (p_team is null) = (p_name is null)))
        or (p_action='remove' and (p_bot is null or p_team is not null or p_name is not null)) then
        raise invalid_parameter_value;
    end if;
    request := jsonb_build_object('team',p_team,'name',p_name,'bot',p_bot,'reason',p_reason);
    perform pg_advisory_xact_lock(hashtextextended('gvi-contest-bot:' || owner_id || ':' || p_operation,0));
    select * into original from gvi_competition_private.bot_admin_audit
     where operator_id=owner_id and operation_id=p_operation;
    if found then
        if (original.event_id,original.action,original.request) is distinct from (p_event,p_action,request) then
            raise invalid_parameter_value;
        end if;
        return original.bot_key;
    end if;
    event := gvi_competition_private.open_registration(p_event);
    if event.ai_model is null or event.ai_slots<1 then raise invalid_parameter_value; end if;
    if p_action='add' then
        bot := gen_random_uuid();
        perform gvi_competition_private.register_bot(p_event,p_team,bot,p_name);
    else
        bot := p_bot;
        delete from gvi_competition_private.entrants
        where event_id=p_event and bot_key=bot returning * into entry;
        if not found then raise invalid_parameter_value; end if;
        insert into gvi_competition_private.roster_events(event_id,entrant_id,team_id,bot_key,ai_mode,action)
          values(p_event,entry.id,entry.team_id,bot,entry.ai_mode,'withdraw');
        delete from gvi_competition_private.teams t where t.event_id=p_event and t.id=entry.team_id
          and not exists(select 1 from gvi_competition_private.entrants e where e.event_id=t.event_id and e.team_id=t.id);
    end if;
    insert into gvi_competition_private.bot_admin_audit(operator_id,operation_id,event_id,action,bot_key,request)
        values(owner_id,p_operation,p_event,p_action,bot,request);
    return bot;
end;
$$;

create function public.gvi_competition_bot_roster()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_competition_private.bot_admin_roster(); $$;

create function public.gvi_manage_competition_bot(
    p_event uuid,p_operation uuid,p_action text,p_team uuid,p_name text,p_bot uuid,p_reason text
)
returns uuid language sql security invoker set search_path=''
as $$ select gvi_competition_private.manage_bot(p_event,p_operation,p_action,p_team,p_name,p_bot,p_reason); $$;

revoke all on function gvi_competition_private.bot_admin_roster(),
    gvi_competition_private.manage_bot(uuid,uuid,text,uuid,text,uuid,text),
    public.gvi_competition_bot_roster(),public.gvi_manage_competition_bot(uuid,uuid,text,uuid,text,uuid,text)
    from public,anon,authenticated,service_role;
commit;
