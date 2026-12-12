begin;

-- The caller must independently verify the old account ID and username key.
-- A matching email by itself never selects an account for deletion.
create function gvi_account_private.erase_verified_legacy_account(
    p_owner uuid, p_request uuid, p_legacy_id bigint, p_legacy_key text
) returns jsonb language plpgsql security invoker set search_path=''
as $$
declare legacy_tables constant text[] := array[
    'account_email_challenges','portfolio_positions','portfolio_snapshots','portfolio_user_settings'
];
declare legacy_relations oid[];
declare old_account oid := to_regclass('public.app_users');
declare relation_name text;
declare confirmed_email text;
declare matching_accounts bigint;
declare linked boolean;
declare removed bigint;
declare receipt jsonb := '{}'::jsonb;
begin
    perform gvi_account_private.lock_verified_erasure(p_owner,p_request);
    if (p_legacy_id is null) <> (p_legacy_key is null)
        or (p_legacy_key is not null and btrim(p_legacy_key)='') then
        raise invalid_parameter_value;
    end if;
    select array_agg(to_regclass(format('public.%I',name))::oid order by name)
    into legacy_relations from unnest(legacy_tables) as items(name);
    if old_account is null and array_remove(legacy_relations,null)='{}'::oid[] then
        if p_legacy_id is not null then
            raise exception using errcode='55000', message='The verified legacy account table is missing';
        end if;
        return jsonb_build_object('status','legacy_tables_absent');
    end if;
    if old_account is null or array_position(legacy_relations,null) is not null then
        raise exception using errcode='55000', message='Legacy ownership schema requires review';
    end if;
    lock table public.account_email_challenges,public.app_users,public.portfolio_positions,
        public.portfolio_snapshots,public.portfolio_user_settings in share row exclusive mode nowait;
    if exists (
        select 1
        from pg_constraint c where c.contype='f'
          and c.confrelid=any(array_append(legacy_relations,old_account))
          and not (c.confrelid=old_account and c.conrelid=any(legacy_relations) and c.confdeltype='c'
            and c.conkey=array[(select attnum from pg_attribute
                where attrelid=c.conrelid and attname='user_id' and not attisdropped)]
            and c.confkey=array[(select attnum from pg_attribute
                where attrelid=old_account and attname='id' and not attisdropped)])
    ) or exists (
        select 1 from unnest(legacy_relations) as relations(rel)
        where not exists(select 1 from pg_constraint c where c.contype='f'
            and c.conrelid=rel and c.confrelid=old_account and c.convalidated)
    ) or exists (
        select 1 from pg_trigger t where t.tgrelid=any(array_append(legacy_relations,old_account))
          and not t.tgisinternal and t.tgenabled<>'D' and (t.tgtype & 8)<>0
    ) then
        raise exception using errcode='55000', message='Legacy foreign keys or deletion triggers need review';
    end if;

    select lower(btrim(u.email)) into confirmed_email from auth.users u
    where u.id=p_owner and u.email_confirmed_at is not null and btrim(u.email)<>'';
    if confirmed_email is null then
        raise exception using errcode='55000', message='A confirmed identity is required for legacy review';
    end if;
    select count(*) into matching_accounts from public.app_users where lower(btrim(email))=confirmed_email;
    if p_legacy_id is null and matching_accounts=0 then
        return jsonb_build_object('status','no_legacy_account_confirmed');
    end if;
    if p_legacy_id is null or matching_accounts<>1 or exists (
        select 1 from auth.users u where lower(btrim(u.email))=confirmed_email and u.id<>p_owner
    ) then
        raise exception using errcode='55000', message='Legacy account ownership requires manual verification';
    end if;
    select true into linked from public.app_users
    where id=p_legacy_id and username_key=p_legacy_key and lower(btrim(email))=confirmed_email;
    if linked is distinct from true then
        raise exception using errcode='55000', message='The verified legacy owner does not match';
    end if;

    foreach relation_name in array legacy_tables loop
        execute format('DELETE FROM public.%I WHERE user_id=$1',relation_name) using p_legacy_id;
        get diagnostics removed = row_count;
        receipt := receipt || jsonb_build_object(relation_name,removed);
    end loop;
    delete from public.app_users where id=p_legacy_id and username_key=p_legacy_key;
    if not found then
        raise exception using errcode='55000', message='Legacy account could not be deleted';
    end if;
    return jsonb_build_object('status','erased','removed_rows',receipt||'{"app_users":1}'::jsonb);
end;
$$;

revoke all on function gvi_account_private.erase_verified_legacy_account(uuid,uuid,bigint,text)
from public, anon, authenticated, service_role;

commit;
