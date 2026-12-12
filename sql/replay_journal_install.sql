begin;

create schema gvi_replay_private;
revoke all on schema gvi_replay_private from public,anon,authenticated,service_role;

create table gvi_replay_private.journals (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    replay_id uuid not null,
    checksum bytea not null,
    snapshot jsonb not null,
    saved_at timestamptz not null default clock_timestamp(),
    unique(user_id,replay_id,checksum),
    check (octet_length(snapshot::text)<=1500000)
);
create index replay_journal_owner_recent on gvi_replay_private.journals(user_id,saved_at desc,id);
alter table gvi_replay_private.journals enable row level security;
revoke all on gvi_replay_private.journals from public,anon,authenticated,service_role;

create function gvi_replay_private.save_journal(p_snapshot jsonb)
returns uuid language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare identity uuid;
declare snapshot_checksum bytea;
declare journal_id uuid;
begin
    perform gvi_platform_access_private.require_access('replay',owner_id);
    if jsonb_typeof(p_snapshot) is distinct from 'object'
        or p_snapshot->>'environment' is distinct from 'historical_replay'
        or p_snapshot->>'schema_version' is distinct from '1'
        or p_snapshot->>'symbol' is null or char_length(p_snapshot->>'symbol') not between 1 and 24
        or char_length(coalesce(p_snapshot->>'review',''))>1000
        or coalesce(p_snapshot->>'last_observed_on','') !~ '^\d{4}-\d{2}-\d{2}$'
        or coalesce(p_snapshot->>'visible_data_sha256','') !~ '^[0-9a-f]{64}$'
        or octet_length(p_snapshot::text)>1500000
        or jsonb_typeof(p_snapshot->'candles') is distinct from 'array'
        or jsonb_typeof(p_snapshot->'events') is distinct from 'array' then
        raise invalid_parameter_value;
    end if;
    if jsonb_array_length(p_snapshot->'candles') not between 1 and 5000
        or jsonb_array_length(p_snapshot->'events')>5000 then
        raise invalid_parameter_value;
    end if;
    if p_snapshot->'candles'->-1->>'day' is distinct from p_snapshot->>'last_observed_on'
        or exists(select 1 from (
            select entry->>'day' as day,lag(entry->>'day') over(order by row_number) as previous
            from jsonb_array_elements(p_snapshot->'candles') with ordinality source(entry,row_number)
        ) ordered where day is null or day !~ '^\d{4}-\d{2}-\d{2}$' or day<=previous) then
        raise invalid_parameter_value;
    end if;
    identity := (p_snapshot->>'replay_id')::uuid;
    if identity is null then raise invalid_parameter_value; end if;
    perform (p_snapshot->>'last_observed_on')::date;
    snapshot_checksum := sha256(convert_to(p_snapshot::text,'UTF8'));
    insert into gvi_replay_private.journals(user_id,replay_id,checksum,snapshot)
        values(owner_id,identity,snapshot_checksum,p_snapshot) on conflict do nothing returning id into journal_id;
    if journal_id is null then
        select j.id into strict journal_id from gvi_replay_private.journals j
          where j.user_id=owner_id and j.replay_id=identity and j.checksum=snapshot_checksum;
    end if;
    return journal_id;
end;
$$;

create function gvi_replay_private.list_journals(p_page integer)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
begin
    perform gvi_platform_access_private.require_access('replay',owner_id);
    if p_page is null or p_page not between 0 and 1000 then raise invalid_parameter_value; end if;
    return (select coalesce(jsonb_agg(jsonb_build_object(
        'id',j.id,'saved_at',j.saved_at,'symbol',j.snapshot->>'symbol',
        'observed_on',j.snapshot->>'last_observed_on','source',j.snapshot->>'source'
    ) order by j.saved_at desc,j.id),'[]') from (
        select * from gvi_replay_private.journals where user_id=owner_id
        order by saved_at desc,id limit 20 offset p_page*20
    ) j);
end;
$$;

create function gvi_replay_private.read_journal(p_id uuid)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare result jsonb;
begin
    perform gvi_platform_access_private.require_access('replay',owner_id);
    select j.snapshot into result from gvi_replay_private.journals j where j.id=p_id and j.user_id=owner_id;
    if not found then raise insufficient_privilege; end if;
    return result;
end;
$$;

create function public.gvi_replay_save_journal(p_snapshot jsonb)
returns uuid language sql security invoker set search_path=''
as $$ select gvi_replay_private.save_journal(p_snapshot); $$;

create function public.gvi_replay_list_journals(p_page integer)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_replay_private.list_journals(p_page); $$;

create function public.gvi_replay_read_journal(p_id uuid)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_replay_private.read_journal(p_id); $$;

revoke all on all functions in schema gvi_replay_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_replay_save_journal(jsonb),public.gvi_replay_list_journals(integer),
    public.gvi_replay_read_journal(uuid) from public,anon,authenticated,service_role;
commit;
