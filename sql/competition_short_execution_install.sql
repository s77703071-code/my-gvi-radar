begin;

create function gvi_competition_private.place_short_for_owner(
    p_owner uuid,p_event uuid,p_operation uuid,p_symbol text,p_side text,p_shares integer,
    p_day date,p_accepted_at timestamptz,p_force_case uuid default null,p_expected_observed timestamptz default null
)
returns jsonb language plpgsql security invoker set search_path=''
as $$
declare event gvi_competition_private.events;
declare account gvi_simulation_private.accounts;
declare rule gvi_competition_private.locked_trade_rules;
declare position gvi_competition_private.short_positions;
declare forced_case gvi_competition_private.short_forced_covers;
declare receipt gvi_competition_private.short_fills;
declare quote gvi_simulation_private.close_observations;
declare borrow gvi_competition_private.short_borrow_observations;
declare policy jsonb;
declare marks jsonb;
declare sold_today bigint;
declare account_sold_today bigint;
declare quantity_after bigint;
declare order_price numeric(28,12);
declare gross numeric;
declare fees numeric(32,12);
declare taxes numeric(32,12);
declare cash_after numeric(32,12);
declare exposure numeric;
declare equity_after numeric;
declare deficit numeric := 0;
begin
    perform gvi_platform_access_private.require_access('competition',p_owner);
    if p_event is null or p_operation is null or p_symbol is null or p_side is null or p_side not in ('short','cover')
        or p_shares is null or p_shares<1000 or p_shares%1000<>0 or p_day is null
        or p_accepted_at is null or p_accepted_at>statement_timestamp() then
        raise exception using errcode='22023',message='空單委託或交易日期無效';
    end if;
    select * into event from gvi_competition_private.events where id=p_event and kind='trading' for share;
    select * into account from gvi_simulation_private.accounts
      where venue='competition' and competition_id=p_event and user_id=p_owner for update;
    if event.id is null or account.id is null then
        raise exception using errcode='42501',message='查無該場空單競賽帳本';
    end if;
    if p_force_case is not null then
        select * into forced_case from gvi_competition_private.short_forced_covers
            where id=p_force_case and account_id=account.id and symbol=p_symbol for update;
        if not found or p_operation<>p_force_case or p_side<>'cover' or p_day<=forced_case.triggered_on then
            raise exception using errcode='22023',message='強制回補識別、方向或估值日期無法核對';
        end if;
    elsif exists(select 1 from gvi_competition_private.short_forced_covers where id=p_operation) then
        raise exception using errcode='22023',message='交易識別已屬於強制回補';
    end if;
    select * into receipt from gvi_competition_private.short_fills
      where account_id=account.id and operation_id=p_operation;
    if found then
        if (receipt.symbol,receipt.side,receipt.shares,receipt.trading_day) is distinct from (p_symbol,p_side,p_shares,p_day)
            or (p_expected_observed is not null and receipt.quote_observed_at<>p_expected_observed) then
            raise exception using errcode='22023',message='交易識別已對應另一筆委託';
        end if;
        return to_jsonb(receipt)-'account_id';
    end if;
    if exists(select 1 from gvi_simulation_private.fills where account_id=account.id and operation_id=p_operation) then
        raise exception using errcode='22023',message='交易識別已對應原競賽委託';
    end if;
    select short.policy into policy from gvi_competition_private.short_policies short where short.event_id=p_event;
    select * into rule from gvi_competition_private.locked_trade_rules where event_id=p_event and symbol=p_symbol;
    if event.state<>'running' or p_accepted_at<event.starts_at or p_accepted_at>=event.ends_at
        or (p_accepted_at at time zone 'Asia/Taipei')::date<>p_day
        or not exists(select 1 from gvi_competition_private.entrants
                      where event_id=p_event and qualified
                        and (user_id=p_owner or (bot_key is not null and id=p_owner and ai_mode='autonomous')))
        or rule.event_id is null or policy is null or not (policy->'symbols' ? p_symbol)
        or (p_force_case is null and p_shares>rule.max_order_shares) then
        raise exception using errcode='22023',message='賽期、資格、標的或單筆限制不符';
    end if;
    select * into position from gvi_competition_private.short_positions where account_id=account.id and symbol=p_symbol;
    if p_force_case is not null and (forced_case.status<>'pending' or p_shares is distinct from position.shares
        or exists(select 1 from gvi_simulation_private.close_observations
                   where symbol=p_symbol and trading_day>forced_case.triggered_on and trading_day<p_day
                     and observed_at<=p_accepted_at and observed_at>=event.starts_at)) then
        raise exception using errcode='22023',message='強制回補須使用下一可驗證收盤及剩餘股數';
    end if;
    select * into quote from gvi_simulation_private.close_observations
        where symbol=p_symbol and trading_day=p_day and source='TWSE'
            and observed_at>=greatest(event.starts_at,(p_day+time '13:33') at time zone 'Asia/Taipei')
            and observed_at<=p_accepted_at
        order by observed_at desc limit 1;
    if not found or (p_expected_observed is not null and quote.observed_at<>p_expected_observed) then
        raise exception using errcode='22023',message='未取得本場可用的正式收盤價';
    end if;
    quantity_after := coalesce(position.shares,0);
    if p_side='short' then
        quantity_after := quantity_after + p_shares;
        if exists(select 1 from gvi_competition_private.short_fee_charges where account_id=account.id and amount_paid<amount)
            or exists(select 1 from gvi_competition_private.short_dividend_charges where account_id=account.id and amount_paid<amount)
            or exists(select 1 from gvi_competition_private.short_cover_deficits where account_id=account.id and amount_paid<amount)
            or exists(select 1 from gvi_competition_private.short_forced_covers where account_id=account.id and status='pending') then
            raise exception using errcode='22023',message='本場仍有未付費用、資金缺口或待回補委託';
        end if;
        if quantity_after>rule.max_position_shares or exists (
            select 1 from gvi_simulation_private.positions where account_id=account.id and symbol=p_symbol
        ) then
            raise exception using errcode='22023',message='超出部位上限或同標的已有多頭持倉';
        end if;
        select * into borrow from gvi_competition_private.short_borrow_at_close(p_event,p_symbol,p_day,quote.observed_at,p_accepted_at);
        if borrow.event_id is null or not borrow.cash_compensation_supported
            or borrow.annual_rate_pct>(policy->>'max_annual_borrow_pct')::numeric then
            raise exception using errcode='22023',message='券源資料或年化券費未通過查核';
        end if;
        perform pg_advisory_xact_lock(hashtextextended(concat_ws('/',p_event::text,p_symbol,p_day::text),1));
        select coalesce(sum(f.shares),0),coalesce(sum(f.shares) filter(where f.account_id=account.id),0)
        into sold_today,account_sold_today
        from gvi_competition_private.short_fills f join gvi_simulation_private.accounts a on a.id=f.account_id
        where a.competition_id=p_event and f.symbol=p_symbol and f.trading_day=p_day and f.side='short';
        order_price := quote.price*(1-rule.slippage_rate);
        if (borrow.min_sell_price is not null and order_price<borrow.min_sell_price)
            or p_shares+sold_today>borrow.market_limit or p_shares+account_sold_today>borrow.borrow_shares then
            raise exception using errcode='22023',message='超過券源、市場限額或平盤限制';
        end if;
    else
        quantity_after := quantity_after - p_shares;
        if quantity_after<0 then
            raise exception using errcode='22023',message='回補超出本場空單股數';
        end if;
        order_price := quote.price*(1+rule.slippage_rate);
    end if;
    gross := order_price*p_shares;
    fees := round(gross*rule.commission_rate,12);
    taxes := case when p_side='short' then round(gross*rule.sell_tax_rate,12) else 0 end;
    cash_after := account.cash + (case when p_side='short' then gross else -gross end)-fees-taxes;
    if cash_after<0 then
        if p_force_case is null then
            raise exception using errcode='22023',message='競賽可用現金不足以完成回補';
        end if;
        deficit := -cash_after;
        cash_after := 0;
    end if;
    if p_side='short' then
        marks := gvi_competition_private.short_portfolio_mark(p_event,account.id,p_day,p_accepted_at);
        if marks->>'status' is distinct from 'complete' then
            raise exception using errcode='22023',message='現有部位缺少同日估值';
        end if;
        exposure := (marks->>'short_liability')::numeric + quote.price*p_shares;
        equity_after := cash_after+(marks->>'long_value')::numeric-exposure;
        if equity_after<=0 or equity_after<exposure*(policy->>'initial_margin_pct')::numeric/100
            or exposure>equity_after*(policy->>'max_exposure_pct')::numeric/100 then
            raise exception using errcode='22023',message='不符合初始保證金或曝險上限';
        end if;
    end if;
    update gvi_simulation_private.accounts set cash=cash_after where id=account.id;
    if quantity_after=0 then
        delete from gvi_competition_private.short_positions where account_id=account.id and symbol=p_symbol;
    elsif p_side='cover' then
        update gvi_competition_private.short_positions set shares=quantity_after where account_id=account.id and symbol=p_symbol;
    else
        insert into gvi_competition_private.short_positions values (
            account.id,p_symbol,quantity_after,
            ((coalesce(position.shares,0)*coalesce(position.average_entry_price,0))+gross)/quantity_after
        ) on conflict (account_id,symbol) do update set shares=excluded.shares,average_entry_price=excluded.average_entry_price;
    end if;
    insert into gvi_competition_private.short_fills
        (account_id,operation_id,symbol,side,shares,trading_day,quote_observed_at,borrow_observed_at,
         execution_price,commission,tax,executed_at)
    values (account.id,p_operation,p_symbol,p_side,p_shares,p_day,quote.observed_at,borrow.observed_at,
            order_price,fees,taxes,p_accepted_at)
    returning * into receipt;
    if p_force_case is not null then
        if deficit>0 then
            insert into gvi_competition_private.short_cover_deficits(account_id,operation_id,amount)
                values (account.id,p_operation,deficit);
        end if;
        update gvi_competition_private.short_forced_covers set status='executed',resolved_at=p_accepted_at
            where id=p_force_case;
    end if;
    return to_jsonb(receipt)-'account_id';
