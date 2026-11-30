# 現況（2026-11-29 改寫）

這份每次是改寫，不是追加；80 行以內。未結事項在 `OPEN.md`。

## 進行中：中文模式卻把按鍵原樣送出（OPEN.md 的 A5、A7），等使用者在真的程式裡試

- 症狀：Chrome、Claude 桌面版、Word 打字時整段變英數字或打不出字，指示器顯示「中」，要切輸入法才好。找到三條路，都改了，都還沒在真的程式裡驗證：
  - Caps Lock 燈亮著時 librime 把每個鍵交給程式（`good_old_caps_lock`）。11-27 再發生時，按一下 Caps Lock 就好了［真實程式：使用者，2026-11-27］。`rime/lua/asus_caps.lua` 改成和華碩一樣：Windows 中文模式燈亮著照樣打中文；Caps Lock 鍵只切燈、不切中英，由 `asus_shift` 交給程式。`tests/test_caps_lock.py` 修正前 6/10。11-28 提交前審查（五個角度，每項兩人反駁）沒有發現會當掉或打錯字的問題，改了寫錯的註解與文件，測試補到 24 項：兩種顯示模式 24/24（`20261128T235633Z-fe6b313-dirty.json`）；13 個故意弄壞的版本（`CAPS_LOCK_MUTANT`，`20261128T235709Z` 到 `20261128T235810Z`）都讓目標檢查失敗，24 項每項至少失敗過一次；全部測試 76/76（`20261128T235833Z-fe6b313-dirty.json`，有點名這個檔）［替身］。新開的記事本開著 Caps Lock 打 `su3cl3` 得到「你好」［真實程式：記事本，使用者，2026-11-28］。提交在 `main` b51a514，隨 0.17.4.22 發佈（OPEN.md 的 A8）。
  - 等補按的 Caps Lock 時略過所有按鍵：0.17.4.20 修好（daohui-weasel 04a7bb7）。有了 `asus_caps`，這台電腦的 Caps Lock 不再切中英，不會走到這條路。
  - 一個請求逾時後，那個程式一直把鍵原樣送出（"server late (echo)"）：0.17.4.21 修好（ec5828c）。`test\TestIpcTimeout\run.bat` 修正前 4 項失敗、修正後 24/24［替身］。
- 0.17.4.21 已發佈（2026-11-27）：https://github.com/TimLin-1231/daohui-weasel/releases/tag/v0.17.4.21 。安裝檔 17,700,497 bytes，SHA-256 `58d38f23faf67c21bb064acdfd0362cb2843033eea21e07bda6cffe1bac8d155`，Defender 沒有發現威脅。資料沿用 11-19 的 `data_daohui`（`main` ec4ef06），更新資訊在 `main` fe6b313。這台電腦 11-27 16:48 裝上它，安裝時的部署讓 `asus_caps` 和下一詞一起上線；之後到 11-28 05:36 `frontend.log` 沒有新紀錄，不知道有沒有打字，不算證據。
- 0.17.4.22 已發佈（2026-11-29，Latest）：https://github.com/TimLin-1231/daohui-weasel/releases/tag/v0.17.4.22 。程式 daohui-weasel 4c9df9c（tag 在 e7a0559，只多了 DATA.md），資料 main 5607637（`--check` ok；`--smoke`、`--smoke --no-gram` 都 9/9、沒有名單外的錯誤［替身］），18,499,614 bytes，SHA-256 `a087fb02…dcfa`（全文在 OPEN.md 的 A8）。測試兩種模式 76/76（`20261129T053543Z-5607637-dirty.json`，只有文件沒提交）。`tools/check_release.py` ok，更新資訊在 `main` bca34d4。這台電腦還是 0.17.4.21。
- 下一步（使用者）：
  - 裝上 0.17.4.22（更新通知按「安裝更新」，會跳出 UAC），再重新開機或重開已經開著的程式（它們還載著舊的前端）。
  - A5（`su3cl3`→「你好」11-28 在記事本已確認）：開著 Caps Lock，在 Word、Chrome、Claude 桌面版各試：打 `su3` 後按 Caps Lock 再接著打；組字中按 BackSpace、Enter、方向鍵、Ctrl+V；Shift＋字母；連按兩下 Shift 切英文，打 `ok` 應該是 `OK`。以前程式在組字途中收不到 Caps Lock，現在收得到，這幾個程式還沒看過。
  - 紀錄的正對照：在裝上之後開的記事本打 `su3` 再按 Caps Lock，`frontend.log` 應該多一行「server did not take it while composing」。安裝之後這個檔一行都沒寫過，要先確認它還在寫，「沒有紀錄」才能當證據。
  - 在某個程式的語言列按「重新部署」，接著馬上打字，應該正常（A7）。
  - 結果用［真實程式：程式、誰、日期］寫進這裡和 OPEN.md。

