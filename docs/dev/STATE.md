# 現況（2026-12-28）

未結事項與實機確認條件見 `OPEN.md`，發佈步驟見 `release-windows.md`、`release-mac.md`。

## 版本與同步

- 方案與設定程式來自 `rime-asus-zhuyin` 的 `main` 93cf9b2。Windows 分支為 `D:\src\daohui` 的 `daohui`，Mac 分支為 `D:\src\daohui-mac` 的 `daohui`。兩平台資料包來自同次打包，未加入個人字詞。
- Windows 0.17.4.24（4201a2c）與 Mac 1.1.2.38（63270bc，搶先版）都升級至 librime 1.19.0。舊版的索引需要重建，學習資料沿用。Windows 建置需指定 `DAOHUI_BUILD`。Mac 版本以 `876adeb..HEAD` 的提交數決定。
- Windows 修正中文路徑。學習紀錄會在按鍵之間分批合併，已有其他裝置時，即使本機沒有新紀錄，也會在間隔到期、輸入停頓後重查。裝置識別碼不符或內容不完整的檔案不匯入。匯出失敗會保留原檔並重試。
- 設定程式發出 `daohui_sync_request`，輸入法回寫 `daohui_learn_status`。裝置和請求編號都符合才算處理過。設定同步完成時可能仍在等待按鍵。每次執行也會把上次的結果寫入 `log/sync.log`。筆數是快照資料列，不能解讀成不重複的詞數。詳見 `app/daohui-settings/SYNC.md`。
- Windows 安裝程式檢查使用中的檔案是否換好。設定程式會提醒排程備份失敗。語言模型維持萬象 LTS 2026-10-06 版，410,679,340 bytes，另行下載。

## 驗證

- ［CI］Windows 前端 52331091800 與兩平台設定程式 52328815389 通過。Mac 設定程式另附於 1.1.2.38 的釋出檔案。GitHub 上的安裝檔已核對大小與 SHA-256。

- ［替身］1.19.0 兩種顯示模式各 43 個測試檔。第一次 `20261228T153708Z-38a7470-dirty.json` 84/86，兩項失敗都是測試把啟用同步後產生的回報檔算成未啟用時寫入。分別檢查啟用前、後再跑 `20261228T154939Z-93cf9b2.json`，同步兩種模式各 67/67。合計覆蓋 86/86，分兩次驗證。
- ［替身］設定程式 Rust 68 項通過，2 項略過。資料包 `--check` 通過，`--smoke` 9/9，沒有引擎錯誤。Windows 六組前端檢查通過，含 800 次並行按鍵回覆。Defender 掃描未發現威脅。
- ［替身］一輪高負載比較，`tools/compare_librime.py` 使用備份副本、21 個 session、5,041 鍵、200 次 Enter。1.13.1 → 1.19.0 每鍵平均 CPU 22.51 → 6.96 ms，p99 74.51 → 26.44 ms，≥50 ms 的打字按鍵 351 → 0，Enter 平均 69.65 → 33.97 ms（≥50 ms 有 188 → 13 次）。每鍵完整回收 1.33 → 0.01 次。兩種模式的開發集都維持句 98/100、字 974/976。無法據此推算使用者實際延遲。
- ［CI］Windows 更新測試 52330709252 從 .22、.23 升級，驗證被鎖定的檔案、無回應的舊伺服器、跨版本保留補全、重建舊索引與移除時保留詞庫。測試用前綴補全區分是否學會，索引標記要寫入 LF，CRLF 會讓引擎重建。
- ［CI］Mac 52329583915、52330330796 讀取模擬 Windows 的不完整與完整快照、部署、打字，從 1.1.2.34 的資料重建索引。ZIP、PKG 更新簽章和兩條線上更新來源皆已驗證，安裝流程 52330971767 通過。沒有 Apple Developer ID 簽署或公證。
- ［真實程式］本機檢查時安裝版本是 Windows 0.17.4.23。僅使用備份副本匯出，已核對同步資料夾的快照。尚未在使用者的 Mac 上試打或核對雙向學習。設定程式與輸入法需要分別更新。

## 這台電腦上正在使用的

- 島輝 Windows 0.17.4.23（解除安裝清單），`C:\Program Files\DaoHui\daohui-0.17.4`；伺服器 `DaoHuiServer.exe` 開機自動啟動，一般使用者權限、正常優先權。
- 使用者目錄＝這個 repo 的 `rime/`（`HKCU\Software\DaoHui` 的 `RimeUserDir`）。改 `rime/` 等於改正在用的輸入法，下次重新部署就上線。`rime/asus_learn.userdb`、`rime/terra_pinyin.userdb` 是目錄連結，指到 `D:\RimeUserData\`（2026-11-30 搬出 Google Drive 備份範圍）。拆連結只用 `cmd /c rmdir`。
- 使用者用「先顯示按鍵」模式（`rime/asus_zhuyin.custom.yaml` 的 `asus_lang/raw_keys: true`）；測試替身預設不帶這個檔，`--both` 或 `RIME_TEST_RAW_KEYS=1` 才加上。
- 舊小狼毫 0.17.4.0 還裝著、還在輸入法清單裡（使用者 11-18 同意移除，等使用者解除安裝）。
- 排程：`RimeLearnBackup`（00:30 起每 2 小時，閒置時備份，會停伺服器 1–3 秒；優先權 4）、`DaoHuiSync`（登入後與每天 12:30；優先權 4）。備份在 `backups/learn/<日期-時間>/`，`tools/profile_lua.py --userdb` 拿最新一份當學習資料。
- 同步資料夾由 `installation.yaml` 的 `sync_dir` 指定，使用 Google Drive。自動排程結束不表示其他裝置已匯入快照。
- 這台電腦的時區是 UTC−6：`.harness/test_runs/` 的檔名是 UTC，紀錄和 doctor 是當地時間。

## 開發環境

- Python：`C:\Users\User\anaconda3\python.exe`（3.11）。另有 VS2022 Build Tools、Rust、NSIS、`gh`。
- 測試替身在 `.harness/`（連到 `D:\.rime-harness`）。`tools/run_tests.py` 只跑追蹤中的測試檔；未追蹤的要指名。
- Windows 前端的六個測試，都不安裝、不註冊：`D:\src\daohui\test\TestIpcTimeout`、`TestIpcConcurrency`、`TestCrashFilter`、`TestDeadSession`、`TestInstaller`、`TestDeployedEngine` 的 `run.bat`。
- 這台電腦很忙時編譯前端：設 `_CL_=-MP3`，不要用 `start /belownormal /wait` 包起來（12-22 卡在環境設定）。
- 量延遲：`tools/profile_lua.py`（每個 Lua 元件的時間、每鍵完整回收次數、堆積；`--userdb --sessions N` 接近真實伺服器）；`tools/latency.py` 只量 process_key。
- 新版 librime 測試用的 DLL：`D:\.rime-harness\librime-1.19.0\x\dist\lib\rime.dll`（用 `RIME_HARNESS_DLL` 指定）。

## 規則

- 「完成」標明證據等級：［替身］、［CI］、［真實程式：程式、誰、日期］。
- 評估的淨變化少於 6 句就寫「量不出差異」。
