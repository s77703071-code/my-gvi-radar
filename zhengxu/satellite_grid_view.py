"""Opt-in, no-orders research workflow for fully committed satellite grid plans."""
import hashlib
import re
from dataclasses import replace
from decimal import Decimal, ROUND_DOWN

import pandas as pd
import streamlit as st

from .satellite_dated_inputs import SatelliteDatedInputs, verify_satellite_inputs
from .satellite_grid_commitment import plan_grid_commitment
from .satellite_grid_rules import evaluate_satellite_lifecycle, suggest_satellite_grid
from .satellite_portfolio_commitment import (
    CommitmentBucket, CommitmentConsent, CommitmentPolicy, NewCommitment,
    PendingReduction, assess_commitment,
)

SATELLITE_GRID = "衛星網格"
SATELLITE_FLAG = "GVI_SATELLITE_GRID_RESEARCH"
SAMPLE_DAY = "2026-12-16"
SYMBOL = "1815.TWO"
D = Decimal
LEVELS = tuple(map(D, ("67.90", "82.45", "97.00", "111.55", "126.10")))
TIERS = {"核心": "core", "衛星": "satellite", "觀察": "watch"}
OBSERVE = "資料不足，僅試算、非可執行建議"


def _d(value):
    result = D(str(value))
    if not result.is_finite():
        raise ValueError("金額或百分比必須是有限數值。")
    return result


def _nt(value):
    return f"NT$ {value:,.2f}"


def _pct(value, capital):
    return f"{_d(value) / _d(capital) * 100:.4f}%"


def _choice_key(key, *context):
    # Discard consent whenever prices, amounts, policy or reductions change.
    digest = hashlib.sha256(repr(context).encode("utf-8")).hexdigest()[:32]
    return key + digest


def _sample_history():
    return pd.DataFrame({"High": 102., "Low": 92., "Close": 97.},
                        index=pd.bdate_range(end=SAMPLE_DAY, periods=21))


def _verified_view(payload, selected_stock):
    """Only evidence delivered by the server may qualify. User form fields never qualify."""
    if not isinstance(payload, SatelliteDatedInputs) or payload.symbol != selected_stock:
        return None, None
    try:
        evidence = verify_satellite_inputs(payload)
    except ValueError:
        return None, None
    bars = pd.DataFrame(
        {"High": [float(row.high) for row in payload.history.bars],
         "Low": [float(row.low) for row in payload.history.bars],
         "Close": [float(row.close) for row in payload.history.bars]},
        index=pd.to_datetime([row.session for row in payload.history.bars]),
    )
    state = evaluate_satellite_lifecycle(
        history=bars, lower=evidence.grid.lower, as_of=payload.as_of,
        fundamental_status="stable" if payload.fcf.amount > 0 else "deteriorating",
        fundamental_as_of=payload.fcf.period_end, institutional_net=evidence.institutional_series(),
    )
    return evidence, state


def _render_plan(plan, capital):
    st.markdown(f"**衛星承諾上限 {_nt(plan.satellite_budget)}**")
    st.write(f"{plan.total_shares:,} 股｜成交本金 {_nt(plan.total_notional)}｜"
             f"每股約 {_nt(plan.average_price or 0)}｜含買進費用 {_nt(plan.total_gross)}")
    with st.expander("逐格股數、金額與費用"):
        st.dataframe([
            {"階段": "初始" if i == 0 else "下方預留", "價格": f"{o.price:.2f}", "股數": o.shares,
             "本金": f"{o.notional:,.2f}", "試算買費": f"{o.buy_commission:,.2f}", "合計": f"{o.gross:,.2f}"}
            for i, o in enumerate(plan.orders)
        ], hide_index=True, width="stretch")
    st.caption(f"買進費用共 {_nt(plan.total_buy_commission)}；以下含費欄只計買進費用，不含賣出費用、稅或滑價。")
    for title, price, clean, funded in (
        ("跌到下緣", plan.lower_price, plan.lower_loss, plan.funded_lower_loss),
        ("下緣再跌 30%", plan.shocked_price, plan.shocked_loss, plan.funded_shocked_loss),
    ):
        st.write(f"{title} {price:.2f}：未含費虧損 {_nt(clean)}（{_pct(clean, capital)}）；"
                 f"含買進費用 {_nt(funded)}（{_pct(funded, capital)}）。")
    if plan.budget_exceeded:
        st.warning("逐格費用會使總承諾超過上限，此版不可保存。")


