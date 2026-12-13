# 未結事項

一列一件事。結案就刪掉那一列（不要劃掉、不要寫「已完成」）；做到一半就改寫那一列。「負責」是誰要動手：使用者、Claude，或兩者（Claude 做、使用者同意或試用）。「步驟」指 `docs/process-audit-2026-11-16.md` 第五節的編號。

最後整理：2026-11-18（2026-11-16 每一列都對照過 repo 或這台電腦）。

## 輸入法本身

| 日期 | 事項 | 負責 | 怎樣算結案 |
|---|---|---|---|
| 2026-12-11 | 卡頓（每鍵 100–400 ms，12-07 一天 524 個）：Windows 的 librime-lua（librime 1.13.1）每個 Lua 翻譯器每鍵做一次**完整** Lua 垃圾回收（`~LuaTranslation`），要走過整個 Lua 堆積，而伺服器同時留著 15–143 個 session（12-06 起每個 session 還各有一組 LM 快取）。已改 `rime/`（已提交，12-13 09:11 重新部署，部署前 24 小時 43 個慢鍵）：6 個 Lua 翻譯器合成 `lua/asus_translate.lua`（每鍵 6 → 1 次、Enter 約 20 → 6 次）；LM 快取只留最近用過的 4 個 session、縮寫表共用（`asus_shared.lua`）；符號表共用（`asus_symbols.lua`）。替身量到（同一台電腦、真的學習資料、多開 20 個 session、開發集）：打字平均 44.8 → 5.4 ms、p99 173 → 17 ms，Enter 平均 126 → 9.9 ms、最慢 624 → 38 ms。21 組開發集 40,690 鍵裡從沒有兩個 Lua 翻譯器同時對一段出字，所以候選順序不變［替身］。`tests/test_lua_heap.py` 守住（四個故意弄壞的版本都會讓它失敗）；doctor 改報 100 ms 以上的按鍵數和 session 高峰 | 使用者 | 重新部署後連續三天，doctor 的「伺服器慢速紀錄」100 ms 以上的按鍵每天 30 個以下［真實程式］ |
| 2026-12-11 | 伺服器從不清理閒置 session：程式結束或 Chrome 各程序沒關 session 時就一直留到 00:30 重啟（12-07 22:36–22:40 Chrome 重連開了 114 個，`frontend.log` 的「echo failed: reconnecting」）。合併翻譯器後每個閒置 session 只佔約 4–20 KB 堆積，已不急；要清的話在 `D:\src\daohui` 伺服器端清掉閒置很久（例如 1 小時）的 session，前端會在下次 echo 失敗時重連（但那個程式手動切的中英狀態會回到預設：品味問題） | Claude＋使用者 | 使用者決定要不要清；要的話發佈並在 doctor 看到高峰下降 |
| 2026-12-11 | 換新版 librime-lua（上游 ec52e48：`~LuaTranslation` 每 256 次才完整回收一次，其餘 `gc_step(32)`）。12-11 查過也量過［替身：這台電腦、使用者最新的學習資料備份、多開 20 個 session、開發集 200 句 5041 鍵＋200 次 Enter，`tools/profile_lua.py`；用 `RIME_HARNESS_DLL` 換 DLL］。①**哪一版有**：Windows 的 1.13.1、Mac 的 1.16.0（`action-install.sh`）都沒有。1.17.0 有 ec52e48 卻沒有 3d54eac（2026-10，關閉 Lua 時不回收），上游用 1.17.0 重現行程結束時 `lua_close` 活鎖：伺服器 00:30 備份重啟會停不下來，不能用。1.18.0（11-25）和 nightly 7dc0efb（12-10）都有（`.7z` 裡的 `version-info.txt` 記著外掛的 commit）。②**1.18.0 不能用**：學習之後使用者詞典變慢（librime #1196 的記憶體快取）：原廠注音方案每句都送出時每鍵平均 0.72 → 6.24 ms（不送出 0.53 → 0.63）；島輝打字 5.1 → 7.0 ms、50 ms 以上的鍵 0 → 38。12-10 的 master 已修好（nightly 原廠方案 0.71 ms），還沒有正式版。③**nightly**：打字 5.1 → 3.3 ms、Enter 8.8 → 2.0 ms、每鍵回收週期 1.33 → 0.01；但垃圾會累積（完整回收後的堆積 7–16 MB，原本 2–3.6 MB），偶爾那一次完整回收讓 50 ms 以上的鍵 0 → 11。generational 更差（23）；`collectgarbage("incremental", 100, 400)` 慢到 20 分鐘跑不完。**送出時在 Lua 裡 `collectgarbage()` 一次最好**：打字 2.6 ms、p99 15.1 → 9.3 ms、20 ms 以上 12 → 6，Enter 13.2 ms（沒有 50 ms 以上的）。nightly 每種設定都有一個約 100–112 ms 的鍵，1.13.1 沒有，原因還沒查。④**換版要動的**：DaoHuiServer／DaoHuiDeployer 只從 rime.dll 匯入 `rime_get_api`；`RimeTraits` 沒變，`RimeApi` 只往後加。換 `D:\src\daohui\output\rime.dll`（`rime-<版本>-Windows-msvc-x64.7z` 的 `dist\lib\rime.dll`，只依賴 KERNEL32、USER32，三個外掛都編在裡面），刪掉 `lib64\rime.lib` 讓 `build_daohui.bat` 重產，`include/`（1.17.0）可以不動，改 `build_daohui.bat`、`DAOHUI.md` 寫的版本。紀錄格式和檔名換了（`librime-gotchas.md`）：`tools/doctor.py` 的 session 高峰（檔名、`engine.cc:72`、時間欄）、Mac 的 `package/smoke_daohui_rime` 要改，約 20 個測試自己用 `line.startswith("E")` 找 Lua 錯誤（test_caps_lock、test_stage1 等），新格式下等於沒檢查，要改用 `rime_harness.ERROR_LINE`；替身、`run_tests.py`、`test_infra`、`test_stage9`、`eval_ime` 的紀錄檢查 12-11 已改成兩種都認（nightly 下 test_stage9 故意觸發的 2 行錯誤照樣抓到）。**librime 2bae6b5（1.18.0 起）每次重寫 `installation.yaml` 都寫入 `sync_dir`，沒設時寫 `<使用者資料夾>\sync`**：`asus_sync.lua` 會以為使用者設了同步、開始記墓碑（nightly 下 `test_sync.py` 兩種模式各 44/45 就是這項），要把這個預設值當成沒設。`tests/test_lua_heap.py` 的每鍵回收上限在新版一定過，要改看慢鍵數（nightly 先顯示按鍵模式下每個 session 的堆積 105 KB > 80 KB 失敗，因為回收得晚）。Lua 在新版時送出就回收一次；新版有 `rime_api.get_time_ms`（librime-lua 701cb4e），可以結掉 2026-10-25 那一列。Mac 換同一版。`run_tests.py --both`：1.13.1 80/80（`20261211T092123Z-12c5d04-dirty.json`），nightly 77/80（`20261211T091028Z-12c5d04-dirty.json`，就是上面 test_sync ×2、test_lua_heap ×1）；`eval_ime.py --sets dev` 兩版都是 98/100、字 974/976（評估不帶學習資料）［替身］ | Claude＋使用者 | 上游出了含 12-10 使用者詞典修正的正式版（1.18.1 或 1.19）後，用 `RIME_HARNESS_DLL` 重跑：原廠方案每句送出平均 ≤ 1 ms、`profile_lua.py --userdb --sessions 20 --limit 200` 50 ms 以上的鍵不多於 1.13.1、`run_tests.py --both` 全過、`eval_ime.py` 開發集分數不降；使用者同意後發佈，doctor 連續三天 100 ms 以上的按鍵 ≤ 30［真實程式］ |
| 2026-11-16 | A3：伺服器啟動時自己設定三種優先權（0.17.4.18，2026-11-19 發佈）；`DaoHuiSync` 排程已改 4，這台電腦的排程 11-18 已重新登記（doctor OK） | Claude＋使用者 | 新版裝上後連續三天 00:30 之後 doctor 都 OK |
| 2026-11-16 | A5：中文模式卻把按鍵原樣交給程式（整段英數字或打不出字，指示器「中」，切輸入法才好；使用者 11-26：Chrome、Claude 桌面版、Word，「這幾天內」還有）。11-19 到 11-26 的 `frontend.log` 只有 1 次逾時，所以走的是當時不寫紀錄的路。0.17.4.20（2026-11-26 發佈；這台電腦 11-27 16:48 裝上包含它的 0.17.4.21，16:48 以前開著的程式要重開才有）修好程式碼證明會卡住的 Caps Lock 計數（以前會讓整個程式的鍵都原樣送出），並把其餘不寫紀錄的路（鍵盤被停用、Rime 在中文模式不收鍵、啟用失敗、輸入法被停用時按著的鍵、組字結束不了）都寫進 `frontend.log`。11-27 00:05 又發生（Claude 桌面版、Word，還是 0.17.4.19）：在那個程式按一下 Caps Lock 就好，之後燈是滅的［真實程式：使用者，2026-11-27］。從程式碼看，表示按之前 Caps Lock 燈是亮的：`good_old_caps_lock: true` 時 librime 把每個帶 Caps 的鍵都交給程式（`ascii_composer.cc:151-163`），Rime 仍是中文、指示器「中」。燈是全域的，所以在任何一個程式誤觸 Caps（就在左 Shift 上面）都會讓其他程式一起這樣。華碩在 Caps Lock 開著時照樣打中文［真實程式：使用者，2026-11-27］，所以 11-27 在 `rime/` 加了 `lua/asus_caps.lua`（Windows、中文模式：帶 Caps 的鍵當成燈滅時的樣子重送；Caps Lock 鍵只切燈，不切中英，由 `asus_shift` 交給程式），11-27 16:48 隨 0.17.4.21 的安裝部署在這台電腦上線（doctor），提交在 main b51a514，隨 0.17.4.22（2026-11-29）發佈。`tests/test_caps_lock.py` 修正前 6/10；提交前審查後補到 24 項，兩種顯示模式 24/24（`20261128T235633Z-fe6b313-dirty.json`），13 個故意弄壞的版本（`CAPS_LOCK_MUTANT`）都讓目標檢查失敗（`20261128T235709Z` 到 `20261128T235810Z`）［替身］。在新開的記事本開著 Caps Lock 打 `su3cl3` 得到「你好」［真實程式：記事本，使用者，2026-11-28］。組字中按 Caps Lock，前端（0.17.4.18 起，包括這台電腦的 0.17.4.21）會在 `frontend.log` 寫一行「server did not take it while composing」：這是 `asus_caps` 把 Caps Lock 交給程式的結果，不能拿來判斷程式載的是哪一版前端。燈亮著時 F4 選單的方向鍵見下一列 | 使用者 | 開著 Caps Lock 連按兩下 Shift 切英文，打出大寫［真實程式］（`su3cl3` 那一半 11-28 已確認）；到 12-12 都沒再發生整段英數字 |
| 2026-11-28 | 燈亮著時 F4／Control+grave 方案選單的方向鍵沒反應：librime 的 switcher 排在所有方案處理器前面，`asus_caps` 重送的鍵開得了選單，之後的方向鍵帶著 Lock 位元，選單不認；數字、空白、Enter、Esc 可以用。要在 Windows 前端送出前拿掉 Lock 位元（順便改 `WeaselTSF/KeyEventSink.cpp:13-26` 已經過時的 Caps Lock 註解：用這份資料時，補按 Caps Lock 那段走不到） | Claude＋使用者 | 開著 Caps Lock 按 F4，方向鍵能移動選項［真實程式］；或使用者說不用修 |
| 2026-11-28 | 英文模式開著組字（`asus_english/compose` 或 `asus_en_compose`，這台電腦沒開）時燈亮著：Down、Tab、空白和清單的鍵帶著 Lock 位元，`asus_english.lua` 只認不帶修飾鍵的（:339、:363、:378、:381），所以先送出打的字、再把鍵交給程式（Down 移游標而不是開清單，空白不做自動修正）。改動前就這樣；`asus_caps` 刻意不動英文模式 | Claude | 決定燈亮時這些鍵要不要和燈滅時一樣；要的話修好並有測試 |
| 2026-11-27 | A7：一個請求逾時後，那個程式之後的鍵一直原樣送出，切輸入法才好（99ae892、04a7bb7 都一樣）。逾時會關掉 pipe（`include/PipeChannel.h:20-24`），之後 `ClientImpl::Echo` 因為 `_Active()` 為假，直接回 false、不送請求，`timed_out` 停在上一次的 true；`_EnsureServerConnected` 把它當成「伺服器慢」，放行而不重連，也沒有東西會把它恢復。11-27 08:28:23 在 Claude 的語言列按「重新部署」，那個 TrayCommand 200 ms 沒回應，之後 80 秒 101 個鍵都記成「server late (echo)」［真實程式：Claude.exe，使用者，2026-11-27］。電腦很忙時，任何一個請求逾時都會這樣。**已修，0.17.4.21 已發佈（2026-11-27，daohui-weasel ec5828c），這台電腦 11-27 16:48 裝上；16:48 以前開著的程式還載著舊前端，要重開**：沒送出的請求依「還在不在暫停期間」設定 `timed_out`，暫停過了就重連並沿用原本的 session；重連時伺服器又慢就保留 session 下次再試，也不算進「重啟伺服器」的次數；伺服器收到語言列命令先回覆再執行（客戶端放棄了照樣執行）。`test\TestIpcTimeout\run.bat`（假伺服器＋真伺服器的派送，各用自己的 pipe）修正前 4 項失敗、修正後 24/24；拿掉保留 session、先回覆、放棄後照樣執行這三部分，各自的檢查都會失敗（舊伺服器回覆 500 ms 的命令要 203 ms，和真實紀錄一樣）［替身］ | 使用者 | 裝上 0.17.4.21、重開程式後，在某個程式的語言列按「重新部署」，接著馬上打字正常；之後 `frontend.log` 不再出現連續的「server late (echo)」［真實程式］ |
| 2026-11-26 | Ctrl+Space 在這台電腦是 Windows 繁中「輸入法／非輸入法切換」的系統快速鍵（`HKCU\Control Panel\Input Method\Hot Keys\00000070`），島輝說明裡也拿它切中英：可能是兩邊各處理一次，或被 Windows 切到別的輸入法（從程式碼看不出來）。0.17.4.20 的「text service deactivated」紀錄會記下當時按著的鍵 | 使用者 | 在記事本打 `su3` 不送出、按 Ctrl+Space，回報發生什麼；再決定要不要請使用者關掉那個系統快速鍵 |
| 2026-11-26 | A8：伺服器所有 pipe 執行緒共用一個收發緩衝區、接收在鎖外。**已修，0.17.4.22 已發佈（2026-11-29，Latest）**：https://github.com/TimLin-1231/daohui-weasel/releases/tag/v0.17.4.22 （tag 在 e7a0559：程式碼是 4c9df9c，e7a0559 只多了 DATA.md）；`daohui-0.17.4.22-installer.exe` 18,499,614 bytes，SHA-256 `a087fb0250fda00c5d886fe4bd2cd0cb74ab507c755d710270b6f3f54a69dcfa`，`DaoHui-Setup.exe` 同一份；Defender 沒有發現威脅；11-28 23:06 建，23:50 在兩個 repo 都乾淨時重建，位元組相同。`tools/check_release.py` ok，`releases/latest/download/DaoHui-Setup.exe` 最後 200、大小相同；更新資訊在 main bca34d4，線上的 `appcast.xml` 最上面是 0.17.4.22。資料是 main 5607637 打包的（Caps Lock 修正 b51a514＋打包程式補上下一詞表 91745ec＋授權說明附 LGPL-3.0 全文 5607637）：`package_daohui_data.py` 50 個檔、`--check` ok，`--smoke` 9/9、0 行錯誤［替身］；安裝檔解開後 `FILES.txt` 的 50 個檔都和 `data_daohui` 相同；安裝檔裡有 `lua\asus_caps.lua`、新版 `asus_shift.lua`（`require("asus_caps")`）和 `opencc\asus_next_word.*`。測試重現了四種：處理某個鍵時別的程式的請求到了，那個鍵的回應沒有內容（吃掉、什麼都沒出現）；新 session 等鎖時程式名稱被蓋掉（`app_options` 失效）；用戶端等太久放棄後，**下一個別的程式的鍵拿到那份舊回應**（別人的上屏字）；四個程式同時打字、不人為卡住，800 個鍵有 9 個沒拿到自己的回應。改成每條 pipe 有自己的緩衝區（`PipeConnection`），線上格式不變。用戶端那一項推測的機制也是真的：程式晚一點才給 edit session（`TF_S_ASYNC`，上游 #1155 的 Word 365）時，按鍵放開、游標位置、焦點改變的請求先送出，那個鍵的上屏字就不見；改成要求 session 時就複製回應。Chromium（Claude.exe、Chrome）沒被鎖時立刻給 session，不受影響。`test\TestIpcConcurrency\run.bat` 修正前 6 項失敗、修正後全過，0.17.4.19／.20 的用戶端原始碼配新伺服器也全過；`--read-late`（舊讀法）前端 3 項失敗；`TestIpcTimeout` 24/24［替身］。前端那一半只在建置裡編譯過 | 使用者 | 裝上 0.17.4.22（更新通知按「安裝更新」，會跳出 UAC）並重開程式；解除安裝清單的版本是 0.17.4.22；之後在 Claude 與 Word 打字送出都正常，`frontend.log` 沒有新的「server late」［真實程式］ |
| 2026-11-16 | 先顯示按鍵模式的兩個修正還沒在真的程式裡看過（程式已修、有測試［替身］）：小框保留的字顯示舊注音（ㄌㄌ）、打 email 開頭時小框沒有「⇥地址」提示。（Backspace 兩次後 Enter 送出「你」已確認［真實程式：記事本，使用者，2026-11-16］） | 使用者 | 記事本打 `su3xx`、Backspace 兩次，小框是「你　su3」；打存過的 email 前三個字看得到提示［真實程式］ |
| 2026-11-16 | 7 個測試檔整檔固定在一般模式（en_short、numbers、stage1、stage12、stage2、stage3、stage5 主工作階段），因為各有 1 到 3 項只在一般模式成立；其他檢查因此沒有在先顯示按鍵模式（使用者實際用的）跑 | Claude | 只把那幾項放到固定一般模式的第二個工作階段，其餘檢查在 `--both` 兩種模式都跑 |
| 2026-11-16 | 先顯示按鍵模式下「謝謝」＋`sup` 行內顯示並送出「謝謝您」，其他沒打完的音節都顯示並送出按鍵（可能是錯字更正，還沒判斷） | Claude | 判斷是不是要的行為，並有測試 |
| 2026-11-19 | 安裝檔（自動更新也是）的部署程式（`DaoHuiDeployer.exe /deploy`）以系統管理員權限執行，寫進使用者資料夾的檔案由系統管理員程式建立。伺服器的同一個問題已在 0.17.4.19 修好（改經 `explorer.exe` 啟動；裝完 doctor：一般使用者，父程式 explorer.exe［真實程式：這台電腦，Claude，2026-11-19］） | Claude | 部署程式以使用者身分執行（或證明系統管理員建立的檔案不會造成問題），新版發佈 |
| 2026-10-25 | Windows：伺服器連續跑 24.86 天後 `os.clock()` 固定是 -1。`asus_clock.lua` 已改成改用 `os.time()`，不會再每兩下 Shift／Tab 都算連按［替身］，但那之後連按改用整秒計時，偶爾按兩下不會切換 | Claude＋使用者 | 島輝 Windows 的 librime-lua 提供 `rime_api.get_time_ms`（`D:\src\daohui`，要重新編譯發佈） |
| 2026-10-30 | 一般使用者的使用者目錄在 `%APPDATA%`：伺服器若由 MSIX 包裝的程式啟動，會被重新導向到另一個資料夾 | Claude | 有重現步驟和修正，或證明前端不會從包裝程式裡啟動伺服器 |
| 2026-11-02 | Mac：組字中按 ⌘V 不經過 Rime（`SquirrelInputController.swift` 略過 Command） | Claude | 修好並發佈；使用者在 Mac 上組字中貼上［真實程式］ |
| 2026-11-28 | Mac：A5 的成因在鼠鬚管上可能一樣（審查讀 squirrel 1.1.2 `SquirrelInputController.swift`：每個程式一個 session，Caps Lock 在 flagsChanged 送出、Lock 位元和 Weasel 一樣翻轉）。在 A 程式按 Caps Lock，A 切英文、燈亮；B 程式還是中文，`good_old_caps_lock` 拒收帶 Lock 的鍵，打出原樣的大寫，指示器卻是中文。`asus_caps` 只在 Windows 生效，「Mac 不需要」沒有驗證過 | Claude＋使用者 | 在真的 Mac 上試：A 程式按 Caps Lock，切到 B 程式打注音，回報結果；再決定 Mac 要不要也用 `asus_caps` |

