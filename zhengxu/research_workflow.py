"""Reproducible, read-only research steps and their evidence."""

from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import cache
import re
from uuid import uuid4

from .asset_state import build_asset_state, ledger_number
from .foundation import ServiceReadError, failure_message
from .portfolio_risk import SCENARIO_VERSION, cash_budget, stress_scenario
from .quote_contract import MarketQuote, QuoteKind, QuoteStatus


RESEARCH_VERSION = "3"
TICKER_PATTERN = re.compile(r"\^?[A-Z0-9][A-Z0-9.=^\-]{0,23}")
EXPECTED_FAILURES = (RuntimeError, TypeError, ValueError, KeyError, OSError, ArithmeticError)
QUOTE_STEP = "日線行情"
OFFICIAL_CLOSE_STEP = "正式收盤驗證"
BUDGET_STEP = "現金預算"
STRATEGY_STEP = "策略樣本外驗證"
SCENARIO_STEP = "投資組合壓力測試"
RADAR_STEP = "已掃描的三雷達證據"
INSTITUTIONAL_STEP = "原法人篩選證據"
HEDGE_STEP = "原避險研究證據"
GRID_HEDGE_STEP = "原網格與避險回測證據"
HEDGE_GRID_COMPARISON_STEP = "原對沖網格樣本外比較"
MULTI_SYMBOL_STEP = "原多標的策略驗證"
VALUATION_STEP = "臺灣歷史估值報表"
RETRYABLE = {"失敗", "缺資料", "沿用最後有效值"}


@dataclass(frozen=True)
class ResearchStep:
    name: str
    status: str
    source: str
    evidence: str
    checked_at: str
    strategy_evidence: dict | None = None


@dataclass(frozen=True)
class ResearchRun:
    run_id: str
    started_at: datetime
    symbol: str
    demo: bool
    steps: tuple[ResearchStep, ...]
    quote: MarketQuote | None
    proposed: Decimal | None = None
    previous_run_id: str | None = None
    strategy_market: str | None = None
    scenario: tuple[float, float, float] | None = None
    official_close: MarketQuote | None = None


def research_symbol(value):
    symbol = value.strip().upper()
    if not TICKER_PATTERN.fullmatch(symbol):
        raise ValueError("請輸入可辨識的股票代碼，例如 2330.TW 或 AAPL。")
    return symbol


def _quote_step(symbol, read_quote):
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        quote = read_quote(symbol)
        if not isinstance(quote, MarketQuote) or quote.symbol != symbol or quote.kind is not QuoteKind.CHART_BAR:
            raise ValueError("Unexpected quote")
        if quote.status is QuoteStatus.UNAVAILABLE:
            step = ResearchStep(QUOTE_STEP, "缺資料", quote.source, "目前沒有可用的日 K 棒。", checked_at)
        else:
            status = "沿用最後有效值" if quote.status is QuoteStatus.LAST_VALID else "完成"
            currency = quote.currency or "幣別未驗證"
            step = ResearchStep(QUOTE_STEP, status, quote.source,
                                f"{quote.as_of.isoformat()} 日 K 棒收盤 {quote.price:,f}（{currency}）。", checked_at)
    except EXPECTED_FAILURES:
        quote = None
        step = ResearchStep(QUOTE_STEP, "失敗", "日線資料服務", "暫時無法取得行情。", checked_at)
    return step, quote


