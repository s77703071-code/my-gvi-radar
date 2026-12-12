"""Completed candles and documented MA levels for structure research."""

from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256

import numpy as np
import pandas as pd

from .research_strategy_evidence import json_bytes
from .chart_quotes import CHART_QUOTE_SOURCE, download_chart_history
from .radar_daily import radar_reference
from .taiwan_holidays import read_twse_closures


PRICE_FIELDS = ("Open","High","Low","Close")
BAR_FIELDS = (*PRICE_FIELDS,"Volume")
LEVELS = {"15m":(1,4,20),"60m":(1,5,25),"1d":(1,5,20,60,120,240),"1w":(1,4,13),"1mo":(1,3,12)}
CALENDAR_PERIODS = {"1d":"D","1w":"W-SUN","1mo":"M"}
BAR_VERSION = "1"


@dataclass(frozen=True)
class StructureBars:
    interval: str
    observed_at: pd.Timestamp
    bars: pd.DataFrame
    missing: tuple[pd.Timestamp, ...]
    source_sha256: str
    source_record: dict


def _normalized_history(history, zone, minute):
    if (not isinstance(history,pd.DataFrame) or not isinstance(history.index,pd.DatetimeIndex)
            or not history.columns.is_unique or not set(BAR_FIELDS)<=set(history.columns)):
        raise ValueError("結構研究需要可核對的開高低收及成交量。")
    values = history.loc[:,list(BAR_FIELDS)].apply(pd.to_numeric,errors="coerce")
    if minute:
        if values.index.tz is None:
            raise ValueError("分 K 資料需要含時區的交易時間。")
        values.index = values.index.tz_convert("UTC")
    elif values.index.tz is not None:
        values.index = values.index.tz_convert(zone).tz_localize(None)
    if (values.index.hasnans or values.index.has_duplicates or not values.index.is_monotonic_increasing
            or (not minute and not values.index.equals(values.index.normalize()))):
        raise ValueError("K 線時間含無法核對、重複或未依序的資料。")
    return values


def _buckets(schedule, interval):
    if interval in CALENDAR_PERIODS:
        for _, group in schedule.groupby(schedule.index.to_period(CALENDAR_PERIODS[interval]),sort=True):
            yield group.index,group["open"].iloc[0],group["close"].iloc[-1]
        return
    duration = pd.Timedelta(minutes=15 if interval=="15m" else 60)
    for session in schedule.itertuples(index=False):
        if pd.notna(session.break_start) or pd.notna(session.break_end):
            raise ValueError("分 K 來源尚無可核對的盤中休息區間。")
        for opened in pd.date_range(session.open,session.close,freq=duration,inclusive="left"):
            closed = min(opened+duration,session.close)
            yield pd.date_range(opened,closed,freq="15min",inclusive="left"),opened,closed


def _rollup(rows):
    prices = rows[list(PRICE_FIELDS)]
    if (not np.isfinite(rows.to_numpy()).all() or prices.le(0).any().any()
            or rows["Volume"].lt(0).any() or rows["Volume"].mod(1).ne(0).any()
            or rows["High"].lt(prices.max(axis=1)).any()
            or rows["Low"].gt(prices.min(axis=1)).any()):
        return None
    return (rows["Open"].iloc[0], rows["High"].max(), rows["Low"].min(),
            rows["Close"].iloc[-1],sum(int(quantity) for quantity in rows["Volume"]))


def _assemble_bars(interval, observed, stops, opens, records, source):
    missing = tuple(stamp for stamp,row in zip(stops,records,strict=True) if row[0] is None)
    if len(missing)==len(records):
        raise ValueError("目前沒有完整且已收盤的 K 線。")
    utc_dtype = "datetime64[ns, UTC]"
    closed_at = pd.DatetimeIndex(stops,name="closed_at").astype(utc_dtype)
    bars = pd.DataFrame(records,index=closed_at,columns=list(BAR_FIELDS))
    bars.insert(0,"opened_at",pd.DatetimeIndex(opens).astype(utc_dtype))
    for level in LEVELS[interval]:
        bars[f"MA{level}"] = bars["Close"].rolling(level,min_periods=level).mean()
    return StructureBars(interval,observed,bars,missing,sha256(json_bytes(source)).hexdigest(),source)


