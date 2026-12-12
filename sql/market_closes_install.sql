begin;

create schema gvi_market_close_private;
revoke all on schema gvi_market_close_private from public,anon,authenticated,service_role;

create table gvi_market_close_private.closes (
    symbol text not null,
    trading_day date not null,
    price numeric(20,8) not null check (price>0),
    observed_at timestamptz not null,
    primary key (symbol,trading_day,observed_at)
);
alter table gvi_market_close_private.closes enable row level security;
revoke all on gvi_market_close_private.closes from public,anon,authenticated,service_role;

create table gvi_market_close_private.us_closes (
    symbol text not null check (symbol ~ '^[A-Z]{1,6}(\.[A-Z])?$'),
    trading_day date not null,
    market text not null check (market in ('XNAS','XNYS')),
    price numeric(20,8) not null check (price>0 and price<1000000000000),
    sip_ns bigint not null,
    observed_at timestamptz not null,
    primary key (symbol,trading_day,observed_at)
);
alter table gvi_market_close_private.us_closes enable row level security;
revoke all on gvi_market_close_private.us_closes from public,anon,authenticated,service_role;

create function gvi_market_close_private.valid_taiwan_symbol(p_symbol text)
returns boolean language sql immutable set search_path=''
as $$
    select coalesce(p_symbol ~ '^(00[0-9]{2,3}[A-Z]?|[1-9][0-9]{3}[A-Z]?)\.(TW|TWO)$'
        and p_symbol !~ '^00[0-9]{3}[KMSC]\.',false);
$$;

create function gvi_market_close_private.ingest_taiwan(
    p_market text,p_day date,p_observed timestamptz,p_prices jsonb
)
returns integer language plpgsql security definer set search_path=''
as $$
declare ingested integer;
begin
    if p_market is null or p_market not in ('TW','TWO') or p_day is null or p_observed is null
        or not isfinite(p_day) or not isfinite(p_observed)
        or p_day<date '2020-01-01' or extract(isodow from p_day)>5
        or p_observed>clock_timestamp()
        or (p_day+time '13:33') at time zone 'Asia/Taipei'>p_observed
        or jsonb_typeof(p_prices) is distinct from 'object' then
        raise invalid_parameter_value;
    end if;
    if octet_length(p_prices::text)>160000 or exists (
        select 1 from jsonb_each(p_prices) r
        where not gvi_market_close_private.valid_taiwan_symbol(r.key)
           or split_part(r.key,'.',2)<>p_market
           or jsonb_typeof(r.value)<>'string'
           or (r.value#>>'{}') !~ '^[0-9]{1,12}(\.[0-9]{1,8})?$'
    ) then raise invalid_parameter_value; end if;
    perform pg_advisory_xact_lock(hashtext('taiwan-close:'||p_market),p_day-date '2020-01-01');
    insert into gvi_market_close_private.closes (symbol,trading_day,price,observed_at)
        select r.key,p_day,r.value::numeric,p_observed from jsonb_each_text(p_prices) r
        left join lateral (
            select c.price,c.observed_at from gvi_market_close_private.closes c
            where c.symbol=r.key and c.trading_day=p_day
            order by c.observed_at desc limit 1
        ) previous on true
        where previous.observed_at is null
           or (p_observed>previous.observed_at and r.value::numeric<>previous.price);
    get diagnostics ingested=row_count;
    return ingested;
end;
$$;

create function gvi_market_close_private.read_taiwan(p_symbol text,p_as_of timestamptz)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
begin
    perform gvi_simulation_private.verified_owner();
    if not gvi_market_close_private.valid_taiwan_symbol(p_symbol) or p_as_of is null
        or not isfinite(p_as_of) or p_as_of>statement_timestamp() then
        raise invalid_parameter_value;
    end if;
    return (select jsonb_build_object('symbol',symbol,'trading_day',trading_day,
                'currency','TWD','source',case when right(symbol,3)='.TW' then 'TWSE' else 'TPEx' end,
                'price',price::text,'observed_at',observed_at)
            from gvi_market_close_private.closes
            where symbol=p_symbol and observed_at<=p_as_of
            order by trading_day desc,observed_at desc limit 1);
end;
$$;

create function public.gvi_read_taiwan_official_close(p_symbol text)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_market_close_private.read_taiwan(p_symbol,statement_timestamp()); $$;

create function gvi_market_close_private.ingest_us(
    p_symbol text,p_day date,p_market text,p_price numeric,p_sip_ns bigint,
    p_close timestamptz,p_observed timestamptz
)
returns boolean language plpgsql security definer set search_path=''
as $$
declare prior gvi_market_close_private.us_closes;
declare reported_sec bigint := p_sip_ns/1000000000;
begin
    if p_symbol is null or p_symbol !~ '^[A-Z]{1,6}(\.[A-Z])?$' or p_day is null
        or p_market is null or p_market not in ('XNAS','XNYS')
        or p_price is null or not (p_price>0 and p_price<1000000000000) or scale(p_price)>8
        or p_sip_ns is null or p_close is null or p_observed is null
        or not isfinite(p_day) or not isfinite(p_close) or not isfinite(p_observed)
        or p_day<date '2020-01-01' or extract(isodow from p_day)>5
        or p_day<>(p_close at time zone 'America/New_York')::date
        or (p_close at time zone 'America/New_York')::time not in (time '13:00',time '16:00')
        or reported_sec<extract(epoch from p_close) or reported_sec>=extract(epoch from p_close)+300
        or p_sip_ns>extract(epoch from p_observed)*1000000000 or p_observed>clock_timestamp() then
        raise invalid_parameter_value;
    end if;
    perform pg_advisory_xact_lock(hashtext('us-close:'||p_symbol),p_day-date '2020-01-01');
    select * into prior from gvi_market_close_private.us_closes
        where symbol=p_symbol and trading_day=p_day order by observed_at desc limit 1;
    if found and (p_observed<=prior.observed_at or (prior.market,prior.price,prior.sip_ns)
                  is not distinct from (p_market,p_price,p_sip_ns)) then return false; end if;
    insert into gvi_market_close_private.us_closes values(p_symbol,p_day,p_market,p_price,p_sip_ns,p_observed);
    return true;
end;
$$;

create function gvi_market_close_private.read_us(p_symbol text)
returns jsonb language plpgsql stable security definer set search_path=''
as $$
begin
    perform gvi_simulation_private.verified_owner();
    if p_symbol is null or p_symbol !~ '^[A-Z]{1,6}(\.[A-Z])?$' then raise invalid_parameter_value; end if;
    return (select jsonb_build_object('symbol',symbol,'trading_day',trading_day,'market',market,
                'currency','USD','source','Massive','price',price::text,'sip_ns',sip_ns::text,'observed_at',observed_at)
            from gvi_market_close_private.us_closes where symbol=p_symbol
            order by trading_day desc,observed_at desc limit 1);
end;
$$;

create function public.gvi_read_us_official_close(p_symbol text)
returns jsonb language sql stable security invoker set search_path=''
as $$ select gvi_market_close_private.read_us(p_symbol); $$;

revoke all on all functions in schema gvi_market_close_private from public,anon,authenticated,service_role;
revoke all on function public.gvi_read_taiwan_official_close(text),public.gvi_read_us_official_close(text)
    from public,anon,authenticated,service_role;
commit;