end;
$$;

create function gvi_competition_private.guard_existing_contest_fill()
returns trigger language plpgsql security invoker set search_path=''
as $$
begin
    if exists(select 1 from gvi_competition_private.short_fills
              where account_id=new.account_id and operation_id=new.operation_id) then
        raise exception using errcode='22023',message='交易識別已對應空單委託';
    end if;
    if exists(select 1 from gvi_competition_private.short_positions where account_id=new.account_id) then
        raise exception using errcode='22023',message='持有空單時原多頭下單流程暫停';
    end if;
    if new.side='buy' and (
        exists(select 1 from gvi_competition_private.short_fee_charges where account_id=new.account_id and amount_paid<amount)
        or exists(select 1 from gvi_competition_private.short_dividend_charges where account_id=new.account_id and amount_paid<amount)
        or exists(select 1 from gvi_competition_private.short_cover_deficits where account_id=new.account_id and amount_paid<amount)
    ) then
        raise exception using errcode='22023',message='本場仍有未付借券費、股利補償或回補缺口';
    end if;
    return new;
end;
$$;
create trigger contest_short_blocks_legacy_fill before insert on gvi_simulation_private.fills
    for each row execute function gvi_competition_private.guard_existing_contest_fill();

revoke all on function gvi_competition_private.place_short_for_owner(uuid,uuid,uuid,text,text,integer,date,timestamptz,uuid,timestamptz),
    gvi_competition_private.guard_existing_contest_fill() from public, anon, authenticated, service_role;
commit;
