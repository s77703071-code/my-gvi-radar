begin;

create schema gvi_financial_private;
revoke all on schema gvi_financial_private from public,anon,authenticated,service_role;
create table gvi_financial_private.settings (
    singleton boolean primary key default true check(singleton),
    enabled boolean not null default false
);
insert into gvi_financial_private.settings default values;
create table gvi_financial_private.issuers (
    cik text primary key check(cik ~ '^[0-9]{10}$' and cik<>'0000000000'),
    symbol text not null unique check(symbol ~ '^[A-Z]{1,6}(-[A-Z])?$'),
    enabled boolean not null default false,
    next_check timestamptz not null default clock_timestamp(),
    lease uuid,
    lease_until timestamptz,
    last_success_at timestamptz,
    check ((lease is null)=(lease_until is null))
);
create table gvi_financial_private.edgar_facts (
    cik text not null references gvi_financial_private.issuers,
    accession text not null check(accession ~ '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'),
    form text not null check(form in ('10-K','10-Q','10-K/A','10-Q/A')),
    filing_date date not null,
    report_date date not null,
    accepted_at timestamptz not null,
    available_at timestamptz not null,
    source text not null,
    concept text not null,
    unit text not null,
    period_start date,
    period_end date not null,
    amount numeric not null check(amount::text not in ('NaN','Infinity','-Infinity') and abs(amount)<=1e20),
    observed_at timestamptz not null,
    unique nulls not distinct(cik,accession,concept,period_start,period_end),
    check (report_date<=filing_date and accepted_at<=available_at and available_at<=observed_at),
    check (
        (concept='EntityCommonStockSharesOutstanding' and period_end>=report_date
         and period_end<=least(filing_date,(accepted_at at time zone 'America/New_York')::date))
        or (concept<>'EntityCommonStockSharesOutstanding' and period_end<=report_date)
    ),
    check (period_start is null or period_start<period_end),
    check ((concept in ('StockholdersEquity','CommonStockSharesOutstanding','EntityCommonStockSharesOutstanding'))=(period_start is null)),
    check (
        (concept in ('CommonStockSharesOutstanding','EntityCommonStockSharesOutstanding') and unit='shares'
          and amount>0 and amount=trunc(amount))
        or (concept in ('StockholdersEquity','NetIncomeLoss','NetCashProvidedByUsedInOperatingActivities',
                       'PaymentsToAcquirePropertyPlantAndEquipment') and unit='USD')
    )
);
create index edgar_issuer_availability on gvi_financial_private.edgar_facts(cik,available_at desc,accession);
alter table gvi_financial_private.settings enable row level security;
alter table gvi_financial_private.issuers enable row level security;
alter table gvi_financial_private.edgar_facts enable row level security;
revoke all on all tables in schema gvi_financial_private from public,anon,authenticated,service_role;

create function gvi_financial_private.claim_issuer()
returns jsonb language plpgsql security definer set search_path=''
as $$
declare now_at timestamptz := clock_timestamp();
declare target gvi_financial_private.issuers;
begin
    if not exists(select 1 from gvi_financial_private.settings where singleton and enabled for share) then
        return null;
    end if;
    select i.* into target from gvi_financial_private.issuers i
    where i.enabled and i.next_check<=now_at and (i.lease is null or i.lease_until<=now_at)
    order by i.next_check,i.cik limit 1 for update skip locked;
    if not found then
        return null;
    end if;
    update gvi_financial_private.issuers set lease=gen_random_uuid(),lease_until=now_at+interval '3 minutes'
    where cik=target.cik returning * into target;
    return jsonb_build_object('cik',target.cik,'symbol',target.symbol,'lease',target.lease);
end;
$$;

