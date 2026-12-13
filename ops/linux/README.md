# 正序背景工作部署

背景工作在獨立 Linux 主機執行。應用程式關閉或使用者登出時，排程仍由主機管理。系統需有 systemd、Python 虛擬環境、psql 及可驗證的資料庫憑證。發行檔放在版本目錄，`/opt/zhengxu/current` 指向已驗收版本。服務單元使用獨立的臨時系統帳號，應用程式目錄只有讀取權限。

| 工作 | 專用資料庫角色 | 資料來源與範圍 |
| --- | --- | --- |
| background | gvi_background_worker | 競賽開賽與取消、結算、獎勵、點數到期 |
| portfolio-risk | gvi_portfolio_risk_worker | 會員訂閱的雲端帳本及風控提醒 |
| hedge-grid-watch | gvi_hedge_grid_watch_worker | 會員訂閱的對沖研究快照與新收盤的公開日線 |
| radar-watch | gvi_radar_watch_worker | 會員訂閱標的的三雷達日線及提醒 |
| research-ai | gvi_research_ai_worker | 以正式收盤資料執行會員提交的 Gemini 查證項目排程 |
| simulation-quotes | gvi_background_quote_worker | 常駐模擬使用的臺灣正式收盤 |
| taiwan-closes | gvi_market_close_worker | 臺灣公開正式收盤資料 |
| us-closes | gvi_us_market_close_worker | 已授權市場資料與標的 |
| competition-trading-ai | gvi_competition_ai_worker | 交易競賽的伺服器模型 |
| competition-pick-ai | gvi_competition_ai_worker | 選股競賽的伺服器模型 |
| competition-short-closeout | gvi_competition_closeout_worker | 已結束的模擬交易賽、證交所成交日曆與空單費用查核 |
| competition-short-market | gvi_competition_short_market_worker | 賽中合格空單標的的證交所當日除權息證據 |
| competition-short-compensation | gvi_competition_short_compensation_worker | 模擬空單賽中的同日現金補償 |
| competition-short-expenses | gvi_competition_live_expense_worker | 進行中模擬空單賽事的過往交易日借券費 |
| competition-short-risk | gvi_competition_short_risk_worker | 模擬空單保證金、停損與待回補 |

對沖網格巡檢須先有原研究封存、雙策略網格帳號權限與站內通知權限。選用批次 hedge-grid-watch 設定啟用後，會員從日誌重跑驗證的結果選擇訂閱。工作依到期順序逐筆領取租約，每次啟動最多處理四筆，前兩分鐘內才會領取新工作。每筆只讀已訂閱研究並核對最新已收盤的公開日線。反向相關由符合原門檻轉為未達門檻時寫入站內提醒。遇到缺日、停牌、公司事件修訂或尚未收盤時保留最後驗證結果。回復時先停計時器，再執行 hedge-grid-watch 的 pause，撤回執行權並使進行中的租約失效。原研究及已完成的巡檢資料仍可於恢復後讀回。

各服務的 `/etc/zhengxu/workers/<工作>.env` 由主機管理者設定，檔案僅 root 可讀。每檔填入 `PGHOST`、`PGPORT`、`PGDATABASE`、`PGUSER`、`PGPASSWORD`、`PGSSLROOTCERT` 和 `GVI_WORKER_LOGIN_ROLE`。憑證檔需允許服務讀取。登入角色只授予表中指定的群組角色，不授予資料表、管理員或其他角色的權限。競賽 AI 另填 `GEMINI_API_KEY` 及 `GVI_COMPETITION_GEMINI_MODELS`。美股另填 `GVI_MASSIVE_OFFICIAL_CLOSE_KEY` 及 `GVI_US_CLOSE_SYMBOLS`。上述值由隔離和正式環境各自保管。

連線可用可驗證伺服器名稱的直連，或從指定專案 **Connect** 取得的 Supavisor Session pooler。使用 Session pooler 時，專案須開啟 SSL Enforcement。連線埠使用 `5432`，`PGUSER` 使用 `<專用登入角色>.<project-ref>`，`GVI_WORKER_LOGIN_ROLE` 使用專用登入角色本名。資料庫管理者在該資料庫為該登入設定預設 `role` 為對應的工作群組角色。啟動器以 `verify-full` 驗證客戶端連線和伺服器名稱，並核對 `pg_stat_ssl`、登入、工作角色及其唯一的群組授權。每個環境各自執行啟動驗證，通過後才執行工作。更改專案 SSL Enforcement 會中斷現有的 pooler 連線，需另安排變更時段。

常駐模擬行情有自己的工作計時器。啟用 `simulation-quotes` 批次後，行情工作透過專用角色依伺服器時間排入並領取收盤價工作。競賽和點數工作可各自維持停用。換回舊版前先停用行情計時器並暫停 `simulation-quotes` 批次，將領取函式恢復為原版。

