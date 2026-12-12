"""On-demand historical validation for the original momentum factor."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from .chart_quotes import load_chart_market_quote
from .financial_factor_study import FINANCIAL_FIELDS, compare_financial_factor, read_financial_csv
from .historical_risk import longest_contiguous, price_intervals
from .portfolio_research import _chart_symbol
from .quote_contract import QuoteStatus
from .radar_factor_study import FACTOR_STUDY_VERSION, WARMUP, compare_momentum
from .radars import RADAR_THRESHOLDS
from .research_workflow import research_symbol


def render_momentum_study():
    with st.expander("驗證動能因子"):
        st.caption(f"使用原 {RADAR_THRESHOLDS['momentum']:g}% 門檻，以之前已知的收盤計算訊號，"
                   "下一收盤才調整，以相同股票池的等權組合為基準。")
        with st.form("workbench_momentum_factor"):
            market, universe = st.columns((1,3))
            currency = market.selectbox("市場",("TWD","USD"),format_func={"TWD":"台股","USD":"美股"}.get)
            tickers = universe.text_input("研究股票池（2 至 6 檔，以逗號分隔）",max_chars=120)
            cols = st.columns(3)
            costs = tuple(col.number_input(label,0.0,5.0,None,step=.01,format="%.4f")
                          for col,label in zip(cols,("手續費（%）","賣出稅（%）","滑價（%）"),strict=True))
            submitted = st.form_submit_button("執行動能因子驗證")
        if not submitted:
            return
        try:
            pool = _research_pool(tickers,currency)
            if any(cost is None for cost in costs):
                raise ValueError("請填寫三項交易成本，可填零。")
            results, eligibility, data, provenance = _run(pool,currency,costs)
        except ValueError as error:
            st.warning(str(error))
            return
        _render_comparison(results,"動能篩選")
        st.caption(f"暖身 {WARMUP} 筆至 {data.index[WARMUP-1]:%Y-%m-%d}，"
                   f"評估 {eligibility.index[0]:%Y-%m-%d} 至 {eligibility.index[-1]:%Y-%m-%d}，"
                   f"共 {len(eligibility)} 筆。規則版本 {FACTOR_STUDY_VERSION}。")
        st.caption(provenance)
        st.caption("使用目前指定的股票池與來源調整後日線。採分數股與相同日終調整時點，"
                   "期末估計賣出費用，沒有合格標的時保留現金。歷史樣本可能受股票池選擇影響。")


def _research_pool(tickers,currency):
    pool = tuple(dict.fromkeys(research_symbol(item) for item in tickers.split(",") if item.strip()))
    if (not 2<=len(pool)<=6 or any(_chart_symbol({
            "asset_type":"股票","symbol":item,"currency":currency}) is None for item in pool)):
        raise ValueError("請輸入兩至六檔同一市場且不同的標的。")
    return pool


def _render_comparison(results,label):
    st.dataframe([{"組別":name,"總報酬 %":(item.equity.iloc[-1]-1)*100,
                   "最大回撤 %":item.drawdown,"累計換手 %":item.turnover*100,"成交成本／本金 %":item.cost*100}
                  for name,item in zip(("等權基準",label),results,strict=True)],hide_index=True)
    baseline, filtered = results
    st.metric("相對基準的報酬差（百分點）",
              f"{(filtered.equity.iloc[-1]-baseline.equity.iloc[-1])*100:+.2f}")
    st.line_chart(pd.DataFrame({"等權基準":baseline.equity,label:filtered.equity}))


def render_financial_study():
    with st.expander("驗證 GVI 與 QARP"):
        st.caption("CSV 必須保留當時公開的原始數值及網址。每次只接受訊號日開始前已公開且未過期的快照。"
                   "來源由匯入者核對，平台檢查格式、時間和必要欄位。ROE 以小數輸入，例如 0.12。")
        st.caption("請核對股價與每股淨值採相同股數基礎，並確認自由現金流與市值以同一幣別和元為單位。")
        st.code(",".join(FINANCIAL_FIELDS),language="text")
        with st.form("workbench_financial_factor"):
            market, method, age = st.columns(3)
            currency = market.selectbox("財務研究市場",("TWD","USD"),format_func={"TWD":"台股","USD":"美股"}.get)
            factor = method.selectbox("財務因子",("GVI","QARP"))
            max_age = age.number_input("財務快照有效天數",1,1095,None,step=1)
            tickers = st.text_input("財務研究股票池（2 至 6 檔，以逗號分隔）",max_chars=120)
            snapshot = st.file_uploader("歷史公告財務 CSV",type=["csv"])
            cols = st.columns(3)
            costs = tuple(col.number_input(label,0.0,5.0,None,step=.01,format="%.4f")
                          for col,label in zip(cols,("手續費（%）","賣出稅（%）","滑價（%）"),strict=True))
            submitted = st.form_submit_button("執行財務因子驗證")
        if not submitted:
            return
        try:
            pool = _research_pool(tickers,currency)
            if max_age is None or snapshot is None or any(cost is None for cost in costs):
                raise ValueError("請提供財務資料、有效天數與各項交易成本。")
            filings = read_financial_csv(snapshot.getvalue(),pool,currency)
            if any(not filings[symbol] for symbol in pool):
                raise ValueError("股票池含缺少歷史快照的標的。")
            adjusted, provenance = _read_prices(pool,currency,True)
            raw = None
            if factor=="GVI":
                unadjusted, raw_source = _read_prices(pool,currency,False)
                common = adjusted.index.intersection(unadjusted.index)
                if not common.equals(adjusted.index):
                    raise ValueError("GVI 未調整價格與回測日線缺少相同資料日期。")
                raw = unadjusted.reindex(adjusted.index)
                provenance += " · GVI 未調整價格 " + raw_source
            zone = ZoneInfo("Asia/Taipei" if currency=="TWD" else "America/New_York")
            results, eligibility, sources = compare_financial_factor(adjusted,raw,filings,factor,zone,max_age,costs)
        except ValueError as error:
            st.warning(str(error))
            return
        _render_comparison(results,f"{factor} 篩選")
        st.caption(f"比較 {eligibility.index[0]:%Y-%m-%d} 至 {eligibility.index[-1]:%Y-%m-%d}，"
                   f"共 {len(eligibility)} 筆連續可核對日期。規則版本 {FACTOR_STUDY_VERSION}。")
        st.caption(provenance)
        st.dataframe([{"標的":symbol,"CSV 公開時間（UTC）":timestamp.isoformat(),"CSV 來源":source}
                      for symbol,timestamp,source in sources],hide_index=True)


def _read_prices(pool,currency,adjusted):
    zone = ZoneInfo("Asia/Taipei" if currency=="TWD" else "America/New_York")
    end = datetime.now(zone).date()
    series = {}
    intervals = {}
    sources = []
    for symbol in pool:
        frame, quote = load_chart_market_quote(symbol,{"p":"2y","i":"1d","auto_adjust":adjusted})
        intervals[symbol] = price_intervals(frame,end)
        if intervals[symbol].empty:
            raise ValueError(f"{symbol} 未取得可對齊的日線，暫停整組比較。")
        close = frame["Close"].copy()
        close.index = pd.DatetimeIndex(close.index.date)
        series[symbol] = close
        sources.append(f"{symbol} {quote.source}" + ("（沿用最後有效）" if quote.status is QuoteStatus.LAST_VALID else ""))
    matched = longest_contiguous(pd.concat(intervals,axis=1,join="inner").sort_index())
    if matched.empty:
        raise ValueError("目前沒有連續共同的完整日線。")
    dates = pd.DatetimeIndex([matched.index[0][0],*matched.index.get_level_values("end")])
    return pd.concat(series,axis=1).reindex(dates)," · ".join(sources)


def _run(pool,currency,costs):
    data, provenance = _read_prices(pool,currency,True)
    results, eligibility = compare_momentum(data,costs)
    return results,eligibility,data,provenance
