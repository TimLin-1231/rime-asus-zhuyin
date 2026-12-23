# 現況（2026-12-23 改寫）

這份每次是改寫，不是追加；80 行以內。未結事項在 `OPEN.md`。

## 這次改了什麼

- **Windows**（0.17.4.23，2026-12-23 發佈；**這台電腦還沒裝**，等使用者按更新；細節在 `D:\src\daohui\DAOHUI.md`「Busy computers, dead clients, other programs' crashes」）：
  - 回應按鍵和畫選字框的執行緒優先權提高（行程本身維持正常優先權）。
  - 慢速紀錄每行多了 CPU 時間和 session 數，分得出「在等處理器」和「在算」。
  - 程式被結束後，它留下的 session 會清掉；還開著的程式不動。
  - 別的程式自己當掉時，不再搶走它的當機處理，也不再留下掛島輝名字的 dump。
- **Mac**（1.1.2.34，2026-12-23 發佈）：
  - 組字中按 ⌘V 先送出正在打的字再貼上。
  - 採用五個上游修正：遠端桌面的假「a」、啟用時讀 Caps Lock 狀態、輸入法被別的程式切走時送出打到一半的字（兩個）、選字框上已經不見的翻頁鈕。
  - CI 的打字測試改成會擋下發佈，而且真的看得到缺表和 Lua 錯誤（以前看不到，見 `librime-gotchas.md`）。
- **工具**：`tools/run_tests.py` 四個檔同時跑（會量時間的最後單獨跑）；`tools/rsi.py` 和 doctor 會說慢鍵主要在等還是在算、連續達標幾天。
- `rime/`（方案、Lua、詞庫）這次沒有動，不用重新部署。

## 按鍵延遲：量到的

- 每天 100 ms 以上的按鍵（`%TEMP%\rime.daohui\DaoHuiServer.slow.log`）：12-13 起 101、84、38、96、29、57、26、12、33、127。結案條件是連續三天 30 個以下，還沒到。
- 12-22：16 個處理器全滿，最多 70 個執行緒在排隊（同時開著好幾個自動化程式和測試）；伺服器 22 小時只用了 159 秒 CPU；不經過 Rime 的 `input_pos` 也要 109–125 ms。所以多半是在等處理器，**但還沒有證實**：優先權實驗裡沒有重現出 100 ms 以上的。裝上 0.17.4.23 後，新的 CPU 時間欄會直接回答。
- 優先權實驗（同一台忙碌的電腦、每次 7 ms 的工作、289 次）：優先權 8：最慢 1 % 25.1 ms、最慢 45.4 ms；10：15.5、17.0；11、12 沒有更好。

## 這台電腦上正在使用的

