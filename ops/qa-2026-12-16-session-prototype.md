# 本機 HTTPS 登入留存原型

此原型只在自動測試中啟動：綁定 127.0.0.1 隨機埠，用短期測試憑證和兩個純假帳號。未改原本 Streamlit 登入、資料庫及部署。測試只驗證同源伺服器端 Cookie 的登入模型，不是已可上線的認證服務。

- 使用 HTTPS 回應發給客戶端無帳號識別的 Session Cookie，設置 Secure、HttpOnly、SameSite=Strict，沒有 Domain，伺服器記憶體只以摘要為索引。
- 每次私人資料請求在伺服器查授權來源。測試用兩份獨立 Cookie 儲存，各重新建立連線 5 次；新訪客無法讀，登出後刷新仍未登入，A 在原用戶端登入 B 後只取得 B 資料。亦測試到期拒絕、登入失敗、來源限制及私人回應不快取。
- 測試使用真實 TLS 與標準 CookieJar，沒有用 Safari / Chrome，更沒有接 Supabase。記憶體儲存會在測試服務重啟時消失，沒有正式持久化。沒有正式流程所需的分散式續期、撤銷、速率限制、MFA 及稽核功能。

執行：`python -m pytest -q tests/test_server_side_session_probe.py`（需要 OpenSSL 命令列建立測試憑證）。

下一關：用額外的隔離 HTTPS 入口、既有 Supabase 測試帳號權限和伺服器端工作階段儲存接通真正的 Streamlit。必須驗證同帳號的資料留存、兩人隔離、登出撤銷、續期及回退；不得用服務角色當使用者，不搬正式資料，不改目前凍結站。
