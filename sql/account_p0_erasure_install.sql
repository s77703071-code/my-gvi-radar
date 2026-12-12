begin;

create function gvi_account_private.lock_verified_erasure(p_owner uuid, p_request uuid)
returns void language plpgsql security invoker set search_path = ''
as $$
declare checked text;
begin
    if p_owner is null or p_request is null then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('gvi own deletion:' || p_owner::text,0));
    perform 1 from auth.users where id=p_owner for update;
    checked := gvi_account_private.inspect_deletion_request(p_owner,p_request)->>'status';
    if checked is distinct from 'eligible_for_data_review' then
        raise insufficient_privilege using message = 'Account erasure prerequisites have not been verified';
    end if;
    if not exists (
        select 1 from pg_db_role_setting s
        where s.setrole='authenticator'::regrole::oid and s.setdatabase=0
        and 'pgrst.db_pre_request=gvi_account_private.require_live_session' = any(s.setconfig)
    ) then
        raise insufficient_privilege using message = 'Account session guard is not configured';
    end if;

end;
$$;
revoke all on function gvi_account_private.lock_verified_erasure(uuid,uuid)
from public, anon, authenticated, service_role;

-- This helper is part of an operator transaction. It has no public wrapper.
create function gvi_account_private.erase_owned_p0_rows(p_owner uuid, p_request uuid)
returns jsonb
language plpgsql security invoker
set search_path = ''
as $$
declare
    namespace constant text := 'gvi_portfolio_pilot_private';
    owned_tables constant text[] := array[
        'income_corrections','trade_corrections','income_entries','trade_entries',
        'position_add_receipts','position_edit_receipts','position_delete_receipts',
        'snapshot_record_receipts','save_receipts','imported_positions','imported_snapshots',
        'account_settings','pilot_accounts'
    ];
    actual text[];
    table_name text;
    relation_text text;
    deleted bigint;
    remaining boolean;
    receipt jsonb := '{}'::jsonb;
begin
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);

    if to_regnamespace(namespace) is null then
        return jsonb_build_object('p0_tables', 'absent', 'removed_rows', receipt);
    end if;
    select coalesce(array_agg(c.relname::text order by c.relname),'{}'::text[])
    into actual
    from pg_class c join pg_namespace n on n.oid=c.relnamespace
    where n.nspname=namespace and c.relkind in ('r','p','m','f');
    if cardinality(actual) <> cardinality(owned_tables) or not actual @> owned_tables then
        raise invalid_parameter_value using message = 'P0 account ownership catalog differs from the reviewed schema';
    end if;

    select string_agg(format('%I.%I',namespace,item),', ' order by item)
    into relation_text from unnest(owned_tables) as names(item);
    execute 'LOCK TABLE ' || relation_text || ' IN SHARE ROW EXCLUSIVE MODE NOWAIT';

    foreach table_name in array owned_tables loop
        if not exists (
            select 1 from pg_attribute a
            where a.attrelid=to_regclass(format('%I.%I',namespace,table_name))
                and a.attname='owner_uid' and not a.attisdropped
                and a.atttypid='pg_catalog.uuid'::regtype
        ) then
            raise invalid_parameter_value using message = 'A P0 ownership column differs from the reviewed schema';
        end if;
        execute format('DELETE FROM %I.%I WHERE owner_uid=$1',namespace,table_name) using p_owner;
        get diagnostics deleted = row_count;
        execute format('SELECT EXISTS (SELECT 1 FROM %I.%I WHERE owner_uid=$1)',namespace,table_name)
            into remaining using p_owner;
        if remaining then
            raise exception using errcode='23514', message='P0 private rows remain after the scoped operation';
        end if;
        receipt := receipt || jsonb_build_object(table_name,deleted);
    end loop;
    return jsonb_build_object('p0_tables', 'verified', 'removed_rows', receipt);
end;
$$;

revoke all on function gvi_account_private.erase_owned_p0_rows(uuid,uuid)
from public, anon, authenticated, service_role;

commit;
