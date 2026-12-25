# librime、librime-lua 和前端的眉角

做這個專案時踩過、而且之後還會用到的事實。每一條都是當時實際量到或試出來的；librime 換版本後要重新確認。版本：Windows 0.17.4.24、Mac 1.1.2.38 起都是 librime 1.19.0；之前 Windows 是 1.13.1（小狼毫 0.17.4 內附）、Mac 是 1.16.0（鼠鬚管 1.1.2）。

## 方案與設定

- 在 custom 檔裡用一個 map 蓋掉原廠的純量值，整個 include 都會壞掉：改用 `__patch`。
- custom patch 裡 include 方案的值要寫成 `asus_zhuyin.schema:/translator`。
- librime 內建的 corrector 會讓一般句子的正確率掉很多（84% → 61%），所以關掉。
- 詞典的權重在句子裡幾乎沒有作用（加到 30 倍結果一樣），句子由語言模型（octagram）決定；要改句子的結果得在 filter 裡換。
- 小狼毫的外觀設定視窗會把 `weasel.custom.yaml` 整份重寫、註解全丟：值一樣的話從 git 還原。
- 小狼毫 0.17.4 的候選排列方向只能整個方案一起設定，沒有「只有展開時直排」。
- 小狼毫的 `app_options` 用小寫的 exe 檔名，可以設任何選項（`asus_en_direct` 等都是這樣來的）。
- `default.yaml` 的 `key_binder` 預設有 emacs 式按鍵：Control+v 是 Page_Down（所以組字中的 Ctrl+V 要在 Lua 裡先攔下來）。
- `terra_pinyin.synced.dict.yaml` 不存在時，詞典編譯會整個失敗：使用者目錄要先有空的 stub。

## 換 librime 版本

- **編譯好的檔案（`build/`）不相容。** prism 的格式 1.13.1 是 3.0、1.16.0 是 4.0、1.19.0 是 5.0，新版不收舊的（紀錄：`Error loading prism for dictionary`），然後每個鍵都原樣送給程式，看起來像輸入法壞了。詞庫檔（userdb）沒有這個問題，兩邊都讀得到。
- Windows 的伺服器啟動時不會自己重新部署（小狼毫把 `start_maintenance` 放在 `#if 0` 裡），安裝檔只替執行它的帳號部署：同一台電腦的其他帳號、由系統管理員代裝的一般帳號會打不出中文。0.17.4.24 起部署程式在 `build/daohui_engine.txt` 記下 librime 版本，伺服器啟動時看到不一樣就自己部署一次（`D:\src\daohui\include\DeployedEngine.h`）。Mac 每次啟動都呼叫 `start_maintenance(false)`，版本一變就會重編，沒有這個問題。
- 留著舊 `build/` 的測試資料夾也一樣：`test\TestDeadSession` 在 2026-12-24 就是這樣才發現的（打 `su3cl3` 出來還是 `su3cl3`）。換了 `rime.dll` 先跑 `package_daohui_data.py --smoke`，再跑它。
- 替身預設載入這台電腦**裝著的**那一版 `rime.dll`。要測另一版用 `RIME_HARNESS_DLL=<rime.dll>`；兩個版本都還有人用的時候，整套測試兩版都要跑。
- 1.18 起，每次重寫 `installation.yaml` 都會寫入 `sync_dir`（沒設時是 `<使用者目錄>/sync`）：島輝把這個值當成沒設同步。
- OpenCC 1.4（1.19.0 內附）到第一次查詢才讀表：`asus_shared.lua` 開表時先查一次，不然第一個用到它的鍵要等 0.3 秒。
- 1.19.0 起所有 session 共用學習的時鐘（上游 7dc0efb，2026-12-09），librime 自己學的字詞比以前早淡掉：教 38 個詞、再打 240 句別的，排第一的 28 → 22 個。島輝學習（預設開）有自己的時鐘，兩版都是 33 個（2026-12-23［替身］）。
- 1.13.1 每開關一個 session，Lua 堆積多約 3 KB，不在任何 Lua table 裡（引擎裡的）；1.19.0 不會。

## 斷詞（segmentor）