常駐模擬行情可先使用共用台股正式收盤資料。以 `simulation-shared-close` 批次安裝並啟用工作角色權限後，在 `simulation-quotes.env` 設定 `GVI_SIMULATION_SHARED_CLOSES=1`。先核對已有成本設定的試行標的、收盤日和取價時間。共用資料未包含合格的當日收盤價時，工作沿用原公開來源。舊日收盤價不供當日模擬委託成交。回復時先移除該設定，再停用此批，既有行情工作及已保存的成交可繼續使用。

先以相同設定在隔離環境執行 `python -m zhengxu.worker_launcher <工作> --verify`。此模式只核對連線，不領取工作。工作單獨試跑後，從管理頁核對開始時間、結果、租約、失敗回復及重送。確認實際資料來源及權限後，再依核准順序啟用單一計時器。交付的單元安裝時均停用，應用程式資料庫的個別工作開關也維持其原有控制。主機系統日誌保留程序成功或失敗，應用程式管理頁保留資料庫的佇列與工作結果。

回復時先停止受影響的計時器及服務，按已審閱 SQL 暫停對應介面和角色，保留帳本、行情和工作紀錄。需要切回前版時，先核對前版指紋，再切換版本目錄及更新服務單元。服務權限需另行收回時，撤銷專用登入角色的群組權限並停用該登入方式。

競賽整批維護使用 `python release_sql.py pause --batch competition-operations`。停止競賽專用計時器及進行中的競賽工作後，再執行此交易。它暫停報名、委託、空單費用入口、AI、競賽結算與獎勵、新的空單及競賽行情同步。會員點數到期、共用收盤價及已開放的個人歷史匯出仍按各自授權執行。恢復時核對未結成交、借券費與公司事件，再依確認範圍分別啟用競賽、相關券源與風控批次及原有計時器。`enable --batch competition` 只回復核心賽務。

## 定期加密備份

備份與其他背景工作使用當前發行目錄 `/opt/zhengxu/current` 的 `.venv`。啟用前核對備份服務及其他工作單元所使用的發行版本。切回上一個已驗收的發行目錄時，一併核對備份程式版本。

備份服務使用 PostgreSQL 17 的 psql、pg_dump、pg_restore 及 GnuPG。部署時以不自動修改資料的讀取角色、直連或可保留工作階段的連線測試。備份角色須讀取已授權的應用結構與 Auth 帳號資料。此角色的核准、憑證及實際託管測試需另行完成。服務採用 TLS 主機名稱和根憑證驗證，資料庫憑證放在服務讀取的 `/etc/zhengxu/backup.pgpass` 與 `/etc/zhengxu/backup-root-ca.crt`。備份環境檔應設定 `PGHOST`、`PGPORT`、`PGDATABASE`、`PGUSER`、`GVI_BACKUP_LABEL`、`GVI_BACKUP_REPOSITORY`、`GVI_BACKUP_GPG_HOME` 和 `GVI_BACKUP_GPG_RECIPIENT`。目的地及公鑰目錄需在服務的私有 StateDirectory 內，並由獲准的管理者匯入與核對公鑰指紋。私鑰在另一個隔離環境保管。連線密碼由 systemd 憑證提供，備份主機無須解密私鑰。

同一次 PostgreSQL 快照涵蓋 public、正序私有結構、Auth 帳號、登入身分，以及來源有提供的 Auth 遷移版本表。Auth 的活動工作階段、更新權杖與驗證因素等表只保留結構。保留遷移版本可避免在已有資料表的還原環境重複執行安裝遷移。備份檔直接加密，發行目錄包含加密資料檔及 SHA-256 清單。還原前核對指紋、雜湊及平台版本。先在相容的隔離資料庫還原並檢查帳號隔離、金額、調整紀錄及既有功能。正式資料庫與 Streamlit 所在主機的 SQLite 各有自己的回復流程。

還原目標先建立與來源平台一致的空資料庫及角色。將 `pg_restore --list` 的清單送入 `python ops/prepare_restore_toc.py`，以輸出清單作為 `pg_restore --use-list` 的輸入。這保留目標預建的 public 結構及平台預設使用權限，並套用備份內的明確角色授權。清單只含目錄項目，原始資料可直接從解密串流送入還原工具。

完成隔離還原後、開放應用程式或工作連線前，以維護角色執行 `python release_sql.py restore-pause` 輸出的交易。此批使用既有全站停用程序，並讓備份中未完成的背景與競賽租約失效。已完成帳本、原嘗試時間、帳號與密碼雜湊予以保留。舊確認信、密碼重設、信箱異動、手機異動與重新驗證碼須重新申請。隔離驗收使用自己的 Auth 簽章金鑰，帳號須重新登入。驗收後按原發布順序逐批開放，背景工作重新領取有效租約。已啟用帳號永久刪除時，另以獨立保管的最新還原世代執行 `ops/verify_restore_generation.sql`；版本不符則隔離留查。

