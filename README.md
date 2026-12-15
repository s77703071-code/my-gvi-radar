# 正序｜投資研究與管理

正序是行情查核、策略驗證與個人投資組合研究工具。不提供下單、個別投資建議或獲利保證；歷史結果與模擬不代表未來績效。功能是否顯示仍受部署設定與帳號權限管理。

## 本機啟動

依 `requirements.txt` 安裝相依套件。正式候選以 Python 3.12 為基準；部署前核對目標主機的版本與相依項目。

```sh
python -m venv .venv
# 先依作業系統啟用虛擬環境
python -m pip install -r requirements.txt
python -m streamlit run preview.py   # 固定資料、免登入、不需要 API 金鑰
python -m streamlit run app.py       # 使用本機或測試環境設定
```

訪客也可在應用程式首頁開啟固定資料示範。正式版登入需在環境變數或 Streamlit Secrets 設定 `SUPABASE_URL` 與該專案的公開用戶端金鑰 `SUPABASE_ANON_KEY`。請勿把服務角色金鑰、使用者匯出資料、備份、或個人設定檔提交至版本庫。不要在正式帳本執行本機測試。環境與回復流程請見 [逐批啟用與回復](ops/rollout.md)。

## 隔離測試

```sh
python -m pip install pytest==9.2.0
python -m pytest -q
```

GitHub Actions 包含應用程式測試、避險背景作業核對及手動測試流程；上述本機測試不代替正式帳號、資料移轉或備份還原驗收。

## 公開資訊

部署者可用 HTTPS 網址設定 `GVI_PUBLIC_PRIVACY_URL`、`GVI_PUBLIC_TERMS_URL` 與 `GVI_PUBLIC_CONTACT_URL`。應先核對實際資料處理與維護者聯絡方式，再公開連結。目前未聲明採用特定開源授權；請勿把可瀏覽的原始碼視為開源授權許可。
