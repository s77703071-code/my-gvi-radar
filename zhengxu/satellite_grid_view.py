"""Flagged, local-session preview of core/satellite grid risk, never a trade route."""
import re

import pandas as pd
import streamlit as st

from .satellite_grid import Candidate, Portfolio, Position, assess_satellite
from .satellite_grid_rules import evaluate_satellite_lifecycle, suggest_satellite_grid

SATELLITE_GRID = "衛星網格"
SATELLITE_FLAG = "GVI_SATELLITE_GRID_RESEARCH"
SAMPLE_DAY = "2026-12-15"
TIERS = {"核心": "core", "衛星": "satellite", "觀察": "watch"}


def _sample_history():
    idx = pd.bdate_range(end=SAMPLE_DAY, periods=21)
    return pd.DataFrame({"High": 102., "Low": 92., "Close": 97.}, index=idx)


def _positions(frame):
    rows = []
    for symbol, tier, value in frame.itertuples(index=False, name=None):
        symbol = symbol.strip() if isinstance(symbol, str) else ""
        if not symbol and (pd.isna(value) or value == 0):
            continue
        if not symbol or tier not in TIERS or pd.isna(value):
            raise ValueError("現有組合每列請填代碼、分級及市值。")
        rows.append(Position(symbol, TIERS[tier], value))
    if len(rows) > 30:
        raise ValueError("研究試算最多 30 檔現有部位。")
    return tuple(rows)


