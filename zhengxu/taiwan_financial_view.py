"""Read Taiwan statements as observed at a specified cutoff."""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import streamlit as st

from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .official_close import TAIPEI
from .simulation_api import request_simulation_rpc
from .taiwan_financials import SOURCES, SYMBOL


TABLE_LABELS = {"income": "綜合損益表", "balance": "資產負債表"}


def _visible_rows(records, symbol, cutoff):
    if not isinstance(records, list):
        raise ServiceReadError()
    rows = []
    for record in records:
        source = SOURCES[record["dataset"]]
        observed = datetime.fromisoformat(record["observed_at"])
        if source.suffix != symbol.rpartition(".")[2] or observed.tzinfo is None or observed >= cutoff:
            raise ServiceReadError()
        for field in source.fields:
            value = record["fields"][field]
            amount = None if value is None else Decimal(value)
            if amount is not None and not amount.is_finite():
                raise ServiceReadError()
            rows.append({
                "會計期間": f'{record["report_year"]} 年第 {record["report_quarter"]} 季',
                "報表": TABLE_LABELS[source.kind],
                "出表日期": record["table_date"],
                "取得時間（臺灣）": observed.astimezone(TAIPEI).strftime("%Y-%m-%d %H:%M:%S"),
                "科目": field,
                "原表數值": "缺值" if amount is None else format(amount, "f"),
                "來源": source.url,
            })
    return rows


def render_taiwan_financials(account):
    if not account or not feature_enabled("GVI_TAIWAN_FINANCIALS") or AccountScope.from_session(account).cloud_id is None:
        return
    now = datetime.now(timezone.utc)
    today = now.astimezone(TAIPEI).date()
    with st.expander("查看臺灣財報原始資料"):
        st.caption("列出查詢日截止前已取得的財報版本。採用原表數值及出表日期，金額單位以來源文件為準。")
        with st.form("workbench_taiwan_financial_archive"):
            left, right = st.columns(2)
            symbol = left.text_input("臺灣股票代碼", placeholder="2330.TW 或 3293.TWO")
            through = right.date_input("查詢至（臺灣日期）", value=today, max_value=today)
            submitted = st.form_submit_button("查詢臺灣財報")
        if not submitted:
            return
        try:
            symbol = symbol.strip().upper()
            if not SYMBOL.fullmatch(symbol):
                raise ValueError("請輸入四位股票代碼及市場後綴，上市用 .TW，上櫃用 .TWO。")
            next_midnight = datetime.combine(through + timedelta(days=1), time.min, TAIPEI)
            cutoff = min(now, next_midnight).astimezone(timezone.utc)
            result = request_simulation_rpc(account, "gvi_taiwan_financial_statements", {
                "p_symbol": symbol, "p_before": cutoff.isoformat(),
            })
            rows = _visible_rows(result, symbol, cutoff)
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError, ServiceReadError) as error:
            st.warning(failure_message(error, "目前無法讀取臺灣財報。"))
            return
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch", column_config={
                "來源": st.column_config.LinkColumn("來源", display_text="查看來源"),
            })
            st.caption("最多列出 50 份已保存的報表版本。同一會計期間可能有多個版本。")
        else:
            st.info("指定日期前沒有這檔股票的封存財報。")
