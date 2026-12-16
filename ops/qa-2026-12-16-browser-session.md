# 正序｜整頁重新整理登入驗收（待修）

## 觀測與本次範圍
- 隔離站凍結版 #83：第三輪刷新 4/4、第四輪 1/1 回到登入；站內切模組不掉線。這不等於已儲存的雲端資料遺失。
- `render_account_gate` 先從 Streamlit Session State 取 `auth_user`，此狀態隨 WebSocket 連線。立刻重新整理後新連線沒有舊帳號可續期；啟用目前的 Supabase 續期旗標也只處理同一連線內已有的登入。參見 [Streamlit Session State](https://docs.streamlit.io/develop/api-reference/caching-and-state/st.session_state)。
- 本修正僅改為登入查核暫時失敗時在站內重新核對，不要求用瀏覽器重整，仍須核對成功才會顯示私人頁面；另加草稿提醒。**整頁重新整理留登入仍未修，不得據此簽核。**

## 正式候選的必要條件
- 優先在獨立環境驗證支援同源 HTTPS 的伺服器端工作階段。瀏覽器只持有伺服器簽發的 HttpOnly / Secure 工作階段 Cookie；不能使用查詢參數、本機儲存或可由 JavaScript 讀取的 Cookie 來保存 Supabase access / refresh token，也不能以瀏覽器自報的 UID 或電子郵件恢復登入。
- 伺服器安全保管與輪替 Supabase 續期憑證，以驗證後的既有 Auth UUID 恢復帳號，沿用使用者權限及 RLS，不使用 service role 代替使用者。登出註銷伺服器工作階段，驗證拒絕或暫時失敗時不開放私人資料；檢查有期限、Cookie 範圍及 CSRF 保護。
- [Streamlit 原生 OIDC](https://docs.streamlit.io/develop/api-reference/user/st.login) 可以保存登入身分，但不可把身分 cookie 當成可續期的 Supabase 帳本憑證。若要使用，須先驗證與既有 UUID、使用者存取權限、Token 續期、撤銷及 MFA 的相容性。[Streamlit st.context](https://docs.streamlit.io/develop/api-reference/caching-and-state/st.context) 的 Cookie 介面只能讀取；目前託管方式不能假設已有可簽發自訂 HttpOnly Cookie 的 HTTP 路由。
- 只在獨立假帳號環境試作，不換凍結站、不搬移正式帳號。先證明可控的同源入口與伺服器工作階段儲存，再評估部署成本與回退點。

## 驗收
1. 手機、桌面各以 A 帳號重整 5 次，均維持同一 Auth UUID；重開分頁按規格檢查。B 以獨立瀏覽器設定檔驗證，兩人資料不互見。
2. 已登入狀態觸發到期與兩分頁同步續期，以個人權限成功讀取自身資料；撤銷或登出後原分頁與新分頁都不能恢復私有內容。
3. 同一瀏覽器登出 A 再登入 B，A 的草稿、帳本、備註與快取不顯示。登出之後重新整理仍登出。
4. 檢查網址、瀏覽器儲存與應用程式日誌沒有 Supabase access / refresh token；驗證工作階段故障時關閉私有資料路徑，而不是退回本機預設帳號。
