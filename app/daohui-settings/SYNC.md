# 島輝 sync: folder layout, formats, the `--sync` run

Several computers share one folder, normally Google Drive's "My Drive" /
`DaoHui-sync` (Windows mirror: `D:\GoogleDrive\DaoHui-sync`; macOS:
`~/Library/CloudStorage/GoogleDrive-<account>/<My Drive>/DaoHui-sync`). The
settings app's 「同步」 page chooses it; `DaoHuiSettings --sync` runs a sync
without a window. Code: `src-tauri/src/sync.rs` (run, commands),
`sync_merge.rs` (the merges, pure), `autosync.rs` (task / LaunchAgent),
`gdrive.rs` (finding "My Drive").

## Configuration (user dir)

`installation.yaml` (Rime's file, Rime's keys; edited line by line, everything
else is kept):

```yaml
installation_id: "2489a486-0e52-406d-93e2-548612575a43"   # kept; a new device gets e.g. "mac-tims-macbook-air"
sync_dir: "D:\\GoogleDrive\\DaoHui-sync"                   # double-quoted like Rime writes it
```

Other files in the user dir:

| File | |
| --- | --- |
| `terra_pinyin.synced.dict.yaml` | Personal words from the other devices (Rime dict, `name: terra_pinyin.synced`), imported by `terra_pinyin.asus.dict.yaml`. Generated; when missing, the run and the page's 儲存 create an empty one (librime does not compile the dictionary without it), never replacing an existing file. |
| `daohui_sync_request` | Atomically replaced at the start of each run. Numeric request id (Unix microseconds, previously seconds), then one line per other device id. Lua cannot list folders on Windows. |
| `daohui_learn_status` | Local receipt written by the input method. One tab-separated line with device id, request id, completion time (Unix seconds), snapshot row count (-1 on export failure), peers checked and peers pending. Contains no words. |
| `daohui_sync_state.json` | Per-key change times seen by the last run (settings, shortcuts, deletions). |
| `daohui_sync.lock` | Held during a run (stale after 30 min). |
| `log/sync.log` | The run's log (rotated to `sync.log.old` at 512 KB). |
| `shortcuts.txt.bak`, `asus_zhuyin.custom.yaml.bak` | The previous version when a sync changes them. |

## Sync folder

```
<sync_dir>/<installation_id>/            Rime's own sync (userdb snapshots, yaml/txt backups)
<sync_dir>/daohui/<installation_id>/     DaoHui's, written only by that device:
    asus_learn.txt   asus_learn.lua's snapshot (see the shared spec)
    personal.txt     word<TAB>pinyin<TAB>weight — own ∪ synced
    emails.txt       one address per line
    shortcuts.txt    the shortcuts file as is, then stamp lines (below)
    settings.txt     key<TAB>value<TAB>unix time
    device.txt       installation_id<TAB>OS<TAB>hostname<TAB>last sync<TAB>version
```

Files are written only when their content changes (temporary file + rename).
Nothing else is written there: no databases, no links.

`shortcuts.txt` ends with comment lines that asus_shortcuts.lua ignores:

```
# 島輝同步：每個縮寫最後修改的時間（由同步程式維護）
#daohui-sync	ㄉㄓ	1793122087
#daohui-sync	ㄆㄆ	1793125687	deleted
```

`settings.txt` keys: `asus_lang/raw_keys`, `prediction`
(= `switches/@last/reset`), `asus_tab/double_ms`, `asus_learn/enabled`,
`asus_english/compose`; values `true`/`false` or milliseconds.

The learned words are exchanged by the input method itself
(`rime/lua/asus_sync.lua`), a little at each key press: a year of learning is
some 37,000 lines, and doing them at once kept one key waiting for 1.8 s. After
a run it goes on at the next keys that are typed, so `asus_learn.txt` can be
older than the run that asked for it.

The settings page shows the receipt matching this device and request. A
scheduled run logs the last receipt and the status of its own request.
No receipt means unconfirmed, even if the settings and personal words have
finished syncing. The count includes all snapshot rows, not distinct words.
It cannot confirm delivery to another machine. A checked peer may have been
unchanged. Incomplete snapshots and mismatched device ids are not imported.
Once another device is known, a pause in typing after the 30-minute interval
also checks for late files, even without new local learning.

The path of the sync folder may contain any characters ("我的雲端硬碟"). Lua
opens files in the system's encoding on Windows and `installation.yaml` is
UTF-8, so the module takes the folder from librime (`rime_api.get_sync_dir()`).
Up to 0.17.4.23 it read the file itself: with such a folder nothing that was
learned ever left the computer. `<user dir>/sync`, which librime 1.18 and later
write by themselves, counts as not set.

## Merge rules

- Personal words: own = `terra_pinyin.personal.dict.yaml`; synced = union of
  the existing synced dict and every other device's `personal.txt`, larger
  weight per (word, pinyin), without own words. Removing a word does not
  propagate (v1).
- E-mail addresses: union (case-insensitive); new ones are appended to the
  local `emails.txt`.
- Shortcuts: per abbreviation (spaces ignored) the newest change wins,
  deletions included. A local change is stamped with the file's modification
  time when its value differs from what the last run saw.
- Settings: per key the newest change wins; a key that was never set
  (default) has time 0.

All merges are idempotent and do not depend on the order of devices
(unit tests in `sync_merge.rs`, an end-to-end test in `sync.rs`).

## A run (`DaoHuiSettings --sync`)

1. Read `installation.yaml`; create the sync folder if only its last part is
   missing; add an `installation_id` if there is none; create
   `<sync_dir>/daohui/<installation_id>/` (Lua cannot make folders on Windows).
2. Write `daohui_sync_request` (time + the other device ids).
3. Rime's sync: `<install dir>\DaoHuiDeployer.exe /sync` (waits) /
   `DaoHui.app/Contents/MacOS/DaoHui --sync` (notifies the running IME).
4. Merge personal words, e-mail addresses, shortcuts, settings; export this
   device's files.
5. If a file in the user dir changed: redeploy (`/deploy` / `--reload`).
6. Write `device.txt`.

Exit codes: 0 done, 4 done with warnings (e.g. the deployer failed), 1
failed, 2 not configured (no user dir or no `sync_dir`), 3 another run in
progress. `DAOHUI_SKIP_DEPLOYER=1` skips steps 3 and 5; `DAOHUI_USER_DIR`
chooses the user dir.

## Automatic sync

Switched on the 「同步」 page.

- Windows: Task Scheduler task `\DaoHuiSync` for the current user (no
  administrator rights), created with `schtasks /Create /TN DaoHuiSync /XML
  <file> /F` from a UTF-16 task XML: at logon (2 min delay) and daily at
  12:30, only after 5 idle minutes (waits up to 12 h), runs
  `DaoHuiSettings.exe --sync`. Removed with `schtasks /Delete /TN DaoHuiSync /F`.
- macOS: `~/Library/LaunchAgents/io.github.timlin-1231.daohui.sync.plist`
  (RunAtLoad, StartInterval 86400), loaded with `launchctl bootstrap
  gui/<uid>`, removed with `launchctl bootout` and deleting the file. The app
  must not be run from a translocated location (move it to /Applications).

`DAOHUI_AUTOSYNC_DRY_RUN=<folder>`: turning it on or off only writes the XML /
plist and `commands.txt` into that folder.
