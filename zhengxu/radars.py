"""Existing GVI, momentum and QARP calculations and screening rules."""

import pandas as pd


RADAR_THRESHOLDS = {"gvi":0.20,"momentum":80.0,"fcf":2.5,"peg":1.5}


def calculate_gvi(price, book_value, roe):
    return (book_value / price) * ((1 + roe) ** 5)


def calculate_momentum(price, closes):
    if len(closes) < 50:
        return None
    high = float(closes.tail(252).max())
    return (price / high) * 100 if pd.notna(high) and high > 0 else None


def calculate_fcf_yield(free_cash_flow, market_cap):
    if free_cash_flow is None or market_cap is None or not market_cap > 0:
        return None
    return free_cash_flow / market_cap * 100.0


def score_gvi(value):
    if value is None:
        return None, "基本面資料不足，未評分。"
    if value >= RADAR_THRESHOLDS["gvi"]:
        return (90 if value >= 0.35 else 75), (
            f"成長價值分數為 {value:.4f}，達到目前設定的價值研究門檻；尚未證明能帶來較佳績效。"
        )
    return 40, f"成長價值分數為 {value:.4f}，未達目前設定的價值研究門檻。"


def score_momentum(value, window):
    if value is None:
        return None, "有效歷史收盤資料少於 50 根，動能值缺失且不納入評分。"
    if value >= RADAR_THRESHOLDS["momentum"]:
        return (95 if value >= 95 else 85), (
            f"目前價格約在{window}可用最高收盤價的 {value:.1f}%，達到趨勢研究門檻。"
        )
    return 50, f"目前價格約在{window}可用最高收盤價的 {value:.1f}%，未達趨勢研究門檻。"


def score_qarp(fcf_yield, peg):
    if fcf_yield is None or peg is None:
        return None, "自由現金流收益率或 PEG 資料不足，未評分。"
    detail = f"現金流收益參考為 {fcf_yield:.2f}%，成長估值參考為 {peg:.2f}"
    if fcf_yield >= RADAR_THRESHOLDS["fcf"] and peg <= RADAR_THRESHOLDS["peg"]:
        return 90, f"{detail}，兩項均達目前研究門檻。"
    return 45, f"{detail}；至少一項未達目前研究門檻。"


def filter_radar_matches(rows, gvi, momentum, qarp):
    if gvi:
        rows = rows[rows["gvi_raw"].notnull() & (rows["gvi_raw"] >= RADAR_THRESHOLDS["gvi"])]
    if momentum:
        rows = rows[rows["mo_raw"].notnull() & (rows["mo_raw"] >= RADAR_THRESHOLDS["momentum"])]
    if qarp:
        rows = rows[
            rows["fcf_raw"].notnull() & (rows["fcf_raw"] >= RADAR_THRESHOLDS["fcf"])
            & rows["本益成長比(PEG)"].notnull() & (rows["本益成長比(PEG)"] <= RADAR_THRESHOLDS["peg"])
        ]
    return rows


def rank_radar_matches(rows, gvi, momentum, qarp):
    ranked = rows.assign(
        GVI_Rank=rows["gvi_raw"].rank(pct=True),
        MO_Rank=rows["mo_raw"].rank(pct=True),
        FCF_Rank=rows["fcf_raw"].rank(pct=True),
    )
    ranked["綜合分數"] = 0.0
    active = 0
    for selected, column in ((gvi, "GVI_Rank"), (momentum, "MO_Rank"), (qarp, "FCF_Rank")):
        if selected:
            ranked["綜合分數"] += ranked[column]
            active += 1
    if active:
        ranked["策略評分_num"] = ((ranked["綜合分數"] / active) * 100).round(1)
    return ranked


def qarp_scan_summary(rows, universe, *, gvi, momentum, limit=5):
    """Keep missing records and near misses separate from eligible matches."""
    code_set = set(universe)
    if rows.empty:
        return {"total": len(code_set), "complete": 0, "missing": sorted(code_set),
                "near": [], "other_gates_missing": [],
                "exclusions": [{"股票代碼": t, "原因": "掃描未取得可用輸入"} for t in sorted(code_set)]}
    complete_mask = rows["fcf_raw"].notna() & rows["本益成長比(PEG)"].notna()
    complete = rows.loc[complete_mask]
    missing = sorted(code_set - set(complete["股票代碼"]))
    other_gates_missing = sorted({
        str(row["股票代碼"]) for _, row in complete.iterrows()
        if (gvi and pd.isna(row["gvi_raw"])) or (momentum and pd.isna(row["mo_raw"]))
    })
    other_eligible = filter_radar_matches(complete, gvi, momentum, False)
    near = []
    for _, row in other_eligible.iterrows():
        fcf = float(row["fcf_raw"])
        peg = float(row["本益成長比(PEG)"])
        fcf_gap = max(0.0, RADAR_THRESHOLDS["fcf"] - fcf)
        peg_gap = max(0.0, peg - RADAR_THRESHOLDS["peg"])
        if not (fcf_gap or peg_gap):
            continue
        normalized_gap = fcf_gap / RADAR_THRESHOLDS["fcf"] + peg_gap / RADAR_THRESHOLDS["peg"]
        near.append((normalized_gap, str(row["股票代碼"]), {
            "股票代碼": row["股票代碼"], "股票名稱": row["股票名稱"],
            "自由現金流收益率": f"{fcf:.2f}%", "距 2.5% 尚差": f"{fcf_gap:.2f} 個百分點",
            "PEG": f"{peg:.2f}", "超過 1.5": f"{peg_gap:.2f}",
            "QARP 資料說明": row.get("QARP 資料說明", ""),
        }))
    near.sort(key=lambda item: (item[0], item[1]))
    reasons = {str(row["股票代碼"]): row.get("QARP 資料說明", "")
               for _, row in rows.loc[~complete_mask].iterrows()}
    return {"total": len(code_set), "complete": len(complete), "missing": missing,
            "near": [entry[2] for entry in near[:limit]], "other_gates_missing": other_gates_missing,
            "exclusions": [{"股票代碼": t, "原因": reasons.get(t) or "掃描未取得可用輸入"} for t in missing]}
