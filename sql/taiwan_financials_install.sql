begin;

create table gvi_financial_private.taiwan_settings (
    singleton boolean primary key default true check(singleton),
    enabled boolean not null default false
);
insert into gvi_financial_private.taiwan_settings default values;
create table gvi_financial_private.taiwan_issuers (
    symbol text primary key check(symbol ~ '^[0-9]{4}\.(TW|TWO)$'),
    enabled boolean not null default false,
    next_check timestamptz not null default clock_timestamp(),
    lease uuid,
    lease_until timestamptz,
    last_success_at timestamptz,
    check ((lease is null)=(lease_until is null))
);
create table gvi_financial_private.taiwan_statements (
    symbol text not null references gvi_financial_private.taiwan_issuers,
    dataset text not null check(dataset in ('twse_income','twse_balance','tpex_income','tpex_balance')),
    report_year smallint not null,
    report_quarter smallint not null check(report_quarter between 1 and 4),
    table_date date not null,
    observed_at timestamptz not null,
    fields jsonb not null,
    primary key(symbol,dataset,observed_at),
    check (report_year<=extract(year from table_date) and
        table_date<=(observed_at at time zone 'Asia/Taipei')::date)
);
alter table gvi_financial_private.taiwan_settings enable row level security;
alter table gvi_financial_private.taiwan_issuers enable row level security;
alter table gvi_financial_private.taiwan_statements enable row level security;
revoke all on gvi_financial_private.taiwan_settings,gvi_financial_private.taiwan_issuers,
    gvi_financial_private.taiwan_statements from public,anon,authenticated,service_role;

create function gvi_financial_private.claim_taiwan_issuer()
returns jsonb language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare target gvi_financial_private.taiwan_issuers;
begin
    if not exists(select 1 from gvi_financial_private.taiwan_settings where singleton and enabled for share) then
        return null;
    end if;
    select i.* into target from gvi_financial_private.taiwan_issuers i
    where i.enabled and i.next_check<=checked_at and (i.lease is null or i.lease_until<=checked_at)
    order by i.next_check,i.symbol limit 1 for update skip locked;
    if not found then
        return null;
    end if;
    update gvi_financial_private.taiwan_issuers set lease=gen_random_uuid(),lease_until=checked_at+interval '3 minutes'
    where symbol=target.symbol returning * into target;
    return jsonb_build_object('symbol',target.symbol,'lease',target.lease);
end;
$$;

create function gvi_financial_private.finish_taiwan_issuer(p_symbol text,p_lease uuid,p_records jsonb)
returns text language plpgsql security definer set search_path=''
as $$
declare checked_at timestamptz := clock_timestamp();
declare item record;
declare previous gvi_financial_private.taiwan_statements;
declare requested integer;
declare expected text[];
begin
    if not exists(select 1 from gvi_financial_private.taiwan_settings where singleton and enabled for share) then
        return 'paused';
    end if;
    perform 1 from gvi_financial_private.taiwan_issuers
    where symbol=p_symbol and enabled and lease=p_lease and lease_until>checked_at for update;
    if not found then
        return 'stale';
    end if;
    if p_records is null then
        update gvi_financial_private.taiwan_issuers
        set next_check=checked_at+interval '2 hours',lease=null,lease_until=null where symbol=p_symbol;
        return 'unavailable';
    end if;
    if jsonb_typeof(p_records) is distinct from 'array' or octet_length(p_records::text)>10000 then
        raise invalid_parameter_value;
    end if;
    requested := jsonb_array_length(p_records);
    if requested not between 1 and 2
        or (select count(distinct x.dataset) from jsonb_to_recordset(p_records) as x(dataset text))<>requested then
        raise invalid_parameter_value;
    end if;
    for item in select * from jsonb_to_recordset(p_records) as x(
        dataset text,year smallint,quarter smallint,table_date date,observed_at timestamptz,fields jsonb
    )
    loop
        if item.dataset not in ('twse_income','twse_balance','tpex_income','tpex_balance')
            or (item.dataset like 'twse_%')<>(right(p_symbol,3)='.TW')
            or item.observed_at is null or item.observed_at>checked_at
            or jsonb_typeof(item.fields) is distinct from 'object' then
            raise invalid_parameter_value;
        end if;
        expected := case when item.dataset like '%_income' then
            array['營業收入','營業利益（損失）','本期淨利（淨損）','淨利（淨損）歸屬於母公司業主','基本每股盈餘（元）']
            else array['資產總計','負債總計','權益總計','歸屬於母公司業主之權益合計','每股參考淨值'] end;
        if not item.fields ?& expected or (select count(*) from jsonb_object_keys(item.fields))<>cardinality(expected)
            or not exists(select 1 from jsonb_each(item.fields) f where jsonb_typeof(f.value)='string')
            or exists(select 1 from jsonb_each(item.fields) f
                      where jsonb_typeof(f.value) not in ('null','string')
                         or (jsonb_typeof(f.value)='string' and
                             (length(f.value#>>'{}')>40 or (f.value#>>'{}') !~ '^[+-]?[0-9]+(\.[0-9]+)?$'))) then
            raise invalid_parameter_value;
        end if;
        select s.* into previous from gvi_financial_private.taiwan_statements s
        where symbol=p_symbol and dataset=item.dataset order by observed_at desc limit 1;
        if found then
            if (previous.report_year,previous.report_quarter,previous.table_date,previous.fields)
                is not distinct from (item.year,item.quarter,item.table_date,item.fields) then
                continue;
            end if;
            if previous.observed_at>=item.observed_at or previous.table_date>item.table_date then
                raise exception using errcode='22023',message='Taiwan financial observation is older than the archived version';
            end if;
        end if;
        insert into gvi_financial_private.taiwan_statements values(
            p_symbol,item.dataset,item.year,item.quarter,item.table_date,item.observed_at,item.fields);
    end loop;
    update gvi_financial_private.taiwan_issuers set
        last_success_at=case when requested=2 then checked_at else last_success_at end,
        next_check=checked_at+case when requested=2 then interval '24 hours' else interval '2 hours' end,
        lease=null,lease_until=null where symbol=p_symbol;
    return case when requested=2 then 'saved' else 'partial' end;
end;
$$;

create function gvi_financial_private.read_taiwan_statements(p_symbol text,p_before timestamptz)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
begin
    perform gvi_simulation_private.verified_owner();
    if p_before is null or p_before>statement_timestamp() or p_symbol is null or p_symbol !~ '^[0-9]{4}\.(TW|TWO)$' then
        raise invalid_parameter_value;
    end if;
    return (select coalesce(jsonb_agg(to_jsonb(x) order by x.observed_at desc,x.dataset),'[]')
        from (select dataset,report_year,report_quarter,table_date,observed_at,fields
              from gvi_financial_private.taiwan_statements where symbol=p_symbol and observed_at<p_before
              order by observed_at desc,dataset limit 50) x);
end;
$$;

create function public.gvi_taiwan_financial_statements(p_symbol text,p_before timestamptz)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_financial_private.read_taiwan_statements(p_symbol,p_before); $$;

revoke all on function gvi_financial_private.claim_taiwan_issuer(),
    gvi_financial_private.finish_taiwan_issuer(text,uuid,jsonb),
    gvi_financial_private.read_taiwan_statements(text,timestamptz),
    public.gvi_taiwan_financial_statements(text,timestamptz) from public,anon,authenticated,service_role;
commit;