## 還沒在真的程式裡試過的功能

| 日期 | 事項 | 負責 | 怎樣算結案 |
|---|---|---|---|
| 2026-11-18 | 先顯示按鍵模式下，自訂縮寫（ㄉㄓ 這種沒有聲調鍵的也一樣）排第一、行內顯示並由 Enter 送出展開的內容（使用者 11-18 的決定；`test_stage2.py` 第二個工作階段［替身］） | 使用者 | 重新部署後在記事本打一個自己的縮寫，看到展開的內容並用 Enter 送出［真實程式］ |
| 2026-11-26 | 送出後的下一詞改查 `opencc/asus_next_word`（essay 語言模型的搭配，`tools/build_lang_data.py`），只用最後一個完整的詞：`eval_ime.py` zh_next 開發 Next1 1→22、Next3 3→44（/409），保留 3→19、7→32（/431）［替身］。11-28 起套件帶這張表（main 91745ec：`--check` ok，`--smoke` 0 行錯誤［替身］），0.17.4.22 安裝檔裡的和這台電腦 `rime/opencc` 的逐位元組相同；打包的電腦 `rime/` 裡要有 `zh-hant-t-essay-bgw.gram`，沒有就會停下來。這台電腦的使用者目錄就是 `rime/`，在這裡試只能驗功能，驗不到安裝檔 | 使用者 | 重新部署後在記事本送出「今天」，選字框出現下一個詞的提示，Tab 接受第一個［真實程式］ |
| 2026-11-26 | Windows 0.17.4.20（2026-11-26 發佈；這台電腦 11-27 16:48 裝上包含它的 0.17.4.21）：伺服器在沒人打字時先建一個暖機 session（替身量到：librime 啟動後第一個 session 0.94–1.0 s，之後 5 ms［替身］）；session 編號維護後不再重複。Caps Lock 只略過注入的那一下：有了 `asus_caps`，這台電腦的 Caps Lock 不再切中英，不用試 | Claude＋使用者 | 備份重啟或同步之後，`DaoHuiServer.slow.log` 不再出現 1 秒以上的 start_session；rime 紀錄有「Warm-up session」［真實程式］ |
| 2026-12-13 | Mac 1.1.2.31（CI 在 GitHub 的 Mac 上部署並打字通過［CI］）：在真的 Mac 上更新、確認輸入法清單裡的島輝能打字 | 使用者 | 使用者在 Mac 上更新並打一段字［真實程式］ |
| 2026-10-17 | Chrome、Claude 桌面版：按 Enter 偶爾丟掉打好的字（v3 前端修正之後沒有回報結果） | 使用者 | 使用者在這兩個程式各打一段後說有沒有再發生 |
| 2026-10-11 | 切換視窗保留沒送出的字：Word、瀏覽器、VS Code 沒試過 | 使用者 | 三個程式各試一次 |
| 2026-10-31 | 卡頓修正只在檔案總管量過，Chrome 沒有涵蓋 | Claude＋使用者 | 在 Chrome 量過，或使用者回報 Chrome 不再卡 |
| 2026-10-25 | Windows 上沒有實機紀錄的功能：英文空白鍵自動修正的「待定」顯示、Tab 切換、Shift+BackSpace 忘記、半形標點、送出後的前文、Ctrl+R 兩輪修正 | 使用者 | 每一項有一次［真實程式］紀錄寫進 `STATE.md` |
| 2026-10-27 | Mac：App 內更新後不用登出就能用；搬到 `~/Library/Input Methods` 之後第一次安靜更新；AI 模型下載與 Metal 的速度；Ctrl＋標點 | 使用者 | 使用者在 Mac 上各試一次並回報 |
| 2026-10-27 | 兩台裝置之間的同步從來沒有實際發生過（`sync.log`：其他裝置來的 0 個） | 使用者 | Mac 設好同步資料夾後，兩邊的 `sync.log` 都有「其他裝置來的」大於 0 |

