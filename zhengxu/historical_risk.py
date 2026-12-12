"""Volatility and correlations using matching observed close-to-close intervals."""

from dataclasses import dataclass
from datetime import date
from itertools import combinations
from math import sqrt

import numpy as np
import pandas as pd


MINIMUM_INTERVALS = 20


@dataclass(frozen=True)
class PriceRisk:
    metrics: tuple
    pairs: tuple
    weighted_volatility: float | None
    weighted_intervals: int


def price_intervals(frame, market_today: date):
    if frame is None or not isinstance(frame.index,pd.DatetimeIndex) or "Close" not in frame:
        return pd.Series(index=pd.MultiIndex.from_tuples([],names=("start","end")),dtype=float)
    prices = frame["Close"].copy().sort_index()
    prices.index = prices.index.date
    prices = prices[prices.index < market_today]
    if not prices.index.is_unique:
        return pd.Series(index=pd.MultiIndex.from_tuples([],names=("start","end")),dtype=float)
    values, intervals = [], []
    observations = list(prices.items())
    for (start, first), (end, last) in zip(observations,observations[1:]):
        if (end - start).days <= 4 and np.isfinite(first) and np.isfinite(last) and first > 0 and last > 0:
            intervals.append((start,end))
            values.append(last / first - 1)
    return pd.Series(values,index=pd.MultiIndex.from_tuples(intervals,names=("start","end")),dtype=float)


def _annualized(series):
    return float(series.std(ddof=1) * sqrt(252) * 100) if len(series) >= MINIMUM_INTERVALS else None


def longest_contiguous(aligned):
    longest = (0,0)
    beginning = 0
    for index, (start, _) in enumerate(aligned.index):
        if index and start != aligned.index[index-1][1]:
            beginning = index
        if index + 1 - beginning > longest[1] - longest[0]:
            longest = (beginning,index+1)
    return aligned.iloc[longest[0]:longest[1]]


def measure_price_risk(intervals, weights):
    metrics = tuple((symbol,len(series),_annualized(series)) for symbol,series in intervals.items())
    pairs = []
    for first, second in combinations(intervals,2):
        samples = pd.concat((intervals[first],intervals[second]),axis=1,join="inner").dropna()
        count = len(samples)
        correlation = None
        if count >= MINIMUM_INTERVALS and (samples.std(ddof=1) > 0).all():
            correlation = float(samples.iloc[:,0].corr(samples.iloc[:,1]))
        pairs.append((first,second,count,correlation))
    joined = pd.concat(intervals,axis=1,join="inner").dropna()
    weighted = None
    if weights is not None and len(joined) >= MINIMUM_INTERVALS:
        weighted = _annualized(joined.mul(weights,axis=1).sum(axis=1))
    return PriceRisk(metrics,tuple(pairs),weighted,len(joined))
