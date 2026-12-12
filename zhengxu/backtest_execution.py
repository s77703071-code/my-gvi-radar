"""Read raw TWSE board-lot prices and model funded trade quantities."""

from bisect import bisect_right
from collections import deque
import csv
from decimal import Decimal
import io
import re

import numpy as np
import pandas as pd
import requests

from .backtest_actions import OHLCV, read_board_lot_stock_dividend_reference, read_yahoo_action_history
from .backtest_calendar import check_daily_sessions
from .official_close import _twse_rows


BOARD_LOT = 1000
TWSE_FIELDS = ("開盤價", "最高價", "最低價", "收盤價", "成交股數")
NUMBER = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")
LIMIT_FIELDS = ("交易日", "股票代號", "漲跌幅狀態", "漲停價", "跌停價")


def read_daily_price_limits(content, ticker, history):
    if not content or len(content) > 64 * 1024:
        raise ValueError("漲跌停資料檔為空或超過 64 KB。")
    try:
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")), strict=True)
        if tuple(reader.fieldnames or ()) != LIMIT_FIELDS:
            raise ValueError("漲跌停欄位需依序為交易日、股票代號、漲跌幅狀態、漲停價、跌停價。")
        days = {}
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"漲跌停 CSV 第 {reader.line_num} 行欄位數不符。")
            day, code, status, upper, lower = (row[name].strip() for name in LIMIT_FIELDS)
            if (code != ticker.removesuffix(".TW") or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day)
                    or day in days):
                raise ValueError(f"漲跌停 CSV 第 {reader.line_num} 行日期、股票代號或重複日期無法核對。")
            if status == "無漲跌幅限制" and not (upper or lower):
                days[day] = (None, None)
                continue
            if status != "有限制" or not (NUMBER.fullmatch(upper) and NUMBER.fullmatch(lower)):
                raise ValueError(f"{day} 需提供有效漲跌停價，或明確標記無漲跌幅限制。")
            high, low = (Decimal(value.replace(",", "")) for value in (upper, lower))
            if not 0 < low < high:
                raise ValueError(f"{day} 的漲跌停價順序或金額無效。")
            days[day] = (high, low)
    except (UnicodeError, csv.Error) as error:
        raise ValueError("無法讀取漲跌停資料，請使用 UTF-8 CSV。") from error
    dates = history.index.strftime("%Y-%m-%d")
    if set(days) != set(dates):
        gaps = [day for day in dates if day not in days]
        extra = sorted(set(days).difference(dates))
        example = "、".join((gaps + extra)[:5])
        raise ValueError(f"漲跌停資料與日線交易日不符（{example}）。")
    limits = [days[day] for day in dates]
    validate_price_limits(history, limits)
    return limits


def validate_price_limits(history, limits, *, exchange="證交所"):
    dates = history.index.strftime("%Y-%m-%d")
    for day, maximum, minimum, (high, low) in zip(dates, history["High"], history["Low"], limits, strict=True):
        if high is not None and (Decimal(str(maximum)) > high or Decimal(str(minimum)) < low):
            raise ValueError(f"{day} 的{exchange}日線超出所提供的漲跌停範圍。")


def _quote_number(raw):
    value = str(raw).strip()
    if not NUMBER.fullmatch(value):
        raise ValueError("證交所日線含無效價格或成交量。")
    return float(value.replace(",", ""))


def read_twse_order_history(ticker, start, end, *, closed_dates=(), paused_dates=(), stock_dividends=None):
    if not re.fullmatch(r"[0-9]{4}\.TW", ticker):
        raise ValueError("整張委託驗證限定證交所上市且適用標準交易單位的普通股。")
    months = pd.period_range(start, end, freq="M")
    if not 1 <= len(months) <= 6:
        raise ValueError("證交所月資料一次最多核對六個月份。")
    first, last = pd.Timestamp(start).date(), pd.Timestamp(end).date()
    rows, seen = {}, set()
    try:
        for month in months:
            for day, *raw in _twse_rows(ticker[:-3], month.start_time.date(), columns=TWSE_FIELDS):
                if first <= day <= last:
                    if day in seen:
                        raise ValueError("證交所日線日期重複。")
                    seen.add(day)
                    if day in paused_dates:
                        if _quote_number(raw[-1]) != 0:
                            raise ValueError("證交所停牌公告與成交紀錄不符。")
                        continue
                    rows[day] = [_quote_number(value) for value in raw]
    except requests.RequestException as error:
        raise ValueError("暫時無法取得證交所原始日線。") from error
    frame = pd.DataFrame.from_dict(rows, orient="index", columns=OHLCV)
    frame.index = pd.DatetimeIndex(frame.index)
    frame.sort_index(inplace=True)
    check_daily_sessions(frame.index, start, end, "XTAI", closed_dates=tuple(closed_dates) + tuple(paused_dates))
    prices = frame[list(OHLCV[:4])]
    if (not np.isfinite(frame).all().all() or (prices <= 0).any().any()
            or (frame["Volume"] <= 0).any()
            or frame["High"].lt(prices[["Open", "Close"]].max(axis=1)).any()
            or frame["Low"].gt(prices[["Open", "Close"]].min(axis=1)).any()):
        raise ValueError("證交所日線開高低收或成交量無法核對。")
    if stock_dividends:
        frame.attrs["exchange_only_price_dates"] = read_board_lot_stock_dividend_reference(
            ticker,frame,stock_dividends,paused_dates=paused_dates,
        )
        return frame
    events = (read_yahoo_action_history(ticker, frame.index, "TWD", paused_dates=paused_dates)
              if paused_dates else read_yahoo_action_history(ticker, frame.index, "TWD"))
    if (events["Stock Splits"] > 0).any():
        raise ValueError("此期間有股票分割或併股，需另行核對當時的股數與調整。")
    ratio = prices.div(events[list(OHLCV[:4])]).to_numpy()
    if not np.allclose(ratio, ratio[0, 3], rtol=0.001, atol=1e-6):
        raise ValueError("原始成交價與公司事件資料的價格基準不一致，可能含有未能辨識的公司事件。")
    return frame