## 流程與工具（審查第五節）

| 日期 | 事項 | 負責 | 怎樣算結案 |
|---|---|---|---|
| 2026-11-16 | B5 剩下的：使用者出一組新的保留集（不進 repo），現有保留集降為第二組開發集；`eval_flicker`、`eval_edit`、`eval_learn` 也要登記保留組 | Claude＋使用者 | 新保留集存在 repo 外；三個工具跑保留組時要求 `--heldout` |
| 2026-11-16 | daohui-weasel 的 CI 每次都是「已取消」：要嘛真的跑、要嘛刪掉（B9 後半） | Claude＋使用者 | CI 最近一次不是「已取消」，或工作流程已刪除 |
| 2026-11-16 | 島輝設定程式還不會顯示 `LAST_BACKUP_FAILED.txt`（`tools/doctor.py` 已經會報 FAIL） | Claude | 有失敗標記時，設定程式顯示提示 |
| 2026-11-30 | 設定程式的學習資料頁、備份、還原認得連到別處的 userdb（分支 `fix/userdb-junction`，`cargo test` 66 過、2 略過，`test_backup.py` 44/44（`20261130T170607Z-799aefc-dirty.json`）［替身］；新程式讀這台電腦的 `rime/`（`userdata_on_this_computer`，唯讀）列出連到 `D:\RimeUserData` 的 asus_learn、terra_pinyin）；這台電腦裝的 0.17.4.21 還看不到這兩個詞庫，它的還原會把連結換成真的資料夾 | Claude＋使用者 | 隨下一版發佈；裝上後學習資料頁列出 asus_learn 和 terra_pinyin［真實程式］ |
| 2026-11-16 | B2 的其餘部分：舊日記搬到 `docs/dev/history-2026-10.md`，記憶資料夾只留索引 | Claude | 記憶資料夾只剩索引和偏好檔 |
| 2026-11-16 | 還有錯的文件：`D:\src\daohui-mac\DAOHUI.md` 的「nothing was built here」 | Claude | 那一處改過並提交到 daohui-squirrel |
| 2026-11-15 | 伺服器每次啟動都刪掉舊紀錄，幾天前的 Lua 錯誤查不到。0.17.4.20（2026-11-26 發佈）改成保留 7 天（`CleanOldLogs` 看最後修改時間）。這台電腦 11-27 16:48 裝上 0.17.4.21；11-28 00:30 備份重啟後，11-27 的紀錄都還在 | Claude | 裝上兩天後（11-29 之後），`%TEMP%\rime.daohui` 裡還有前一天的 `rime.daohui.*.log` |
| 2026-11-15 | 工作排程器的歷程記錄是關的；兩個排程都在 12:30 | 使用者同意 | 歷程記錄打開；其中一個排程移開 12:30 |
| 2026-11-28 | 套件守不住漏表或空表（11-28 唯讀審查）。①建安裝檔不看資料完不完整：`install.nsi:293-298` 用萬用字元收 `data_daohui`，`build_daohui.bat` 也不先看檢查結果；打包程式一開始就清空輸出（`package_daohui_data.py:334`），所以中途停下或 `--check` 失敗的資料照樣會包進安裝檔，沒有 `.gram` 時還會先刪掉上一份好的資料。②Lua 開的 OpenCC 表和 `CC_NAMES` 是兩份手寫清單，沒有檢查互相比對；漏表（c701e83 到 91745ec 就是）只有 `--smoke` 的 librime 紀錄抓得到。③空的 `asus_next_word` 表照樣通過打包、`--check`、`--smoke` | Claude | 建安裝檔前確認資料來自一次完整、`--check` 通過的打包；`--check` 靜態比對 Lua 開的表和套件，表是空的就失敗；兩項新檢查用 91745ec 之前的清單、空表各證明一次會失敗 |
| 2026-11-28 | Mac 的 `D:\src\daohui-mac\package\smoke_daohui_rime` 只印出 librime 的 ERROR（第 77-79、98-100 行），只有含 `asus_fix` 的錯誤才算失敗（第 161 行）；Windows 的 `--smoke` 遇到名單外的錯誤就失敗。Mac 漏表、或 ocd2 在 librime 1.16 上讀不進來時，CI 還是綠的 | Claude | Mac smoke 遇到名單外的 ERROR 就失敗，並在故意拿掉一張表時證明會失敗［CI］ |

