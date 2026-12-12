"""Review archived SEC facts without reinterpreting the original financial fields."""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlsplit

import streamlit as st

from .edgar_financials import EDGAR_TIME
from .foundation import AccountScope, ServiceReadError, failure_message, feature_enabled
from .radar_daily import radar_reference
from .simulation_api import request_simulation_rpc


CONCEPT_NAMES = {
    "StockholdersEquity":"股東權益",
    "CommonStockSharesOutstanding":"財報期末普通股數",
    "EntityCommonStockSharesOutstanding":"封面基準日普通股數",
    "NetIncomeLoss":"淨利或虧損",
    "NetCashProvidedByUsedInOperatingActivities":"營業活動現金流",
    "PaymentsToAcquirePropertyPlantAndEquipment":"不動產、廠房與設備支出",
}


def _safe_source(value):
    parsed = urlsplit(value)
    if (parsed.scheme!="https" or parsed.netloc!="www.sec.gov"
            or not parsed.path.startswith("/Archives/edgar/data/") or parsed.query or parsed.fragment):
        raise ServiceReadError()
    return value


def _visible_rows(records):
    if not isinstance(records,list):
        raise ServiceReadError()
    rows = []
    for record in records:
        amount = Decimal(record["amount"])
        if not amount.is_finite():
            raise ServiceReadError()
        rows.append({
            "科目":CONCEPT_NAMES[record["concept"]],"數值":format(amount,"f"),"單位":record["unit"],
            "期間起日":record["period_start"],"期間迄日":record["period_end"],"表單":record["form"],
            "申報索引時間（UTC）":record["available_at"],"SEC 接收時間（UTC）":record["accepted_at"],
            "平台取得時間（UTC）":record["observed_at"],
            "申報編號":record["accession"],"SEC 原申報":_safe_source(record["source"]),
        })
    return rows


def render_edgar_financials(account):
    if not account or not feature_enabled("GVI_EDGAR_FINANCIALS") or AccountScope.from_session(account).cloud_id is None:
        return
    now = datetime.now(timezone.utc)
    today = now.astimezone(EDGAR_TIME).date()
    with st.expander("查看 SEC 財報原始資料"):
        st.caption("依美東截止日期查閱原始申報與修訂。研究使用平台確實取得的存檔時間。")
        with st.form("workbench_edgar_financial_archive"):
            cols = st.columns(2)
            symbol = cols[0].text_input("美股代碼",placeholder="AAPL",key="workbench_edgar_symbol")
            through = cols[1].date_input("查詢至（美東日期）",value=today,max_value=today,key="workbench_edgar_day")
            basis = st.selectbox("查詢時間依據",("平台取得時間","申報索引時間"),key="workbench_edgar_basis")
            submitted = st.form_submit_button("查詢 SEC 財報")
        if not submitted:
            return
        try:
            ticker,exchange,_ = radar_reference(symbol)
            if exchange!="XNYS":
                raise ValueError("請輸入已納入 SEC 財務更新範圍的美股代碼。")
            cutoff = min(now,datetime.combine(through+timedelta(days=1),time.min,EDGAR_TIME))
            rpc = "gvi_edgar_observed_facts" if basis=="平台取得時間" else "gvi_edgar_facts"
            result = request_simulation_rpc(account,rpc,{
                "p_symbol":ticker,"p_before":cutoff.astimezone(timezone.utc).isoformat(),
            })
            rows = _visible_rows(result)
        except (ArithmeticError,AttributeError,KeyError,TypeError,ValueError,ServiceReadError) as error:
            st.warning(failure_message(error,"目前無法讀取 SEC 原始申報。"))
            return
        if rows:
            st.dataframe(rows,hide_index=True,width="stretch",column_config={
                "SEC 原申報":st.column_config.LinkColumn("SEC 原申報",display_text="查看文件"),
            })
            st.caption("最多列出 200 筆。期末普通股數及封面普通股數各自顯示基準日。")
            if basis=="申報索引時間":
                st.caption("SEC 接收與公開資料實際到達的時間可能不同。索引時間供查閱申報。")
        else:
            st.info("指定日期前沒有這檔股票的封存申報。")