計時器使用台北時間每日 04:30，交付時保持停用。驗收服務權限、定期告警、加密檔的異地保存與還原之後，才啟用計時器。停用時停止計時器與服務，既有加密備份保留。備份清理依已確認的保存週期另行處理。

雲端投資組合風控提醒使用 portfolio-risk 設定檔及 gvi_portfolio_risk_worker 角色。安裝和啟用 SQL 依共用發布清單執行，依賴已安裝的 P0 帳本。計時器每五分鐘檢查，每個訂閱的查核間隔至少十五分鐘。只有次數寫入主機日誌。停用須同時暫停計時器與撤銷角色執行權限。

三雷達使用 radar-watch 設定檔及 gvi_radar_watch_worker 角色。每十五分鐘喚醒計時器，單次最多領取三檔。排程會延後重試缺行情或已保存同一交易日的標的。財報與日線依已核准的行情來源及參照日曆查核。主機日誌只留本批筆數。停用時停止計時器，再暫停單一批次或全部批次。

臺灣財報使用 taiwan-financials 設定檔和 gvi_taiwan_financial_worker 角色。每十五分鐘喚醒計時器，單次領取一家公司。完整取得兩張報表後隔日再查，部分成功兩小時後重試。確認資料庫連線採 verify-full 後才啟動。停用時先停止計時器，再暫停臺灣財報批次。

背景回測使用 backtest 設定檔和 gvi_backtest_worker 角色。每分鐘喚醒，單次領取一項保存的回測。計算子程序最多執行 45 秒，工作租約兩分鐘，逾時或暫時失敗最多自動嘗試三次。停用時先停止計時器，再暫停後端批次。

背景 Gemini 使用 research-ai 設定檔及 gvi_research_ai_worker 角色。每五分鐘檢查，單次領取一筆。另設定 `GVI_BACKGROUND_GEMINI_API_KEY` 與 `GVI_BACKGROUND_GEMINI_MODEL`，並在已核准的隔離環境驗證模型及用量。背景服務只取得經確認的公開價格和來源。

工作角色建立後啟用 worker-telemetry，再在指定的工作環境設定 `GVI_WORKER_TELEMETRY=1`。回報包括最近狀態、筆數及累計統計。沒有啟用回報的工作仍可執行。查核中若失去資料庫連線，管理頁保留上次成功接收的回報時間，主機日誌記錄本次錯誤。

模擬空單賽後查核依賴已安裝的 short-policy、short-book、short-cost、short-dividends、short-risk-action、short-scoring 與 short-closeout。安裝 competition-short-closeout-worker 後先以專用帳號驗證連線，再經核准啟用該批次與計時器。工作以交易所台北日期辨識已結束且交易日期已過去的賽事，領取十分鐘租約後才能封存交易日及分批列帳。主機日誌只列場次、已列帳、待證據和期末處理數量。停用時先停計時器，再執行 competition-short-closeout-worker 的 pause。證據、費用與期末紀錄保留。實際券源、賽中風控與排名發布有各自的工作與權限。

賽中除權息工作使用 competition-short-market 設定檔及 gvi_competition_short_market_worker。工作在台北收盤後、已收到正式收盤且賽事仍有效時取得當日需核對的標的。證交所報表以當日取得時間及 SHA-256 封存，非現金除權留待獨立查核。工作只領取標的與日期。資料庫選用批次 competition-short-market-worker 和計時器須分開啟用。暫停時先停止計時器，再回收該批次的執行權限並保留既有證據。

賽中補償工作使用 competition-short-compensation 設定檔及 gvi_competition_short_compensation_worker。依賴先行啟用的官方行情、除權息證據來源及 competition-short-intraday 的候選函式。開啟補償後，含前日空單的帳本須完成當日補償才可新增成交。停止工作時先暫停本場委託入口，再停止計時器與撤回專用角色。暫停作業保留補償等待條件和已入帳費用，恢復時先核對來源與未結費用。

賽中券源選用批次 competition-short-borrow-import 預設停用。啟用前須核准券商來源、確認管理員可使用原件，並完成隔離資料庫的 RLS、開賽、行情與費用驗收。這個入口由 Super Admin 操作，無需主機排程。台北 13:30 前核對當日券商股數、年化費率、補償條件、證交所狀態與市場上限。每次最多十檔，平台只保存查核欄位、原件 SHA-256 和伺服器收件時間。收件完畢仍需等待正式收盤價和風控閘門。暫停時執行該批次的 pause 並關閉 GVI_COMPETITION_BORROW_IMPORT；停止競賽委託另須關閉空單參賽接口。已封存的查核紀錄予以保留。

