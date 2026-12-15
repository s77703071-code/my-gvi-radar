"""Company-event attribution on an explicitly split-adjusted daily history."""

from dataclasses import dataclass
from datetime import timedelta

import numpy as np
import pandas as pd
import yfinance as yf


OHLCV = ("Open","High","Low","Close","Volume")
ACTION_FIELDS = ("Dividends","Stock Splits")


@dataclass(frozen=True)
class ActionAttribution:
    equity: pd.Series
    dividend_entitlement: pd.Series

    @property
    def ending_value(self):
        return float(self.equity.iloc[-1])

    @property
    def deepest_drawdown(self):
        return float((self.equity/self.equity.cummax()-1).min())


def _listed_days(dates):
    days = sorted(set(dates))
    return "、".join(day.strftime("%Y-%m-%d") for day in days[:5]) + (
        f"（共 {len(days)} 日）" if len(days) > 5 else ""
    )


def align_action_dates(frame, expected_dates, *, price_only=False):
    """Keep exchange-local dates; discard only provably non-trading extra rows.

    Never move a dividend/split to a nearby bar or fabricate a missing trading day.
    A price-only caller may ignore action-only rows, but not rows with a quote.
    """
    if (not isinstance(frame, pd.DataFrame) or frame.empty
            or not isinstance(frame.index, pd.DatetimeIndex) or not frame.columns.is_unique
            or not set(OHLCV).issubset(frame.columns)):
        raise ValueError("缺少可核對的日線索引或開高低收量欄位。")
    if frame.index.hasnans:
        raise ValueError("日線含無法辨識的日期。")
    dates = frame.index.tz_localize(None).normalize()
    expected = pd.DatetimeIndex(expected_dates).tz_localize(None).normalize()
    if dates.has_duplicates:
        raise ValueError(f"來源有重複日線：{_listed_days(dates[dates.duplicated()])}。")
    if not dates.is_monotonic_increasing:
        raise ValueError("來源日線的交易日期倒序。")
    rows = frame.copy().set_axis(dates)
    action_fields = [name for name in (*ACTION_FIELDS, "Capital Gains") if name in rows]
    extra = rows.loc[~dates.isin(expected)]
    price_fields = [*OHLCV[:4], *(["Adj Close"] if "Adj Close" in rows else [])]
    placeholders = extra[price_fields].isna().all(axis=1) & (extra["Volume"].isna() | extra["Volume"].eq(0))
    if not price_only:
        placeholders &= extra[action_fields].eq(0).all(axis=1)
    rows = rows.drop(index=extra.index[placeholders])
    missing = expected.difference(rows.index)
    extra = rows.loc[~rows.index.isin(expected)]
    details = []
    if not missing.empty:
        details.append("缺少交易日：" + _listed_days(missing))
    if not extra.empty:
        details.append("非預期交易日：" + _listed_days(extra.index))
        labels = {"Dividends":"現金分配", "Stock Splits":"拆股／股數變動", "Capital Gains":"資本利得分配"}
        for field in action_fields:
            flagged = extra.loc[~extra[field].eq(0), field]
            if not flagged.empty:
                values = "、".join(f"{day:%Y-%m-%d} ({value})" for day,value in flagged.head(5).items())
                details.append(f"{labels[field]}：{values}")
    if details or not rows.index.equals(expected):
        raise ValueError("公司事件資料與交易日不一致。" + "；".join(details) + "。")
    return rows


def normalize_price_only_history(frame, expected_dates):
    """Verified OHLCV dates, deliberately omitting event amounts for research."""
    rows = align_action_dates(frame, expected_dates, price_only=True)
    result = rows.loc[:, list(OHLCV)].apply(pd.to_numeric, errors="coerce")
    prices = result.loc[:, list(OHLCV[:4])]
    invalid = (
        ~np.isfinite(result).all(axis=1) | prices.le(0).any(axis=1)
        | result["Volume"].lt(0)
        | result["High"].lt(prices[["Open","Close"]].max(axis=1))
        | result["Low"].gt(prices[["Open","Close"]].min(axis=1))
    )
    if invalid.any():
        raise ValueError(f"僅價格試算仍需要有效日線：{_listed_days(result.index[invalid])}。")
    return result.assign(Dividends=0.0)


