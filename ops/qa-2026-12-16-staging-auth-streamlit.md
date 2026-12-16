# 真實隔離 A/B 登入續期：操作員驗收
本候選依 #93 開發。正式網站入口、隔離網站入口和資料庫設定皆未變更。測試入口不供託管，也不供手機直接登入。只接正序既有隔離 Supabase 專案。

## 在可信 Windows 或 Linux 終端執行
1. 取本 PR 分支，使用 Python 3.12 安裝鎖定依賴 `python -m pip install -r requirements.txt`，並確認終端可呼叫 OpenSSL。
2. 從 repo 根目錄執行 `python -m ops.run_staging_streamlit_probe`。僅輸入既有 A／B 測試帳號各自的 Auth UUID、Email 和密碼，以及隔離專案 publishable key。互動式輸入不回顯，不接收命令列、環境變數或管道憑證。不要貼憑證、Cookie 或終端原始紀錄到聊天。
3. 程式於本機 HTTPS／WebSocket 逐案查核，連線使用短效、隨機的識別碼，權杖留在伺服器記憶體。只讀取私人的自選股，不印帳號及股票內容。驗收：未登入不可讀、A／B 實際刷新權杖後身分相同、各五次新連線仍可單獨讀自己的資料、A 登出後驗證舊 refresh token 已被拒絕、A 舊分頁下一次操作不能復活、B 仍可讀。最後撤銷本次建立的兩個 Auth session，不登出使用者其他工作階段。
4. 交回是否通過即可。失敗保留具體安全提示和環境，不補填不明資訊。

本機對模擬 Auth 傳輸已覆蓋重連、刷新身分不符、Auth 暫時不可用、登出和隔離。真實帳號尚未輸入，不能聲稱 Auth 與託管整合已通過。即使通過此工具，仍須以可接同源 HTTPS 的隔離入口做 Chrome／Safari 整頁重整，不能以此取代上線驗收。 [Supabase Auth Sessions](https://supabase.com/docs/guides/auth/sessions)
