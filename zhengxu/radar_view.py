"""Three-radar stock scanning controls and ranked results."""

from dataclasses import replace
from datetime import date, datetime, timezone
import pandas as pd
import sqlite3
from time import monotonic
import streamlit as st
import yfinance as yf

from .account_research_notes import render_research_notes
from .account_watchlist import render_watchlist_save
from .chart_quotes import download_chart_history
from .edgar_financial_view import render_edgar_financials
from .taiwan_radar_book import TaiwanRadarBooks
from .taiwan_financial_view import render_taiwan_financials
from .taiwan_valuation_view import render_taiwan_valuation_history
from .foundation import AccountScope, feature_enabled
from .module_registry import RADAR_DISPLAY_NAME
from .radar_research import RADAR_EVIDENCE_KEY, RADAR_HANDOFF_KEY, RADAR_NAMES, capture_radar
from .radar_opportunities import explore_radar
from .radar_factor_view import render_financial_study, render_momentum_study
from .radar_watch_view import render_radar_watches
from .radar_risk import RiskFinding, risk_status
from .market_source_diagnostics import source_failure_kind
from .us_closes import recent_sessions
from .radar_scan import _company_info, evaluate_radar_scan
from .radars import (
    filter_radar_matches,
    qarp_scan_summary,
    radar_scan_audit,
    RADAR_SCORE_METHOD,
    rank_radar_matches,
)

from .chart_tools import (
    _format_optional_cell,
)
from .market_data import (
    AUTO_TW_UNIVERSE,
    AUTO_US_UNIVERSE,
    STOCK_NAME_MAP,
    TRADER_WATCHLIST_DEFAULTS,
    calculate_chip_and_backtest,
    canonical_watch_symbol,
    is_cache_valid,
    legacy_gvi_inputs,
    signature_save_to_db,
)
from .storage import (
    DB_FILE,
)
from .research_ai import generate_content_with_retry
from .research_handoff import open_research_with_evidence
from .result_layout import (
    COMPACT_RESULTS, FULL_RESULTS, choose_compact_result, choose_table_result, display_iso_date,
)


class RadarGeminiUnavailable(RuntimeError):
    pass


def _open_workflow_from_radar(scope, evidence):
    open_research_with_evidence(st.session_state, RADAR_HANDOFF_KEY, scope, evidence)


def _request_exploration(prompt, schema):
    try:
        key = str(st.secrets.get("GEMINI_API_KEY","")).strip()
    except (KeyError,FileNotFoundError):
        key = ""
    if not key:
        raise RadarGeminiUnavailable()
    return generate_content_with_retry(prompt,key,response_schema=schema)


def _render_scan_evidence(scope):
    saved = st.session_state.get(RADAR_EVIDENCE_KEY)
    if scope is None or not saved or saved[0] != scope or not saved[1]:
        return
    candidates = saved[1]
    with st.expander("核對本次掃描的原始證據"):
        selected = st.selectbox("本次掃描標的",tuple(candidates),key="workbench_radar_evidence_symbol")
        evidence = candidates[selected]
        st.write(evidence.decision)
        st.dataframe([{"因子":name,"本次篩選":chosen,"結果":check}
                      for name,chosen,check in zip(RADAR_NAMES,evidence.chosen,evidence.checks,strict=True)],
                     hide_index=True)
        if feature_enabled("GVI_RADAR_OPPORTUNITIES"):
            tolerance = st.number_input("探索標籤的相對門檻差距（%）",0.0,10.0,0.0,step=0.5,
                key="workbench_radar_tolerance",help="只用於「接近」或「正在形成」的研究解讀，原篩選門檻照常。")
            if st.button("以 Gemini 探索本標的",key="workbench_radar_explore"):
                try:
                    label = explore_radar(evidence,tolerance,_request_exploration)
                except RadarGeminiUnavailable:
                    st.warning("目前未設定 Gemini，仍可查看程式判定。")
                except ValueError:
                    st.warning("本次分類未經程式核對，原篩選證據仍可查看。")
                except Exception:
                    st.warning("Gemini 暫時無法分析，原篩選證據仍可查看。")
                else:
                    evidence = replace(evidence,exploration=label,exploration_tolerance=tolerance)
                    candidates[selected] = evidence
        st.caption(evidence.evidence_text())
        st.button("接續至研究工作流",key="workbench_radar_handoff_button",
                  on_click=_open_workflow_from_radar,args=(scope,evidence))