def _official_close_step(symbol, read_close, previous=None):
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        quote = read_close(symbol)
        if not isinstance(quote, MarketQuote) or quote.symbol != symbol or quote.kind is not QuoteKind.OFFICIAL_CLOSE:
            raise ValueError("Unexpected official close")
        if quote.status is not QuoteStatus.UNAVAILABLE and type(quote.as_of) is not date:
            raise ValueError("Unexpected trading day")
    except EXPECTED_FAILURES:
        quote = MarketQuote(symbol, "正式收盤服務", QuoteKind.OFFICIAL_CLOSE, QuoteStatus.UNAVAILABLE)

    if previous is not None and previous.status is not QuoteStatus.UNAVAILABLE and (
        quote.status is QuoteStatus.UNAVAILABLE or quote.as_of < previous.as_of
    ):
        quote = replace(previous, status=QuoteStatus.LAST_VALID)
    if quote.status is QuoteStatus.UNAVAILABLE:
        step = ResearchStep(OFFICIAL_CLOSE_STEP, "缺資料", quote.source, "暫無可核對的正式收盤。", checked_at)
    else:
        status = "沿用最後有效值" if quote.status is QuoteStatus.LAST_VALID else "完成"
        evidence = f"{quote.as_of.isoformat()} 交易日正式收盤 {quote.price:,f}（{quote.currency or '幣別未驗證'}）。"
        if quote.published_at is not None:
            evidence += f"發布 {quote.published_at.isoformat()}。"
        if quote.retrieved_at is not None:
            evidence += f"取得 {quote.retrieved_at.isoformat()}。"
        step = ResearchStep(OFFICIAL_CLOSE_STEP, status, quote.source, evidence, checked_at)
    return step, quote


def _budget_step(read_ledger, amount):
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        if amount is None or amount < 0:
            raise ValueError("Invalid proposed amount")
        positions, settings, source = read_ledger()
        budget = cash_budget(build_asset_state(positions), settings or {})
        decision = budget.covers(amount)
        if decision is None:
            status, detail = "缺資料", "需核對帳本現金與已存最低保留額。"
        else:
            status = "預算內" if decision else "超出預算或低於保留額"
            detail = f"試算投入 NT$ {amount:,.2f}，可用預算 NT$ {budget.available:,.2f}。"
        return ResearchStep(BUDGET_STEP, status, source, detail, checked_at)
    except EXPECTED_FAILURES as error:
        return ResearchStep(BUDGET_STEP, "失敗", "投資組合",
                            failure_message(error, "暫時無法核對帳本現金。"), checked_at)


def _scenario_step(read_ledger, rates):
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        positions, _, source = read_ledger()
        impact = stress_scenario(positions, build_asset_state(positions), *rates)
    except EXPECTED_FAILURES as error:
        return ResearchStep(SCENARIO_STEP, "失敗", "投資組合",
                            failure_message(error, "目前無法執行情境試算。"), checked_at)
    if impact is None:
        return ResearchStep(SCENARIO_STEP, "缺資料", source, "需要完整估值、幣別及資產類別。", checked_at)
    stocks, bonds, fx = rates
    evidence = (
        f"情境版本 {SCENARIO_VERSION}，股票 {stocks:+.2f}%，債券 {bonds:+.2f}%，外幣 {fx:+.2f}%。"
        f"基準 NT$ {impact.before:,.2f}，估算 NT$ {impact.after:,.2f}，"
        f"變動 NT$ {impact.change:+,.2f}。"
    )
    return ResearchStep(SCENARIO_STEP, "完成", source, evidence, checked_at)


