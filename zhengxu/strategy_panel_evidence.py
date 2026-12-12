"""Create a small journal record from a completed multi-stock comparison."""

from dataclasses import dataclass
from hashlib import sha256
import json


@dataclass(frozen=True)
class MultiSymbolEvidence:
    symbol: str
    symbols: tuple[str, ...]
    observed_at: str
    evidence: str


def capture_multi_symbol_study(result, symbol):
    if symbol not in result["symbols"]:
        raise ValueError("請使用本次策略比較的股票。")
    lines = [f'規則版本 {result["version"]}。{result["currency"]}。共同標的 {"、".join(result["symbols"])}。']
    for key, label in (("selection", "樣本內"), ("holdout", "樣本外")):
        span = result[key]
        lines.append(f'{label} {span["from"]} 至 {span["through"]}，共 {span["sessions"]} 日。')
    costs = result["costs"]
    lines.append(f'每邊手續費 {costs["fee"]:g}%，賣出稅 {costs["sell_tax"]:g}%，每邊滑價 {costs["slip"]:g}%。'
                 f'敏感度滑價 {costs["stress_slip"]:g}%。')
    if result["selected"]:
        lines.append(f'共同策略 {result["selected"]}。{result["rules"]}')
        for item in result["validation"]:
            normal, stress = item["normal"], item["higher_slippage"]
            line = (f'{item["symbol"]} 樣本外 {normal["trades"]} 筆，策略含息 {normal["strategy"]["return"]:+.2%}，'
                    f'持有含息 {normal["benchmark"]["return"]:+.2%}，策略最大回撤 {normal["strategy"]["mdd"]:.2%}。')
            if stress:
                line += f'較高滑價下策略含息 {stress["strategy"]["return"]:+.2%}。'
            lines.append(line)
    else:
        lines.append("樣本內沒有選出共同策略，樣本外保留。")
    market = result.get("market_regimes")
    if market and market["status"] == "available":
        anchor = next(item for item in result["validation"] if item["symbol"] == symbol)
        counts = "、".join(f'{item["regime"]} {item["sessions"]} 日' for item in anchor["normal"]["market_regimes"])
        lines.append(f'樣本外 {market["index"]} 指數分組 {counts}。收盤序列指紋 {market["digest"]}。')
    elif market and market["status"] == "unavailable":
        lines.append(f'{market["index"]} 收盤資料不完整，未按市場走勢分組。')
    if tpex := result.get("tpex_calendar"):
        reports = tpex["report_digests"]
        proof = json.dumps(reports,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")
        lines.append(f'已核對 {len(reports)} 份櫃買交易報表，來源清單 SHA-256 {sha256(proof).hexdigest()}。')
    payload = json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    lines.append(f"比較結果 SHA-256 {sha256(payload).hexdigest()}。")
    lines.extend(f'{ticker} 日線與公司事件指紋 {digest}。' for ticker, digest in result["input_digests"].items())
    return MultiSymbolEvidence(symbol, tuple(result["symbols"]), result["checked_through"], "\n".join(lines))