def _buckets(frame):
    result = []
    for name, symbol, tier, held, pending in frame.itertuples(index=False, name=None):
        minor = ((pd.isna(held) or held == 0) and (pd.isna(pending) or pending == 0))
        if not isinstance(name, str) or not name.strip():
            if minor:
                continue
            raise ValueError("請填寫每筆預留的計畫名稱，再評估曝險。")
        if not isinstance(symbol, str) or not symbol.strip() or tier not in ("核心", "衛星"):
            raise ValueError("每筆既有計畫需有標的及核心／衛星分級。")
        result.append(CommitmentBucket(name.strip(), symbol.strip().upper(), TIERS[tier],
                                       0 if pd.isna(held) else held, 0 if pd.isna(pending) else pending))
    if len(result) > 30:
        raise ValueError("目前預覽最多 30 筆既有計畫。")
    return tuple(result)


def _sample_lifecycle(key, history, lower):
    scenario = st.selectbox("合成事件", ("條件正常", "跌破區間下緣", "自由現金流轉負", "法人連續賣超",
                                        "缺 ROE 與籌碼", "收盤站回 MA20"), key=key+"event")
    if scenario == "跌破區間下緣":
        history.loc[history.index[-1], ["High", "Low", "Close"]] = [70., 65., 66.]
    elif scenario == "收盤站回 MA20":
        history.loc[history.index[-1], "Close"] = 98.
    missing = scenario == "缺 ROE 與籌碼"
    flows = None if missing else pd.Series(
        [-20., -25., -30.] if scenario == "法人連續賣超" else [10., 15., 20.],
        index=history.index[-3:],
    )
    return evaluate_satellite_lifecycle(
        history=history, lower=lower, as_of=SAMPLE_DAY, institutional_net=flows,
        fundamental_status=None if missing else "deteriorating" if scenario == "自由現金流轉負" else "stable",
        fundamental_as_of=None if missing else SAMPLE_DAY,
    )


def _render_lifecycle(state):
    if state is None:
        return
    line = f"{state.status}｜" + "；".join(state.alerts)
    if state.status == "失效":
        st.error(line + "；已停止新增或加碼規劃。")
    elif state.status == "僅觀察":
        st.warning(line)
    else:
        st.info(line)


