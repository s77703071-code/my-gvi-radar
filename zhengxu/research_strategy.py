"""Summarize the existing strategy study as a reproducible workflow step."""

from datetime import datetime, timezone

from .backtest import run_ai_candidate_backtests
from .quote_contract import QuoteStatus
from .research_strategy_evidence import MARKET_OPTIONS, capture_strategy_evidence
from .research_workflow import EXPECTED_FAILURES, ResearchStep, STRATEGY_STEP


def strategy_step(symbol, market, read_history, *, capture_input=False):
    checked_at = datetime.now(timezone.utc).isoformat()
    if market not in MARKET_OPTIONS:
        return ResearchStep(STRATEGY_STEP, "缺資料", "策略回測", "請確認普通股市場的成本假設。", checked_at)
    is_taiwan = MARKET_OPTIONS[market]
    if symbol.endswith((".TW", ".TWO")) != is_taiwan or symbol.startswith("^"):
        return ResearchStep(STRATEGY_STEP, "缺資料", "策略回測", "股票代碼與已選普通股市場不符。", checked_at)
    try:
        history, quote = read_history(symbol)
        if quote is None or quote.symbol != symbol:
            raise ValueError("History does not match the requested symbol")
        source = f"{quote.source} · 策略回測"
        if quote.status is QuoteStatus.UNAVAILABLE:
            return ResearchStep(STRATEGY_STEP, "缺資料", source, "目前無可用的歷史日線。", checked_at)
        result = (run_ai_candidate_backtests(history, is_taiwan, capture_input=True) if capture_input
                  else run_ai_candidate_backtests(history, is_taiwan))
        if result["table"].empty:
            return ResearchStep(STRATEGY_STEP, "缺資料", source, result["text"], checked_at)
        cached = quote.status is QuoteStatus.LAST_VALID
        evidence = (
            f"{result['period']}成本假設由選定市場 {market} 決定。{result['advice']}\n"
            f"{result['assumptions']}"
        )
        archive = None
        if capture_input:
            try:
                archive = capture_strategy_evidence(result, symbol, market, quote)
            except ValueError:
                evidence += "\n日線證據超出原樣保存上限，仍可保存研究摘要。"
        return ResearchStep(STRATEGY_STEP, "沿用最後有效值" if cached else "完成", source, evidence, checked_at, archive)
    except EXPECTED_FAILURES:
        return ResearchStep(STRATEGY_STEP, "失敗", "策略回測", "策略驗證暫時無法執行。", checked_at)
