begin;

create function gvi_market_close_private.read_simulation_taiwan_close(p_symbol text, p_at timestamptz)
returns jsonb language sql stable security definer set search_path=''
as $$
    with latest as (
        select q.trading_day, q.price, q.observed_at
        from gvi_market_close_private.closes q
        join gvi_simulation_private.costs c using (symbol)
        where p_symbol in ('2330.TW', '3293.TWO') and q.symbol = p_symbol
          and isfinite(p_at) and p_at <= statement_timestamp()
          and q.trading_day = (p_at at time zone 'Asia/Taipei')::date
          and (q.observed_at at time zone 'Asia/Taipei')::date = q.trading_day
          and (q.observed_at at time zone 'Asia/Taipei')::time >= time '13:33'
          and q.observed_at <= p_at
        order by q.observed_at desc
        limit 1
    )
    select jsonb_build_object('trading_day', q.trading_day, 'price', q.price::text, 'observed_at', q.observed_at)
    from latest q
    where q.price < 1000000000000 and q.price = round(q.price, 4);
$$;

revoke all on function gvi_market_close_private.read_simulation_taiwan_close(text,timestamptz)
from public,anon,authenticated,service_role;
commit;