def _real_levels(evidence):
    grid = evidence.grid
    reference = evidence.inputs.close.price
    low, high = _d(grid.lower), _d(grid.upper)
    step_count = max(1, (grid.levels - 1) // 2)
    quant = D(".01")
    left = [low + (reference - low) * i / step_count for i in range(step_count)]
    right = [reference + (high - reference) * i / step_count for i in range(1, step_count + 1)]
    return tuple(dict.fromkeys([v.quantize(quant) for v in left] + [reference] + [v.quantize(quant) for v in right]))


def render_satellite_grid(account, selected_stock, *, source_evidence=None):
    key = f"satellite_grid:{account['id']}:"
    st.subheader("衛星網格｜核心–衛星研究")
    st.caption("所有未成交網格買進都算入曝險。此頁不連投資帳本、不下單、不發外部通知；壓力情境不保證最大虧損。")
    symbol = str(selected_stock).strip().upper()
    tier = "觀察"
    if re.fullmatch(r"[0-9A-Z][0-9A-Z.=\-]{0,23}", symbol):
        st.caption(f"目前研究標的：{symbol}｜可用側邊欄切換。")
        intent_key = key + "tier_marks"
        marks = st.session_state.get(intent_key, {})
        tier = st.selectbox(
            "研究分類（僅本次登入）", tuple(TIERS), index=tuple(TIERS).index(marks.get(symbol, "觀察")),
            key=key + "intent:" + symbol,
            help="分類不是資格審核。登出後清除標記，不變更帳本。",
        )
        if marks.get(symbol) != tier and (symbol in marks or len(marks) < 30):
            st.session_state[intent_key] = {**marks, symbol: tier}
    demo = st.checkbox("使用富喬 1815.TWO 固定驗收案例（非即時行情）", key=key+"demo")
    evidence, state = _verified_view(source_evidence, symbol) if not demo else (None, None)
    if not demo and evidence is None:
        st.info(OBSERVE + "。尚無已核對行情及 ROE、自由現金流、法人資料；可切換至固定案例核對。")
        st.session_state.pop(key+"saved", None)
        return
    if demo:
        symbol = SYMBOL
        st.warning(OBSERVE + "。富喬驗收案例，不假設基本面與籌碼已齊，不得存成可執行計畫。")
        history = _sample_history()
        dynamic = suggest_satellite_grid(history, as_of=SAMPLE_DAY)
        reference, levels, initial = D("97"), LEVELS, 50
        st.caption("固定行情 97.00、5 個價位、初始 50% 供對帳。"
                   f"同一合成日線若走波動規則，ATR20 為 {dynamic.atr:.2f}、"
                   f"配置 {dynamic.initial_fraction:.0%}，不取代固定驗收輸入。")
        state = _sample_lifecycle(key, history, float(levels[0]))
    else:
        reference = evidence.inputs.close.price
        levels, initial = _real_levels(evidence), evidence.grid.initial_fraction * 100
        st.caption(f"已核對資料日 {evidence.inputs.as_of}；ATR20 {evidence.grid.atr:.2f}；初始比例 {initial:.0f}%。")
    st.caption("區間 " + f"{levels[0]:.2f}–{levels[-1]:.2f}｜價位 " + " / ".join(f"{p:.2f}" for p in levels))
    _render_lifecycle(state)
    invalid_key = key + ("fixture_invalid" if demo else "live_invalid:" + symbol)
    if state is not None and state.status == "失效":
        st.session_state[invalid_key] = True
        st.session_state.pop(key+"saved", None)
        return
    latched = bool(st.session_state.get(invalid_key))
    if latched:
        st.warning("先前已標記失效；站回 MA20 只提示重新評估，不自動恢復新增或加碼。")

    capital = st.number_input("組合總資金（新台幣）", 1.0, 1e9, 100000.0, step=1000.0, key=key+"capital")
    loss_cap = st.number_input("最大情境回撤（%）", 0., 100., 20., step=1., key=key+"drawdown")
    cap = st.number_input("股票總曝險上限（新台幣）", 0., 1e9, 65000., step=1000., key=key+"exposure")
    single = st.number_input("每檔衛星上限（%）", 0., 100., 10., step=1., key=key+"single")
    aggregate = st.number_input("全體衛星上限（%）", 0., 100., 20., step=1., key=key+"all")
    rate = st.number_input("模擬買費費率（%）", 0., 100., .1425, step=.001, format="%.4f", key=key+"fee_rate")
    minfee = st.number_input("模擬每筆最低買費（新台幣）", 0., 1e6, 20., step=1., key=key+"minfee")
    st.caption("費率與最低手續費是試算參數，不代表所有券商實收。股數取整，未用完的承諾額不會自動挪作他用。")
    try:
        budgets = (5_000, 10_000) if demo else (st.number_input(
            "擬用衛星總承諾額（新台幣）", 0., 1e9, 5000., step=1000., key=key+"request"),)
        fixture_shares = {5000: (25, 15, 18), 10000: (51, 30, 37)}
        plans = {budget: plan_grid_commitment(
            reference, levels, budget, initial_pct=initial, commission_rate_pct=rate, min_commission=minfee,
            planned_shares=fixture_shares[budget] if demo else None,
        ) for budget in budgets if budget > 0}
        if demo:
            st.caption("固定案例沿用指定股數；10,000 版最下格 37 股不是該格預算直接向下取整。"
                       "一般試算逐格向下取整，固定案例也照樣核對整筆承諾上限。")
        if not plans:
            st.info("未選擇新增承諾額。")
            return
        for plan in plans.values():
            _render_plan(plan, capital)
        budget = (st.radio("要檢查的承諾版本", list(plans), format_func=_nt,
                           horizontal=True, key=key+"candidate") if len(plans) > 1 else next(iter(plans)))
        plan = plans[budget]
        _portfolio_review(key, symbol, capital, loss_cap, cap, single, aggregate, plan,
                          demo, evidence, state, tier, latched)
    except ValueError as error:
        st.warning(str(error))
        st.session_state.pop(key+"saved", None)


def _show_exposure(title, cost, capital):
    st.markdown(f"**{title}**")
    st.write(f"全部成交曝險 {_nt(cost.total)}（{_pct(cost.total, capital)}）")
    st.write(f"已持有 {_nt(cost.existing_stock)}｜未成交買進承諾 {_nt(cost.pending_buys)}")
    st.write(f"核心 {_nt(cost.core)}（{_pct(cost.core, capital)}）｜衛星 {_nt(cost.satellite)}（{_pct(cost.satellite, capital)}）")
    st.write(f"承諾後可用現金 {_nt(_d(capital) - cost.total)}")
    st.write(f"所有股票跌 20%：{_nt(cost.loss_20)}（{_pct(cost.loss_20, capital)}）")
    st.write(f"所有股票跌 30%：{_nt(cost.loss_30)}（{_pct(cost.loss_30, capital)}）")


def _portfolio_review(key, symbol, capital, loss_cap, cap, single, aggregate, plan, demo, evidence, state, tier, latched):
    st.markdown("#### 組合曝險與挪移")
    st.caption("總曝險以現有部位加上所有未成交買進承諾計算。衛星先保留完整上限；"
               "逐格本金與費用另外列示，不能暗中動用剩餘現金。組合壓力是曝險乘跌幅的情境，"
               "不另計出場費用、稅或滑價。")
    rows = ([("既有核心", "2330.TW", "核心", 42_000., 0.),
             ("既有核心第二階段", "2603.TW", "核心", 0., 22_972.)] if demo else [])
    frame = pd.DataFrame(rows, columns=("計畫", "代碼", "分級", "已持有市值", "未成交買進預留"))
    if frame.empty:
        frame = frame.astype({"計畫": "string", "代碼": "string", "分級": "string",
                              "已持有市值": "float", "未成交買進預留": "float"})
    positions = st.data_editor(
        frame, key=key+"positions", num_rows="dynamic", hide_index=True, width="stretch",
        column_config={
            "計畫": st.column_config.TextColumn(required=True, max_chars=44),
            "代碼": st.column_config.TextColumn(required=True, max_chars=24),
            "分級": st.column_config.SelectboxColumn(options=["核心", "衛星"], required=True),
            "已持有市值": st.column_config.NumberColumn(min_value=0., max_value=1e9),
            "未成交買進預留": st.column_config.NumberColumn(min_value=0., max_value=1e9),
        },
    )
    buckets = _buckets(positions)
    policy = CommitmentPolicy(capital, cap, loss_cap, single, aggregate)
    addition = NewCommitment(symbol, plan.satellite_budget)
    untouched = assess_commitment(policy, buckets, addition)
    before, after = st.columns(2)
    with before:
        _show_exposure("加入前", untouched.baseline, capital)
    with after:
        _show_exposure("直接加入後（未挪預留）", untouched.projected, capital)
    st.caption(f"目前採用股票曝險上限 {_nt(cap)}；若只按全持股跌 30% 與回撤上限反推，"
               f"理論界線 {_nt((_d(capital) * _d(loss_cap) / 30).quantize(D('.01'), rounding=ROUND_DOWN))}。"
               "兩條上限都要符合。")
    if not untouched.executable:
        st.warning("直接加入未符合現行上限：" + "；".join(untouched.reasons))
    decision = st.radio(
        "曝險超限處理", ("不調整", "挪出既有未成交預留", "明確提高上限"),
        key=key+"decision",
    )
    effective = untouched
    if decision != "不調整":
        draft = None
        if decision == "挪出既有未成交預留":
            names = tuple(b.name for b in buckets if _d(b.pending_buy) > 0)
            if not names:
                st.warning("沒有具名未成交預留可挪；不能從持股市值或無名現金挪用。")
            else:
                source = st.selectbox("要挪移的既有計畫", (None, *names), key=key+"reduction")
                if source:
                    st.caption(f"從「{source}」的未成交預留挪 {_nt(plan.satellite_budget)}，不動已持有部位。")
                    draft = CommitmentConsent(reductions=(PendingReduction(source, plan.satellite_budget),))
        else:
            proposed_cap = st.number_input("新股票曝險上限（新台幣）", 0., 1e9, float(cap),
                                           step=1000., key=key+"new_exposure")
            proposed_loss_cap = st.number_input("新最大情境回撤（%）", 0., 100., float(loss_cap),
                                                step=.0001, format="%.4f", key=key+"new_loss")
            st.caption("若新壓力虧損超過舊回撤上限，須自行調整回撤上限並確認。"
                       "不會預填成剛好通過，且不能略過衛星單檔或總額限制。")
            draft = CommitmentConsent(new_exposure_cap=proposed_cap, new_loss_cap_pct=proposed_loss_cap)
        if draft is not None:
            projected = assess_commitment(policy, buckets, addition, consent=draft)
            _show_exposure("採用所選方案後（研究預覽）", projected.projected, capital)
            amount = projected.projected.loss_30
            confirm_label = f"我已確認這份曝險調整：跌 30% 虧損 {_nt(amount)}（{_pct(amount, capital)}）。"
            key_confirm = _choice_key(key+"accept:", projected.scenario_id, plan, demo, evidence, tier)
            accepted = st.checkbox(confirm_label, value=False, key=key_confirm)
            effective = assess_commitment(
                policy, buckets, addition,
                consent=replace(draft, confirmed=accepted,
                                acknowledged_projected_loss=amount if accepted else None,
                                acknowledged_scenario=projected.scenario_id if accepted else None),
            )
            if not effective.executable:
                st.warning("方案尚未通過：" + "；".join(effective.reasons))
            elif demo:
                st.info("配置規則已通過；此驗收案例仍然僅供試算，不會保存為計畫。")
        else:
            st.session_state.pop(key+"saved", None)
            return
    if (demo or latched or evidence is None or state is None or
            state.status not in ("衛星有效", "可評估升核心") or
            tier != "衛星" or not effective.executable or plan.budget_exceeded or not plan.total_shares):
        st.session_state.pop(key+"saved", None)
        return
    # Remains a session-only research plan. A real order or ledger update has no path here.
    plan_key = _choice_key(key+"save:", effective.scenario_id, plan, evidence, tier)
    saved = st.session_state.get(key+"saved")
    if not isinstance(saved, dict) or saved.get("fingerprint") != plan_key:
        st.session_state.pop(key+"saved", None)
    st.success("可執行研究計畫：資料資格及承諾限制均已通過（不下單）。")
    if st.button("保存本次研究計畫", key=plan_key):
        st.session_state[key+"saved"] = {
            "fingerprint": plan_key, "symbol": symbol, "plan": plan, "assessment": effective,
            "verified_date": evidence.inputs.as_of,
        }
    if key+"saved" in st.session_state:
        st.caption("已保存本次登入的研究計畫；登出清除，不寫入持倉或帳本。")
