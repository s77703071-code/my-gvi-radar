begin;

create table gvi_account_private.restore_generation_history (
    generation uuid primary key
);
create table gvi_account_private.restore_generation (
    singleton boolean primary key default true check(singleton),
    generation uuid not null references gvi_account_private.restore_generation_history(generation),
    previous_generation uuid references gvi_account_private.restore_generation_history(generation),
    blocked boolean not null default false,
    erasure_committed boolean not null default false,
    check (blocked or not erasure_committed),
    check (blocked = (previous_generation is not null))
);
alter table gvi_account_private.restore_generation enable row level security;
alter table gvi_account_private.restore_generation_history enable row level security;
revoke all on gvi_account_private.restore_generation, gvi_account_private.restore_generation_history
from public, anon, authenticated, service_role;

create function gvi_account_private.begin_restore_generation(p_current uuid,p_next uuid)
returns void language plpgsql security invoker set search_path=''
as $$
begin
    if p_next is null or p_next is not distinct from p_current then
        raise invalid_parameter_value;
    end if;
    insert into gvi_account_private.restore_generation_history values(p_next);
    if p_current is null then
        insert into gvi_account_private.restore_generation(generation) values(p_next);
    else
        update gvi_account_private.restore_generation
        set generation=p_next,previous_generation=p_current,blocked=true,erasure_committed=false
        where singleton and not blocked and generation=p_current;
        if not found then
            raise exception using errcode='55000', message='Current restore generation cannot be rotated';
        end if;
    end if;
end;
$$;

create function gvi_account_private.cancel_restore_generation(p_next uuid)
returns void language plpgsql security invoker set search_path=''
as $$
begin
    update gvi_account_private.restore_generation
    set generation=previous_generation,previous_generation=null,blocked=false
    where singleton and generation=p_next and blocked and not erasure_committed;
    if not found then
        raise exception using errcode='55000', message='A committed account erasure cannot be rolled back';
    end if;
end;
$$;

create function gvi_account_private.finish_restore_generation(p_next uuid)
returns void language plpgsql security invoker set search_path=''
as $$
begin
    perform 1 from gvi_account_private.restore_generation
    where singleton and generation=p_next and blocked and erasure_committed for update;
    if not found or exists(select 1 from gvi_account_private.reauthentication where erasure_request is not null) then
        raise exception using errcode='55000', message='Account erasure must finish before the restore generation is usable';
    end if;
    update gvi_account_private.restore_generation
    set previous_generation=null,blocked=false,erasure_committed=false where singleton;
end;
$$;

create function gvi_account_private.restore_generation_matches(p_expected uuid)
returns boolean language sql stable security invoker set search_path=''
as $$
    select exists(select 1 from gvi_account_private.restore_generation
                  where singleton and generation=p_expected and not blocked);
$$;

create function gvi_account_private.prepare_auth_erasure(
    p_owner uuid, p_request uuid, p_legacy_id bigint, p_legacy_key text
) returns jsonb language plpgsql security invoker set search_path=''
as $$
declare existing_request uuid;
declare receipt jsonb;
begin
    if p_owner is null or p_request is null then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock_shared(hashtextextended('gvi session guard operations',0));
    perform pg_advisory_xact_lock(hashtextextended('gvi own deletion:' || p_owner::text,0));
    perform 1 from auth.users where id=p_owner and deleted_at is null for update;
    if not found then
        raise exception using errcode='55000', message='Active Auth identity not found for erasure';
    end if;
    select r.erasure_request into existing_request
    from gvi_account_private.reauthentication r where r.user_id=p_owner for update;
    if existing_request is not null and existing_request <> p_request then
        raise insufficient_privilege using message='Another account erasure request is already in progress';
    end if;
    if existing_request=p_request then
        return jsonb_build_object('status','auth_deletion_pending');
    end if;

    perform 1 from gvi_account_private.restore_generation where singleton and blocked for update;
    if not found then
        raise exception using errcode='55000', message='Restore generation must be rotated before account erasure';
    end if;
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);
    if to_regclass('storage.objects') is not null then
        if exists(select 1 from storage.objects o
             where o.owner_id=p_owner::text or o.owner=p_owner) then
            raise exception using errcode='55000', message='Owned Storage objects must be removed through Storage before Auth';
        end if;
    end if;

    receipt := jsonb_build_object('p0',gvi_account_private.erase_owned_p0_rows(p_owner,p_request));
    receipt := receipt || jsonb_build_object('operator',gvi_account_private.erase_operator_links(p_owner,p_request));
    receipt := receipt || jsonb_build_object('private',gvi_account_private.erase_owned_private_history(p_owner,p_request));
    receipt := receipt || jsonb_build_object('competition',gvi_account_private.erase_owned_competition_history(p_owner,p_request));
    receipt := receipt || jsonb_build_object('community',gvi_account_private.erase_owned_community_and_redemptions(p_owner,p_request));
    receipt := receipt || jsonb_build_object('legacy',gvi_account_private.erase_verified_legacy_account(
        p_owner,p_request,p_legacy_id,p_legacy_key));
    if to_regclass('gvi_portfolio_risk_private.subscriptions') is not null then
        delete from gvi_portfolio_risk_private.subscriptions where user_id=p_owner;
    end if;
    if to_regclass('gvi_radar_watch_private.subscriptions') is not null then
        delete from gvi_radar_watch_private.subscriptions where user_id=p_owner;
        delete from gvi_radar_watch_private.alerts where user_id=p_owner;
    end if;
    if to_regclass('gvi_radar_watch_private.strategy_subscriptions') is not null then
        delete from gvi_radar_watch_private.strategy_subscriptions where user_id=p_owner;
        delete from gvi_radar_watch_private.strategy_alerts where user_id=p_owner;
    end if;

    update gvi_account_private.reauthentication set erasure_request=p_request where user_id=p_owner;
    if not found then
        raise exception using errcode='55000', message='Account session guard state was removed during erasure';
    end if;
    update gvi_account_private.restore_generation set erasure_committed=true where singleton;
    return jsonb_build_object('status','auth_deletion_pending','cloud_changes',receipt);
end;
$$;

revoke all on function gvi_account_private.prepare_auth_erasure(uuid,uuid,bigint,text)
from public, anon, authenticated, service_role;
revoke all on function gvi_account_private.begin_restore_generation(uuid,uuid),
    gvi_account_private.cancel_restore_generation(uuid),
    gvi_account_private.finish_restore_generation(uuid),
    gvi_account_private.restore_generation_matches(uuid)
from public, anon, authenticated, service_role;

commit;