## 清理（都要使用者同意）

| 日期 | 事項 | 負責 | 怎樣算結案 |
|---|---|---|---|
| 2026-10-26 | 舊小狼毫還在輸入法清單裡（它的伺服器 11-03 到 11-12 鎖住詞庫，備份失敗 104 次）。測試替身已經先用島輝的 `rime.dll`；使用者 11-18 同意移除，步驟給了使用者（解除安裝要 UAC） | 使用者 | doctor 的「只有一個 Rime 伺服器」一直是 OK；輸入法清單裡沒有小狼毫 |
| 2026-10-17 | 使用者環境變數 `WEASEL_TSF_LOG` 還設著；`System32`、`SysWOW64` 還有 8 個 `weasel.dll.orig-*`（要系統管理員權限，指令給了使用者） | 使用者 | doctor 不再報 `WEASEL_TSF_LOG`；兩個資料夾沒有 `.orig` 檔 |
| 2026-11-16 | `rime\*.userdb.restore-20261025-125706` 三個空資料夾（要在伺服器停止時刪）；備份的空殼資料夾會由下一次成功的備份自動刪掉 | Claude＋使用者 | 三個資料夾不在了；`backups/learn` 裡沒有空殼 |
| 2026-10-30 | `D:\.rime-harness\srvtest`（舊的測試伺服器複本）；`D:\src\weasel` 有 12 個未提交的檔案 | 使用者同意 | 資料夾刪掉；`D:\src\weasel` 的改動提交或丟掉 |
| 2026-10-27 | `update/` 裡有兩個 `pubDate` 寫成 `+0800`（時區錯，不影響更新） | Claude | 全文搜尋 `+0800` 是 0 筆 |
| 2026-10-25 | 圖示 16–20 px 用的是微軟正黑體（`SMALL_GLYPH_FONT = FONT_CJK`），授權乾淨的版本要換 Noto Sans TC | Claude＋使用者 | `branding/make_icons.py` 換字型並重新產生圖示 |

