"""Back up what the input method has learned (local only).

Copies the learned data into backups/learn/<YYYYMMDD-HHMMSS>/:
  rime/*.userdb          asus_learn (corrections, next words, English words,
                         email addresses) and Rime's own user dictionaries
  rime/emails.txt, rime/shortcuts.txt, rime/*.custom.yaml,
  rime/installation.yaml, rime/user.yaml, lexicon/*_words.txt
then checks that the copy can really be opened (a staged librime reads it
back and counts the entries), writes backup.json, and removes old backups:
the newest of each of the last 14 days that have one, and the newest of each
of the last 12 months, are kept. backups/ is never versioned.

    python tools/backup_learn.py                 back up now
    python tools/backup_learn.py --list          what is there
    python tools/backup_learn.py --install       once a day (Task Scheduler,
                                                 current user, no admin rights)
    python tools/backup_learn.py --uninstall
    python tools/backup_learn.py --restore latest          show what would happen
    python tools/backup_learn.py --restore latest --yes    do it

WeaselServer keeps the newest part of each database (LevelDB's log and
MANIFEST) locked against all reading, so a faithful copy needs the server
stopped: every running server in SERVERS (島輝 and 小狼毫 share the folder) is
asked to quit, the files are copied (well under a second) and they are
started again, about 2-3 seconds without the input method in all. The
scheduled run (--scheduled) therefore waits until nobody has touched the
keyboard or mouse for IDLE_SECONDS, tries again every two hours until a
backup of the day exists, and does nothing once it does.

A failed backup leaves backups/learn/LAST_BACKUP_FAILED.txt (what failed,
when, what to do; removed by the next good backup). While it is from today,
the scheduled run does not stop the input method again: it retries only if
no server is running, else it waits for the next day.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import procprio  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TASK_NAME = "RimeLearnBackup"
NAME_RE = re.compile(r"^(\d{8})-(\d{6})$")
KEEP_DAYS, KEEP_MONTHS, KEEP_BAD_DAYS = 14, 12, 7
IDLE_SECONDS = 120      # --scheduled: keyboard and mouse untouched this long
IDLE_WAIT = 25 * 60     # ...and how long to wait for that before giving up
# The input method's server and the registry key whose WeaselRoot is its
# folder: 島輝 (DaoHui) first, then stock 小狼毫 (Weasel). Whichever runs is
# stopped for the copy; both lock the databases the same way.
SERVERS = [("DaoHuiServer.exe", r"SOFTWARE\WOW6432Node\DaoHui"),
           ("WeaselServer.exe", r"SOFTWARE\WOW6432Node\Rime\Weasel")]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Left in backups/learn/ after a failed backup (tools/doctor.py reads it).
MARKER = "LAST_BACKUP_FAILED.txt"

# Staged librime reads the copied asus_learn.userdb back and counts its
# entries by kind (the first character of the key).
CHECK_LUA = r'''
local function init(env)
  local out = io.open(rime_api.get_user_data_dir() .. "/asus_learn.check.txt", "w")
  if not out then return end
  local ok, db = pcall(UserDb, "asus_learn", "userdb")
  if not (ok and db and db:open()) then
    out:write("error cannot open\n")
    out:close()
    return
  end
  local counts = {}
  local q = db:query("")
  if q then
    for k, _ in q:iter() do
      local kind = k:sub(1, 1)
      if k:sub(2, 2) == "\t" then counts[kind] = (counts[kind] or 0) + 1 end
    end
  end
  q = nil
  collectgarbage()  -- release the LevelDB iterator before closing
  for kind, n in pairs(counts) do out:write(kind .. " " .. n .. "\n") end
  out:write("done\n")
  out:close()
end
return { init = init, func = function() return 2 end }
'''
CHECK_PATCH = ('patch:\n  asus_learn/enabled: false\n'
               '  "engine/processors/@before 0": lua_processor@*asus_backup_check\n')
KINDS = {"c": "corrections", "r": "chosen words", "x": "undone corrections", "w": "own words",
         "n": "next words", "e": "English words", "m": "email addresses", "b": "banned predictions"}


def log(msg: str, dest: Path | None = None) -> None:
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    if sys.stdout:  # None under pythonw (the scheduled task)
        print(msg)
    if dest:
        dest.mkdir(parents=True, exist_ok=True)
        with (dest / "backup.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def sources(root: Path) -> tuple[list[Path], list[Path]]:
    """(database folders, single files) that exist, as paths under root."""
    rime = root / "rime"
    dbs = sorted(p for p in rime.glob("*.userdb") if p.is_dir())
    files = [rime / "emails.txt", rime / "shortcuts.txt", rime / "installation.yaml", rime / "user.yaml",
             root / "lexicon" / "personal_words.txt", root / "lexicon" / "english_words.txt"]
    files += sorted(rime.glob("*.custom.yaml"))
    return dbs, [f for f in files if f.is_file()]


def db_state(db: Path) -> list[tuple[str, int]]:
    """LevelDB's immutable files: these must not change while copying."""
    out = []
    for f in sorted(db.iterdir()):
        if f.suffix == ".ldb" or f.name.startswith("MANIFEST") or f.name == "CURRENT":
            try:
                out.append((f.name, f.stat().st_size))
            except OSError:
                out.append((f.name, -1))
    return out


