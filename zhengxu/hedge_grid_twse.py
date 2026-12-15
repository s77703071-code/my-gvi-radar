"""Use verified raw exchange prices for isolated vendor feed gaps."""

from datetime import timedelta
import re

import numpy as np
import pandas as pd
import requests

from .backtest_actions import ACTION_FIELDS, OHLCV, _listed_days, normalize_action_history
from .backtest_execution import TWSE_FIELDS, _quote_number
from .official_close import _twse_rows
from .taiwan_cash_distributions import read_twse_cash_distributions


PRICES = list(OHLCV[:4])
VENDOR_PRICE_FIELDS = [*PRICES, "Adj Close"]
TWSE_GAP_LIMIT = 5


def reconcile_twse_price_gaps(symbol, frame, sessions, *, read_month=_twse_rows,
                              read_distributions=read_twse_cash_distributions):
    if not re.fullmatch(r"[1-9][0-9]{3}\.TW",symbol):
        raise ValueError("來源沒有可核對的上市普通股日線及公司事件欄位。")
    provider, absent, missing, neighbors, verified = prepare_gap_rows(frame,sessions)
    try:
        check_gap_distributions(symbol,provider,missing,read_distributions)
        months = pd.DatetimeIndex(sorted(set(missing).union(neighbors))).to_period("M").unique()
        for month in months:
            raw = read_month(symbol[:-3], month.start_time.date(), columns=TWSE_FIELDS)
            official = pd.DataFrame(
                [[_quote_number(value) for value in row[1:]] for row in raw],
                index=pd.DatetimeIndex([row[0] for row in raw]), columns=OHLCV,
            ).sort_index()
            active = sessions[sessions.to_period("M") == month]
            if not official.index.is_unique or not active.isin(official.index).all():
                raise ValueError("證交所未提供完整且不重複的對照交易日。")
            official = official.loc[active]
            missing_month = active[absent.loc[active].to_numpy()]
            witness = active[~absent.loc[active].to_numpy()]
            if (len(witness) < min(5, len(active)) or official["Volume"].le(0).any()
                    or official[PRICES].le(0).any().any()
                    or official["High"].lt(official[["Open","Close"]].max(axis=1)).any()
                    or official["Low"].gt(official[["Open","Close"]].min(axis=1)).any()
                    or not np.allclose(official.loc[witness,PRICES], verified.loc[witness,PRICES],
                                       rtol=0.00001, atol=0.000001)):
                raise ValueError("證交所與原行情提供者的未還原開高低收無法對帳。")
            provider.loc[missing_month,list(OHLCV)] = official.loc[missing_month,list(OHLCV)]
    except requests.RequestException as error:
        raise ValueError("暫時無法取得證交所股票日線。") from error
    return finalized_gap_rows(provider,missing)


def prepare_gap_rows(frame, sessions):
    if (not isinstance(frame,pd.DataFrame)
            or not isinstance(frame.index,pd.DatetimeIndex) or not frame.columns.is_unique
            or not set((*VENDOR_PRICE_FIELDS,*OHLCV,*ACTION_FIELDS)).issubset(frame.columns)):
        raise ValueError("來源沒有可核對的日線及公司事件欄位。")
    dates = frame.index.tz_localize(None).normalize()
    if not dates.equals(sessions):
        raise ValueError("來源須保留完整共同交易日與未填值的原始列。")
    provider = frame.copy().set_axis(dates)
    absent = provider[VENDOR_PRICE_FIELDS].isna().all(axis=1)
    missing = sessions[absent.to_numpy()]
    if not len(missing):
        missing_fields = provider[VENDOR_PRICE_FIELDS].isna()
        partial = missing_fields.any(axis=1)
        if partial.any():
            names = {"Open":"開盤", "High":"最高", "Low":"最低", "Close":"收盤", "Adj Close":"還原收盤"}
            details = "；".join(
                f"{day:%Y-%m-%d} 缺{'、'.join(names[field] for field in VENDOR_PRICE_FIELDS if row[field])}"
                for day,row in missing_fields.loc[partial].head(5).iterrows()
            )
            raise ValueError(f"部分價位欄缺失（{details}），不可當作完整留白補值。"
                             "請等來源補齊後重跑，或明確改選有資料的起訖日。")
        raise ValueError("沒有可補核的完整留白日線。")
    if absent.iloc[0] or absent.iloc[-1]:
        boundary = missing.intersection(sessions[[0,-1]])
        raise ValueError(f"研究區間端點的來源日線完整留白（{_listed_days(boundary)}），缺少兩側交易日核對。"
                         "請等來源補齊後重跑，或明確改選有資料的起訖日。")
    if len(missing) > TWSE_GAP_LIMIT:
        raise ValueError(f"完整留白日線超過補核上限 {TWSE_GAP_LIMIT} 日（{_listed_days(missing)}）。")
    touching = absent | absent.shift(1, fill_value=False) | absent.shift(-1, fill_value=False)
    neighbors = set()
    for day in missing:
        location = sessions.get_loc(day)
        if absent.iloc[location-1] or absent.iloc[location+1]:
            raise ValueError("連續價格缺口需要額外的相鄰日證據。")
        neighbors.update((sessions[location-1], sessions[location+1]))
    event_fields = [*ACTION_FIELDS]
    if "Capital Gains" in provider:
        event_fields.append("Capital Gains")
    if (not provider.loc[touching,event_fields].eq(0).all().all()
            or provider.loc[absent,"Volume"].fillna(0).ne(0).any()):
        raise ValueError("日線缺口附近有公司事件或存在尚未核對的成交紀錄。")
    verified = normalize_action_history(provider.loc[~absent], sessions[~absent.to_numpy()])
    return provider,absent,missing,neighbors,verified


def check_gap_distributions(symbol, provider, missing, read_distributions):
    witness_start = missing[0].date() - timedelta(days=7)
    witness_end = missing[-1].date() + timedelta(days=7)
    start = max(provider.index[0].date(), witness_start)
    end = min(provider.index[-1].date(), witness_end)
    dividends = read_distributions(symbol,start,end)
    observed = provider.loc[pd.Timestamp(start):pd.Timestamp(end),"Dividends"]
    if set(dividends).difference(observed.index.date) or any(
        not np.isclose(float(value),float(dividends.get(day.date(),0)),rtol=0.00001,atol=0.000001)
        for day,value in observed.items()
    ):
        raise ValueError("交易所與原行情提供者的公司分配資料不一致。")


def finalized_gap_rows(provider, missing):
    # The unobserved vendor-adjusted close is omitted from repaired rows. Trading uses raw prices.
    repaired = provider.loc[:,[*OHLCV,"Adj Close",*ACTION_FIELDS]].apply(pd.to_numeric,errors="coerce")
    return repaired, tuple(day.date().isoformat() for day in missing)
