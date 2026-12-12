"""Reconcile isolated TPEx vendor gaps against adjacent official unadjusted prices."""

import re

import numpy as np

from .backtest_actions import OHLCV
from .backtest_execution import NUMBER
from .hedge_grid_twse import PRICES, check_gap_distributions, finalized_gap_rows, prepare_gap_rows
from .tpex_cash_distributions import read_tpex_distribution_table
from .tpex_order_history import _prices, read_tpex_close_row


def reconcile_tpex_price_gaps(symbol, frame, sessions, *, read_daily=read_tpex_close_row,
                              read_distributions=read_tpex_distribution_table):
    if not re.fullmatch(r"[1-9][0-9]{3}\.TWO",symbol):
        raise ValueError("櫃買缺口補核適用於上櫃普通股。")
    provider,absent,missing,neighbors,verified = prepare_gap_rows(frame,sessions)

    def cash_amounts(symbol, first, last):
        return {day:fields[0] for day,fields in read_distributions(symbol,first,last).items()}

    check_gap_distributions(symbol,provider,missing,cash_amounts)
    for session in sorted(set(missing)|neighbors):
        row = read_daily(session.date(),symbol[:-4])
        prices = _prices(row)
        change = row[3].strip() if isinstance(row[3],str) else ""
        if change.startswith(("+","-")):
            change = change[1:]
        if prices is None or not NUMBER.fullmatch(change):
            raise ValueError("櫃買補核日期有無成交或待確認的公司事件。")
        if absent.at[session]:
            provider.loc[session,list(OHLCV)] = prices
        elif not np.allclose(prices[:4],verified.loc[session,PRICES],rtol=0.00001,atol=0.000001):
            raise ValueError("櫃買中心與原行情提供者的相鄰日原始價格不符。")
    return finalized_gap_rows(provider,missing)
