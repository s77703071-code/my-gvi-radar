# 私人研究草稿（預設停用）

研究工作流的「私人草稿」只保存研究標題、代碼與筆記，與研究日誌、策略證據、帳本、AI 分開。
不會執行研究，也不會把草稿當作驗證過的結論。固定示範不顯示草稿。
只有非匿名的登入帳號可讀寫自己的草稿；畫面每頁最多 30 筆。

獨立測試環境中先套用 `research_drafts_install.sql`，驗證沒有授權；
再經人工審核套用 `research_drafts_enable.sql`，最後明確設 `GVI_RESEARCH_DRAFTS=1`。
正式環境不應只開前端而未核對 Data API 的資料表存取、RLS 與以下驗收。
驗收用兩個測試帳號新增、編輯、登出再登入、確認對方無法讀寫、刪除後確認另一帳號仍保留，
並以兩個視窗測試過期編輯和刪除。資料庫失敗不應改用本機假資料。
回退：關閉旗標並執行 `research_drafts_pause.sql`。既有草稿不刪除。

本機驗證：`pytest -q tests/test_research_drafts.py`（Streamlit + 假 HTTP transport），及
`NODE_PATH="$(pwd)/tests/sql/deps/node_modules" node tests/sql/research_draft_isolation.cjs`
（PGlite 核對 SQL；依既有方式先 `npm ci --prefix tests/sql/deps --ignore-scripts`）。