def run_research(symbol, read_quote, *, read_ledger=None, proposed=None, study_strategy=None,
                 strategy_market=None, demo=False, scenario=None, scenario_only=False, radar_evidence=None,
                 read_official_close=None, institutional_evidence=None, hedge_evidence=None, multi_symbol_evidence=None,
                 valuation_evidence=None):
    symbol = research_symbol(symbol)
    if radar_evidence is not None and (demo or symbol != radar_evidence.symbol):
        raise ValueError("請使用與雷達證據相同的實際研究標的。")
    if institutional_evidence is not None and (demo or symbol != institutional_evidence.symbol):
        raise ValueError("請使用與法人證據相同的實際研究標的。")
    if hedge_evidence is not None and (demo or symbol != hedge_evidence.symbol):
        raise ValueError("請使用與避險證據相同的實際研究標的。")
    if multi_symbol_evidence is not None and (demo or symbol != multi_symbol_evidence.symbol):
        raise ValueError("請使用接續多標的比較時指定的實際研究標的。")
    if valuation_evidence is not None and (demo or symbol != valuation_evidence.symbol):
        raise ValueError("請使用與估值報表相同的實際研究標的。")
    started = datetime.now(timezone.utc)
    quote_step, quote = _quote_step(symbol, read_quote)
    steps = [quote_step]
    official = None
    if read_official_close is not None and not demo:
        step, official = _official_close_step(symbol, read_official_close)
        steps.append(step)
    if radar_evidence is not None:
        steps.append(ResearchStep(RADAR_STEP,radar_evidence.decision,"三核心策略雷達原掃描",
                                  radar_evidence.evidence_text(),radar_evidence.observed_at))
    if institutional_evidence is not None:
        steps.append(ResearchStep(INSTITUTIONAL_STEP, institutional_evidence.decision, institutional_evidence.source,
                                  institutional_evidence.evidence_text(), institutional_evidence.observed_at))
    if hedge_evidence is not None:
        if getattr(hedge_evidence,"archive",None):
            name = HEDGE_GRID_COMPARISON_STEP
        else:
            name = GRID_HEDGE_STEP if hedge_evidence.grid else HEDGE_STEP
        steps.append(ResearchStep(name, "完成", hedge_evidence.source,
                                  hedge_evidence.evidence, hedge_evidence.observed_at,
                                  strategy_evidence=getattr(hedge_evidence,"archive",None)))
    if multi_symbol_evidence is not None:
        steps.append(ResearchStep(MULTI_SYMBOL_STEP, "完成", "Yahoo Finance · 多標的策略驗證",
                                  multi_symbol_evidence.evidence, multi_symbol_evidence.observed_at))
    if valuation_evidence is not None:
        source = "櫃買中心歷史估值" if symbol.endswith(".TWO") else "證交所歷史估值"
        steps.append(ResearchStep(VALUATION_STEP, "已取得", source, valuation_evidence.evidence_text(),
                                  valuation_evidence.observed_at.isoformat()))
    amount = None
    if read_ledger is not None:
        load_once = cache(read_ledger)
        if not scenario_only:
            amount = ledger_number(proposed)
            steps.append(_budget_step(load_once, amount))
        if scenario is not None:
            steps.append(_scenario_step(load_once, scenario))
    if study_strategy is not None and not demo:
        steps.append(study_strategy(symbol, strategy_market))
    return ResearchRun(uuid4().hex, started, symbol, demo, tuple(steps), quote,
                       proposed=amount, strategy_market=strategy_market, scenario=scenario, official_close=official)


def retry_research_step(run, step_name, read_quote, read_ledger, study_strategy=None, *, read_official_close=None):
    if run.demo or not any(step.name == step_name and step.status in RETRYABLE for step in run.steps):
        raise ValueError("這一步目前無需重試。")
    started = datetime.now(timezone.utc)
    official = run.official_close
    if step_name == QUOTE_STEP:
        new_step, quote = _quote_step(run.symbol, read_quote)
    elif step_name == OFFICIAL_CLOSE_STEP and read_official_close is not None:
        new_step, official = _official_close_step(run.symbol, read_official_close, official)
        quote = run.quote
    elif step_name == BUDGET_STEP:
        new_step, quote = _budget_step(read_ledger, run.proposed), run.quote
    elif step_name == STRATEGY_STEP and study_strategy is not None:
        new_step, quote = study_strategy(run.symbol, run.strategy_market), run.quote
    elif step_name == SCENARIO_STEP and run.scenario is not None:
        new_step, quote = _scenario_step(read_ledger, run.scenario), run.quote
    else:
        raise ValueError("無法辨識研究步驟。")
    steps = tuple(new_step if step.name == step_name else step for step in run.steps)
    return replace(run, run_id=uuid4().hex, started_at=started, steps=steps,
                   quote=quote, official_close=official, previous_run_id=run.run_id)


def public_ai_prompt(run):
    quote = run.quote
    if run.demo or quote is None or quote.status is QuoteStatus.UNAVAILABLE:
        raise ValueError("目前沒有可用的公開行情。")
    return (
        "請用繁體中文整理這一筆公開日線行情。先列可核對的事實，再列至少兩項待查資料。"
        "只可使用提供的證據。不可推論投資人的持倉、不可給買賣指令，也不可捏造即時價格或其他數據。\n"
        f"標的={quote.symbol}；資料日={quote.as_of.isoformat()}；日 K 棒收盤={quote.price}；"
        f"幣別={quote.currency or '未驗證'}；來源={quote.source}；狀態={quote.status.value}"
    )