- segmentor 呼叫後如果結尾在起點或起點之前，librime 的斷詞迴圈就停了：倒回之後要把到呼叫起點為止的每一段都加回去。
- 保留下來的 segment 和這次的斷詞計畫對不上，會造成「倒回 → 重加 → 對不上」的無窮迴圈（撇號標點、整段被改字取代都發生過）。`asus_lang.lua` 有每秒 300 次的保護。
- `Segmentation::Reset` 會保留結尾在變動位置之前的 segment（連同選單）；同樣大小的 `add_segment` 只會合併 tag。要讓保留的 segment 重新轉換，必須把它 pop 掉。
- librime 每按一鍵都把整串輸入重新轉換：每鍵延遲和還沒送出的字數成正比（10 字約 4 ms、50 字約 20 ms，原廠方案也一樣）。

## Lua 元件

- librime 1.13.1 的 librime-lua 沒有 `rime_api.get_time_ms`（1.16 起有，`asus_clock.lua` 有就用它）；MSVC 的 `os.clock()` 是 rime.dll 載入後的牆上時間（毫秒），2^31 毫秒（24.86 天）之後永遠是 -1；其他平台是 CPU 時間。統一用 `rime/lua/asus_clock.lua`，它在 -1 之後改用 `os.time()`。
- 每個 Lua 模組都要自己定義 `kAccepted`／`kNoop` 等常數：沒有全域的，少了會出現 `bad argument #1 to '?'`。
- translator 拿到的 `seg` 是唯讀的；要改提示文字用 `ctx.composition:back()`。
- filter 會對每一個 segment 的轉換結果各跑一次：不要用 `composition:back()` 決定行為，要看候選自己的 type 和 span。
- 經過 OpenCC 轉換的候選 type 是 `simplified`：任何檢查 `cand.type` 的 filter 都要把它算進去。
- uniquifier 會把插入的候選重新包一層：用 span＋文字比對，不要用物件比對。
- `Component.Translator(env.engine, "", "script_translator@translator")` 再 `query()` 可以在 Lua 裡另外轉換；句子權重用 `cand:get_genuine():to_phrase().weight`；句子裡的 `DictEntry.commit_count` 永遠是 0。
- librime-lua 沒辦法替「指定的一段文字」打語言模型分數，所以依前後文判斷的學習只能做到看相鄰字。
- 大的詞表要放在 OpenCC 字典裡，不要放 Lua table：放 table 每鍵多約 40 ms（見下一條）。
- librime 1.13.1 的 librime-lua 每次銷毀一個 `LuaTranslation` 就做一次**完整**的 Lua 垃圾回收（`lua_gc(LUA_GCCOLLECT)`），要走過整個 Lua 堆積；自動回收實際上沒在跑，只靠這個（拿掉所有 Lua 翻譯器後，堆積漲到 47 MB、一次回收都沒有）。每個 Lua 翻譯器每查一段就有一次，有沒有出候選都一樣；Lua filter 不會（2026-12-11 用 `tools/profile_lua.py` 數的：拿掉一個 translator 每鍵 6 → 5 次，拿掉 filter 不變；換成 generational 或 incremental 模式都一樣）。所以：Lua 翻譯器只能有一個（`asus_translate.lua`），堆積要小，每個 session 的狀態更要小（伺服器同時留著 15 到 143 個 session，全在同一個 Lua 堆積裡）。多 10 MB 的閒置 table，每鍵從 3.6 ms 變 63 ms。上游 2026-05 的 ec52e48 改成 256 次才一次完整回收（其餘 `gc_step(32)`）：在 nightly 7dc0efb 上量到每鍵回收週期 1.33 → 0.01，但垃圾會累積（完整回收後堆積 7–16 MB），偶爾那一次完整回收要 50–110 ms；generational 更差；送出時自己 `collectgarbage()` 一次最好（2026-12-11，OPEN 表）。librime 1.17.0 有 ec52e48 卻沒有 3d54eac，行程結束時 `lua_close` 會活鎖；1.18.0 在學習之後使用者詞典變慢（原廠方案每鍵 0.7 → 6.2 ms），都不能用。1.19.0 兩個問題都沒有，0.17.4.24 起用它，送出時的回收在 `asus_translate.lua`；上面關於「每鍵完整回收」的規則仍然要守：Lua 堆積還是整個行程共用一份。
- librime 1.18 起不用 glog：紀錄行是 `[2026-12-11 02:28:10.643] [程式] [error] [檔:行] 訊息`（等級 info／warning／error／critical），檔名 `<程式>.<yyyymmdd[-hhmmss]>.<pid>.<等級>.log`，另有硬連結 `<程式>.<等級>`。`tools/rime_harness.py` 的 `ERROR_LINE` 兩種都認；`RIME_HARNESS_DLL=<rime.dll>` 讓替身改載別版 librime。
- Mac 上每個外掛（librime-lua 連同它的 OpenCC、octagram）各有一份自己的 glog，librime 沒有替它們設定紀錄資料夾：Lua 錯誤和缺 OpenCC 表都只印在 stderr（開頭有「Logging before InitGoogleLogging()」），librime 的紀錄檔裡一行都沒有。只看紀錄檔的檢查永遠會過（2026-12-22，GitHub 的 Mac，拿掉 `asus_next_word` 照樣全過）；`package/smoke_daohui_rime` 現在兩邊都看。
- `tools/profile_lua.py` 量每個 Lua 元件的時間、每鍵完整回收次數、多 session 的堆積；`tests/test_lua_heap.py` 守住上面這幾件事。量「活著的」堆積要一直回收到不再變小：有終結器的物件（librime 給的都是）第一次回收只執行終結器，下一次才還記憶體，它留住的東西再下一次。1.13.1 每個按鍵都在回收，收一次就夠；1.19.0 收一次讀到 2.7–3.8 MB，收到底是 1.5 MB，開關 60 個 session 也不會長（2026-12-23）。
- Windows 上 Lua 的路徑是系統編碼（台灣是 Big5），`installation.yaml` 是 UTF-8：檔案裡的路徑有中文時，`io.open` 打不開，也不能拿來和 `rime_api.get_user_data_dir()` 比。要用 librime 轉好的 `rime_api.get_sync_dir()`、`get_user_data_dir()`、`get_shared_data_dir()`。2026-12-23 才發現：同步資料夾是「我的雲端硬碟」的電腦，學習資料從來沒有同步過（`folder … is missing`），librime 1.18 起自己寫的預設值 `<使用者目錄>/sync` 也認不出來。Big5 的第二個位元組可以是反斜線（許、功、蓋），所以不要從尾端刪斜線，也不要用斜線切開。
- `Composition` 沒有 `size()`。
- `select_notifier` 觸發時 `Engine::OnSelect` 已經往下走了：要記錄使用者選了什麼，得在 processor 裡、`asus_keys` 之前記。
- 在選字當中呼叫會改選單的東西（例如記住英文字）會把選單在選字底下重建：延到送出時再做。
- librime 的預覽一定會把 `cand._end` 之後的輸入原樣接在後面；反白比整段短的候選時，行內就會出現按鍵（`asus_list.lua` 用替身解決）。
- librime-lua 的 Lua 狀態是整個行程共用的：模組的 local 變數所有程式共用。
- `rime.lua`（使用者目錄）會在任何元件建立前執行一次；`*模組*名稱` 由全域的 `require` 載入，所以可以在 `rime.lua` 裡先把模組包起來（`tools/profile_shim.lua` 就是這樣量時間的）。
- 建立 session 後再 `select_schema`，元件會建兩次（第一次是預設方案）：每個 session 的 init 跑兩遍。
- Rime 對空輸入的 segment 也會回報 `is_composing`：前端會因此開一個 TSF 組字，邊顯示小框邊放行按鍵並不安全。
- `UserDb`（LevelDB）可以用，但查詢的 iterator 可能還活著時不能關掉（會當掉）：開著用到行程結束，iterator 用完 `collectgarbage()`。資料庫開著時，iterator 可以跨很多次按鍵留著（`asus_sync.lua` 每次按鍵只做一點），做到一半結束行程也沒事（`tests/test_sync.py`）。
- Lua 的 `io.open` 可以開具名管道；讀到已關閉的一端時 `f:read("a")` 回傳 nil（所以伺服器送一行、Lua 讀 `"l"`）；只有一個管道實例時連續寫入會掉資料（開 4 個）。
- 小狼毫把 VK_F24 對應成 0xFFD5、F23 是 0xFFD4（島輝拿來當「答案好了」的按鍵）。