空單規則發布使用 competition-short-policy 的 enable，仍須通過既有 Super Admin 與賽事發布權限。託管試行前另核對主機計時器實際執行、報表時點、券商原件、資料匯出與刪除權限。空單參賽使用 competition-short-portal 的 enable，其資料庫檢查要求券源入口及賽中、賽後各項風控設定已啟用。任一前置服務被暫停時，新增空單會被拒絕，已成交的操作識別仍可讀回。整批撤收先暫停空單參賽，再依次停用發布、收件和相關計時器。所有已鎖定賽規、委託回條與稽核紀錄保留。

AI 空單選用批次 competition-short-ai 須先啟用原競賽 AI、空單發布與經驗收的券源及風控工作；GVI_COMPETITION_SHORT_AI 分別用於發布介面及既有 competition-trading-ai 工作設定。僅在新賽事發布時明確鎖定，參賽者依報名選擇的模式執行。模型輸入限已核對的公開收盤與賽規動作範圍，各筆委託由既有空單帳本核對及留存。停用先關閉工作設定的開關，再套用該批 pause。手動空單及舊式 AI 多頭流程仍依原開關管理。賽後空單證據使用獨立的 competition-short-recap 和 GVI_COMPETITION_SHORT_RECAP，隱藏該介面時保留結算及成交紀錄。

賽中過往費用工作使用 competition-short-expenses 設定檔及 gvi_competition_live_expense_worker。依賴賽後共用工作結構、賽中日曆及費用函式。啟用 competition-short-live-expense-worker 後，需先封存截至昨日的交易日並核算費用，之後才可在模擬帳本新增曝險。工作只核對歷史費用。停用計時器與工作角色後，費用等待條件仍生效；同時關閉相關新委託，再核對來源與帳本回復。

模擬強制回補使用 competition-short-risk 設定檔及 gvi_competition_short_risk_worker。依賴已核對的借券費、當日補償及正式收盤。工作依鎖定賽規新增待處理的回補，並在之後第一個已核對的正式收盤處理舊待辦。資料缺少時保留待查，原成交和費用不挪動。停用時關閉對應計時器及 competition-short-risk-worker 批次，保留待辦。恢復前先核對未結費用、來源和上一個已確認的收盤。

競賽正式收盤同步使用選用批次 competition-taiwan-close-sync。先完成基本臺灣收盤匯入與競賽權限驗收，再啟用此批，並在既有 taiwan-closes 工作設定 GVI_COMPETITION_TAIWAN_CLOSE_SYNC=1。資料庫依台北交易日、來源取得時間、已鎖定的標的及既有成本設定核對當日正式收盤，每次同步最多 100 筆，原取得時間保留於行情紀錄。基本行情來源缺資料時，競賽保留最後有效紀錄。發布介面的同名開關可向資料庫查詢已有成本設定及正式收盤紀錄的臺股；由 Super Admin 決定賽規與鎖定標的。停用先關閉工作與介面的同步開關，再執行選用批次的 pause。已驗證行情及原交易紀錄保留，基本臺灣收盤更新可繼續運作。

競賽空單日誌使用選用批次 competition-short-journal，依賴核心交易日誌與 competition-short-policy、competition-short-book。請先部署可辨識借券方向及來源的介面，再啟用此批。參賽者可於原競賽日誌核對自己近 50 筆成交，包含買賣、借券賣出、買回與風控強制回補。行情使用成交時保存的版本，事後紀錄沿用同一帳本及操作識別。一般角色與原有模組仍使用既有日誌權限。此批無需背景工作。執行獨立 pause 可暫停顯示空單與其事後紀錄，保留全部原始資料。

競賽空單帳號匯出由 competition-short-account-export 提供。請使用能處理事後日誌紀錄的應用程式版本。成交以帳本、賽事及操作識別對回筆記、AI 成交或風控回補。成交按成交時間、筆記按保存時間，各自套用同一 UTC 匯出範圍。讀取筆記還須有帳號的交易日誌權限。暫停匯出可執行該批次 pause，保留帳本與筆記。

對沖網格背景巡檢可補查多個已收盤交易日。每個符合原門檻的變化都保存當時決策所用日期、變化前後的相關係數、研究快照與風險序列指紋。部署時核對介面、`hedge-grid-watch` 資料庫批次、工作程式版本及計時器。回復先停計時器，再暫停批次，保留已產生的通知證據。舊版通知仍可開啟原研究。

狀態為 `data_unavailable` 時，可從計時器的執行紀錄查閱原因。`archive_replay_failed` 表示原快照未通過重跑核對，`market_history_unavailable` 表示行情來源未回傳可核對資料，`calendar_session_unavailable` 表示尚未取得已收盤交易日，`evaluation_failed` 表示其他執行錯誤。原因碼可公開於驗收紀錄，工作程式只輸出固定文字。