def _writable_again(func, path, _exc) -> None:
    """rmtree error handler: clear the read-only attribute and try once more.
    Folders under D:\\Document carry it (the Drive client sets it), and
    Windows will not remove a read-only folder."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> bool:
    """Delete a folder even if parts of it are read-only. True only if it is gone."""
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_writable_again)
        else:
            shutil.rmtree(path, onerror=_writable_again)
    except OSError:
        pass  # e.g. a file held open by another process: reported by the caller
    return not path.exists()


def live_path(path: Path) -> Path:
    """Where path's data really is: the folder it points at when path is a
    junction or symlink, else path. A userdb may be linked out of rime/ (on
    this PC D:\\Document is backed up by Google Drive, which cannot read the
    files librime keeps open). Restoring there keeps the link: moving the link
    itself would put a real folder back into rime/ and the link into the
    _before-restore folder. (Python 3.11's is_symlink() misses junctions.)"""
    try:
        st = os.lstat(path)
    except OSError:
        return path
    mount_point = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    if path.is_symlink() or getattr(st, "st_reparse_tag", 0) == mount_point:
        return Path(os.path.realpath(path))
    return path


class _RmUniqueProcess(ctypes.Structure):
    # FILETIME is two DWORDs (4-byte aligned), not one 8-byte integer.
    _fields_ = [("dwProcessId", ctypes.c_ulong), ("StartLow", ctypes.c_ulong), ("StartHigh", ctypes.c_ulong)]


class _RmProcessInfo(ctypes.Structure):
    _fields_ = [("Process", _RmUniqueProcess), ("strAppName", ctypes.c_wchar * 256),
                ("strServiceShortName", ctypes.c_wchar * 64), ("ApplicationType", ctypes.c_int),
                ("AppStatus", ctypes.c_ulong), ("TSSessionId", ctypes.c_ulong), ("bRestartable", ctypes.c_int)]


def _image_path(pid: int) -> Path | None:
    """The executable of a process, by asking for query rights only."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p,
                                               ctypes.POINTER(ctypes.c_ulong)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(len(buf))
        return Path(buf.value) if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else None
    finally:
        k32.CloseHandle(h)


def holders(paths: list[Path]) -> list[str]:
    """Which processes have any of these files open, as "Name.exe (pid N)".
    Asks the Restart Manager, which only reads: nothing is closed or stopped."""
    paths = [p for p in paths if p.exists()]
    if not paths or os.name != "nt":
        return []
    try:
        rm = ctypes.WinDLL("rstrtmgr")
    except OSError:
        return []
    session = ctypes.c_ulong()
    key = ctypes.create_unicode_buffer(64)  # CCH_RM_SESSION_KEY + 1 is 33
    if rm.RmStartSession(ctypes.byref(session), 0, key):
        return []
    try:
        names = (ctypes.c_wchar_p * len(paths))(*[str(p) for p in paths])
        if rm.RmRegisterResources(session, len(paths), names, 0, None, 0, None):
            return []
        needed, count, reasons = ctypes.c_uint(), ctypes.c_uint(0), ctypes.c_ulong()
        infos = (_RmProcessInfo * 1)()
        rc = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
        for _ in range(3):  # ERROR_MORE_DATA: retry with room for them (more may open meanwhile)
            if rc != 234 or not needed.value:
                break
            infos = (_RmProcessInfo * needed.value)()
            count.value = needed.value
            rc = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons))
        if rc:
            return []
        out = []
        for info in infos[:count.value]:
            pid = info.Process.dwProcessId
            image = _image_path(pid)
            out.append(f"{image.name if image else info.strAppName or '?'} (pid {pid})")
        return sorted(set(out))
    finally:
        rm.RmEndSession(session)


def copy_db(src: Path, dst: Path) -> None:
    for attempt in range(4):
        before = db_state(src)
        if dst.exists() and not remove_tree(dst):
            raise RuntimeError(f"could not clear {dst} for a second copy")
        rc = subprocess.run(["robocopy", str(src), str(dst), "/E", "/R:2", "/W:1", "/XF", "LOCK",
                             "/NFL", "/NDL", "/NJH", "/NJS", "/NP"],
                            capture_output=True, creationflags=NO_WINDOW).returncode
        if rc >= 8:  # robocopy: < 8 is success
            held = holders([f for f in src.iterdir() if f.is_file()])
            raise RuntimeError(f"robocopy {src.name} failed with code {rc}"
                               + (f"; held open by {', '.join(held)}" if held else ""))
        if db_state(src) == before:
            return
        time.sleep(0.5 * (attempt + 1))  # LevelDB was compacting: copy again
    raise RuntimeError(f"{src.name} kept changing while it was copied")


def tree_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def hashes(base: Path, rels: list[str]) -> dict[str, str]:
    """sha256 of every file under base/<rel> (a file or a folder), by path relative to base."""
    out: dict[str, str] = {}
    for rel in rels:
        top = base / rel
        for f in ([top] if top.is_file() else sorted(x for x in top.rglob("*") if x.is_file())):
            out[f.relative_to(base).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def verify(backup: Path) -> dict:
    """Open the copied databases with a staged librime (in a subprocess)."""
    try:
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--verify-worker", str(backup)],
                              capture_output=True, timeout=180, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"ok": False, "errors": ["verification timed out"]}
    try:
        return json.loads(proc.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        return {"ok": False, "errors": [f"verification failed (exit {proc.returncode})"] + tail}


def verify_worker(backup: Path) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from rime_harness import ERROR_LINE, Rime, stage_user_dir
    user = stage_user_dir("backup-verify", "project", False, (),
                          {"asus_zhuyin.custom.yaml": CHECK_PATCH, "lua/asus_backup_check.lua": CHECK_LUA})
    dbs = sorted(p for p in (backup / "rime").glob("*.userdb") if p.is_dir())
    for db in dbs:
        shutil.copytree(db, user / db.name)
    rime = Rime(user, log_name="backup-verify")
    errors: list[str] = []
    if not rime.select_schema("asus_zhuyin"):
        errors.append("the schema did not load")
    rime.type("su3cl3")  # opens Rime's own user dictionary
    if not rime.snapshot().preview:
        errors.append("typing produced nothing")
    rime.clear()
    rime.close()
    counts: dict[str, int] = {}
    check = user / "asus_learn.check.txt"
    lines = check.read_text(encoding="utf-8").split("\n") if check.exists() else []
    if "done" not in lines:
        if any(d.name == "asus_learn.userdb" for d in dbs):
            errors.append("asus_learn.userdb could not be read back")
    for line in lines:
        m = re.match(r"^(\S) (\d+)$", line)
        if m:
            counts[m.group(1)] = int(m.group(2))
    for f in rime.log_dir.glob("*.log*"):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            low = line.lower()
            if ERROR_LINE.match(line) and ("db" in low or "lua" in low) and line[:200] not in errors:
                errors.append(line[:200])
    sys.stdout.write("\n" + json.dumps({"ok": not errors, "errors": errors[:5], "asus_learn": counts}) + "\n")
    return 0


# -- the input method's server ------------------------------------------------
def _pids(name: str) -> list[int]:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH", "/FO", "CSV"],
                         capture_output=True, creationflags=NO_WINDOW).stdout.decode("mbcs", "replace")
    pids = []
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) > 1 and cols[0].lower() == name.lower() and cols[1].isdigit():
            pids.append(int(cols[1]))
    return pids


def _running(name: str) -> bool:
    return bool(_pids(name))


def _root(key: str) -> Path | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            return Path(winreg.QueryValueEx(k, "WeaselRoot")[0])
    except OSError:
        return None


def running_servers() -> list[Path]:
    """Every server in SERVERS that is running (島輝 first). Both lock the
    shared databases, so all of them must be stopped for a copy."""
    out = []
    for name, key in SERVERS:
        pids = _pids(name)
        if not pids:
            continue
        root = _root(key)
        exe = root / name if root and (root / name).exists() else _image_path(pids[0])
        out.append(exe or Path(name))  # a bare name: stop_server() will report it
    return out


def server_running() -> bool:
    return any(_running(name) for name, _ in SERVERS)


def stop_servers(servers: list[Path]) -> tuple[list[Path], list[str]]:
    """Ask each to quit: (the ones that did, an error for each one that did not)."""
    stopped, errors = [], []
    for exe in servers:
        if stop_server(exe):
            stopped.append(exe)
        else:
            errors.append(f"{exe.name} did not quit; its databases are locked")
    return stopped, errors


def start_servers(servers: list[Path]) -> list[str]:
    """Start again what stop_servers() stopped: an error for each that does not come back."""
    return [f"{exe.name} did not start again: start it from the Start menu (島輝 / 小狼毫算法服務)"
            for exe in servers if not start_server(exe)]


def wait_for(cond, seconds: float, step: float = 0.2) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return bool(cond())


def stop_server(exe: Path) -> bool:
    try:
        subprocess.run([str(exe), "/q"], cwd=str(exe.parent), creationflags=NO_WINDOW)
    except OSError:
        return False  # its folder is unknown: it cannot be asked to quit
    return wait_for(lambda: not _running(exe.name), 15)


def start_server(exe: Path) -> bool:
    for _ in range(3):  # without the server there is no input method at all
        proc = subprocess.Popen([str(exe)], cwd=str(exe.parent), creationflags=NO_WINDOW)
        if wait_for(lambda: _running(exe.name), 10):
            # Started from a background task, the server would inherit its
            # below-normal CPU, low I/O and memory priority and starve under
            # load (keys then reach the application as plain letters).
            try:
                procprio.set_normal(proc.pid)
            except OSError:
                pass  # it may have handed over to another instance already
            return True
    return False


def idle_seconds() -> float:
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def backups(dest: Path) -> list[tuple[str, dict]]:
    """(name, manifest) of every backup, oldest first."""
    out = []
    if dest.is_dir():
        for d in sorted(dest.iterdir()):
            if d.is_dir() and NAME_RE.match(d.name):
                try:
                    manifest = json.loads((d / "backup.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    manifest = {"ok": False, "errors": ["no backup.json (unfinished)"]}
                out.append((d.name, manifest))
    return out


def to_keep(items: list[tuple[str, dict]], today: dt.date) -> set[str]:
    good = [n for n, m in items if m.get("ok")]
    keep: set[str] = set()
    by_day: dict[str, str] = {}
    by_month: dict[str, str] = {}
    for name in good:  # oldest first: later ones overwrite
        by_day[name[:8]] = name
        by_month[name[:6]] = name
    keep.update(by_day[d] for d in sorted(by_day)[-KEEP_DAYS:])
    keep.update(by_month[m] for m in sorted(by_month)[-KEEP_MONTHS:])
    # A backup that failed its check is kept for a while to be looked at.
    for name, m in items:
        if not m.get("ok"):
            day = dt.datetime.strptime(name[:8], "%Y%m%d").date()
            if (today - day).days <= KEEP_BAD_DAYS:
                keep.add(name)
    return keep


def prune(dest: Path, today: dt.date) -> tuple[list[str], list[str]]:
    """Remove the backups to_keep() does not keep: (removed, could not be removed).
    Only folders that are really gone count as removed."""
    items = backups(dest)
    keep = to_keep(items, today)
    removed, stuck = [], []
    for name, _ in items:
        if name not in keep:
            (removed if remove_tree(dest / name) else stuck).append(name)
    return removed, stuck


def total(manifest: dict) -> int:
    return sum((manifest.get("asus_learn") or {}).values())


def backup(root: Path, dest: Path, check: bool = True, now: dt.datetime | None = None,
           service: bool = True) -> tuple[Path, dict]:
    now = now or dt.datetime.now()
    previous = [m for _, m in backups(dest) if m.get("ok")]
    target = dest / now.strftime("%Y%m%d-%H%M%S")
    target.mkdir(parents=True)
    dbs, files = sources(root)
    manifest: dict = {"time": now.isoformat(timespec="seconds"), "ok": True, "errors": [], "files": {}}
    servers = running_servers() if service and dbs else []
    stopped: list[Path] = []
    t0 = time.monotonic()
    try:
        stopped, errors = stop_servers(servers)
        if errors:
            manifest["ok"] = False
            manifest["errors"] += errors
        manifest["servers_stopped"] = [exe.name for exe in stopped]
        for db in dbs:
            rel = db.relative_to(root)
            try:
                copy_db(db, target / rel)
                manifest["files"][rel.as_posix()] = tree_size(target / rel)
            except (RuntimeError, OSError) as e:
                manifest["ok"] = False
                manifest["errors"].append(str(e))
    finally:
        if servers:
            errors = start_servers(stopped)
            if errors:
                manifest["ok"] = False
                manifest["errors"] += errors
            manifest["server_down_seconds"] = round(time.monotonic() - t0, 1)
    for f in files:
        rel = f.relative_to(root)
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target / rel)
        manifest["files"][rel.as_posix()] = f.stat().st_size
    if not dbs:
        manifest["ok"] = False
        manifest["errors"].append("no *.userdb found: nothing has been learned yet?")
    if check and manifest["ok"]:
        res = verify(target)
        manifest["verified"] = True
        manifest["asus_learn"] = res.get("asus_learn", {})
        if not res.get("ok"):
            manifest["ok"] = False
            manifest["errors"] += res.get("errors", [])
        # Much less than last time is suspicious (a damaged or emptied
        # database): keep everything older until someone has looked.
        if previous and total(previous[-1]) >= 20 and total(manifest) < total(previous[-1]) / 2:
            manifest["shrunk"] = True
    # For --restore: the backup must still be what was written here.
    manifest["sha256"] = hashes(target, sorted(manifest["files"]))
    (target / "backup.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return target, manifest


def describe(manifest: dict) -> str:
    counts = manifest.get("asus_learn") or {}
    parts = [f"{n} {KINDS.get(k, k)}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    size = sum(manifest.get("files", {}).values())
    return f"{size / 1024:.0f} KB" + (", " + ", ".join(parts) if parts else "")


# -- restore -------------------------------------------------------------------
def restore(root: Path, dest: Path, name: str, yes: bool, service: bool = True, check: bool = True,
            fail_after: int | None = None) -> int:
    """All or nothing: the backup is checked and a full copy is staged next
    to the live files before anything is touched; then the live files are
    moved aside and the staged ones moved in, and if any step fails every
    step already made is undone. (fail_after: a failure for the tests.)"""
    items = backups(dest)
    good = [n for n, m in items if m.get("ok")]
    if name == "latest":
        if not good:
            print("There is no good backup to restore.")
            return 1
        name = good[-1]
    src = dest / name
    if not (src / "backup.json").exists():
        print(f"No such backup: {name}")
        return 1
    manifest = dict(items)[name]
    if not manifest.get("ok"):
        print(f"{name} did not pass its check: {manifest.get('errors')}; not restoring it.")
        return 1
    rels = sorted(manifest.get("files", {}))
    print(f"Restore {name} ({describe(manifest)}):")
    for rel in rels:
        print(f"  {rel}")
    if not yes:
        print("Nothing was changed. Add --yes to restore; what is there now is first moved to "
              "backups/learn/_before-restore-<time>/.")
        return 0

    # 1. Is the backup still what was written? Can its databases be read?
    missing = [rel for rel in rels if not (src / rel).exists()]
    if missing:
        print(f"The backup is incomplete (missing {missing}); nothing was changed.")
        return 1
    want = manifest.get("sha256")
    if not isinstance(want, dict):
        # Without checksums a damaged table cannot be told from a good one.
        print(f"{name} has no checksums (sha256) in its backup.json, so it cannot be checked; "
              "nothing was changed.")
        return 1
    have = hashes(src, rels)
    if have != want:
        bad = sorted(k for k in set(want) | set(have) if want.get(k) != have.get(k))
        print(f"The backup has changed since it was made ({bad[:3]}...); nothing was changed.")
        return 1
    if check and not manifest.get("verified"):
        res = verify(src)
        if not res.get("ok"):
            print(f"The backup cannot be read back ({res.get('errors')}); nothing was changed.")
            return 1

    # 2. Stage a complete copy beside the live files (same disk: moving it in
    #    later is a rename) and compare it with the backup. A linked userdb is
    #    swapped where its data is, behind the link (live_path).
    stamp = f"{dt.datetime.now():%Y%m%d-%H%M%S}"
    live = {rel: live_path(root / rel) for rel in rels}
    staged = {rel: live[rel].with_name(live[rel].name + f".restore-{stamp}") for rel in rels}
    aside = dest / f"_before-restore-{stamp}"
    done: list[tuple[str, str]] = []  # ("aside" | "in", rel), in the order made
    stopped: list[Path] = []
    try:
        try:
            for rel in rels:
                staged[rel].parent.mkdir(parents=True, exist_ok=True)
                if (src / rel).is_dir():
                    shutil.copytree(src / rel, staged[rel])
                else:
                    shutil.copy2(src / rel, staged[rel])
            for rel in rels:
                top = staged[rel]
                files = [top] if top.is_file() else sorted(x for x in top.rglob("*") if x.is_file())
                for f in files:
                    key = rel if top.is_file() else f"{rel}/{f.relative_to(top).as_posix()}"
                    if hashlib.sha256(f.read_bytes()).hexdigest() != have[key]:
                        raise OSError(f"the staged copy of {key} differs from the backup")
        except OSError as e:
            print(f"Could not prepare the restore ({e}); nothing was changed.")
            return 1

        # 3. Swap, with the server stopped; undo everything if a step fails.
        stopped, errors = stop_servers(running_servers() if service else [])
        if errors:
            print(f"{'; '.join(errors)}; nothing was changed.")
            return 1  # the finally below starts again the ones that did quit
        try:
            for n, rel in enumerate(rels):
                if fail_after is not None and n >= fail_after:
                    raise OSError("failure requested by the test")
                cur = live[rel]
                if cur.exists():
                    (aside / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(cur), str(aside / rel))
                    done.append(("aside", rel))
                shutil.move(str(staged[rel]), str(cur))
                done.append(("in", rel))
        except OSError as e:
            for step, rel in reversed(done):
                cur = live[rel]
                if step == "in":
                    shutil.move(str(cur), str(staged[rel]))
                else:
                    shutil.move(str(aside / rel), str(cur))
            print(f"The restore failed ({e}); everything was put back as it was.")
            return 1
    finally:
        left = []
        for path in staged.values():  # whatever was not moved in
            if path.is_dir():
                gone = remove_tree(path)  # copytree carried the read-only attribute over
            else:
                try:
                    if path.exists():
                        os.chmod(path, stat.S_IWRITE)
                        path.unlink()
                except OSError:
                    pass
                gone = not path.exists()
            if not gone:
                left.append(str(path))
        if aside.is_dir() and not any(f.is_file() for f in aside.rglob("*")) and not remove_tree(aside):
            left.append(str(aside))
        if left:
            print(f"Could not remove {left}: delete them by hand.")
        for error in start_servers(stopped):
            print(error + ".")
    print("Restored." + (f" The previous files are in {aside}." if aside.is_dir() else ""))
    return 0


# -- Task Scheduler --------------------------------------------------------------
TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Daily local backup of what the Rime input method has learned (tools/backup_learn.py).</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <Repetition>
        <Interval>PT2H</Interval>
        <Duration>P1D</Duration>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-01-01T00:30:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT40M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
      <WorkingDirectory>{cwd}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def install() -> int:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")  # no console window
    command = pythonw if pythonw.exists() else exe
    xml = TASK_XML.format(command=xml_escape(str(command)),
                          arguments=xml_escape(f'"{Path(__file__).resolve()}" --scheduled'),
                          cwd=xml_escape(str(ROOT)))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "task.xml"
        path.write_text(xml, encoding="utf-16")
        proc = subprocess.run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(path), "/F"],
                              capture_output=True)
    print((proc.stdout + proc.stderr).decode("mbcs", "replace").strip())
    if proc.returncode == 0:
        print(f"Task {TASK_NAME}: one backup a day, made when the PC has been idle for "
              f"{IDLE_SECONDS // 60} minutes (checked every 2 hours).")
    return proc.returncode


def uninstall() -> int:
    proc = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], capture_output=True)
    print((proc.stdout + proc.stderr).decode("mbcs", "replace").strip())
    return proc.returncode


# -- one run, and what the daily task does --------------------------------------
def write_marker(dest: Path, now: dt.datetime, what: str, errors: list[str]) -> None:
    """A failure nobody sees is a failure that repeats: leave a file in plain sight."""
    lines = ["島輝學習資料備份失敗", "",
             f"時間：{now:%Y-%m-%d %H:%M:%S}",
             f"備份：{what}",
             "原因："] + [f"  - {e}" for e in errors] + [
             "",
             "怎麼辦：",
             "  - 原因寫「held open by WeaselServer.exe」或「did not quit」：小狼毫的伺服器還開著，"
             "它和島輝共用詞庫。從語言設定移除小狼毫，或先結束它，再手動備份一次。",
             "  - 手動備份：python tools/backup_learn.py（輸入法會停 2-3 秒）",
             "  - 詳細紀錄：backups/learn/backup.log",
             "",
             "今天的排程不會再停止輸入法重試（只在伺服器沒有執行時才重試），明天起照常。",
             "下一次備份成功後，這個檔案會自動刪除。",
             "",
             f"failed_at={now.isoformat(timespec='seconds')}", ""]
    dest.mkdir(parents=True, exist_ok=True)
    (dest / MARKER).write_text("\n".join(lines), encoding="utf-8")


def clear_marker(dest: Path) -> None:
    try:
        (dest / MARKER).unlink()
    except FileNotFoundError:
        pass


def marker_day(dest: Path) -> dt.date | None:
    """The day of the last failure, if its marker is there."""
    path = dest / MARKER
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"^failed_at=(\d{4}-\d\d-\d\d)", text, re.M)
    if m:
        try:
            return dt.date.fromisoformat(m.group(1))
        except ValueError:  # a date like 2026-13-40 edited in by hand
            pass
    return dt.date.fromtimestamp(path.stat().st_mtime)  # edited by hand: its date will do


def run_once(root: Path, dest: Path, check: bool = True, service: bool = True,
             now: dt.datetime | None = None) -> int:
    """Back up, prune, log, and keep the failure marker up to date."""
    now = now or dt.datetime.now()
    try:
        target, manifest = backup(root, dest, check=check, now=now, service=service)
    except Exception as e:  # the scheduled task has no console: leave a trace
        log(f"FAILED {type(e).__name__}: {e}", dest)
        write_marker(dest, now, "（沒有完成）", [f"{type(e).__name__}: {e}"])
        return 1
    if manifest["ok"] and not manifest.get("shrunk"):
        removed, stuck = prune(dest, now.date())
        clear_marker(dest)
        log(f"ok {target.name}: {describe(manifest)}" + (f"; removed {len(removed)} old" if removed else "")
            + (f"; could not remove {len(stuck)} old: {stuck[:3]}" if stuck else ""), dest)
        return 0
    if manifest["ok"]:
        clear_marker(dest)
        log(f"WARNING {target.name}: far fewer entries than the previous backup ({describe(manifest)}); "
            f"nothing old was removed", dest)
        return 0
    write_marker(dest, now, target.name, manifest["errors"])
    log(f"BAD {target.name}: {manifest['errors']}", dest)
    return 1


def scheduled(root: Path, dest: Path, check: bool = True, now: dt.datetime | None = None,
              service: bool = True) -> int:
    """What the task runs every two hours: one good backup a day, the input
    method stopped at most once a day."""
    now = now or dt.datetime.now()
    today = now.strftime("%Y%m%d")
    if any(n.startswith(today) and m.get("ok") for n, m in backups(dest)):
        return 0  # today's backup exists
    if marker_day(dest) == now.date():
        # It failed today with the server stopped once already: do not take
        # the input method away again. Without a server there is nothing to
        # stop, so trying again costs nothing.
        if server_running():
            log(f"skipped: today's backup failed (see {MARKER}); the input method is not stopped "
                "again until tomorrow", dest)
            return 0
        return run_once(root, dest, check=check, service=False, now=now)
    if not wait_for(lambda: idle_seconds() >= IDLE_SECONDS, IDLE_WAIT, step=5):
        log("skipped: the PC was in use; trying again in two hours", dest)
        return 0
    return run_once(root, dest, check=check, service=service, now=now)


def main() -> int:
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--restore", metavar="NAME", help="a backup name from --list, or 'latest'")
    ap.add_argument("--yes", action="store_true", help="with --restore: really do it")
    ap.add_argument("--no-verify", action="store_true", help="skip reading the copy back")
    ap.add_argument("--scheduled", action="store_true",
                    help="what the daily task runs: once a day, only while the PC is idle")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)  # tests
    ap.add_argument("--no-service", action="store_true", help=argparse.SUPPRESS)  # tests
    ap.add_argument("--verify-worker", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--fail-after", type=int, help=argparse.SUPPRESS)  # tests
    args = ap.parse_args()
    if args.verify_worker:
        return verify_worker(args.verify_worker)
    dest = args.root / "backups" / "learn"
    if args.install:
        return install()
    if args.uninstall:
        return uninstall()
    if args.list:
        for name, m in backups(dest):
            state = "ok " if m.get("ok") else "BAD"
            print(f"{name}  {state} {describe(m)}" + (f"  {m.get('errors')}" if not m.get("ok") else ""))
        if (dest / MARKER).exists():
            print(f"{MARKER}: the last backup failed on {marker_day(dest)}; see {dest / MARKER}")
        return 0
    if args.restore:
        return restore(args.root, dest, args.restore, args.yes, service=not args.no_service,
                       check=not args.no_verify, fail_after=args.fail_after)
    if args.scheduled:
        return scheduled(args.root, dest, check=not args.no_verify, service=not args.no_service)
    if not args.no_service and server_running() and sys.stdout:
        print("The input method stops for 2-3 seconds while its databases are copied...")
    return run_once(args.root, dest, check=not args.no_verify, service=not args.no_service)


if __name__ == "__main__":
    sys.exit(main())