## 學習與資料

- Return 送出、Space 是第一聲；Ctrl／Shift+Return 照打的字母送出。
- Rime 自己會從連續選的單字學到人名。
- `asus_learn` 只在整串輸入都是中文音節時學改字。
- 伺服器用 share mode 0 鎖住 LevelDB 的 `.log` 和 `MANIFEST`：執行中複製只拿得到 `.ldb`，備份一定要先停伺服器。兩個伺服器（島輝和小狼毫）用同一個使用者目錄時，後開的打不開資料庫。
- Rime 自己的同步會在 `asus_learn.userdb` 裡加上 `w \t…` 的鍵：不影響我們的值，但快照不要收它們。
- 評估時不要開學習，每個案例前先送出一個「。」：不然 contextual_suggestions 會把上一題帶到下一題。
- `make_eval_set` 把「台」打成 ㄧˊ：混打的評估句不要用「台」。
- `opencc_dict` 開不了含非 ASCII 字元的路徑：切到那個資料夾、用相對路徑。
- 要讀同音字清單的工具一定要先按 Down 展開：不然 `asus_compact` 只留 1、2 個候選。
- 除錯：`RIME_LOG_LEVEL=0` 加上 `asus_lang/debug: true` 會把斷詞計畫印進測試替身的紀錄。