## 等使用者決定或回覆

| 日期 | 事項 | 負責 | 怎樣算結案 |
|---|---|---|---|
| 2026-10-12 | 華碩會自動做、島輝還沒做的事，請使用者舉例 | 使用者 | 使用者舉例後，各自變成一列或說不用 |
| 2026-10-25 | 和華碩比較時沒有還原華碩的學習資料（在 Program Files，要系統管理員權限） | 使用者 | 使用者確認華碩的學習資料沒問題，或不再使用華碩 |
| 2026-10-11 | 寫作小幫手：系統匣圖示、開機自動啟動（提議過，沒決定） | 使用者 | 使用者說要或不要 |
| 2026-10-27 | Mac：鼠鬚管 1.1.2 之後沒有採用的上游修正（`D:\src\daohui-mac\DAOHUI.md` 末段） | Claude | 逐一決定採用或不採用 |
| 2026-11-26 | 猜字與學習：使用者選先做下一詞（已做，見「還沒在真的程式裡試過」）。其餘三項（打錯音更正：漏按一鍵 56/100；常打的詞句、學新詞：學習後對手詞被誤改，前文組 8/9 → 3/9）等下一個對話；品味問題：第 2、3 個預測怎麼選、相近音更正預設開關、全不打聲調要不要轉中文 | 使用者 | 使用者回答品味問題；之後每項各自一列，有改前改後的評估數字與測試結果檔 |