def normalize_action_history(frame, expected_dates):
    if (not isinstance(frame,pd.DataFrame) or frame.empty
            or not isinstance(frame.index,pd.DatetimeIndex) or not frame.columns.is_unique
            or not set((*OHLCV,"Adj Close",*ACTION_FIELDS)).issubset(frame.columns)):
        raise ValueError("缺少可分辨價格調整基準或公司事件的日線欄位。")
    frame = align_action_dates(frame, expected_dates)
    result = frame.loc[:,[*OHLCV,"Adj Close",*ACTION_FIELDS]].apply(pd.to_numeric,errors="coerce")
    if (not np.isfinite(result).all().all() or (result[["Open","High","Low","Close","Adj Close"]]<=0).any().any()
            or (result[["Volume",*ACTION_FIELDS]]<0).any().any()):
        raise ValueError("價格、股息或股票分割欄位有缺漏或無效值。")
    if (result["High"].lt(result[["Open","Close"]].max(axis=1)).any()
            or result["Low"].gt(result[["Open","Close"]].min(axis=1)).any()):
        raise ValueError("日線開高低收價格無法核對。")
    close = result["Close"].shift()
    ratios = result["Adj Close"]/result["Close"]
    dividend_days = result["Dividends"].gt(0) & close.notna()
    expected_ratio = (1-result["Dividends"]/close)[dividend_days]
    adjusted_ratio = (ratios.shift()/ratios)[dividend_days]
    unmatched = expected_ratio.le(0) | ~np.isclose(expected_ratio,adjusted_ratio,rtol=0.0001,atol=0.000001)
    if unmatched.any():
        days = unmatched.index[unmatched]
        raise ValueError(f"股息與還原收盤價的調整比例不符：{_listed_days(days)}。無法確認加計股息會否重複。")
    if "Capital Gains" in frame:
        distributions = pd.to_numeric(frame["Capital Gains"],errors="coerce")
        unmatched = ~np.isfinite(distributions) | distributions.ne(0)
        if unmatched.any():
            raise ValueError(f"資本利得分配有資料或缺漏：{_listed_days(distributions.index[unmatched])}。"
                             "需要適用的公司事件規則。")
    return result


def _read_yahoo_actions(ticker, expected_dates, currency, *, equity_only=False, paused_dates=(), instrument_types=None):
    start,end = expected_dates[0].date(),expected_dates[-1].date()
    instrument = yf.Ticker(ticker)
    data = instrument.history(start=start.isoformat(),end=(end+timedelta(days=1)).isoformat(),interval="1d",
                              auto_adjust=False,actions=True,keepna=True,timeout=10)
    if instrument.history_metadata.get("currency") != currency:
        raise ValueError("來源的交易幣別與本次回測市場不符。")
    quote_type = instrument.history_metadata.get("instrumentType")
    if equity_only and quote_type != "EQUITY":
        raise ValueError("來源未將這個標的列為股票。")
    if instrument_types is not None and quote_type not in instrument_types:
        raise ValueError("來源未將這個標的列為本研究支援的股票或 ETF。")
    if paused_dates and isinstance(data.index, pd.DatetimeIndex) and "Volume" in data:
        paused = np.isin(data.index.date, list(paused_dates))
        if pd.to_numeric(data.loc[paused, "Volume"], errors="coerce").gt(0).any():
            raise ValueError("行情供應商顯示停牌日期有成交量，請核對資料來源。")
        data = data.loc[~paused]
    return data


def read_yahoo_action_history(ticker, expected_dates, currency, *, equity_only=False, paused_dates=(),
                              instrument_types=None):
    data = _read_yahoo_actions(ticker,expected_dates,currency,equity_only=equity_only,paused_dates=paused_dates,
                               instrument_types=instrument_types)
    return normalize_action_history(data,expected_dates)