## Windows

- 真正被載入的 TSF DLL 是 `C:\Windows\System32\daohui.dll`（x64）和 `SysWOW64`（x86）；`Program Files` 裡的只是安裝來源。裝了新的 DLL 之後，已經開著的程式要重開才會換。
- 從 Claude 桌面版（MSIX 包裝）啟動的程式，寫到 `AppData` 的檔案會被重新導向到 `AppData\Local\Packages\Claude_…\LocalCache`，一般程式看不到：測試檔放 `%USERPROFILE%` 底下。
- NSIS 寫的是 32 位元的登錄檔檢視（`HKLM\SOFTWARE\WOW6432Node\DaoHui`）。
- NSIS 的 `SetOverwrite try` 遇到使用中的檔案就跳過，只設錯誤旗標、不會說：0.17.4.23 的更新就這樣留下舊的伺服器和 `rime.dll`（2026-12-23）。執行中的程式檔不能覆寫，但可以改名再放新的（`output\files_in_use.nsh`）。
- 一般權限的程式對系統管理員程式建立的 mutex 用 `CreateMutex`，得到的是 `ERROR_ACCESS_DENIED`，不是 `ERROR_ALREADY_EXISTS`：只想知道在不在，用 `OpenMutex`，而且兩種都算在。
- `Start-Process -Wait` 會等安裝程式啟動的子行程（DaoHuiServer）結束，永遠不會回來：改用 `-PassThru` 再對安裝程式本身 `WaitForExit()`。
- Windows PowerShell 5.1 的 `.ps1` 要存成有 BOM 的 UTF-8，中文才不會壞。
- SendInput 的方向鍵和 Home 要加 `KEYEVENTF_EXTENDEDKEY`，不然 Down 變成數字鍵盤的 2、Shift 會掉。
- ctypes 用 `addressof()` 傳的暫存 buffer 會在呼叫前被釋放。
- Python 用有緩衝的 `open()` 開具名管道會得到 EINVAL：`buffering=0`。
- Git Bash 把中文參數交給 Python 時會用 cp950 弄壞：中文經由檔案傳。
- heredoc 會吃掉或改掉反斜線（`\a`、`\t`、`\U`）；`sed -i` 和 Python 的 `write_text` 會改掉 CRLF。寫檔用 Write／Edit 工具。
- `cmd | cut` 這種管線會把前一個指令的失敗藏起來：重要的步驟分開跑、看結束碼。
- 一長串清單不要手抄進工具呼叫（會漏、會重複）：寫成檔案，用雜湊核對。

## Mac

- 鼠鬚管在 App 自己結束組字時（網頁、Electron 的編輯器在 Backspace 時會這樣做）原本送出的是原始按鍵：島輝改成送出畫面上的文字。
- 鼠鬚管的 `keyDown` 不處理帶 Command 的鍵，所以 ⌘V 不經過 Rime。
- 從 root 用 `sudo -u <使用者>` 執行輸入法註冊時，用的還是 root 的 bootstrap：要用 `launchctl asuser <uid> sudo -u <使用者>`。
- 換掉 App 之後，它會從使用者的「已啟用輸入方式」裡消失，但 TIS 還回報「已啟用」：要無條件重新註冊、停用再啟用、選取（`DaoHui --update-input-source`）。還是灰色時登出再登入。
- Sparkle 不輸入密碼就沒辦法把 `.pkg` 或任何東西裝進 `/Library`：所以 App 放在 `~/Library/Input Methods`，自動更新用 zip。
- postinstall 寫進已簽章的 App 會破壞簽章：預先編好的資料要在簽章前放進 `SharedSupport/build`。
