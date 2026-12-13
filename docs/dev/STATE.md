# 現況（2026-12-13 改寫）

這份每次是改寫，不是追加；80 行以內。未結事項在 `OPEN.md`。

## Windows 已部署，持續觀察真實按鍵延遲

- 真實紀錄：伺服器慢速紀錄（`%TEMP%\rime.daohui\DaoHuiServer.slow.log`，只記 100 ms 以上）12-07 一天 524 個鍵，Enter 最多（中位數 156 ms），聲調鍵、空白、標點次之；12-10 有 74 個。
- 原因（替身量到，2026-12-11，`tools/profile_lua.py`）：
  - Windows 的 librime-lua（librime 1.13.1）每銷毀一個 `LuaTranslation` 就做一次**完整** Lua 垃圾回收，要走過整個 Lua 堆積。每個 Lua 翻譯器每查一段就一次：6 個翻譯器＝每鍵 6 次、Enter 約 20 次。多 10 MB 的閒置 table，每鍵從 3.6 ms 變 63 ms。
  - 伺服器同時留著 15–143 個 session（rime 紀錄的 engine 數；12-07 22:36–22:40 Chrome 重連開了 114 個），全在同一個 Lua 堆積裡；12-06 那版又讓每個 session 各有一組 LM 快取。
  - 真的學習資料＋8 個 session：拿掉 6 個 Lua 翻譯器，打字 8.4 → 2.2 ms/鍵、Enter 17.4 → 1.0 ms。
- `rime/` 的主要改動已推送至 `main`，Windows 於 12-13 09:11 重新部署。
  - `lua/asus_translate.lua`：6 個 Lua 翻譯器合成一個，各自的 env／init／fini 照舊，候選照 librime 的 MergedTranslation 方式合併。21 組開發集 40,690 鍵、2,685 次 Enter 裡，從沒有兩個 Lua 翻譯器同時對同一段出字，所以順序不變［替身］。
  - `lua/asus_shared.lua`：LM 快取只留最近寫過快取的 4 個 session；自訂縮寫表全程序共用一份。
  - `lua/asus_symbols.lua`：符號表全程序共用一份（每個 session 初始化留下的堆積 70 → 4 KB）。
  - 結果（替身，同一台電腦，真的學習資料、多開 20 個 session、開發集 5,392 鍵＋230 次 Enter；改之前＝HEAD 的方案與 Lua）：打字平均 44.8 → 5.4 ms、p99 173 → 17 ms；Enter 平均 126 → 9.9 ms、最慢 624 → 38 ms；每鍵完整回收 7.5 → 1.4 次、Enter 22 → 6.3 次；21 個 session 的堆積 7.5 → 3.2 MB。
- 新的檢查：`tests/test_lua_heap.py` 9 項（只有一個 Lua 翻譯器、沒有兩個部分同時出字、每鍵與每次 Enter 的完整回收次數、每個 session 的堆積、session 來去後有沒有還回），兩種模式 9/9（`20261211T073829Z-38f171a-dirty.json`）；`LUA_HEAP_MUTANT=translators|caches|leak|twoparts` 四個故意弄壞的版本各自讓目標檢查失敗（`20261211T073447Z`、`073534Z`、`073606Z`、`073636Z`）。doctor 改報 100 ms 以上的按鍵數（超過 30 個提醒；12-07 那天會是 524）和 session 高峰（超過 80 提醒；12-07 是 143）。
- 審查（四個角度、每項再找人反駁）：沒有會打錯字或當掉的問題；改了它找到的測試漏洞（主 session 的快取被淘汰會蓋掉殘留）、剖析工具的時間歸屬、縮寫表共用、子模組缺欄位時要記錯。
- 全部測試：見下面「驗證到哪一層」。
- 12-13 更新。依標籤跳過沒有候選的翻譯器，一般轉換省略未使用的詞界計算。相同按鍵、相同輸入反覆分段時，第 25 次回退嘗試即停止，保留原先跨輸入的限制。故意加入舊錯誤時，原本第 101 次才停止，曾耗時 2.5 秒。
- 本機 `tools/doctor.py` 已整合 `tools/rsi.py --check` 的慢鍵統計。部署前 24 小時有 43 個慢鍵，最慢 703 ms。沒有總鍵數，不能用慢鍵次數推算比例。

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
| rime-asus-zhuyin（方案、Lua、工具、設定程式、更新資訊） | `D:\Document\輸入法` | `main`（現在在 `fix/userdb-junction`） | 只有語言模型 `model-wanxiang-lts-20261006` |
| daohui-weasel（Windows 前端、安裝檔） | `D:\src\daohui` | `daohui` | v0.17.4.22（2026-11-29，資料來自 `main` 5607637） |
| daohui-squirrel（Mac 前端） | `D:\src\daohui-mac` | `daohui` | v1.1.2.31（2026-12-13，資料來自 `main` 01a106c，搶先版） |

