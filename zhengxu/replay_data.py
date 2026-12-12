"""Import daily replay candles and export only observations already visible."""

from csv import DictReader, Error as CsvError
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import StringIO
import json
import re

from .replay import ReplayBar, ReplayBorrowQuote, ReplayState


MAX_CSV_BYTES = 1_000_000
MAX_CANDLES = 5_000
COLUMNS = ("date", "open", "high", "low", "close")
BORROW_COLUMNS = ("symbol","date","observed_at","shares","annual_rate_pct","reference_price","source")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
PRICE_PATTERN = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,12})?")
REPLAY_RULE_VERSION = "daily-next-open-v2"


@dataclass(frozen=True)
class ReplayDataset:
    name: str
    bars: tuple[ReplayBar, ...]


def read_replay_csv(content, source):
    source = source.strip()
    if not source or len(source) > 100:
        raise ValueError("請提供 1 至 100 字的行情來源。")
    if not content or len(content) > MAX_CSV_BYTES:
        raise ValueError("請上傳大小不超過 1 MB 的 CSV。")
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeError as error:
        raise ValueError("CSV 必須使用 UTF-8 編碼。") from error
    rows = DictReader(StringIO(decoded, newline=""), strict=True)
    bars = []
    try:
        if tuple(rows.fieldnames or ()) != COLUMNS:
            raise ValueError("CSV 欄位必須依序為 date,open,high,low,close。")
        for row in rows:
            if len(bars) >= MAX_CANDLES:
                raise ValueError(f"單次匯入最多 {MAX_CANDLES:,} 根日 K。")
            try:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError()
                raw_date = row["date"].strip()
                prices = [row[column].strip() for column in COLUMNS[1:]]
                if not DATE_PATTERN.fullmatch(raw_date) or not all(PRICE_PATTERN.fullmatch(v) for v in prices):
                    raise ValueError()
                bar = ReplayBar(date.fromisoformat(raw_date), *(Decimal(value) for value in prices))
                if bars and bar.day <= bars[-1].day:
                    raise ValueError("日期重複或未遞增")
            except (InvalidOperation, ValueError) as error:
                reason = str(error) or "日期或價格格式不正確"
                raise ValueError(f"CSV 第 {rows.line_num} 行資料無效。{reason}。") from error
            bars.append(bar)
    except CsvError as error:
        raise ValueError(f"CSV 第 {rows.line_num} 行格式無法解析。") from error
    if len(bars) < 2:
        raise ValueError("至少需要兩根有效日 K。")
    return ReplayDataset(source, tuple(bars))


def read_replay_borrow_csv(content, symbol):
    if not content or len(content)>MAX_CSV_BYTES:
        raise ValueError("請上傳大小不超過 1 MB 的券源 CSV。")
    try:
        rows = DictReader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(rows.fieldnames or ())!=BORROW_COLUMNS:
            raise ValueError("券源 CSV 欄位或順序不符。")
        quotes = []
        for row in rows:
            try:
                if len(quotes)>=MAX_CANDLES or None in row or any(value is None for value in row.values()):
                    raise ValueError()
                code,day,observed,shares,rate,reference,source = (row[key].strip() for key in BORROW_COLUMNS)
                if (code!=symbol or not DATE_PATTERN.fullmatch(day) or not re.fullmatch(r"[0-9]{1,10}",shares)
                        or not PRICE_PATTERN.fullmatch(rate) or (reference and not PRICE_PATTERN.fullmatch(reference))):
                    raise ValueError()
                quotes.append(ReplayBorrowQuote(
                    date.fromisoformat(day),datetime.fromisoformat(observed),int(shares),Decimal(rate)/100,
                    Decimal(reference) if reference else None,source,
                ))
            except (ValueError,InvalidOperation) as error:
                message = str(error) or "標的、日期、數量或費率格式不符。"
                raise ValueError(f"券源 CSV 第 {rows.line_num} 行資料無效。{message}") from error
    except (UnicodeDecodeError,CsvError) as error:
        raise ValueError("券源檔須為 UTF-8 CSV。") from error
    if not quotes:
        raise ValueError("券源 CSV 沒有可用資料。")
    return tuple(quotes)


def replay_journal(state: ReplayState, source, review):
    bars = [asdict(bar) for bar in state.visible_candles]
    canonical = json.dumps(bars, default=str, separators=(",", ":"), sort_keys=True).encode("utf-8")
    entry = {
        "environment": "historical_replay",
        "schema_version": 1,
        "rules_version": REPLAY_RULE_VERSION,
        "replay_id": str(state.replay_id),
        "symbol": state.symbol,
        "currency": state.currency,
        "source": source,
        "completed": state.completed,
        "last_observed_on": state.visible_candles[-1].day,
        "visible_data_sha256": sha256(canonical).hexdigest(),
        "candles": bars,
        "rules": asdict(state.rules),
        "initial_capital": state.initial_capital,
        "cash": state.cash,
        "shares": state.shares,
        "short_average_entry": state.short_price,
        "short_exposure": state.short_exposure,
        "equity": state.equity,
        "pending": asdict(state.pending) if state.pending else None,
        "events": [asdict(event) for event in state.activity],
        "borrow_charges": [asdict(charge) for charge in state.borrow_charges],
        "terminal_alert": state.terminal_alert,
        "review": review.strip(),
    }
    if state.borrow_quotes is not None:
        entry.update(rules_version="daily-next-open-borrow-v4",
                     borrow_checks=[asdict(check) for check in state.borrow_checks],
                     accrued_dividends=state.accrued_dividends,
                     cash_distributions=[asdict(item) for item in state.cash_distributions])
    return json.dumps(entry, default=str, ensure_ascii=False, indent=2).encode("utf-8")