def _render_scan_audit(audit):
    counts, records = audit["counts"], audit["records"]
    timed_out = [symbol for symbol, row in records.items() if row["timed_out"]]
    skipped_timeouts = [symbol for symbol in timed_out if records[symbol]["status"] == "未完成掃描"]
    st.caption(
        f"掃描母體（去重） {audit['total']} 檔｜通過 {counts['通過']} 檔｜"
        f"未達門檻 {counts['未達門檻']} 檔｜資料不足 {counts['資料不足']} 檔｜"
        f"未完成掃描 {counts['未完成掃描']} 檔（逾時跳過 {len(skipped_timeouts)} 檔）。"
    )
    with_source_issue = sum(
        row.get("known_source_failure", False) for row in records.values() if row["status"] == "資料不足"
    )
    if counts["資料不足"]:
        st.caption(f"資料不足中：{with_source_issue} 檔同時有來源異常，"
                   f"{counts['資料不足'] - with_source_issue} 檔未觀察到明確來源異常。"
                   "這是診斷線索，不代表來源異常就是唯一原因。")
    if timed_out:
        st.caption("觀察到來源逾時：" + "、".join(timed_out) + "。如有其他可用來源，標的仍可繼續判讀。")
    with st.expander("查看淘汰原因、資料缺口及來源警示"):
        st.dataframe([
            {"代碼": symbol, "狀態": row["status"], "原因": row["reason"],
             "來源警示": "；".join(row["warnings"])}
            for symbol, row in records.items()
        ], width="stretch", hide_index=True)
    with st.expander("雷達評分方法與個股子分數"):
        st.caption(RADAR_SCORE_METHOD)
        if records:
            symbol = st.selectbox("查看這檔的門檻及子分數", tuple(records),
                                  key="radar_scan_audit_symbol")
            item = records[symbol]
            st.write(f"{symbol}｜{item['status']}：{item['reason']}")
            if item["total_score"] is not None:
                st.caption(f"策略評分：{item['total_score']:.1f} 分")
            if item["details"]:
                st.dataframe(item["details"], width="stretch", hide_index=True)


def _render_us_daily_coverage(price_dates):
    """Check the scan's Yahoo daily-bar labels against the latest completed US session."""
    try:
        sessions = recent_sessions(datetime.now(timezone.utc))
        expected = sessions[0][0] if sessions else None
    except (ValueError, ImportError, IndexError):
        expected = None
    if expected is None:
        st.caption("美股日線來源：Yahoo Finance（非正式收盤）。目前無法核對最近已收盤交易日。")
        return
    st.caption(
        f"美股日線來源：Yahoo Finance（非正式收盤）｜紐約最近已收盤交易日：{expected:%Y-%m-%d}。"
        "每次按掃描重抓資料；供應商更新時間可能落後。"
    )
    rows = []
    for symbol, raw in price_dates.items():
        try:
            observed = date.fromisoformat(raw) if raw else None
        except (TypeError, ValueError):
            observed = None
        if observed == expected:
            continue
        if observed is None:
            status = "本次未取得可核對的日線"
        elif observed < expected:
            status = "早於最近已收盤交易日"
        else:
            status = "日期較新，可能仍在盤中，並非已核對收盤"
        rows.append({"股票代碼": symbol, "行情日期": raw or "待核對", "狀態": status})
    if rows:
        st.warning(f"美股日線有 {len(rows)} 檔日期未與最近已收盤交易日一致；排名仍使用本次實際取得的資料。")
        with st.expander("核對美股日線日期"):
            st.dataframe(rows, hide_index=True, width="stretch")


