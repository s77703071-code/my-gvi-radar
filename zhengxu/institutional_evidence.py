"""Capture the inputs and rule used by the institutional watchlist scan."""

from dataclasses import dataclass
from datetime import datetime, timezone

from .dividend import _finite_number
from .market_data import _normalize_chip_trade_date
from .research_handoff import INSTITUTIONAL_HANDOFF_KEY


INSTITUTIONAL_SCAN_KEY = "workbench_institutional_scan"


@dataclass(frozen=True)
class InstitutionalEvidence:
    symbol: str
    source: str
    observed_at: str
    trading_day: str
    investor: str
    net_shares: float | None
    issued_shares: float | None
    profile_day: str | None
    threshold_pct: float

    @property
    def result_pct(self):
        return None if self.net_shares is None or not self.issued_shares else self.net_shares / self.issued_shares * 100

    @property
    def decision(self):
        pct = self.result_pct
        return "缺資料" if pct is None else "達門檻" if pct >= self.threshold_pct else "未達門檻"

    def evidence_text(self):
        net = "未取得" if self.net_shares is None else f"{self.net_shares:+,.0f} 股"
        shares = "未取得" if not self.issued_shares else f"{self.issued_shares:,.0f} 股"
        pct = "未計算" if self.result_pct is None else f"{self.result_pct:+.4f}%"
        profile_day = self.profile_day or "未提供"
        return (
            f"{self.symbol} {self.trading_day} {self.investor}淨買賣超 {net}。"
            f"已發行股數 {shares}，股數出表日期 {profile_day}。"
            f"淨量佔已發行股數 {pct}，本次篩選門檻 {self.threshold_pct:+.4f}%。"
            "使用此次可取得的股數，原始法人數據為交易流量。"
        )


def capture_institutional(tickers, trades, shares_by_code, investor, threshold_pct):
    checked = datetime.now(timezone.utc).isoformat()
    results = {}
    for ticker in tickers:
        code, _, suffix = ticker.partition(".")
        market = {"TW": "上市", "TWO": "上櫃"}.get(suffix)
        trade = trades.get(code)
        if market is None or not trade or trade["市場"] != market:
            continue
        trading_day = _normalize_chip_trade_date(trade.get("日期"))
        if trading_day is None:
            continue
        net_shares = _finite_number(trade.get(f"{investor}買賣超股數"))
        shares = _finite_number(shares_by_code.get(code))
        source = "臺灣證券交易所 T86／公司基本資料" if market == "上市" else "櫃買中心 三大法人明細／公司基本資料"
        results[ticker] = InstitutionalEvidence(
            ticker, source, checked, trading_day, investor, net_shares,
            shares if shares is not None and shares > 0 else None,
            trade.get("發行股數出表日期"), threshold_pct,
        )
    return results
