begin;

alter table gvi_competition_private.publications alter column published_by drop not null;

do $$
declare check_name text;
declare field_name text;
begin
    foreach field_name in array array['approved_by','cancelled_by'] loop
        select c.conname into strict check_name from pg_constraint c
        join pg_attribute a on a.attrelid=c.conrelid and a.attnum=any(c.conkey)
        where c.conrelid='gvi_background_private.jobs'::regclass and c.contype='c'
          and a.attname=field_name;
        execute format('ALTER TABLE gvi_background_private.jobs DROP CONSTRAINT %I',check_name);
    end loop;
end;
$$;

alter table gvi_background_private.jobs
    add column approval_redacted boolean not null default false,
    add column cancellation_redacted boolean not null default false,
    add constraint job_approval_present check (
        (event_id is not null) = (approved_by is not null or approval_redacted)
        and (not approval_redacted or (approved_by is null and state in ('succeeded','failed','cancelled')))
    ),
    add constraint job_cancellation_present check (
        (state='cancelled') = (cancelled_by is not null or cancellation_redacted)
        and (not cancellation_redacted or cancelled_by is null)
    );

create function gvi_account_private.erase_operator_links(p_owner uuid,p_request uuid)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare redacted_jobs integer;
declare redacted_publications integer;
declare erased_bot_entries integer;
declare legacy_table text;
declare legacy_tables constant text[] := array['super_admins','delegations','member_access','audit'];
begin
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);
    lock table gvi_platform_access_private.audit, gvi_platform_access_private.delegations,
        gvi_platform_access_private.member_access, gvi_competition_private.publications,
        gvi_competition_private.bot_admin_audit, gvi_competition_private.reward_batches, gvi_background_private.jobs
        in share row exclusive mode nowait;
    if to_regnamespace('gvi_access_private') is not null then
        foreach legacy_table in array legacy_tables loop
            if to_regclass(format('gvi_access_private.%I',legacy_table)) is null then
                raise exception using errcode='55000', message='Legacy access schema needs review before erasure';
            end if;
            execute format('LOCK TABLE gvi_access_private.%I IN SHARE ROW EXCLUSIVE MODE NOWAIT',legacy_table);
        end loop;
    end if;
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);

    if exists(select 1 from gvi_background_private.jobs
              where approved_by=p_owner and state in ('queued','running')) then
        raise exception using errcode='55000', message='Pending reward approval requires handover before erasure';
    end if;
    if exists (
        with affected_events as (
            select event_id from gvi_competition_private.publications where published_by=p_owner
            union
            select event_id from gvi_competition_private.bot_admin_audit where operator_id=p_owner
            union
            select event_id from gvi_competition_private.reward_batches where issued_by=p_owner
            union
            select event_id from gvi_background_private.jobs where approved_by=p_owner or cancelled_by=p_owner
        )
        select 1 from affected_events e where e.event_id is not null
          and not exists (select 1 from gvi_account_private.retained_competition_audit a where a.event_id=e.event_id)
    ) then
        raise exception using errcode='55000', message='Operator competition history requires a sealed audit before erasure';
    end if;
    update gvi_background_private.jobs
    set approval_redacted=approval_redacted or coalesce(approved_by=p_owner,false),
        cancellation_redacted=cancellation_redacted or coalesce(cancelled_by=p_owner,false),
        approved_by=nullif(approved_by,p_owner), cancelled_by=nullif(cancelled_by,p_owner)
    where approved_by=p_owner or cancelled_by=p_owner;
    get diagnostics redacted_jobs = row_count;
    update gvi_competition_private.publications set published_by=null where published_by=p_owner;
    get diagnostics redacted_publications = row_count;
    update gvi_competition_private.reward_batches set issued_by=null where issued_by=p_owner;
    delete from gvi_competition_private.bot_admin_audit where operator_id=p_owner;
    get diagnostics erased_bot_entries = row_count;

    delete from gvi_platform_access_private.audit where p_owner in (actor_id, member_id, delegate_id);
    delete from gvi_platform_access_private.delegations where p_owner in (admin_id,member_id);
    delete from gvi_platform_access_private.member_access where member_id=p_owner;
    if to_regnamespace('gvi_access_private') is not null then
        delete from gvi_access_private.audit where p_owner in (actor_id,target_id,delegate_id);
        delete from gvi_access_private.delegations where p_owner in (admin_id,member_id);
        delete from gvi_access_private.member_access where user_id=p_owner;
    end if;

    return jsonb_build_object('jobs',redacted_jobs,'competition_publications',redacted_publications,
        'competition_bot_audit_rows',erased_bot_entries);
end;
$$;

revoke all on function gvi_account_private.erase_operator_links(uuid,uuid)
from public, anon, authenticated, service_role;

commit;