def render_satellite_grid(account, selected_stock):
    key = f"satellite_grid:{account['id']}:"
    st.subheader("衛星網格｜核心–衛星研究")
    st.caption("僅供研究情境試算，不讀寫投資帳本、不下單、不發外部通知。所有金額同為新台幣；回撤上限不是保證。")
    demo = st.checkbox("使用富喬 1815.TWO 合成驗收情境（不是現行行情）", key=key+"demo")
    if not demo:
        symbol = str(selected_stock).strip().upper()
        if re.fullmatch(r"[0-9A-Z][0-9A-Z.=\-]{0,23}", symbol):
            st.caption(f"目前研究標的：{symbol}｜可用側邊欄搜尋切換股票。")
            intent_key = key + "tier_marks"
            marks = st.session_state.get(intent_key, {})
            intent = st.selectbox(
                "研究分類（僅本次登入）", tuple(TIERS), index=tuple(TIERS).index(marks.get(symbol, "觀察")),
                key=key + "intent:" + symbol,
                help="這是你的研究標記，不代表符合衛星條件或已持有。登出後清除標記。",
            )
            if marks.get(symbol) != intent and (symbol in marks or len(marks) < 30):
                st.session_state[intent_key] = {**marks, symbol: intent}
            elif symbol not in marks:
                st.caption("本次最多保留 30 檔研究分類。")
        st.info("資料不足，僅觀察。尚未接入可共同核對的實際日線、ROE、自由現金流及法人資料，不顯示網格區間、投入金額或股數。")
        return
    st.warning("以下價格、財務與法人資料為合成驗收資料；不要拿去委託交易。")
    tier = st.selectbox("富喬研究分級", tuple(TIERS), index=1, key=key+"tier")
    total = st.number_input("組合總資金（新台幣）", min_value=1.0, max_value=1_000_000_000.0,
                            value=100_000.0, step=10_000.0, key=key+"capital")
    drawdown = st.number_input("組合回撤上限（%）", min_value=0.0, max_value=100.0, value=20.0,
                               step=1.0, key=key+"drawdown")
    single_cap = st.number_input("每檔衛星上限（%）", min_value=0.0, max_value=100.0, value=5.0,
                                 step=1.0, key=key+"single")
    total_cap = st.number_input("全體衛星上限（%）", min_value=0.0, max_value=100.0, value=20.0,
                                step=1.0, key=key+"all")
    costs = st.number_input("新部位成本預留（%）", min_value=0.0, max_value=100.0, value=1.0,
                            step=0.1, key=key+"fees")
    st.caption("試算以 20 日收盤波動率與 ATR20／收盤比例較高者縮減額度；預留整個網格曝險，不假設跌破時能按指定價格賣出。")
    st.write("現有研究部位")
    positions = st.data_editor(
        pd.DataFrame({"代碼": pd.Series(dtype="string"), "分級": pd.Series(dtype="string"),
                      "市值（新台幣）": pd.Series(dtype=float)}),
        key=key+"positions", num_rows="dynamic", hide_index=True, width="stretch",
        column_config={
            "代碼": st.column_config.TextColumn(required=True, max_chars=24),
            "分級": st.column_config.SelectboxColumn(options=list(TIERS), required=True),
            "市值（新台幣）": st.column_config.NumberColumn(min_value=0., max_value=1_000_000_000., required=True),
        },
    )
    scenario = st.selectbox("合成事件", ("條件正常", "跌破區間下緣", "自由現金流轉負", "法人連續賣超",
                                        "缺 ROE 與籌碼", "收盤站回 MA20"), key=key+"event")
    history = _sample_history()
    grid = suggest_satellite_grid(history, as_of=SAMPLE_DAY)
    st.caption(f"合成研究日：{SAMPLE_DAY}｜ATR20：{grid.atr:.2f}｜區間：{grid.lower:.2f}–{grid.upper:.2f}"
               f"｜價位級距 {grid.levels} 檔｜間距約 {grid.spacing:.2f}｜初始配置參考 {grid.initial_fraction:.0%}")
    if scenario == "跌破區間下緣":
        history.loc[history.index[-1], ["High", "Low", "Close"]] = [70., 65., 66.]
    elif scenario == "收盤站回 MA20":
        history.loc[history.index[-1], "Close"] = 98.
    no_evidence = scenario == "缺 ROE 與籌碼"
    flows = None if no_evidence else pd.Series(
        [-20., -25., -30.] if scenario == "法人連續賣超" else [10., 15., 20.],
        index=history.index[-3:],
    )
    lifecycle = evaluate_satellite_lifecycle(
        history=history, lower=grid.lower, as_of=SAMPLE_DAY, institutional_net=flows,
        fundamental_status=(None if no_evidence else "deteriorating" if scenario == "自由現金流轉負" else "stable"),
        fundamental_as_of=None if no_evidence else SAMPLE_DAY,
    )
    line = f"{lifecycle.status}｜" + "；".join(lifecycle.alerts)
    if lifecycle.status == "失效":
        st.error(line)
    elif lifecycle.status == "僅觀察":
        st.warning(line)
    else:
        st.info(line)
    try:
        # Invalid, unverified and non-satellite assessments still show existing exposure in the
        # engine, but never show an allocation. Use 20 completed close-to-close returns.
        daily_vol = float(history.Close.pct_change().dropna().std(ddof=0) * 100)
        may_size = tier == "衛星" and lifecycle.status in ("衛星有效", "可評估升核心")
        result = assess_satellite(
            Portfolio(total, drawdown, single_cap, total_cap, _positions(positions)),
            Candidate("1815.TWO", float(history.Close.iloc[-1]), grid.lower, grid.upper,
                      roe=0.12 if may_size else None, fcf=1000. if may_size else None,
                      institutions=float(flows.iloc[-1]) if may_size else None,
                      expense_pct=costs, volatility_pct=max(daily_vol, grid.atr_fraction * 100)),
        )
    except ValueError as error:
        st.warning(str(error))
        return
    if may_size and result.status == "eligible":
        st.success(f"研究額度上限：NT$ {result.max_investment:,.2f}（含成本預留），最多 {result.max_shares:,} 股。")
        st.caption(f"按初始配置比例分段投入，第一筆研究用上限約 {int(result.max_shares * grid.initial_fraction)} 股；模擬並非買進建議。")
    elif may_size and result.status == "blocked":
        st.warning("未配置：" + "；".join(result.reasons))
    if tier != "衛星":
        st.caption(f"目前標記為「{tier}」，試算不分配衛星新增額度。")
    if result.max_shares:
        st.caption(f"富喬跌到網格下緣：總資金損失 {result.band_loss_pct:.2f}%｜富喬歸零：{result.zero_loss_pct:.2f}%。")
    st.table([
        {"組合": name, "新台幣": f"{value:,.2f}", "比重": f"{value / total:.2%}"}
        for name, value in (("核心", result.core_value), ("衛星", result.satellite_value),
                            ("現金", result.projected_cash),
                            ("股票曝險", result.core_value + result.satellite_value))
    ])
    st.caption("以下是固定情境的總資金損失，占比不含未投入的現金；不是可保證的最大損失。")
    for label, loss in (
        ("所有股票下跌 20%", result.shock_20_pct),
        ("所有股票下跌 30%", result.shock_30_pct),
        ("衛星歸零、核心跌 30%", result.worst_case_pct),
        ("全部股票歸零", result.all_zero_pct),
    ):
        text = f"{label}：{loss:.2f}%"
        if loss > drawdown:
            st.warning(text + f"（超過回撤上限 {drawdown:.2f}%）")
        else:
            st.write(text)
