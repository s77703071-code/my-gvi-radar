"""Questions for reviewing decisions without assuming a person's motives."""

import streamlit as st


REVIEW_QUESTIONS = {
    "journal": "確認偏誤 · 是否有留下反對原判斷的證據，以及什麼條件會讓你改變做法？",
    "simulation": "過度交易 · 下筆交易是否符合事前條件？上一筆的結果有沒有改變你的做法？",
    "competition": "報復性交易與 AI 依賴 · 排名變動後，操作是否仍符合原規則？有核對 AI 引用的資料嗎？",
    "research": "AI 依賴 · 哪些依據已核對來源及日期？有哪些判斷還需要查證？",
    "education": "錨定效應 · 換一個起始價格或觀察期間後，你會得到同樣的結論嗎？",
}


def render_discipline(context, evidence=None):
    with st.expander("交易紀律自我檢查" if evidence is None else "最近成交的紀律紀錄"):
        if evidence is not None:
            st.markdown("**可核對的紀錄**")
            st.write(f"本帳本最近最多 50 筆成交，本次納入 {evidence['sample']} 筆。")
            st.table({
                "紀錄": ["有風險文字紀錄", "有事後檢討", "附有早於成交的研究", "附有事後或時間未核對的研究"],
                "成交筆數": [evidence["risk"], evidence["review"], evidence["before_fill"], evidence["retrospective"]],
            })
            st.caption("同一成交可符合多項。對真實成交，只在研究日期早於成交日期時列為成交前研究。")
        st.markdown("**可能偏誤與自我檢查**")
        st.write(REVIEW_QUESTIONS[context])
        st.caption("目前的資料不足以判定交易者的動機。可以記下操作理由和改變判斷的條件，留待日後核對。")