def verify_board_lot_stock_dividend_prices(frame, reference, stock_dividends):
    """Verify raw exchange quotes against the secondary source's disclosed share basis."""
    if (not isinstance(reference,pd.DataFrame) or not isinstance(reference.index,pd.DatetimeIndex)
            or not reference.columns.is_unique or not set((*OHLCV,*ACTION_FIELDS)).issubset(reference.columns)
            or not reference.index.tz_localize(None).normalize().equals(frame.index)):
        raise ValueError("配股期間的交叉來源交易日或欄位無法核對。")
    reference = reference.set_axis(frame.index)
    actions = reference.loc[:,list(ACTION_FIELDS)].apply(pd.to_numeric,errors="coerce")
    if not np.isfinite(actions).all().all() or (actions<0).any().any():
        raise ValueError("配股期間的交叉來源公司事件有缺漏。")
    if "Capital Gains" in reference and not pd.to_numeric(reference["Capital Gains"],errors="coerce").eq(0).all():
        raise ValueError("配股期間含無法核對的資本利得分配。")

    expected = {day: 1 + float(event.stock_per_thousand / 1000) for day,event in stock_dividends.items()}
    splits = actions["Stock Splits"]
    factor = pd.Series(1.0,index=frame.index)
    for stamp, observed in splits[splits>0].items():
        known = expected.get(stamp.date())
        if known is None or not np.isclose(observed,known,rtol=1e-6,atol=1e-8):
            raise ValueError("配股期間含未能和公告核對的股數調整。")
        factor.loc[factor.index < stamp] *= known

    columns = list(OHLCV[:4])
    quotes = reference[columns].apply(pd.to_numeric,errors="coerce")
    blank = reference[columns].isna().all(axis=1)
    known_event_dates = frame.index.isin(pd.Timestamp(day) for day in expected)
    critical = (pd.Series(known_event_dates,index=frame.index)
                | pd.Series(known_event_dates,index=frame.index).shift(-1,fill_value=False)
                | actions.ne(0).any(axis=1))
    if blank.iloc[0] or blank.iloc[-1] or (blank & critical).any():
        raise ValueError("配股事件或期間界線缺少第二來源價格。")
    matched = quotes.loc[~blank]
    if not np.isfinite(matched).all().all() or (matched<=0).any().any():
        raise ValueError("配股期間的交叉來源價格格式無法核對。")
    quotients = (frame.loc[~blank,columns]/matched).div(factor.loc[~blank],axis=0).to_numpy()
    if not np.allclose(quotients,quotients[-1,3],rtol=0.001,atol=1e-6):
        raise ValueError("原始成交價與已核對配股後的價格基準不一致。")
    return tuple(frame.index[blank].date)


def read_board_lot_stock_dividend_reference(ticker, frame, stock_dividends, *, paused_dates=()):
    reference = _read_yahoo_actions(ticker,frame.index,"TWD",equity_only=True,paused_dates=paused_dates)
    return verify_board_lot_stock_dividend_prices(frame,reference,stock_dividends)


def add_dividend_entitlements(history, trades, analysis, initial_capital, buy_fee_pct, slip_pct, *,
                              benchmark=False, benchmark_entry_price=None):
    """Add ex-date receivables from previously held shares to price-only equity.

    Shares use the same split normalization as OHLC and the event feed.
    Accrued distributions stay outside trading capital throughout this report.
    """
    equity = analysis["benchmark_equity"] if benchmark else analysis["strategy_equity"]
    if not equity.index.equals(history.index):
        raise ValueError("股息事件和績效時間不同步。")
    dividends = history["Dividends"].to_numpy(dtype=float)
    credit = np.zeros(len(history))
    available_factor = 1-(buy_fee_pct+slip_pct)/100
    if benchmark:
        anchor = history["Close"].iloc[0] if benchmark_entry_price is None else benchmark_entry_price
        shares = initial_capital*available_factor/anchor
        credit[1:] = dividends[1:]*shares
    elif trades is not None and not trades.empty:
        prior_exit = -1
        for trade in trades.sort_values("_entry_index").to_dict(orient="records"):
            entry,exit = int(trade["_entry_index"]),int(trade["_exit_index"])
            price = float(trade["_entry_fill_price"])
            if not prior_exit<entry<=exit<len(history) or not np.isfinite(price) or price<=0:
                raise ValueError("持倉時間或成交價無法核對，暫停股息歸屬。")
            before = initial_capital if entry==0 else float(equity.iloc[entry-1])
            shares = before*available_factor/price
            credit[entry+1:exit+1] = dividends[entry+1:exit+1]*shares
            prior_exit = exit
    credit_series = pd.Series(credit,index=history.index,name="稅前股息權利")
    return ActionAttribution(equity+credit_series.cumsum(),credit_series)
