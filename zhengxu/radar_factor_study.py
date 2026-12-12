"""Compare the fixed momentum factor with a matched historical baseline."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .radars import RADAR_THRESHOLDS


WARMUP = 50
MOMENTUM_WINDOW = 252
FACTOR_STUDY_VERSION = "1"


@dataclass(frozen=True)
class FactorTrack:
    equity: pd.Series
    turnover: float
    cost: float

    @property
    def drawdown(self):
        return float((1-self.equity/self.equity.cummax().clip(lower=1)).max()*100)


def _replay(prices, targets, buy_rate, sell_rate):
    cash = 1.0
    units = np.zeros(prices.shape[1])
    values = []
    fees = 0.0
    turnover = 0.0
    for close,target in zip(prices,targets,strict=True):
        ownership = units*close
        equity = cash+ownership.sum()
        desired = equity*target
        sell = np.maximum(ownership-desired,0)
        buy = np.maximum(desired-ownership,0)
        after_sales = cash+sell.sum()*(1-sell_rate)
        max_buy = after_sales/(1+buy_rate)
        if buy.sum() > max_buy:
            buy *= max_buy / buy.sum()
        units = np.maximum(0,units+(buy-sell)/close)
        cash = max(0.,after_sales-buy.sum()*(1+buy_rate))
        fees += sell.sum()*sell_rate+buy.sum()*buy_rate
        turnover += (sell.sum()+buy.sum())/equity
        values.append(cash+(units*close).sum()*(1-sell_rate))
    return values,turnover,fees


def compare_momentum(closes, costs):
    if (not isinstance(closes.index,pd.DatetimeIndex) or not closes.index.is_unique
            or not closes.index.is_monotonic_increasing or closes.index.hasnans
            or not closes.columns.is_unique or len(closes.columns)<2 or len(closes)<WARMUP+30):
        raise ValueError("至少需要兩檔標的及 80 筆依日期排序的共同日線。")
    peak = closes.rolling(MOMENTUM_WINDOW,min_periods=WARMUP).max()
    qualifies = (closes/peak*100 >= RADAR_THRESHOLDS["momentum"]).shift(1,fill_value=False).iloc[WARMUP:]
    return compare_factor_tracks(closes.iloc[WARMUP:],qualifies,costs),qualifies


def compare_factor_tracks(prices, qualifies, costs):
    data = prices.to_numpy(dtype=float)
    if not np.isfinite(data).all() or (data<=0).any():
        raise ValueError("有缺漏或無效收盤價，請先核對行情資料。")
    if len(costs)!=3 or any(not np.isfinite(rate) or not 0<=rate<=5 for rate in costs):
        raise ValueError("費用各項須介於 0% 至 5%。")
    if not prices.index.equals(qualifies.index) or not prices.columns.equals(qualifies.columns):
        raise ValueError("研究日期或股票池無法對齊。")
    fee,tax,slippage = (rate/100 for rate in costs)
    weights = qualifies.div(qualifies.sum(axis=1).clip(lower=1),axis=0)
    baseline = np.full(data.shape,1/data.shape[1])
    results = []
    for target in (baseline,weights.to_numpy()):
        values,turnover,fees = _replay(data,target,fee+slippage,fee+slippage+tax)
        results.append(FactorTrack(pd.Series(values,index=qualifies.index),turnover,fees))
    return tuple(results)