- Windows 前端 a8c1d99 已推送，GitHub Actions 49100968628 的逾時、重連與 800 次並行按鍵測試通過。這次未發行 Windows 安裝檔。
- 三個都是公開的。daohui-squirrel 的 `upstream`（rime/squirrel）禁止推送。每一版 Windows 改了什麼寫在 `D:\src\daohui\DAOHUI.md`。

## 版本與資料

- Windows：librime 1.13.1（和小狼毫 0.17.4 同一個 `rime.dll`，librime-lua 是每次銷毀翻譯就完整回收的舊版）。版本號第 4 位用 `DAOHUI_BUILD` 指定。
- Mac：鼠鬚管 1.1.2，librime 1.16。
- 語言模型：萬象 LTS 2026-10-06 版，410,679,340 bytes。
- 送出後的下一詞：`opencc/asus_next_word`（0.17.4.22 起安裝檔裡有）。

## 開發環境

- Python：`C:\Users\User\anaconda3\python.exe`（3.11）。另有 VS2022 Build Tools、Rust、NSIS、`gh`。
- 測試替身在 `.harness/`（連到 `D:\.rime-harness`）。`tools/run_tests.py` 只跑追蹤中的測試檔；未追蹤的要指名。
- 量延遲：`tools/profile_lua.py`（每個 Lua 元件的時間、每鍵完整回收次數、堆積；`--userdb --sessions N` 接近真實伺服器）；`tools/latency.py` 只量 process_key。

## 驗證到哪一層

- ［真實程式］Windows 部署程式回傳 0，doctor 確認 09:11 部署。實際應用程式內的延遲與候選視窗尚待觀察。
- ［替身］`20261213T111629Z-01a106c.json` 兩種模式 82/82。先顯示按鍵模式下 test_lua_heap 平均每鍵 5.06 ms、Enter 9.09 ms。兩模式的 test_stage9 都通過 13/13。
- ［CI］Mac 1.1.2.31（ddba4b5）建置、部署、打字與發版通過（49104549466）。ZIP、PKG 都通過舊版 Sparkle 公鑰、長度和 SHA-256 驗證。兩條線上更新來源已核對。Mac 全新安裝、重跑與移除通過（49126105437）。尚未在使用者的 Mac 上試打。
- 改之前／之後的對照腳本只在這次對話的暫存資料夾；要重做就用 `tools/profile_lua.py --userdb --sessions 20`，改之前的版本用 `git show HEAD:` 取出方案檔和 `asus_shared.lua`、`asus_symbols.lua` 放進 `profile()` 的 `schema_text`／`extra_files`。
- 先顯示按鍵模式 `su3xx`、Backspace 兩次、Enter 送出「你」［真實程式：記事本，使用者，2026-11-16］；Caps Lock 開著打 `su3cl3` 得到「你好」［真實程式：記事本，使用者，2026-11-28］。

## 已知壞掉的（細節在 OPEN.md）

- 伺服器從不清理閒置的 session（12-07 有 143 個）。
- 中文模式卻把按鍵原樣送出（A5、A7）：都改了，等使用者在 Word、Chrome、Claude 桌面版試。
- 燈亮著時 F4 選單的方向鍵沒反應。
- Mac：組字中 ⌘V 不經過 Rime；A5 的 Caps Lock 症狀可能也有。

## 規則

- 「完成」標明證據等級：［替身］、［CI］、［真實程式：程式、誰、日期］。
- 評估的淨變化少於 6 句就寫「量不出差異」。