## 這台電腦上正在使用的

- 島輝 Windows 0.17.4.21，裝在 `C:\Program Files\DaoHui\daohui-0.17.4`；伺服器 `DaoHuiServer.exe` 開機自動啟動，一般使用者權限、正常優先權。doctor 0 FAIL（11-29 06:54 使用者重新部署之後；1 項提醒 `WEASEL_TSF_LOG`）。
- 使用者目錄＝這個 repo 的 `rime/`（`HKCU\Software\DaoHui` 的 `RimeUserDir`）。改 `rime/` 等於改正在用的輸入法，下次重新部署就上線。其中 `rime/asus_learn.userdb`、`rime/terra_pinyin.userdb` 是目錄連結，指到 `D:\RimeUserData\`（2026-11-30 搬出：Google Drive 備份 `D:\Document`，讀不到伺服器開著的 LevelDB 檔案，一直重試報錯；搬後 Drive 只剩兩個連結各重試 20 次，和 `.harness` 一樣）。搬移前的複本在 `D:\RimeUserData\_premove-20261130`。拆連結只用 `cmd /c rmdir`。
- 舊小狼毫 0.17.4.0 還裝著、還在輸入法清單裡，`RimeUserDir` 也指向 `rime/`（自動啟動已拿掉）。它的伺服器一啟動就會鎖住詞庫。使用者 11-18 同意移除，等使用者解除安裝。
- 排程：`RimeLearnBackup`（00:30 起每 2 小時，閒置時備份，會停伺服器 1–3 秒；優先權 4）、`DaoHuiSync`（登入後與每天 12:30；優先權 4，11-18 重新登記）。最近一次備份成功：11-30 00:30。
- 同步：`installation.yaml` 的 `sync_dir` 指向 Google Drive 的鏡像資料夾；只有這一台裝置。
- AI 修正（Ctrl+R）的模型在 `%USERPROFILE%\.daohui\ai`。
- 這台電腦的時區是 UTC−6：`.harness/test_runs/` 的檔名是 UTC，`frontend.log`、doctor、檔案時間是當地時間。

## 三個 repo

| repo | 本機 | 分支 | 最新發佈 |
|---|---|---|---|
| rime-asus-zhuyin（方案、Lua、工具、設定程式、更新資訊） | `D:\Document\輸入法` | `main` | 只有語言模型 `model-wanxiang-lts-20261006` |
| daohui-weasel（Windows 前端、安裝檔） | `D:\src\daohui` | `daohui` | v0.17.4.22（2026-11-29，資料來自 `main` 5607637） |
| daohui-squirrel（Mac 前端） | `D:\src\daohui-mac` | `daohui` | v1.1.2.29（2026-11-19，資料來自 `main` ec4ef06） |

- 三個都是公開的。daohui-squirrel 的 `upstream`（rime/squirrel）禁止推送。
- 每一版 Windows 改了什麼，寫在 `D:\src\daohui\DAOHUI.md`。
- `D:\src\weasel` 是舊的小狼毫修補原始碼，不再發佈。
- `git` 刪不掉 `.git\worktrees` 底下的資料夾（Permission denied），PowerShell 的 `Remove-Item` 可以：先拆掉 worktree 裡的 `.harness` 目錄連結再刪。

## 版本與資料

- Windows：librime 1.13.1（和小狼毫 0.17.4 同一個 `rime.dll`）。版本號第 4 位要用 `DAOHUI_BUILD` 指定（commit 數已經比發佈過的小）；exe 的檔案版本一律是 0.17.4.0，實際版本看解除安裝清單。
- Mac：鼠鬚管 1.1.2，librime 1.16；版本號＝`876adeb` 之後的 commit 數。
- 更新資訊在 `update/`：`appcast.xml`（Windows 0.17.4.22）、`appcast-macos-app.xml` 與 `appcast-macos.xml`（Mac 1.1.2.29）。
- 語言模型：萬象 LTS 2026-10-06 版，410,679,340 bytes，從我們自己的 Release 下載並比對 SHA-256。
- 送出後的下一詞（c701e83）：`opencc/asus_next_word` 由 `zh-hant-t-essay-bgw.gram` 的搭配建出（`tools/build_lang_data.py`），用最後一個完整的詞查；評估 `eval_ime.py --sets zh_next`［替身］。11-27 16:48 隨安裝部署上線，還沒在真的程式裡看過。打包程式到 91745ec 才帶上這張表，0.17.4.22 起的安裝檔裡有（0.17.4.21 以前只有舊的 `asus_next`）。

## 開發環境

- Python：`C:\Users\User\anaconda3\python.exe`（3.11）。另有 VS2022 Build Tools、Rust、NSIS、`gh`。
- 發佈前先 `gh auth switch -u TimLin-1231`，`tools/check_release.py` 會確認帳號。
- 測試替身在 `.harness/`（連到 `D:\.rime-harness` 的目錄連結）。大檔案、建置輸出放 `D:\.rime-harness\` 或 `D:\src\`。
- `tools/run_tests.py` 只跑追蹤中的測試檔；未追蹤的要指名才會跑。
- 從 Claude 桌面版啟動的程式寫 `AppData` 會被重新導向到 MSIX 的私有資料夾；測試檔放 `%USERPROFILE%` 底下。

## 驗證到哪一層

- 測試：用 `tools/run_tests.py` 跑，結果檔在 `.harness/test_runs/`；最新一次的檔名寫在提交訊息裡［替身］。
- 評估：44 組的數字和 10 月 31 日的紀錄完全相同［替身，2026-11-15］。
- 組字中 Ctrl+V 貼上、ㄔㄥˊㄕˋ＝程式、清單最後一列的注音［真實程式：使用者，2026-10-31／11-02］。
- 先顯示按鍵模式：`su3xx`、Backspace 兩次、Enter 送出「你」［真實程式：記事本，使用者，2026-11-16］。
- 最新的學習資料備份完好（獨立的 LevelDB 讀取器逐塊驗證，2026-11-15）。
- 這台電腦的使用者目錄就是 `rime/`，Lua 和 OpenCC 表都先從這裡找：在這台電腦的真實程式裡試，驗不到安裝檔帶了什麼。安裝檔只能靠 `--smoke`、空的使用者目錄或另一台電腦。

## 已知壞掉的（細節與負責人在 OPEN.md）

- 中文模式卻把按鍵原樣送出：三條路都改了，等使用者試（見上面「進行中」，OPEN.md 的 A5、A7）。
- 伺服器所有 pipe 執行緒共用一個收發緩衝區：兩個程式的請求剛好同時到時，一個鍵會被吃掉、什麼都沒出現；用戶端等太久放棄後，下一個別的程式的鍵會拿到那份舊回應。已修在 0.17.4.22（2026-11-29 發佈，見上面「進行中」），前端在晚給 edit session 的程式（Word）掉上屏字的那一半也一起修了；測試［替身］，還沒在真的程式裡看過（OPEN.md 的 A8）。
- 先顯示按鍵模式（使用者正在用）：小框顯示舊注音、email 提示不見，已修好並部署，還沒在真的程式裡看過。
- 燈亮著時 F4 選單的方向鍵沒反應（`asus_caps` 管不到選單，要在前端拿掉 Caps 位元）。
- 檢查的漏洞：建安裝檔不看資料完不完整，`--check` 不比對 Lua 開的表（11-28 審查）；daohui-weasel 的 CI 每次都是「已取消」；Mac 的 smoke 不因 librime 錯誤失敗。
- Mac：組字中 ⌘V 不經過 Rime；A5 的 Caps Lock 症狀在鼠鬚管上可能也有（沒驗證）。

## 規則

- 「完成」標明證據等級：［替身］、［CI］、［真實程式：程式、誰、日期］。
- 評估的淨變化少於 6 句就寫「量不出差異」，不拿來當決定的理由。