create function gvi_financial_private.finish_issuer(p_cik text,p_lease uuid,p_observed_at timestamptz,p_facts jsonb)
returns text language plpgsql security definer set search_path=''
as $$
declare now_at timestamptz := clock_timestamp();
declare totals integer;
begin
    if not exists(select 1 from gvi_financial_private.settings where singleton and enabled for share) then
        return 'paused';
    end if;
    perform 1 from gvi_financial_private.issuers
    where cik=p_cik and enabled and lease=p_lease and lease_until>now_at for update;
    if not found then
        return 'stale';
    end if;
    if p_facts is null and p_observed_at is null then
        update gvi_financial_private.issuers
        set next_check=now_at+interval '2 hours',lease=null,lease_until=null where cik=p_cik;
        return 'unavailable';
    end if;
    if p_observed_at is null or p_observed_at>now_at or jsonb_typeof(p_facts) is distinct from 'array'
        or octet_length(p_facts::text)>4000000 then
        raise invalid_parameter_value;
    end if;
    totals := jsonb_array_length(p_facts);
    if totals not between 1 and 10000 then
        raise invalid_parameter_value;
    end if;
    if exists (
        select 1 from jsonb_to_recordset(p_facts) as f(
            accession text,source text,filing_date date,report_date date,accepted_at timestamptz
        )
        where accession is null or accession !~ '^[0-9]{10}-[0-9]{2}-[0-9]{6}$'
            or source is null or not starts_with(source,
                'https://www.sec.gov/Archives/edgar/data/' || p_cik::bigint || '/' || replace(accession,'-','') || '/')
            or regexp_replace(source,'^.*/','') !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,149}\.(htm|html)$'
            or length(source)<>length('https://www.sec.gov/Archives/edgar/data/' || p_cik::bigint || '/' ||
                replace(accession,'-','') || '/' || regexp_replace(source,'^.*/',''))
            or (accepted_at at time zone 'America/New_York')::date<report_date
            or accepted_at>p_observed_at or filing_date<report_date
    ) then
        raise invalid_parameter_value using message='Unverified SEC accession or publication evidence';
    end if;

    insert into gvi_financial_private.edgar_facts(cik,accession,form,filing_date,report_date,
        accepted_at,available_at,source,concept,unit,period_start,period_end,amount,observed_at)
    select p_cik,f.accession,f.form,f.filing_date,f.report_date,f.accepted_at,
        greatest(f.accepted_at,f.filing_date::timestamp at time zone 'America/New_York'),
        f.source,f.concept,f.unit,f.period_start,f.period_end,f.amount,p_observed_at
    from jsonb_to_recordset(p_facts) as f(
        accession text,form text,filing_date date,report_date date,accepted_at timestamptz,source text,
        concept text,unit text,period_start date,period_end date,amount numeric
    ) on conflict do nothing;

    if exists (
        select 1 from jsonb_to_recordset(p_facts) as f(
            accession text,form text,filing_date date,report_date date,accepted_at timestamptz,source text,
            concept text,unit text,period_start date,period_end date,amount numeric
        )
        where not exists(select 1 from gvi_financial_private.edgar_facts saved
            where saved.cik=p_cik and saved.accession=f.accession and saved.concept=f.concept
            and saved.period_start is not distinct from f.period_start and saved.period_end=f.period_end
            and (saved.form,saved.filing_date,saved.report_date,saved.accepted_at,saved.source,saved.unit,saved.amount)
                =(f.form,f.filing_date,f.report_date,f.accepted_at,f.source,f.unit,f.amount))
    ) then
        raise exception using errcode='22023',message='A previously archived SEC fact disagrees with the new response';
    end if;
    update gvi_financial_private.issuers set last_success_at=now_at,
        next_check=now_at+interval '24 hours',lease=null,lease_until=null where cik=p_cik;
    return 'saved';
end;
$$;

create function gvi_financial_private.read_edgar_facts(p_symbol text,p_before timestamptz,p_observed_only boolean)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
begin
    perform gvi_simulation_private.verified_owner();
    if p_before is null or p_before>statement_timestamp() or p_symbol is null or p_observed_only is null
        or p_symbol !~ '^[A-Z]{1,6}(-[A-Z])?$' then
        raise invalid_parameter_value;
    end if;
    return (
        select coalesce(jsonb_agg(to_jsonb(f) || jsonb_build_object('amount',f.amount::text)
            order by f.available_at desc,f.accession,f.concept,f.period_end desc),'[]')
        from (select x.accession,x.form,x.source,x.concept,x.unit,x.period_start,x.period_end,x.amount,
                     x.available_at,x.accepted_at,x.report_date,x.observed_at
              from gvi_financial_private.issuers i join gvi_financial_private.edgar_facts x using(cik)
              where i.symbol=p_symbol and x.available_at<p_before
                and (not p_observed_only or x.observed_at<p_before)
              order by x.available_at desc,x.accession,x.concept,x.period_end desc,x.period_start desc limit 200) f
    );
end;
$$;

create function public.gvi_edgar_facts(p_symbol text,p_before timestamptz)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_financial_private.read_edgar_facts(p_symbol,p_before,false); $$;

create function public.gvi_edgar_observed_facts(p_symbol text,p_before timestamptz)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_financial_private.read_edgar_facts(p_symbol,p_before,true); $$;

revoke all on all functions in schema gvi_financial_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_edgar_facts(text,timestamptz),public.gvi_edgar_observed_facts(text,timestamptz)
    from public,anon,authenticated,service_role;
commit;