def ordinary_settlement_dates(trading_dates, settlement_only, *, market_sessions=()):
    trade_days = tuple(pd.DatetimeIndex(trading_dates).date)
    if not trade_days or list(trade_days) != sorted(set(trade_days)):
        raise ValueError("交割計算需要完整且不重複的交易日。")
    business_days = sorted(set(trade_days).union(settlement_only, market_sessions))
    settlement_dates = []
    for day in trade_days:
        due = bisect_right(business_days, day) + 1
        settlement_dates.append(business_days[due] if due < len(business_days) else None)
    return tuple(settlement_dates)


class BoardLotAccount:
    """Advance funded sizing at the moment a close/open entry is attempted."""

    def __init__(self, initial_capital, commission_pct, tax_pct, slippage_pct, *, price_limits=None,
                 minimum_commission=0, trading_dates=None, settlement_dates=None,
                 partial_pause_indices=(), reopening_indices=(), stock_dividends=(),
                 reopening_reason="原預計成交日停牌，買進訊號已略過"):
        self.initial_cash = float(initial_capital)
        self.cash = Decimal(str(initial_capital))
        hundred = Decimal(100)
        self.commission = Decimal(str(commission_pct)) / hundred
        self.tax = Decimal(str(tax_pct)) / hundred
        self.slippage = Decimal(str(slippage_pct)) / hundred
        self.shares = 0
        self.declined = []
        self.restricted = []
        self.fills = []
        self.price_limits = price_limits
        self.minimum_commission = Decimal(str(minimum_commission))
        if not self.minimum_commission.is_finite() or self.minimum_commission < 0:
            raise ValueError("每筆最低手續費須為非負金額。")
        if settlement_dates is not None and (trading_dates is None or len(trading_dates) != len(settlement_dates)):
            raise ValueError("交割與交易日期筆數不符。")
        self.trading_dates = None if trading_dates is None else tuple(pd.DatetimeIndex(trading_dates).date)
        self.settlement_dates = settlement_dates
        self.receipts = []
        self.settlement_blocks = []
        self.partial_pauses = frozenset(partial_pause_indices)
        self.reopenings_after_pause = frozenset(reopening_indices)
        self.reopening_reason = reopening_reason
        self._equity_cash = []
        self._stock_events = deque(sorted(
            (day, phase, event.ex_day, event)
            for event in stock_dividends
            for day, phase in ((event.ex_day, 0), (event.delivery_day, 2))
        ))
        self._has_stock_events = bool(self._stock_events)
        if self._has_stock_events and self.trading_dates is None:
            raise ValueError("配股帳本需要交易日序列。")
        self.stock_rights = {}
        self._pending_stock = {}
        self._stock_balances = {}

    @property
    def outstanding_cash(self):
        return sum((amount for _, amount in self.receipts), Decimal(0))

    def _settle(self, trade_day, *, include_day=False):
        pending = []
        for due, amount in self.receipts:
            if due is not None and (due < trade_day or (include_day and due == trade_day)):
                self.cash += amount
            else:
                pending.append((due, amount))
        self.receipts = pending

    def settle_at_period_end(self, date):
        self._settle(pd.Timestamp(date).date(), include_day=True)

    @property
    def pending_shares(self):
        return sum(shares for shares, _ in self._pending_stock.values())

    def _record_stock_balance(self, day, phase):
        pending_cash = sum((cash for _, cash in self._pending_stock.values()), Decimal(0))
        economic_cash = self.cash + self.outstanding_cash + pending_cash
        self._stock_balances[day, phase] = (float(economic_cash), self.shares, self.pending_shares)

    def _apply_stock_events(self, day, phase):
        while self._stock_events and self._stock_events[0][:2] <= (day,phase):
            event_day, event_phase, ex_day, event = self._stock_events.popleft()
            if event_phase==0:
                eligible = self.shares
                if eligible:
                    right = event.entitlement(eligible)
                    self.stock_rights[ex_day] = right
                    self._pending_stock[ex_day] = right
            elif ex_day in self._pending_stock:
                shares, cash = self._pending_stock.pop(ex_day)
                self.shares += shares
                self.cash += cash
            self._record_stock_balance(event_day,event_phase)

    def finish_stock_distributions(self, end):
        self._apply_stock_events(pd.Timestamp(end).date(),2)

    def enter(self, index, price):
        if self._has_stock_events:
            self._apply_stock_events(self.trading_dates[index],0)
        if self.settlement_dates is not None:
            self._settle(self.trading_dates[index])
        if index in self.partial_pauses or index in self.reopenings_after_pause:
            note = "當日暫停交易，日線無法確認開盤成交" if index in self.partial_pauses else self.reopening_reason
            self.restricted.append((index, "買進", note))
            return False
        if self.price_limits is not None:
            high, _ = self.price_limits[index]
            if high is not None and Decimal(str(price)) >= high:
                self.restricted.append((index, "買進", "漲停省略買進"))
                return False
        unit = Decimal(str(price)) * (1 + self.slippage)
        lot_value = unit * BOARD_LOT
        fee = max(lot_value * self.commission, self.minimum_commission)
        percentage_lots = self.cash // (lot_value * (1 + self.commission))
        minimum_fee_lots = (self.cash - self.minimum_commission) // lot_value
        quantity = int(max(0, min(percentage_lots, minimum_fee_lots))) * BOARD_LOT
        if not quantity:
            required = lot_value + fee
            self.declined.append((index, float(required), float(self.cash)))
            if self.cash + self.outstanding_cash >= required:
                self.settlement_blocks.append(index)
            return False
        notional = quantity * unit
        self.cash -= notional + max(notional * self.commission, self.minimum_commission)
        self.shares += quantity
        self._record(index, "買進", quantity)
        return True

    def exit(self, index, price):
        if self._has_stock_events:
            self._apply_stock_events(self.trading_dates[index],0)
        if self.settlement_dates is not None:
            self._settle(self.trading_dates[index])
        if index in self.partial_pauses:
            self.restricted.append((index, "賣出", "當日暫停交易，等候下一可模擬交易日"))
            return False
        if self.price_limits is not None:
            _, low = self.price_limits[index]
            if low is not None and Decimal(str(price)) <= low:
                self.restricted.append((index, "賣出", "跌停等待下一交易日"))
                return False
        unit = Decimal(str(price)) * (1 - self.slippage)
        quantity = self.shares // BOARD_LOT * BOARD_LOT
        if not quantity:
            return False
        notional = quantity * unit
        proceeds = notional * (1 - self.tax) - max(notional * self.commission, self.minimum_commission)
        if proceeds < 0 and self.cash + proceeds < 0:
            raise ValueError("賣出費用超過賣出所得及可用現金，請核對最低手續費。")
        if self.settlement_dates is None or proceeds <= 0:
            self.cash += proceeds
        else:
            self.receipts.append((self.settlement_dates[index], proceeds))
        self.shares -= quantity
        self._record(index, "賣出", quantity)
        return True

    def _record(self, index, action, quantity):
        self.fills.append((index, action, quantity, self.shares, float(self.cash)))
        self._equity_cash.append(float(self.cash + self.outstanding_cash))
        if self._has_stock_events:
            self._record_stock_balance(self.trading_dates[index],1)

    def _stock_closing_balances(self, close):
        rows = {pd.Timestamp(day): balances for (day, _), balances in sorted(self._stock_balances.items())}
        changes = pd.DataFrame.from_dict(rows, orient="index", columns=["cash", "shares", "pending"])
        days = close.index.union(pd.DatetimeIndex(changes.index))
        return changes.reindex(days).ffill().fillna({"cash":self.initial_cash,"shares":0,"pending":0})

    def _closing_balances(self, close):
        cash, shares = close.astype(float).copy(), close.astype(float).copy()
        cash[:] = np.nan
        shares[:] = np.nan
        for (index, _, _, quantity, _), balance in zip(self.fills, self._equity_cash, strict=True):
            cash.iloc[index] = balance
            shares.iloc[index] = quantity
        return cash.ffill().fillna(self.initial_cash), shares.ffill().fillna(0)

    def equity(self, close):
        if self._has_stock_events:
            balances = self._stock_closing_balances(close)
            marks = close.reindex(balances.index).ffill()
            exposure = balances.shares + balances.pending
            return balances.cash + (exposure * marks).where(exposure != 0, 0)
        cash, shares = self._closing_balances(close)
        return cash + shares * close

    def equity_with_distributions(self, close, distributions):
        if self._has_stock_events:
            equity = self.equity(close)
            balances = self._stock_closing_balances(close)
            shares = balances.shares
        else:
            cash, shares = self._closing_balances(close)
            equity = cash + shares * close
        rights = {}
        for day, per_share in sorted(distributions.items()):
            day = pd.Timestamp(day)
            previous = shares.index.searchsorted(day, side="left") - 1
            eligible_shares = int(shares.iloc[previous]) if previous >= 0 else 0
            if eligible_shares:
                rights[day] = per_share * eligible_shares
        if not rights:
            return equity, rights
        credits = pd.Series(rights,dtype=float)
        days = equity.index.union(credits.index)
        return equity.reindex(days).ffill() + credits.reindex(days,fill_value=0).cumsum(), rights