def prepare_structure_bars(history, schedule, interval, observed_at, zone):
    """Use a schedule covering whole buckets and reject incomplete source coverage."""
    observed = pd.Timestamp(observed_at)
    if pd.isna(observed) or observed.tz is None or interval not in LEVELS:
        raise ValueError("行情查核需要明確的級數週期及含時區的時間。")
    minute = interval not in CALENDAR_PERIODS
    values = _normalized_history(history,zone,minute)
    schedule_columns = {"open","close","break_start","break_end"} if minute else {"open","close"}
    if (not isinstance(schedule,pd.DataFrame) or schedule.empty or not schedule_columns<=set(schedule.columns)
            or not schedule.columns.is_unique or not isinstance(schedule.index,pd.DatetimeIndex)
            or schedule.index.has_duplicates or not schedule.index.is_monotonic_increasing
            or not schedule.index.equals(schedule.index.normalize()) or schedule.index.tz is not None
            or any(not isinstance(schedule[field].dtype,pd.DatetimeTZDtype) or schedule[field].isna().any()
                   for field in ("open","close"))
            or (schedule["close"]<=schedule["open"]).any()
            or (schedule["open"]<schedule["close"].shift(1)).any()):
        raise ValueError("無法核對交易所開盤與收盤時間。")
    stops, opens, records, inputs = [], [], [], []
    for timestamps, opened, closed in _buckets(schedule,interval):
        if closed>observed:
            break
        source = values.reindex(timestamps)
        rolled = _rollup(source)
        stops.append(closed)
        opens.append(opened)
        records.append(rolled if rolled is not None else (None,)*len(BAR_FIELDS))
        raw = [[float(value).hex() for value in row] for row in source.to_numpy()] if rolled is not None else None
        inputs.append([opened.isoformat(),closed.isoformat(),[t.isoformat() for t in timestamps],raw])
    source_record = {"version":BAR_VERSION,"interval":interval,"buckets":inputs}
    return _assemble_bars(interval,observed,stops,opens,records,source_record)


def restore_structure_bars(source, observed_at):
    """Rebuild the same candles from archived source rows without contacting the provider."""
    if not isinstance(source,dict) or set(source)!={"version","interval","buckets"} or source["version"]!=BAR_VERSION:
        raise ValueError("無法辨識備份的 K 線版本。")
    interval, buckets = source["interval"],source["buckets"]
    observed = pd.Timestamp(observed_at)
    if (not isinstance(interval,str) or interval not in LEVELS or pd.isna(observed) or observed.tz is None
            or not isinstance(buckets,list) or not 1<=len(buckets)<=1500):
        raise ValueError("備份的 K 線期間或查核時間無法辨識。")
    stops, opens, records = [], [], []
    for bucket in buckets:
        if not isinstance(bucket,list) or len(bucket)!=4:
            raise ValueError("備份的 K 線格式有誤。")
        start, end, dates, raw = bucket
        opened,closed = map(pd.Timestamp,(start,end))
        if (pd.isna(opened) or pd.isna(closed) or opened.tz is None or closed.tz is None or opened>=closed
                or closed>observed or (stops and opened<stops[-1]) or not isinstance(dates,list) or not 1<=len(dates)<=32):
            raise ValueError("備份含重疊或未完成的 K 線。")
        labels = pd.DatetimeIndex(dates)
        minute = interval not in CALENDAR_PERIODS
        if (labels.hasnans or labels.has_duplicates or not labels.is_monotonic_increasing
                or minute and not labels.equals(pd.date_range(opened,closed,freq="15min",inclusive="left"))
                or not minute and (labels.tz is not None or not labels.equals(labels.normalize())
                                    or len(labels.to_period(CALENDAR_PERIODS[interval]).unique())!=1)):
            raise ValueError("備份的來源列未符合 K 線週期。")
        if raw is None:
            rolled = (None,)*len(BAR_FIELDS)
        else:
            if not isinstance(raw,list) or len(raw)!=len(dates) or any(
                not isinstance(row,list) or len(row)!=len(BAR_FIELDS)
                or any(not isinstance(value,str) or len(value)>30 for value in row) for row in raw
            ):
                raise ValueError("備份的價格與成交量欄位無法辨識。")
            values = pd.DataFrame([[float.fromhex(value) for value in row] for row in raw],columns=list(BAR_FIELDS))
            rolled = _rollup(values)
            if rolled is None:
                raise ValueError("備份含無效的價格或成交量。")
        stops.append(closed)
        opens.append(opened)
        records.append(rolled)
    return _assemble_bars(interval,observed,stops,opens,records,source)


def read_structure_bars(symbol, interval, *, observed_at=None, download=download_chart_history,
                        read_closures=read_twse_closures):
    """Read the shared chart feed, with calendar coverage for whole higher-period buckets."""
    import exchange_calendars as calendars

    name, exchange, zone = radar_reference(symbol)
    observed = pd.Timestamp.now(tz="UTC") if observed_at is None else pd.Timestamp(observed_at)
    if interval not in LEVELS or pd.isna(observed) or observed.tz is None:
        raise ValueError("行情查核需要明確的級數週期及含時區的時間。")
    local_day = observed.tz_convert(zone).date()
    intraday = interval not in CALENDAR_PERIODS
    start = local_day-timedelta(days=30 if intraday else 1095)
    finish = local_day
    if not intraday:
        bucket = CALENDAR_PERIODS[interval]
        start = pd.Period(start,bucket).start_time.date()
        finish = pd.Period(local_day,bucket).end_time.date()
    calendar = calendars.get_calendar(exchange,start=start-timedelta(days=7),end=finish+timedelta(days=7))
    schedule = calendar.schedule.loc[str(start):str(finish)]
    sources = ()
    if exchange=="XTAI":
        closed, sources = read_closures(start,finish)
        schedule = schedule.drop(pd.DatetimeIndex(closed),errors="ignore")
    history = download(name,{"i":"15m" if intraday else "1d","auto_adjust":False},start=start,end=local_day)
    result = prepare_structure_bars(history,schedule,interval,observed,zone)
    return result, zone, f"{CHART_QUOTE_SOURCE} · {exchange} 參照" + (f" · {', '.join(sources)}" if sources else "")
