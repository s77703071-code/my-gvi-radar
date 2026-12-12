begin;

create table gvi_competition_private.short_borrow_imports (
    event_id uuid not null references gvi_competition_private.short_policies(event_id),
    import_id uuid not null,
    reviewer_id uuid references auth.users(id) on delete set null,
    file_sha256 text not null check (file_sha256 ~ '^[0-9a-f]{64}$'),
    review jsonb not null check (jsonb_typeof(review)='array'),
    received_at timestamptz not null default clock_timestamp(),
    primary key(event_id,import_id)
);
alter table gvi_competition_private.short_borrow_imports enable row level security;
revoke all on gvi_competition_private.short_borrow_imports from public,anon,authenticated,service_role;

create function gvi_competition_private.open_short_borrow_imports()
returns jsonb language plpgsql stable security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare d date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
declare market_close timestamptz := (d+time '13:30') at time zone 'Asia/Taipei';
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if not gvi_competition_private.can_publish() then raise insufficient_privilege; end if;
    return (
        select coalesce(jsonb_agg(jsonb_build_object('id',e.id,'name',e.name,'symbols',p.policy->'symbols')
            order by e.starts_at,e.id),'[]'::jsonb)
        from gvi_competition_private.events e join gvi_competition_private.short_policies p on p.event_id=e.id
        where e.state='running' and e.starts_at<=statement_timestamp()
          and statement_timestamp()<market_close and ((d+time '13:33') at time zone 'Asia/Taipei')<e.ends_at
    );
end;
$$;

create function gvi_competition_private.save_short_borrow_import(
    p_event uuid,p_import uuid,p_sha256 text,p_items jsonb,p_reviewed boolean
)
returns jsonb language plpgsql security definer set search_path=''
as $$
declare owner_id uuid := gvi_simulation_private.verified_owner();
declare existing gvi_competition_private.short_borrow_imports;
declare target gvi_competition_private.events;
declare input gvi_competition_private.short_borrow_observations;
declare item jsonb;
declare report_day date;
declare stamp text;
declare seen text[] := '{}';
declare d date := (clock_timestamp() at time zone 'Asia/Taipei')::date;
declare market_close timestamptz := (d+time '13:30') at time zone 'Asia/Taipei';
begin
    perform gvi_platform_access_private.require_access('competition',owner_id);
    if not gvi_competition_private.can_publish() then raise insufficient_privilege; end if;
    if p_event is null or p_import is null or p_reviewed is not true or coalesce(p_sha256,'') !~ '^[0-9a-f]{64}$'
        or jsonb_typeof(p_items) is distinct from 'array' or not jsonb_array_length(p_items) between 1 and 10
        or octet_length(p_items::text)>18000 then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtextextended('short borrow import/'||p_event::text,0));
    select * into existing from gvi_competition_private.short_borrow_imports
        where event_id=p_event and import_id=p_import;
    if found then
        if (existing.reviewer_id,existing.file_sha256,existing.review) is distinct from (owner_id,p_sha256,p_items) then
            raise invalid_parameter_value;
        end if;
        return jsonb_build_object('import_id',p_import,'reviewed',jsonb_array_length(p_items));
    end if;
    select e.* into target from gvi_competition_private.events e
      join gvi_competition_private.short_policies p on p.event_id=e.id
      where e.id=p_event and e.state='running' and e.starts_at<=clock_timestamp() for share of e;
    if not found or clock_timestamp()>=market_close or ((d+time '13:33') at time zone 'Asia/Taipei')>=target.ends_at then
        raise exception using errcode='22023',message='券源須在有效賽期且於台北 13:30 前封存';
    end if;
    stamp := to_char(d,'YYYYMMDD');
    for item in select value from jsonb_array_elements(p_items) loop
        if jsonb_typeof(item) is distinct from 'object' or item-array[
            'symbol','trading_day','observed_at','valid_through','borrow_shares','market_limit','annual_rate_pct',
            'cash_compensation_supported','exchange_status_source','exchange_delivery_source','exchange_limit_source',
            'limit_report_day'] <> '{}'::jsonb
            or coalesce(item->>'symbol','') !~ '^[1-9][0-9]{3}\.TW$' or (item->>'symbol')=any(seen)
            or item->>'trading_day' is distinct from d::text
            or coalesce(item->>'limit_report_day','') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            or coalesce(item->>'observed_at','') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
            or coalesce(item->>'valid_through','') !~ '(Z|[+-][0-9]{2}:[0-9]{2})$'
            or jsonb_typeof(item->'borrow_shares') is distinct from 'number'
            or jsonb_typeof(item->'market_limit') is distinct from 'number'
            or item->>'borrow_shares' !~ '^[0-9]{1,10}$'
            or item->>'market_limit' !~ '^[0-9]{1,10}$'
            or jsonb_typeof(item->'cash_compensation_supported') is distinct from 'boolean'
            or coalesce(item->>'annual_rate_pct','') !~ '^(0|[1-9][0-9]?)(\.[0-9]{1,6})?$'
            or item->>'exchange_status_source' is distinct from
               ('https://www.twse.com.tw/exchangeReport/TWT92U?response=html&date='||stamp)
            or item->>'exchange_delivery_source' is distinct from
               ('https://www.twse.com.tw/exchangeReport/TWT85U?response=html&date='||stamp) then
            raise invalid_parameter_value;
        end if;
        report_day := (item->>'limit_report_day')::date;
        if report_day>=d or report_day<d-15 or item->>'exchange_limit_source' is distinct from
            ('https://www.twse.com.tw/exchangeReport/TWT93U?response=html&date='||to_char(report_day,'YYYYMMDD')) then
            raise invalid_parameter_value;
        end if;
        input := jsonb_populate_record(null::gvi_competition_private.short_borrow_observations,item);
        input.event_id := p_event;
        input.evidence_sha256 := p_sha256;
        if clock_timestamp()>=market_close then raise invalid_parameter_value; end if;
        perform gvi_competition_private.record_short_borrow_observation(input);
        seen := array_append(seen,input.symbol);
    end loop;
    if clock_timestamp()>=market_close then raise invalid_parameter_value; end if;
    insert into gvi_competition_private.short_borrow_imports(event_id,import_id,reviewer_id,file_sha256,review)
        values(p_event,p_import,owner_id,p_sha256,p_items);
    return jsonb_build_object('import_id',p_import,'reviewed',jsonb_array_length(p_items));
exception
    when invalid_text_representation or invalid_datetime_format or datetime_field_overflow
         or numeric_value_out_of_range or integrity_constraint_violation then
        raise exception using errcode='22023',message='券源數字、證據來源或收盤時間未通過核對';
end;
$$;

create function public.gvi_open_short_borrow_imports()
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_competition_private.open_short_borrow_imports(); $$;
create function public.gvi_save_short_borrow_import(
    p_event uuid,p_import uuid,p_sha256 text,p_items jsonb,p_reviewed boolean
)
returns jsonb language sql security invoker set search_path=''
as $$ select gvi_competition_private.save_short_borrow_import($1,$2,$3,$4,$5); $$;

revoke all on function gvi_competition_private.open_short_borrow_imports(),
    gvi_competition_private.save_short_borrow_import(uuid,uuid,text,jsonb,boolean),
    public.gvi_open_short_borrow_imports(),public.gvi_save_short_borrow_import(uuid,uuid,text,jsonb,boolean)
from public,anon,authenticated,service_role;
commit;