- 島輝 Windows 0.17.4.22（解除安裝清單），`C:\Program Files\DaoHui\daohui-0.17.4`；伺服器 `DaoHuiServer.exe` 開機自動啟動，一般使用者權限、正常優先權。
- 使用者目錄＝這個 repo 的 `rime/`（`HKCU\Software\DaoHui` 的 `RimeUserDir`）。改 `rime/` 等於改正在用的輸入法，下次重新部署就上線。`rime/asus_learn.userdb`、`rime/terra_pinyin.userdb` 是目錄連結，指到 `D:\RimeUserData\`（2026-11-30 搬出 Google Drive 備份範圍）。拆連結只用 `cmd /c rmdir`。
- 使用者用「先顯示按鍵」模式（`rime/asus_zhuyin.custom.yaml` 的 `asus_lang/raw_keys: true`）；測試替身預設不帶這個檔，`--both` 或 `RIME_TEST_RAW_KEYS=1` 才加上。
- 舊小狼毫 0.17.4.0 還裝著、還在輸入法清單裡（使用者 11-18 同意移除，等使用者解除安裝）。
- 排程：`RimeLearnBackup`（00:30 起每 2 小時，閒置時備份，會停伺服器 1–3 秒；優先權 4）、`DaoHuiSync`（登入後與每天 12:30；優先權 4）。備份在 `backups/learn/<日期-時間>/`，`tools/profile_lua.py --userdb` 拿最新一份當學習資料。
- 同步：`installation.yaml` 的 `sync_dir` 指向 Google Drive；伺服器紀錄說同步資料夾不存在（設定程式要建）。
- 這台電腦的時區是 UTC−6：`.harness/test_runs/` 的檔名是 UTC，紀錄和 doctor 是當地時間。

## 三個 repo

| repo | 本機 | 分支 | 最新發佈 |
|---|---|---|---|
| rime-asus-zhuyin（方案、Lua、工具、設定程式、更新資訊） | `D:\Document\輸入法` | `main` | 只有語言模型 `model-wanxiang-lts-20261006` |
| daohui-weasel（Windows 前端、安裝檔） | `D:\src\daohui` | `daohui` | v0.17.4.23（2026-12-23，資料來自 `main` 8a5abd1） |
| daohui-squirrel（Mac 前端） | `D:\src\daohui-mac` | `daohui` | v1.1.2.34（2026-12-23，資料和 1.1.2.31 相同，來自 `main` 01a106c，搶先版） |

- 三個都是公開的。daohui-squirrel 的 `upstream`（rime/squirrel）禁止推送。每一版 Windows 改了什麼寫在 `D:\src\daohui\DAOHUI.md`，Mac 的在 `D:\src\daohui-mac\DAOHUI.md`。

## 版本與資料

- Windows：librime 1.13.1（和小狼毫 0.17.4 同一個 `rime.dll`，librime-lua 是每次銷毀翻譯就完整回收的舊版）。版本號第 4 位用 `DAOHUI_BUILD` 指定。
- Mac：鼠鬚管 1.1.2，librime 1.16。
- 語言模型：萬象 LTS 2026-10-06 版，410,679,340 bytes。
- 送出後的下一詞：`opencc/asus_next_word`（0.17.4.22 起安裝檔裡有）。

## 開發環境

- Python：`C:\Users\User\anaconda3\python.exe`（3.11）。另有 VS2022 Build Tools、Rust、NSIS、`gh`。
- 測試替身在 `.harness/`（連到 `D:\.rime-harness`）。`tools/run_tests.py` 只跑追蹤中的測試檔；未追蹤的要指名。
- Windows 前端的三個測試，都不安裝、不註冊：`D:\src\daohui\test\TestIpcTimeout`、`TestIpcConcurrency`、`TestCrashFilter` 的 `run.bat`。
- 這台電腦很忙時編譯前端：設 `_CL_=-MP3`，不要用 `start /belownormal /wait` 包起來（12-22 卡在環境設定）。
- 量延遲：`tools/profile_lua.py`（每個 Lua 元件的時間、每鍵完整回收次數、堆積；`--userdb --sessions N` 接近真實伺服器）；`tools/latency.py` 只量 process_key。
- 新版 librime 測試用的 DLL：`D:\.rime-harness\librime-1.19.0\x\dist\lib\rime.dll`（用 `RIME_HARNESS_DLL` 指定）。

## 驗證到哪一層

- ［替身］整套測試兩種模式 82 項全部通過，但不是同一次跑完：電腦記憶體不足，12-23 那輪跑到 68 項被系統停掉，剩下的在後面的提交上補跑（提交之間只差測試和 `tools/run_tests.py`，`rime/` 沒有動）。結果檔：`20261223T053506Z-884213f.json`（67 項通過，`test_backup` 一般模式超時）、`20261223T060345Z-45c1e8f.json`（`test_backup`、`test_tab`、`test_stage1`）、`20261223T062112Z-5bdf599.json`（`test_raw_keys`、`test_stage6`、`test_stage14`）、`20261223T063914Z-8a5abd1.json`（`test_lua_heap`、`test_stage9`）。
- 補跑時發現兩個計時檢查量錯東西，已修，並用故意弄壞的版本證明會失敗：`test_stage14`（`STAGE14_MUTANT=slower`）、`test_stage9`（`STAGE9_MUTANT=late`；它一直把測試自己載入對照表的 2 秒算進去，輸入法只用 0.3 秒）。
- ［替身］Windows 前端 0.17.4.23：`TestIpcTimeout`、`TestIpcConcurrency`（GitHub 51256044504 也通過［CI］）、`TestCrashFilter`、`TestDeadSession`（真的 `rime.dll`）。資料包 `--check`、`--smoke` 9/9。安裝檔拆開逐檔比對相同，Defender 沒有發現威脅。**還沒有在真的程式裡用過。**
- ［CI］Mac 1.1.2.34：編譯、部署、打字通過，拿掉一張詞表會失敗（51256373689）。⌘V 和五個上游修正只有編譯過，**還沒有在真的 Mac 上試過**。

## 已知壞掉的（細節在 OPEN.md）

- 中文模式卻把按鍵原樣送出（A5、A7）：都改了，等使用者在 Word、Chrome、Claude 桌面版試。
- 燈亮著時 F4 選單的方向鍵沒反應。
- Mac：A5 的 Caps Lock 症狀可能也有。

## 規則

- 「完成」標明證據等級：［替身］、［CI］、［真實程式：程式、誰、日期］。
- 評估的淨變化少於 6 句就寫「量不出差異」。
