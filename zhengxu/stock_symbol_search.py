"""Read-only name and ticker resolution from verified listed-market snapshots."""
from collections import defaultdict
from csv import DictReader
from datetime import date
from functools import lru_cache
from pathlib import Path
import re
from unicodedata import normalize

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SNAPSHOTS = (
    ("twse_company_search.tsv", "TW"),
    ("tpex_company_search.tsv", "TWO"),
    ("twse_etf_search.tsv", "TW"),
)
FIELDS=("symbol","short_name","full_name","listed_on","issued_on")
TAIWAN_CODE = r"(?:[0-9]{4,6}|00[0-9]{2,4}[A-Z])"
TW_EXPLICIT=re.compile(rf"({TAIWAN_CODE})[.](TW|TWO)")
TW_BARE=re.compile(TAIWAN_CODE)
TICKER=re.compile(r"\^?[A-Z0-9][A-Z0-9.=^\-]{0,23}")


def _symbol(value):
    return normalize("NFKC", str(value or "")).strip().upper()


def _name(value):
    return "".join(_symbol(value).replace("臺","台").split())


@lru_cache(maxsize=1)
def _official_catalog():
    rows = {}
    names = defaultdict(set)
    for filename, market in SNAPSHOTS:
        entries = {}
        try:
            with (ASSETS / filename).open(encoding="utf-8", newline="") as data:
                reader = DictReader(data, delimiter="\t")
                if tuple(reader.fieldnames or ()) != FIELDS:
                    raise ValueError("Unexpected search snapshot")
                for row in reader:
                    symbol = row["symbol"]
                    if (not TW_EXPLICIT.fullmatch(symbol) or not symbol.endswith("."+market)
                        or symbol in entries or symbol in rows or not row["short_name"] or not row["full_name"]
                        or date.fromisoformat(row["listed_on"]) > date.fromisoformat(row["issued_on"])):
                        raise ValueError("Invalid search snapshot")
                    entries[symbol] = (row["short_name"], row["full_name"])
        except (OSError, ValueError, TypeError, KeyError):
            continue  # Built-in aliases still work, but incomplete rows cannot map a market.
        rows.update(entries)
        for symbol, labels in entries.items():
            for label in labels:
                names[_name(label)].add(symbol)
    return rows, names


def company_display_name(symbol):
    rows, _ = _official_catalog()
    return rows[symbol][0] if symbol in rows else None


def resolve_stock_symbol(query, aliases):
    symbol = _symbol(query)
    rows, names = _official_catalog()
    if not TICKER.fullmatch(symbol):
        if not symbol or len(symbol) > 100:
            return None, "請輸入公司名稱或股票代碼；目前標的未更改。"
        key = _name(symbol)
        # Preserve deliberately supported aliases (e.g. 臺/台 and US Chinese names).
        matches = sorted(set(names.get(key, ())) | {code for code, name in aliases.items() if _name(name) == key})
        if len(matches) == 1:
            return matches[0], None
        if matches:
            options = "、".join(matches[:5])
            return None, f"公司名稱符合多個標的：{options}。請輸入代碼；目前標的未更改。"
        return None, "找不到相符的公司名稱。請輸入完整名稱、簡稱或股票代碼；目前標的未更改。"
    explicit = TW_EXPLICIT.fullmatch(symbol)
    if explicit is not None and symbol not in rows and symbol not in aliases:
        alternative = explicit[1] + (".TWO" if explicit[2] == "TW" else ".TW")
        if alternative in rows or alternative in aliases:
            label = company_display_name(alternative) or aliases.get(alternative, "")
            return None, f"{label}的市場代碼為 {alternative}，請改用該代碼；目前標的未更改。"
    if TW_BARE.fullmatch(symbol):
        candidates = [symbol + extension for extension in (".TW", ".TWO")
                      if symbol + extension in rows or symbol + extension in aliases]
        if len(candidates) != 1:
            return None, (f"無法從官方或內建清單唯一確認 {symbol} 的市場。"
                          "請加上 .TW（上市）或 .TWO（上櫃）；目前標的未更改。")
        symbol = candidates[0]
    return symbol, None