def render_radar(_render_stock_actions, cfg, explanation_style, selected_tf, *, account=None):
    scope = AccountScope.from_session(account) if account and feature_enabled("GVI_RADAR_WORKFLOW") else None
    st.markdown("---")
    st.subheader(RADAR_DISPLAY_NAME)
    scan_tab, watch_tab, validation_tab = st.tabs(("掃描與結果", "自訂觀察", "因子驗證"))
    with scan_tab:
        col_s1, col_s2, col_s3 = st.columns(3)
        with col_s1:
            strat_gvi = st.checkbox("開啟 GVI 價值雷達", value=True, key="strat_gvi_check")
            st.caption("研究假設：以 ROE 與淨值資料計算 GVI，並假設目前 ROE 未來五年維持不變；財報更新較慢，產業間可比性有限。")
        with col_s2:
            strat_momentum = st.checkbox("開啟動能突破雷達", value=False, key="strat_momentum_check")
            st.caption("研究假設：以可用歷史高點計算距離。歷史資料少於 50 根時不評分、不納入篩選。")
        with col_s3:
            strat_qarp = st.checkbox("開啟 QARP 現金流雷達", value=False, key="strat_qarp_check")
            st.caption("研究假設：以自由現金流收益率與 PEG 作條件；缺少任一資料時不計入。")
        st.caption(
            f"動能比值比較最近最多 252 根「{selected_tf}」K 棒的最高收盤價；時間軸切換會改變比較期間，"
            "至少 50 根有效收盤資料才計算，不一定等同近一年。"
        )

    with validation_tab:
        momentum_study = feature_enabled("GVI_RADAR_FACTOR_STUDY")
        st.warning(
            "這些門檻目前是研究假設，尚未證明具有穩定優勢。選股分數僅反映目前資料與條件。"
        )
        validation_status = pd.DataFrame([
            {"因子": "GVI", "驗證狀態": "可匯入歷史快照" if momentum_study else "未驗證",
             "資料限制": "需要同幣別的歷史 ROE、每股淨值及原公告時點。"},
            {"因子": "動能", "驗證狀態": "可執行歷史驗證" if momentum_study else "未驗證",
             "資料限制": "目前指定的股票池及調整後日線，個別研究不代表全市場結果。"},
            {"因子": "QARP", "驗證狀態": "可匯入歷史快照" if momentum_study else "未驗證",
             "資料限制": "需要歷史自由現金流、市值、PEG 及當時可得日期。"},
        ])
        st.dataframe(validation_status, use_container_width=True, hide_index=True)
        st.caption(
            "有效比較需以相同股票池與期間，比較未加條件的基準組和逐一加入單一因子的組合；先鎖定參數，再用未參與調參的後段資料檢查超額報酬、回撤、換手與交易成本。"
            "缺少歷史點時財報時不會以當期基本面回填過去，避免前視偏誤。動能採最近最多 252 根所選週期 K 棒，切換時間軸會改變區間。"
        )
        if momentum_study:
            render_momentum_study()
            render_financial_study()
        render_edgar_financials(account)
        render_taiwan_financials(account)
        render_taiwan_valuation_history(account)

        st.info(
            "🧠 三核心的市場心理讀法\n\n"
            "價值（GVI）：可能吸引重視公司獲利與帳面價值的投資者，但低估值不等於安全。\n\n"
            "趨勢（動能）：接近近期高位可能吸引順勢買盤，也要留意追價過度與交易擁擠。\n\n"
            "現金流與估值（QARP）：可能吸引重視現金創造力和價格合理性的投資者，仍要查證現金流是否持續、成長預估是否可靠。\n\n"
            "條件分歧時先找出原因，不要只挑支持原有看法的指標；分數只表示本次條件比對，不是勝率或績效保證。"
        )

    with watch_tab:
        render_radar_watches(account)
        st.markdown("#### ✍️ 操盤手自訂觀察代碼掃描區")
        st.caption("每個欄位輸入一檔股票代碼。台股上市請加 .TW、上櫃請加 .TWO；美股輸入代碼即可。下方掃描結果沿用台股／美股核心池的明細欄位與策略評分方式。")
        watch_defaults = TRADER_WATCHLIST_DEFAULTS
        saved_watch_codes = list(st.session_state.get("trader_watchlist_values", watch_defaults))
        sync_watch_widgets = bool(st.session_state.pop("trader_watchlist_sync_needed", False))
        for watch_index in range(12):
            watch_key = f"trader_watch_ticker_{watch_index + 1}"
            if sync_watch_widgets or watch_key not in st.session_state:
                st.session_state[watch_key] = saved_watch_codes[watch_index]
        watch_columns = st.columns(3)
        custom_scan_list = []
        duplicate_watch_codes = []
        for watch_index in range(12):
            with watch_columns[watch_index % 3]:
                watch_code = st.text_input(
                    f"觀察代碼 {watch_index + 1}",
                    placeholder="例如 2330.TW 或 NVDA",
                    key=f"trader_watch_ticker_{watch_index + 1}",
                ).strip().upper()
            ticker = canonical_watch_symbol(watch_code)
            if ticker:
                if ticker in custom_scan_list:
                    duplicate_watch_codes.append(ticker)
                else:
                    custom_scan_list.append(ticker)
        st.session_state["trader_watchlist_values"] = [
            str(st.session_state.get(f"trader_watch_ticker_{index + 1}", watch_defaults[index])).strip().upper()
            for index in range(12)
        ]
        render_watchlist_save(account, st.session_state["trader_watchlist_values"])
        render_research_notes(account, "watch", {code: code for code in custom_scan_list})
        if duplicate_watch_codes:
            st.caption("重複代碼已自動略過：" + "、".join(dict.fromkeys(duplicate_watch_codes)))
        st.caption(f"自訂掃描使用已離開欄位的草稿，去重後 {len(custom_scan_list)} 檔；不等於雲端已儲存檔數。")

        coach_history = st.session_state.get("trader_backtest_history", [])
        if coach_history:
            matched_history = [item for item in coach_history if item.get("ticker") in custom_scan_list]
            if not matched_history:
                matched_history = coach_history[-20:]
                st.caption("目前觀察代碼沒有對應的回測紀錄，以下先顯示最近測試過的條件；加入該股票代碼後會一併列入觀察名單。")
            if matched_history:
                st.markdown("#### 🧭 技術指標回測條件觀察紀錄")
                st.caption("僅整理您在回測頁手動執行過的條件；不會自動改動選股分數或替您下單。")
                status_rank = {"可優先列入觀察": 0, "繼續觀察": 1, "樣本不足": 2, "暫不建議直接採用": 3}
                matched_history.sort(key=lambda item: (
                    status_rank.get(item.get("status"), 4),
                    -(item.get("win_rate_pct") if item.get("win_rate_pct") is not None else -1),
                    -(item.get("total_return_pct") if item.get("total_return_pct") is not None else -1),
                ))
                coach_view = pd.DataFrame(matched_history[:20])
                coach_columns = ["ticker", "stock_name", "condition", "timeframe", "period", "trade_count", "win_rate_pct",
                                 "total_return_pct", "buy_hold_pct", "dca_pct", "grid_pct", "oos_pct",
                                 "profit_factor", "status", "advice"]
                coach_view = coach_view[[column for column in coach_columns if column in coach_view.columns]].rename(columns={
                    "ticker": "股票代碼", "stock_name": "股票名稱", "condition": "回測條件", "timeframe": "週期", "period": "資料期間",
                    "trade_count": "交易筆數", "win_rate_pct": "勝率(%)", "total_return_pct": "整段報酬(%)",
                    "buy_hold_pct": "長期持有(%)", "dca_pct": "定期定額(%)", "grid_pct": "網格(%)",
                    "oos_pct": "較晚期間(%)", "profit_factor": "賺賠金額比", "status": "操盤手提示", "advice": "建議摘要",
                })
                coach_formats = {
                    "勝率(%)": "{:.1f}%",
                    "整段報酬(%)": "{:+.2f}%",
                    "長期持有(%)": "{:+.2f}%",
                    "定期定額(%)": "{:+.2f}%",
                    "網格(%)": "{:+.2f}%",
                    "較晚期間(%)": "{:+.2f}%",
                    "賺賠金額比": "{:.2f}",
                }
                coach_formatters = {
                    column: (lambda value, spec=spec: _format_optional_cell(value, spec))
                    for column, spec in coach_formats.items()
                }
                st.dataframe(coach_view.style.format(coach_formatters, na_rep="—"),
                             use_container_width=True, hide_index=True)
            else:
                st.caption("目前觀察代碼中尚無技術指標回測紀錄；請先在回測頁執行條件測試。")
        else:
            st.caption("技術指標回測完成後，條件勝率與報酬建議會出現在此處；紀錄保留於目前工作階段。")

    def render_stock_screen_results(result_view, title, qarp_summary=None, audit=None, generation=0, us_price_dates=None):
        st.markdown(f"#### {title}（依已啟用研究條件排名，最多 20 檔）")
        if us_price_dates is not None:
            _render_us_daily_coverage(us_price_dates)
        if audit is not None:
            _render_scan_audit(audit)
        if qarp_summary is not None:
            st.caption(
                f"QARP 可用資料：{qarp_summary['complete']}／{qarp_summary['total']} 檔；"
                f"缺 QARP 輸入或未取到資料 {len(qarp_summary['missing'])} 檔。"
                "門檻：自由現金流收益率 ≥ 2.5%，且 PEG ≤ 1.5。"
            )
            if qarp_summary["exclusions"]:
                with st.expander("核對 QARP 資料缺口與期間"):
                    st.dataframe(qarp_summary["exclusions"], hide_index=True, use_container_width=True)
            if qarp_summary["other_gates_missing"]:
                with st.expander("QARP 齊全，但其他已選因子缺資料"):
                    st.write("、".join(qarp_summary["other_gates_missing"]))
        if result_view.empty:
            if qarp_summary is not None and (qarp_summary["missing"] or qarp_summary["other_gates_missing"]):
                st.info("目前可判讀的資料沒有符合標的；有資料缺口，不代表整個掃描母體皆未達門檻。")
            elif audit is not None and any(audit["counts"][status] for status in ("資料不足", "未完成掃描")):
                st.info("目前可判讀的資料沒有符合標的；掃描有缺件，不代表整個母體皆未達門檻。")
            else:
                st.info("本次無符合標的。沒有放寬已選門檻。")
            if qarp_summary is not None and qarp_summary["near"]:
                st.caption("接近 QARP 門檻（仍未入選）：只列已達其他勾選條件且 QARP 資料齊全的標的，依兩項相對門檻差距合計排序。")
                st.dataframe(qarp_summary["near"], hide_index=True, use_container_width=True)
            return
        if explanation_style.startswith("生動童趣"):
            st.caption("分數像這次班上的相對排名，不是考試及格率；換一批股票或勾選條件，名次就可能改變。GVI 假設目前 ROE 五年不變，像假設樹每年都結一樣多果實，並不是未來保證。")
        else:
            st.caption("GVI、動能、自由現金流與成長估值是研究用估算；策略評分只表示本次股票池中的相對排序，不是勝率或預期報酬。股票池或勾選條件改變時會重新排名，不宜跨次比較。GVI 假設目前 ROE 未來五年不變，尚未證明能穩定改善績效。價格接近高位可能吸引順勢買盤，也可能增加追價風險；價量動能不是實際籌碼或法人資料。")
        st.caption("選取標的後可即時診斷或加入自訂觀察；手機可直接看重點卡片，不用橫向捲動。")
        st.caption("價量動能為成交量加權估算（−6 至 +6 分，非股價漲跌幅）。連續根數比較相鄰 K 棒的分數；正分也可能連續下降。")
        if "風險狀態" in result_view:
            st.caption("共用風險關卡顯示查核原因與來源。原有篩選與排名依勾選的雷達條件計算。")
        layout = st.radio("雷達結果顯示", (COMPACT_RESULTS, FULL_RESULTS),
                          key="stock_screen_results_layout", horizontal=True)
        if layout == COMPACT_RESULTS:
            selected_row = choose_compact_result(
                result_view, key=f"stock_screen_result_card:{generation}", label="選擇要查看的雷達標的",
                title_fields=("排名", "股票代碼", "股票名稱", "策略評分"),
                primary=("排名", "股票代碼", "股票名稱", "目前股價", "期末或快取價格", "價格依據",
                         "策略評分", "風險狀態", "行情日期", "行情來源"),
            )
        else:
            selected_row = choose_table_result(result_view, key=f"stock_screen_results_table:{generation}",
                                               pin="股票代碼")
        if selected_row is not None:
            selected_result = result_view.iloc[selected_row]
            selected_ticker = str(selected_result["股票代碼"])
            st.session_state["stock_screen_selected_ticker"] = selected_ticker
            _render_stock_actions(selected_ticker, str(selected_result.get("股票名稱", "")), "stock_screen_selected")
        else:
            st.session_state.pop("stock_screen_selected_ticker", None)

    def load_data_from_sqlite_and_render(filter_list, title, progress_region, is_custom_mode=False, us_market=False):
        st.session_state["stock_screen_result"] = None
        st.session_state.pop(RADAR_EVIDENCE_KEY,None)
        captures = {}
        st.session_state.pop("stock_screen_selected_ticker", None)
        st.session_state.pop("stock_screen_results_table", None)
        if not any((strat_gvi, strat_momentum, strat_qarp)):
            st.info("請至少開啟一項研究條件，再執行掃描。")
            return
        generation = int(st.session_state.get("stock_screen_generation", 0)) + 1
        st.session_state["stock_screen_generation"] = generation
        chosen = (strat_gvi, strat_momentum, strat_qarp)
        symbols = list(dict.fromkeys(filter_list))
        source_issues = {t: [] for t in symbols}
        skipped = {}
        if scope is not None:
            missing = (RiskFinding("資料不足","原掃描未取得完整記錄。","三核心策略雷達"),)
            captures.update((symbol,capture_radar(symbol,selected_tf,"待核對",chosen,(None,)*4,missing))
                            for symbol in symbols)
            st.session_state[RADAR_EVIDENCE_KEY] = (scope,captures)
        budget = monotonic() + 45.0
        official_books = TaiwanRadarBooks() if strat_gvi else None
        progress = progress_region.progress(0.0, text=f"準備掃描 {len(symbols)} 檔；正在讀取資料。")
        conn = sqlite3.connect(DB_FILE)
        try: df_db = pd.read_sql_query("SELECT * FROM market_data", conn)
        except Exception: df_db = pd.DataFrame()
        conn.close()

        cached = ({str(row["ticker"]): row for _, row in df_db.iterrows()}
                  if not df_db.empty else {})
        raw_portfolio = []

        budget_skipped = 0
        for index, t in enumerate(symbols):
            if monotonic() >= budget:
                for pending in symbols[index:]:
                    skipped[pending] = "掃描時間預算已到，尚未讀取"
                budget_skipped = len(symbols) - index
                break
            progress.progress(index / len(symbols), text=f"掃描中：{index + 1}/{len(symbols)} · {t}")
            row = cached.get(t, {})
            report_issue = lambda source, kind, symbol=t: source_issues[symbol].append((source, kind))
            try:
                company = yf.Ticker(t)
                info = _company_info(company, report_issue)
                legacy = any(legacy_gvi_inputs(row.get("bv_source"), row.get("roe_source")))
                if len(row) == 0 or legacy or not is_cache_valid(row.get("updated_at")):
                    refreshed = signature_save_to_db(t, report_source_issue=report_issue, stock=company, info=info)
                    if refreshed is not None:
                        row = refreshed
                ch_name = STOCK_NAME_MAP.get(t, t)
                try:
                    if cfg.get("calendar_months"):
                        df_hist = download_chart_history(t, cfg)
                        if df_hist is None:
                            df_hist = pd.DataFrame(columns=["Close", "Low", "Volume"], index=pd.DatetimeIndex([]))
                    else:
                        df_hist = yf.download(t, period=cfg["p"], interval=cfg["i"], progress=False, timeout=8)
                except Exception as error:
                    kind = source_failure_kind(error)
                    report_issue("Yahoo Finance 歷史 K 棒", kind)
                    df_hist = pd.DataFrame(columns=["Close", "Low", "Volume"], index=pd.DatetimeIndex([]))
                if df_hist is None or df_hist.empty:
                    if not any(source == "Yahoo Finance 歷史 K 棒" for source, _ in source_issues[t]):
                        report_issue("Yahoo Finance 歷史 K 棒", "來源未提供資料")
                    df_hist = pd.DataFrame(columns=["Close", "Low", "Volume"], index=pd.DatetimeIndex([]))
                observation = evaluate_radar_scan(t, selected_tf, df_hist, row, company, chosen,
                                                  info=info, report_source_issue=report_issue,
                                                  official_books=official_books)
                gvi_live,momentum_value,fcf_yield,peg_val = observation.evidence.values
                risk_findings = observation.evidence.findings
                try:
                    _, chip_status_text, _ = calculate_chip_and_backtest(t, observation.history, selected_tf)
                except Exception:
                    report_issue("價量動能分數", "未取得可計算的欄位")
                    chip_status_text = "資料不足"
                if scope is not None:
                    captures[t] = observation.evidence

                price_label = "目前股價"
                if cfg.get("calendar_months"):
                    price_label = "期末或快取價格"
                raw_portfolio.append({
                    "價格依據": observation.price_basis,
                    "行情來源": ("Yahoo Finance 歷史 K 棒（非正式收盤）"
                                  if observation.evidence.dates != "待核對" else
                                  "先前行情快取（資料日待核對）" if observation.price is not None else "未取得"),
                    "行情日期": display_iso_date(None if observation.evidence.dates == "待核對"
                                                else observation.evidence.dates),
                    '股票代碼': t, '股票名稱': ch_name, price_label: observation.price,
                    'GVI值': gvi_live,
                    '動能分數': momentum_value,
                    '自由現金流收益': fcf_yield,
                    '本益成長比(PEG)': peg_val,
                    'QARP 資料說明': observation.sources['qarp'],
                    'GVI 資料說明': observation.sources['gvi'],
                    '每股淨值查核來源': observation.sources['book_value'],
                    '價量動能分數／變化': chip_status_text,
                    '風險狀態': risk_status(risk_findings),
                    '風險原因': "；".join(finding.reason for finding in risk_findings),
                    '查核來源': "；".join(dict.fromkeys(finding.source for finding in risk_findings)),
                    'gvi_raw': gvi_live,
                    'mo_raw': momentum_value,
                    'fcf_raw': fcf_yield
                })
            except Exception as error:
                kind = source_failure_kind(error)
                skipped[t] = f"個股掃描{kind}"
                report_issue("個股掃描", kind)

        attempted = len(symbols) - budget_skipped
        progress.progress(attempted / len(symbols) if symbols else 0.0,
                          text=f"掃描結束：已嘗試 {attempted}/{len(symbols)} 檔｜未讀取 {budget_skipped} 檔")
        partial = (
            f"本次只完成部分掃描：{budget_skipped} 檔因時間預算未讀取。排名只代表本次已完成的資料。"
            if budget_skipped else None
        )
        if partial:
            st.warning(partial)
        df_raw = pd.DataFrame(raw_portfolio)
        qarp_summary = (qarp_scan_summary(df_raw, symbols, gvi=strat_gvi, momentum=strat_momentum)
                        if strat_qarp else None)
        df_matched = (filter_radar_matches(df_raw, *chosen) if not df_raw.empty else df_raw)
        df_ranked = (rank_radar_matches(df_matched, *chosen) if not df_matched.empty else df_matched)
        audit = radar_scan_audit(df_raw, symbols, df_ranked, chosen, skipped=skipped, issues=source_issues)

        if not df_ranked.empty:
            df_res = df_ranked
            df_res = df_res.sort_values(by='綜合分數', ascending=False).head(20).reset_index(drop=True)

            df_res['排名'] = [f"第 {i+1} 名" for i in range(len(df_res))]
            df_res['策略評分'] = df_res['策略評分_num'].astype(str) + " 分"
            df_res['GVI價值指標'] = df_res['GVI值'].apply(lambda x: f"{x:.4f}" if (pd.notnull(x) and x is not None) else "資料不足")
            df_res['動能(創高距離)'] = df_res['動能分數'].apply(lambda value: f"{value:.1f}%" if pd.notna(value) else "資料不足")
            df_res['自由現金流收益率'] = df_res['自由現金流收益'].apply(lambda x: f"{x:.2f}%" if (pd.notnull(x) and x is not None) else "資料不足")
            df_res['本益成長比(PEG)'] = df_res['本益成長比(PEG)'].apply(lambda x: f"{x:.2f}" if (pd.notnull(x) and x is not None) else "資料不足")

            cols = ['排名', '股票代碼', '股票名稱', '目前股價', '策略評分']
            if cfg.get("calendar_months"):
                cols[3:4] = ["期末或快取價格", "價格依據"]
            if strat_gvi: cols.append('GVI價值指標')
            if strat_momentum: cols.append('動能(創高距離)')
            if strat_qarp: cols.extend(['自由現金流收益率', '本益成長比(PEG)', 'QARP 資料說明'])
            if not strat_gvi and not strat_momentum and not strat_qarp:
                cols.extend(['GVI價值指標', '動能(創高距離)', '自由現金流收益率', '本益成長比(PEG)'])
            cols.extend(('行情日期', '行情來源', '價量動能分數／變化', '風險狀態', '風險原因', '查核來源'))

            result = df_res[cols]
        else:
            result = pd.DataFrame(columns=['排名', '股票代碼', '股票名稱', '目前股價', '策略評分'])
        us_price_dates = None
        if us_market and selected_tf == "1日":
            us_price_dates = dict.fromkeys(symbols)
            us_price_dates.update({row["股票代碼"]: row["行情日期"] for row in raw_portfolio
                                   if row["行情日期"] != "待核對"})
        st.session_state["stock_screen_result"] = {
            "us_price_dates": us_price_dates,
            "view": result.copy(), "title": title, "qarp": qarp_summary, "audit": audit, "generation": generation,
            "criteria": (chosen, selected_tf), "owner": scope, "partial": partial,
            "custom_universe": tuple(symbols) if is_custom_mode else None,
        }
        render_stock_screen_results(result, title, qarp_summary, audit, generation, us_price_dates)

    scan_triggered_this_run = False
    with scan_tab:
        col_btn1, col_btn2, col_btn3 = st.columns(3)
        with col_btn1:
            scan_tw = st.button("🇹🇼 掃描台股核心名單", type="secondary", use_container_width=True)
        with col_btn2:
            scan_us = st.button("🇺🇸 掃描美股核心名單", type="secondary", use_container_width=True)
        with col_btn3:
            scan_custom = st.button("🚀 掃描自訂觀察名單", type="primary", use_container_width=True)
        progress_region = st.empty()
        if scan_tw:
            scan_triggered_this_run = True
            load_data_from_sqlite_and_render(AUTO_TW_UNIVERSE, "🇹🇼 台灣股市核心策略篩選結果", progress_region)
        elif scan_us:
            scan_triggered_this_run = True
            load_data_from_sqlite_and_render(AUTO_US_UNIVERSE, "🇺🇸 美國股市核心策略篩選結果", progress_region, us_market=True)
        elif scan_custom:
            scan_triggered_this_run = True
            load_data_from_sqlite_and_render(custom_scan_list, "🎯 操盤手自訂名單策略篩選結果",
                                             progress_region, is_custom_mode=True)
        saved_screen_result = st.session_state.get("stock_screen_result")
        criteria = ((strat_gvi, strat_momentum, strat_qarp), selected_tf)
        has_saved_result = isinstance(saved_screen_result, dict) and isinstance(
            saved_screen_result.get("view"), pd.DataFrame,
        )
        if has_saved_result and (
            saved_screen_result.get("criteria") != criteria
            or saved_screen_result.get("owner") != scope
            or (saved_screen_result.get("custom_universe") is not None
                and saved_screen_result["custom_universe"] != tuple(dict.fromkeys(custom_scan_list)))
        ):
            st.session_state.pop("stock_screen_selected_ticker", None)
            st.info("目前勾選條件、週期、觀察名單或帳號與上次掃描不同。請重新執行；不顯示舊結果或舊證據。")
        else:
            if not scan_triggered_this_run and has_saved_result:
                if notice := saved_screen_result.get("partial"):
                    st.warning(notice)
                render_stock_screen_results(
                    saved_screen_result["view"], saved_screen_result.get("title", "選股策略篩選結果"),
                    saved_screen_result.get("qarp"), saved_screen_result.get("audit"),
                    saved_screen_result.get("generation", 0), saved_screen_result.get("us_price_dates"),
                )
            _render_scan_evidence(scope)
