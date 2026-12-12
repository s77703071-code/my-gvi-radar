"""Verify a broker-supplied simulation snapshot against public exchange limits."""

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
import io
import re

from .backtest_execution import NUMBER
from .official_close import TAIPEI
from .taiwan_short_status import (
    DELIVERY_SOURCE, LIMIT_SOURCE, _read_report, parse_twse_altered_trading, parse_twse_borrow_market_limit,
    read_twse_short_status,
)
from .twse_market_sessions import read_twse_market_sessions


BORROW_IMPORT_COLUMNS = ("symbol","date","observed_at","valid_through","shares","annual_rate_pct",
                         "cash_compensation_supported")
SYMBOL = re.compile(r"[1-9][0-9]{3}\.TW")
ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class ContestBorrowSnapshot:
    symbol: str
    day: date
    observed_at: datetime
    valid_through: datetime
    shares: int
    annual_rate_pct: Decimal
    cash_compensation_supported: bool


def read_contest_borrow_csv(content, now):
    if not content or len(content)>10000 or now.utcoffset() is None:
        raise ValueError("請提供 UTF-8 券源 CSV，大小須在 10 KB 內。")
    local = now.astimezone(TAIPEI)
    day = local.date()
    close = datetime.combine(day,time(13,30),TAIPEI)
    valid_after = datetime.combine(day,time(13,33),TAIPEI)
    if local>=close:
        raise ValueError("券源需在本交易日 13:30 前取得並存入。")
    try:
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"),newline=""),strict=True)
        if tuple(reader.fieldnames or ())!=BORROW_IMPORT_COLUMNS:
            raise ValueError("券源 CSV 欄位或順序不符。")
        entries = {}
        for row in reader:
            if len(entries)>=10 or None in row or any(value is None for value in row.values()):
                raise ValueError("資料行不完整或超過十檔。")
            symbol,date_text,start,end,shares,rate,cash = (row[key].strip() for key in BORROW_IMPORT_COLUMNS)
            if (not SYMBOL.fullmatch(symbol) or symbol in entries or not ISO_DAY.fullmatch(date_text)
                    or date.fromisoformat(date_text)!=day or not re.fullmatch(r"[0-9]{1,10}",shares)
                    or int(shares)>2_147_483_647 or not NUMBER.fullmatch(rate) or "," in rate or cash not in ("yes","no")):
                raise ValueError("標的、日期、股數、費率或現金補償欄位無法核對。")
            observed, through = (datetime.fromisoformat(value) for value in (start,end))
            annual = Decimal(rate)
            if (observed.utcoffset() is None or through.utcoffset() is None or observed.astimezone(TAIPEI).date()!=day
                    or through.astimezone(TAIPEI).date()!=day or observed>local or through<valid_after
                    or not 0<=annual<100 or annual.as_tuple().exponent<-6):
                raise ValueError("券源觀察時間、有效期限或借券費率不符。")
            entries[symbol] = ContestBorrowSnapshot(symbol,day,observed,through,int(shares),annual,cash=="yes")
    except (UnicodeDecodeError,csv.Error) as error:
        raise ValueError("券源檔須為 UTF-8 CSV。") from error
    if not entries:
        raise ValueError("券源檔沒有資料。")
    return tuple(entries.values())


def read_contest_borrow_market(symbol, day, now):
    status = read_twse_short_status(symbol,day)
    delivery = parse_twse_altered_trading(
        _read_report(DELIVERY_SOURCE,day,"證交所變更交易名單暫時無法取得。"),symbol,day,
    )
    if not status.listed or status.borrow_sale_suspended or delivery.full_delivery or delivery.periodic_auction:
        raise ValueError(f"{symbol} 今日未取得可接受的借券賣出資格。")
    if status.below_reference_restricted:
        raise ValueError(f"{symbol} 今日受平盤限制，候選入口尚無已核對的當日平盤參考價。")
    previous = day-timedelta(days=1)
    dates = read_twse_market_sessions(previous-timedelta(days=14),previous,now=now)
    if not dates.sessions:
        raise ValueError("未取得前一個實際交易日。")
    last = dates.sessions[-1]
    limits = parse_twse_borrow_market_limit(
        _read_report(LIMIT_SOURCE,last,"證交所次一營業日借券限額暫時無法取得。"),symbol,last,day,
    )
    return status,delivery,limits


def verified_contest_borrow(content, now, allowed_symbols, *, read_market=read_contest_borrow_market):
    snapshots = read_contest_borrow_csv(content,now)
    digest = sha256(content).hexdigest()
    items = []
    for snapshot in snapshots:
        if snapshot.symbol not in allowed_symbols:
            raise ValueError(f"{snapshot.symbol} 不在本場鎖定的空單標的。")
        status,delivery,limit = read_market(snapshot.symbol,snapshot.day,now)
        if (status.symbol!=snapshot.symbol or status.day!=snapshot.day or delivery.day!=snapshot.day
                or limit.trade_day!=snapshot.day or not snapshot.day-timedelta(days=15)<=limit.report_day<snapshot.day
                or not 0<=limit.shares<=2_147_483_647 or not status.listed
                or any(flag is not False for flag in (status.borrow_sale_suspended, status.below_reference_restricted,
                                                      delivery.full_delivery, delivery.periodic_auction))):
            raise ValueError(f"{snapshot.symbol} 的交易日或來源限制未通過核對。")
        items.append({
            "symbol":snapshot.symbol, "trading_day":snapshot.day.isoformat(),
            "observed_at":snapshot.observed_at.isoformat(), "valid_through":snapshot.valid_through.isoformat(),
            "borrow_shares":snapshot.shares, "market_limit":limit.shares,
            "annual_rate_pct":format(snapshot.annual_rate_pct,"f"),
            "cash_compensation_supported":snapshot.cash_compensation_supported,
            "exchange_status_source":status.source, "exchange_delivery_source":delivery.source,
            "exchange_limit_source":limit.source, "limit_report_day":limit.report_day.isoformat(),
        })
    return digest,items
