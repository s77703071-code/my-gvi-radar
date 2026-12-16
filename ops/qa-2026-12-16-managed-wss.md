# 刷新登入：同源 HTTPS／WebSocket 隔離驗收
以 PR #92 為基準，沿用 #90 的伺服器登入門檻，不接到預設網站入口。
`python -m pytest -q tests/test_managed_wss_listener.py` 在本機啟動實際 Streamlit ASGI 伺服器，同一 HTTPS origin 提供假登入端點與 Streamlit WebSocket。只監聽 loopback；Cookie 只含隨機識別碼，假帳號與狀態留在測試程序記憶體。不可部署測試入口。POSIX 測試需 OpenSSL 與網站所使用的 Streamlit／Uvicorn／websockets。
- 兩個獨立 Cookie 容器各建立五次全新的 WebSocket，不帶前次 Streamlit session ID；只看得到自己的假資料。
- A 使用實際 Streamlit 登出按鈕；同一狀態的另一條已開連線在下一次重跑即不顯示私人區，新連線也不恢復。B 不受影響。
- A 的容器再登入 B，顯示 B 而非 A。Cookie 有 Secure、HttpOnly、SameSite=Strict，無 Domain。
- 尚未在 Chrome／Safari 測試整頁刷新；未連真實 Supabase A/B，也未聲稱已測跨裝置登出或閒置頁面即時刷新。
- 下一個放行條件：先用 #91 對既有隔離的 A/B 測試帳號驗 Auth 續期與當次撤銷，再在獨立同源 HTTPS 託管測試手機重整與 RLS，驗過才考慮導入網站。不得拿正式帳號或讓測試功能公開，也不得把登入權杖放 URL、可讀 Cookie 或 localStorage。

參考：[Streamlit Session State](https://docs.streamlit.io/develop/api-reference/caching-and-state/st.session_state)、[Streamlit st.App](https://docs.streamlit.io/1.65.0/develop/api-reference/server/st.app)、[Supabase Auth Sessions](https://supabase.com/docs/guides/auth/sessions)。
