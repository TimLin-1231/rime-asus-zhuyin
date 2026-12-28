"""Drive librime (the installed DaoHui's, else Weasel's, rime.dll) from Python
for automated tests.

The harness deploys a *copy* of the config into a private staging directory
(.harness/<name>/user), so the live IME and its learned data are never touched.
librime can only be initialised once per process; run one config per process.

librime errors: every log dir this process opened is in LOG_DIRS, and
error_lines() returns their glog ERROR/FATAL lines. Rime.close() prints how
many there were; a log dir with errors nobody read with error_lines() is kept
(not deleted by the next run of the same name).

RIME_TEST_RAW_KEYS=1 (tools/run_tests.py --both) stages every project config
with asus_lang/raw_keys: true, unless the test sets raw_keys itself.

RIME_HARNESS_DLL=<path to a rime.dll> loads that librime instead of the
installed one (to compare librime versions; keep the unpacked release outside
D:\\Document, e.g. under D:\\.rime-harness). Shared data still comes from the
installed IME.

Example:
    python tools/rime_harness.py --keys "su3cl3"
    python tools/rime_harness.py --config stock --schema bopomofo_tw --keys "su3cl3"
"""

from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import json
import os
import shutil
import re
import subprocess
import sys
import threading
import time
import winreg
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RIME_SRC = ROOT / "rime"
HARNESS_DIR = ROOT / ".harness"
# Short id of this checkout: log dirs under %TEMP% are per checkout, so two
# checkouts (worktrees, audit copies) never delete each other's logs.
ROOT_TAG = hashlib.sha256(str(ROOT).lower().encode("utf-8")).hexdigest()[:8]

# Files in rime/ that are runtime state, not configuration.
# asus_zhuyin.custom.yaml holds the live IME's personal settings (raw_keys):
# tests and evals measure the schema's defaults, and write their own with
# extra= when they need one.
# installation.yaml also holds the live IME's sync_dir: a staged user dir never
# syncs unless a test writes its own (extra=). daohui_sync_request is the
# settings app's sync request (lua/asus_sync.lua).
SKIP_NAMES = {"build", "sync", "installation.yaml", "user.yaml", "asus_zhuyin.custom.yaml",
              "daohui_sync_request", "daohui_sync_request.tmp", "daohui_learn_status"}
SKIP_SUFFIXES = (".userdb",)
# Imported by terra_pinyin.asus.dict.yaml; in rime/ only once the settings
# app's sync (or tools/build_lexicon.py) has written it.
SYNCED_STUB = ("terra_pinyin.synced.dict.yaml",
               "# Rime dictionary\n# encoding: utf-8\n# Empty stub (rime_harness.py).\n---\n"
               "name: terra_pinyin.synced\nversion: \"1\"\nsort: by_weight\n"
               "use_preset_vocabulary: false\n...\n")

# A key that librime does not finish within this many seconds ends the
# process (exit code KEY_TIMEOUT_EXIT): an endless loop in a Lua component
# once ran for three days and filled the disk with logs. The first key of a
# session loads the dictionaries and the language model, well under this.
KEY_TIMEOUT = float(os.environ.get("RIME_KEY_TIMEOUT", "30"))
KEY_TIMEOUT_EXIT = 124

# Every librime log dir opened in this process, in order. glog writes all
# sessions of a process into the FIRST session's dir, so error_lines() has to
# read all of them.
LOG_DIRS: list[Path] = []
# An ERROR/FATAL line. glog (librime <= 1.17, DaoHui's 1.13.1):
#   E20261211 02:28:10.643000 1234 file.cc:12] message
# librime 1.18+ (spdlog; master since 2026-12-10 its own writer, same lines;
# files <app>.<yyyymmdd[-hhmmss]>.<pid>.<SEVERITY>.log):
#   [2026-12-11 02:28:10.643] [rime.name] [error] [file.cc:12] message
ERROR_LINE = re.compile(r"^(?:[EF]\d{8} |\[\d{4}-\d\d-\d\d [\d:.]+\] \[[^\]]*\] \[(?:error|critical)\] )")
# Written into a log dir whose error lines nobody has read with error_lines();
# the next run of the same name then logs to <name>~2 (up to KEEP_UNREAD dirs).
UNREAD_MARK = "UNREAD_ERRORS.txt"
KEEP_UNREAD = 5
_READ: set[str] = set()      # error lines handed out by error_lines()
_REPORTED: set[str] = set()  # error lines a close() already printed

RAW_KEYS_ENV = "RIME_TEST_RAW_KEYS"
CUSTOM = "asus_zhuyin.custom.yaml"

# X11 keysyms / masks used by librime.
XK = {
    "space": 0x20, "Return": 0xFF0D, "Escape": 0xFF1B, "BackSpace": 0xFF08,
    "Tab": 0xFF09, "Left": 0xFF51, "Up": 0xFF52, "Right": 0xFF53, "Down": 0xFF54,
    "Page_Up": 0xFF55, "Page_Down": 0xFF56, "Home": 0xFF50, "End": 0xFF57,
    "Shift_L": 0xFFE1, "Shift_R": 0xFFE2, "Control_L": 0xFFE3, "Control_R": 0xFFE4,
    "Caps_Lock": 0xFFE5, "F23": 0xFFD4, "F24": 0xFFD5, "KP_Enter": 0xFF8D, "Insert": 0xFF63,
    "KP_Multiply": 0xFFAA, "KP_Add": 0xFFAB, "KP_Subtract": 0xFFAD, "KP_Decimal": 0xFFAE,
    "KP_Divide": 0xFFAF, **{f"KP_{i}": 0xFFB0 + i for i in range(10)},
}
SHIFT_MASK, CONTROL_MASK, RELEASE_MASK = 1 << 0, 1 << 2, 1 << 30

Bool = C.c_int
RimeSessionId = C.c_size_t


class RimeTraits(C.Structure):
    _fields_ = [
        ("data_size", C.c_int),
        ("shared_data_dir", C.c_char_p),
        ("user_data_dir", C.c_char_p),
        ("distribution_name", C.c_char_p),
        ("distribution_code_name", C.c_char_p),
        ("distribution_version", C.c_char_p),
        ("app_name", C.c_char_p),
        ("modules", C.POINTER(C.c_char_p)),
        ("min_log_level", C.c_int),
        ("log_dir", C.c_char_p),
        ("prebuilt_data_dir", C.c_char_p),
        ("staging_dir", C.c_char_p),
    ]


class RimeComposition(C.Structure):
    _fields_ = [
        ("length", C.c_int), ("cursor_pos", C.c_int),
        ("sel_start", C.c_int), ("sel_end", C.c_int),
        ("preedit", C.c_char_p),
    ]


class RimeCandidate(C.Structure):
    _fields_ = [("text", C.c_char_p), ("comment", C.c_char_p), ("reserved", C.c_void_p)]


class RimeMenu(C.Structure):
    _fields_ = [
        ("page_size", C.c_int), ("page_no", C.c_int), ("is_last_page", Bool),
        ("highlighted_candidate_index", C.c_int), ("num_candidates", C.c_int),
        ("candidates", C.POINTER(RimeCandidate)), ("select_keys", C.c_char_p),
    ]


class RimeCommit(C.Structure):
    _fields_ = [("data_size", C.c_int), ("text", C.c_char_p)]


class RimeContext(C.Structure):
    _fields_ = [
        ("data_size", C.c_int),
        ("composition", RimeComposition),
        ("menu", RimeMenu),
        ("commit_text_preview", C.c_char_p),
        ("select_labels", C.POINTER(C.c_char_p)),
    ]


class RimeStatus(C.Structure):
    _fields_ = [
        ("data_size", C.c_int),
        ("schema_id", C.c_char_p), ("schema_name", C.c_char_p),
        ("is_disabled", Bool), ("is_composing", Bool), ("is_ascii_mode", Bool),
        ("is_full_shape", Bool), ("is_simplified", Bool), ("is_traditional", Bool),
        ("is_ascii_punct", Bool),
    ]


_F = C.CFUNCTYPE
_P = C.POINTER
# Order must match rime_api.h of librime 1.13.1 exactly.
_API_FIELDS = [
    ("data_size", C.c_int),
    ("setup", _F(None, _P(RimeTraits))),
    ("set_notification_handler", C.c_void_p),
    ("initialize", _F(None, _P(RimeTraits))),
    ("finalize", _F(None)),
    ("start_maintenance", _F(Bool, Bool)),
    ("is_maintenance_mode", _F(Bool)),
    ("join_maintenance_thread", _F(None)),
    ("deployer_initialize", _F(None, _P(RimeTraits))),
    ("prebuild", _F(Bool)),
    ("deploy", _F(Bool)),
    ("deploy_schema", _F(Bool, C.c_char_p)),
    ("deploy_config_file", _F(Bool, C.c_char_p, C.c_char_p)),
    ("sync_user_data", _F(Bool)),
    ("create_session", _F(RimeSessionId)),
    ("find_session", _F(Bool, RimeSessionId)),
    ("destroy_session", _F(Bool, RimeSessionId)),
    ("cleanup_stale_sessions", _F(None)),
    ("cleanup_all_sessions", _F(None)),
    ("process_key", _F(Bool, RimeSessionId, C.c_int, C.c_int)),
    ("commit_composition", _F(Bool, RimeSessionId)),
    ("clear_composition", _F(None, RimeSessionId)),
    ("get_commit", _F(Bool, RimeSessionId, _P(RimeCommit))),
    ("free_commit", _F(Bool, _P(RimeCommit))),
    ("get_context", _F(Bool, RimeSessionId, _P(RimeContext))),
    ("free_context", _F(Bool, _P(RimeContext))),
    ("get_status", _F(Bool, RimeSessionId, _P(RimeStatus))),
    ("free_status", _F(Bool, _P(RimeStatus))),
    ("set_option", _F(None, RimeSessionId, C.c_char_p, Bool)),
    ("get_option", _F(Bool, RimeSessionId, C.c_char_p)),
    ("set_property", _F(None, RimeSessionId, C.c_char_p, C.c_char_p)),
    ("get_property", _F(Bool, RimeSessionId, C.c_char_p, C.c_char_p, C.c_size_t)),
    ("get_schema_list", C.c_void_p),
    ("free_schema_list", C.c_void_p),
    ("get_current_schema", _F(Bool, RimeSessionId, C.c_char_p, C.c_size_t)),
    ("select_schema", _F(Bool, RimeSessionId, C.c_char_p)),
    ("schema_open", C.c_void_p),
    ("config_open", C.c_void_p),
    ("config_close", C.c_void_p),
    ("config_get_bool", C.c_void_p),
    ("config_get_int", C.c_void_p),
    ("config_get_double", C.c_void_p),
    ("config_get_string", C.c_void_p),
    ("config_get_cstring", C.c_void_p),
    ("config_update_signature", C.c_void_p),
    ("config_begin_map", C.c_void_p),
    ("config_next", C.c_void_p),
    ("config_end", C.c_void_p),
    ("simulate_key_sequence", _F(Bool, RimeSessionId, C.c_char_p)),
    ("register_module", C.c_void_p),
    ("find_module", C.c_void_p),
    ("run_task", _F(Bool, C.c_char_p)),
    ("get_shared_data_dir", C.c_void_p),
    ("get_user_data_dir", C.c_void_p),
    ("get_sync_dir", C.c_void_p),
    ("get_user_id", C.c_void_p),
    ("get_user_data_sync_dir", C.c_void_p),
    ("config_init", C.c_void_p),
    ("config_load_string", C.c_void_p),
    ("config_set_bool", C.c_void_p),
    ("config_set_int", C.c_void_p),
    ("config_set_double", C.c_void_p),
    ("config_set_string", C.c_void_p),
    ("config_get_item", C.c_void_p),
    ("config_set_item", C.c_void_p),
    ("config_clear", C.c_void_p),
    ("config_create_list", C.c_void_p),
    ("config_create_map", C.c_void_p),
    ("config_list_size", C.c_void_p),
    ("config_begin_list", C.c_void_p),
    ("get_input", _F(C.c_char_p, RimeSessionId)),
    ("get_caret_pos", _F(C.c_size_t, RimeSessionId)),
    ("select_candidate", _F(Bool, RimeSessionId, C.c_size_t)),
    ("get_version", _F(C.c_char_p)),
]


class RimeApi(C.Structure):
    _fields_ = _API_FIELDS


# Installs that register a WeaselRoot (the folder with rime.dll and data/),
# tried in this order: DaoHui first, so that the tests keep working once the
# old Weasel is uninstalled. Both ship the same librime build.
INSTALL_KEYS = (r"SOFTWARE\WOW6432Node\DaoHui", r"SOFTWARE\WOW6432Node\Rime\Weasel")


def weasel_root() -> Path:
    """The installed IME folder holding rime.dll and data/ (DaoHui, else Weasel)."""
    tried = []
    for sub in INSTALL_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub) as k:
                root = Path(winreg.QueryValueEx(k, "WeaselRoot")[0])
        except OSError:
            tried.append(f"HKLM\\{sub} has no WeaselRoot")
            continue
        if (root / "rime.dll").is_file():
            return root
        tried.append(f"HKLM\\{sub} WeaselRoot {root} has no rime.dll")
    raise RuntimeError("rime_harness: no installed rime.dll found; install DaoHui (or Weasel). "
                       + "; ".join(tried))


DLL_ENV = "RIME_HARNESS_DLL"


def rime_dll(root: Path | None = None) -> Path:
    """The rime.dll to load: $RIME_HARNESS_DLL if set, else the install's."""
    alt = os.environ.get(DLL_ENV)
    if alt:
        p = Path(alt)
        if not p.is_file():
            raise RuntimeError(f"rime_harness: {DLL_ENV}={alt} is not a file")
        return p
    return (root or weasel_root()) / "rime.dll"


# DaoHui's installer puts this project's own files on top of the stock Rime
# data (tools/package_daohui_data.py). A user dir staged by this harness must
# not see them: a file that a test leaves out (exclude=, e.g. grammar.yaml for
# an ablation) or that is missing from rime/ would silently come from the
# installed release instead, and config "stock" would no longer be stock Rime.
PRODUCT_FILE = re.compile(
    r"^(asus_[^/]*|grammar\.yaml|shortcuts\.example\.txt|DAOHUI_DATA_LICENSES\.txt|FILES\.txt"
    r"|terra_pinyin\.(asus|mcb|tw|personal|synced)\.dict\.yaml|lua/.*|opencc/asus_[^/]*|preview/.*)$")
# default.yaml / weasel.yaml: the product's root __patch is appended after this.
PRODUCT_PATCH = re.compile(r"\r?\n# -{10,}\r?\n# 島輝 DaoHui product defaults")
STOCK_RULES = 1  # bump when PRODUCT_FILE / PRODUCT_PATCH change


def stock_data_dir(root: Path | None = None) -> Path:
    """The installed shared data without DaoHui's product layer, cached as
    .harness/_stock/<id>; rebuilt when the install changes."""
    root = root or weasel_root()
    src = root / "data"
    files = sorted((p.relative_to(src).as_posix(), p) for p in src.rglob("*") if p.is_file())
    stamp = json.dumps({"rules": STOCK_RULES, "src": str(src),
                        "files": [(rel, p.stat().st_size, p.stat().st_mtime_ns) for rel, p in files]})
    tag = hashlib.sha256(str(src).lower().encode("utf-8")).hexdigest()[:8]
    # Resolved: .harness may be a junction, and an ASCII path is safest for librime.
    out = (HARNESS_DIR / "_stock").resolve() / tag
    stamp_file = out / ".stamp.json"
    if stamp_file.exists() and stamp_file.read_text(encoding="utf-8") == stamp:
        return out
    tmp = out.parent / f"{tag}.tmp-{os.getpid()}"
    for stale in out.parent.glob(f"{tag}.tmp-*"):  # earlier processes' leftovers
        if stale != tmp:
            shutil.rmtree(stale, ignore_errors=True)
    shutil.rmtree(tmp, ignore_errors=True)
    for rel, p in files:
        if PRODUCT_FILE.match(rel):
            continue
        dst = tmp / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if "/" not in rel and rel.endswith(".yaml"):
            text = p.read_bytes().decode("utf-8")
            m = PRODUCT_PATCH.search(text)
            if m:
                dst.write_bytes((text[:m.start()].rstrip() + "\n").encode("utf-8"))
                continue
        shutil.copy2(p, dst)
    (tmp / ".stamp.json").write_text(stamp, encoding="utf-8")
    # Never delete the old copy in place: another librime process (a test's
    # child, another checkout's suite) may be reading it. Move it aside, put the
    # new one in, then try to delete the old one; leftovers are retried later.
    for old in out.parent.glob(f"{tag}.old-*"):
        shutil.rmtree(old, ignore_errors=True)
    aside = out.parent / f"{tag}.old-{os.getpid()}"
    try:
        if out.exists():
            out.rename(aside)
        tmp.rename(out)
    except OSError:  # held open, or another process swapped it meanwhile
        if out.exists() and (out / ".stamp.json").exists() \
                and (out / ".stamp.json").read_text(encoding="utf-8") == stamp:
            shutil.rmtree(tmp, ignore_errors=True)
            return out
        return tmp  # complete and private to this process; removed by the next rebuild
    shutil.rmtree(aside, ignore_errors=True)
    return out


def _under_harness(path: Path) -> bool:
    for p, base in ((path, HARNESS_DIR), (path.resolve(), HARNESS_DIR.resolve())):
        try:
            p.relative_to(base)
            return True
        except ValueError:
            pass
    return False


# -- librime's logs ------------------------------------------------------------
def _log_base() -> Path:
    # glog cannot open non-ASCII paths on Windows, so log under %TEMP%.
    return Path(os.environ["TEMP"]) / "rime.harness" / ROOT_TAG


def _fresh_log_dir(name: str) -> Path:
    """An empty log dir for a run called name, registered in LOG_DIRS.

    A dir of an earlier run that still holds unread error lines (UNREAD_MARK)
    is kept; this run then takes the next free <name>~<n>. A dir this process
    already opened is reused as is (glog may still be writing into it)."""
    base = _log_base()
    slots = [base / (name if i == 1 else f"{name}~{i}") for i in range(1, KEEP_UNREAD + 1)]
    chosen = None
    for d in slots:
        if d in LOG_DIRS:
            chosen = d
            break
        if not (d / UNREAD_MARK).exists():
            shutil.rmtree(d, ignore_errors=True)
            chosen = d
            break
    if chosen is None:  # every slot holds unread errors: give up the oldest
        chosen = min(slots, key=lambda d: (d / UNREAD_MARK).stat().st_mtime)
        sys.stderr.write(f"rime_harness: {KEEP_UNREAD} log dirs of {name!r} hold unread errors; "
                         f"deleting the oldest, {chosen}\n")
        shutil.rmtree(chosen, ignore_errors=True)
    chosen.mkdir(parents=True, exist_ok=True)
    if chosen not in LOG_DIRS:
        LOG_DIRS.append(chosen)
    return chosen


def _scan_errors(dirs) -> list[tuple[Path, str]]:
    """(dir, line) for each distinct glog ERROR/FATAL line, oldest first."""
    seen: set[str] = set()
    found: list[tuple[Path, str]] = []
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if not f.is_file() or f.name == UNREAD_MARK:
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                if ERROR_LINE.match(line) and line not in seen:
                    seen.add(line)
                    found.append((d, line))
    found.sort(key=lambda dl: dl[1][1:25])  # yyyymmdd hh:mm:ss.uuuuuu
    return found


def error_lines(dirs=None) -> list[str]:
    """The distinct glog ERROR/FATAL lines of dirs (default: every log dir this
    process opened, LOG_DIRS), oldest first. Reading them marks those dirs as
    read: the next run of the same name may delete them again."""
    dirs = list(LOG_DIRS) if dirs is None else [Path(d) for d in dirs]
    lines = [line for _, line in _scan_errors(dirs)]
    _READ.update(lines)
    for d in dirs:
        try:
            (d / UNREAD_MARK).unlink()
        except OSError:
            pass
    return lines


def _report_errors() -> None:
    """After a session: say on stderr how many new error lines librime logged,
    and mark the dirs holding unread ones so that they are kept."""
    found = _scan_errors(LOG_DIRS)
    new = [line for _, line in found if line not in _REPORTED]
    _REPORTED.update(new)
    if new:
        dirs = sorted({str(d) for d, line in found if line in new})
        sys.stderr.write(f"rime_harness: {len(new)} error log line(s), first: {new[0]}\n"
                         f"rime_harness: logs kept in {', '.join(dirs)}\n")
        # The segmentor's safety net (asus_lang.lua) hides an endless loop
        # behind a poor conversion; say so wherever it happened.
        trips = sum("did not settle" in line for line in new)
        if trips:
            sys.stderr.write(f"rime_harness: the segmentation guard tripped {trips} time(s); "
                             f"see {', '.join(dirs)}\n")
    unread: dict[Path, list[str]] = {}
    for d, line in found:
        if line not in _READ:
            unread.setdefault(d, []).append(line)
    for d, lines in unread.items():
        try:
            (d / UNREAD_MARK).write_text(
                f"{len(lines)} librime error line(s) not read with rime_harness.error_lines(); "
                f"this folder is kept until then.\nfirst: {lines[0]}\n", encoding="utf-8")
        except OSError:
            pass


def _link_or_copy(src: Path, dst: Path) -> None:
    """Copy small files; hard-link large ones from a private cache copy.

    Linking straight to rime/ would make staged links undeletable while the
    live Weasel server keeps the original memory-mapped.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    if src.stat().st_size < (1 << 20):
        shutil.copy2(src, dst)
        return
    cached = HARNESS_DIR / "_cache" / src.name
    st = src.stat()
    if not cached.exists() or cached.stat().st_size != st.st_size \
            or cached.stat().st_mtime < st.st_mtime:
        cached.parent.mkdir(parents=True, exist_ok=True)
        # Whole or not at all: another test may be staging the same file.
        part = cached.with_name(f"{cached.name}.{os.getpid()}.tmp")
        shutil.copy2(src, part)
        try:
            os.replace(part, cached)
        except OSError:  # the old copy is in use
            part.unlink(missing_ok=True)
            shutil.copy2(src, dst)
            return
    try:
        os.link(cached, dst)
    except OSError:
        shutil.copy2(cached, dst)


def _patch_map(text: str | None):
    """The patch: mapping of a custom file's text, or None."""
    import yaml  # only needed in raw-keys mode
    try:
        doc = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        return None
    patch = doc.get("patch") if isinstance(doc, dict) else None
    return patch if isinstance(patch, dict) else None


def _sets_raw_keys(text: str | None) -> bool:
    patch = _patch_map(text)
    return patch is not None and ("asus_lang/raw_keys" in patch or isinstance(patch.get("asus_lang"), dict))


def _with_raw_keys(text: str | None) -> str | None:
    """A custom file's text with asus_lang/raw_keys: true added (a new file if
    text is None); None when the test sets raw_keys itself or the file is not
    a plain block-style patch map (an empty or malformed file a test checks)."""
    if text is None:
        return "patch:\n  asus_lang/raw_keys: true\n"
    patch = _patch_map(text)
    if patch is None or _sets_raw_keys(text):
        return None
    m = re.search(r"^patch:[ \t]*(#.*)?\r?\n", text, re.M)
    if not m:
        return None
    rest = text[m.end():]
    ind = re.search(r"^([ \t]+)[^\s#]", rest, re.M)
    new = text[:m.end()] + f"{ind.group(1) if ind else '  '}asus_lang/raw_keys: true\n" + rest
    return new if _patch_map(new) == {"asus_lang/raw_keys": True, **patch} else None


def stage_user_dir(name: str, config: str, with_userdb: bool = False,
                   exclude: tuple[str, ...] = (), extra: dict[str, str] | None = None) -> Path:
    """Create .harness/<name>/user from rime/ ("project") or empty ("stock").

    exclude: top-level names to leave out (e.g. "grammar.yaml" for ablations).
    extra: additional files to write, {relative path: text}.
    """
    user = HARNESS_DIR / name / "user"
    trash = HARNESS_DIR / "_trash"
    if trash.exists():
        shutil.rmtree(trash, ignore_errors=True)  # best effort
    if user.exists():
        try:
            shutil.rmtree(user)
        except PermissionError:
            # A hard link whose target the live Weasel keeps mapped cannot be
            # deleted; the directory can still be moved out of the way. If even
            # that fails (handle still held, e.g. by a scanner), use a fresh dir.
            try:
                trash.mkdir(parents=True, exist_ok=True)
                user.rename(trash / f"{name}-{time.time_ns()}")
            except OSError:  # (or another test just emptied the trash)
                user = HARNESS_DIR / f"{name}-{os.getpid()}" / "user"
                shutil.rmtree(user, ignore_errors=True)
    user.mkdir(parents=True)
    if config == "project":
        for src in RIME_SRC.rglob("*"):
            rel = src.relative_to(RIME_SRC)
            top = rel.parts[0]
            if (top in SKIP_NAMES or top in exclude or top.endswith(SKIP_SUFFIXES)
                    or not src.is_file()):
                continue
            _link_or_copy(src, user / rel)
        if not (user / SYNCED_STUB[0]).exists():
            (user / SYNCED_STUB[0]).write_bytes(SYNCED_STUB[1].encode("utf-8"))
        if with_userdb:
            for db in RIME_SRC.glob("*.userdb"):
                # The live Weasel keeps the leveldb files open; robocopy can
                # still read them where Python's open() is denied. LOCK is
                # skipped (leveldb recreates it). Exit codes < 8 mean success.
                rc = subprocess.run(["robocopy", str(db), str(user / db.name), "/E",
                                     "/R:1", "/W:1", "/XF", "LOCK", "/NFL", "/NDL", "/NJH",
                                     "/NJS", "/NP"], capture_output=True).returncode
                if rc >= 8:
                    raise RuntimeError(f"robocopy {db} failed with code {rc}")
    elif config != "stock":
        raise ValueError(f"unknown config {config!r}")
    if config == "project" and os.environ.get(RAW_KEYS_ENV) == "1" and CUSTOM not in exclude:
        extra = dict(extra or {})
        text = extra.get(CUSTOM)
        new = _with_raw_keys(text)
        if new is not None:
            extra[CUSTOM] = new
        elif not _sets_raw_keys(text):
            sys.stderr.write(f"rime_harness: {RAW_KEYS_ENV}=1: {name}: {CUSTOM} is not a plain patch "
                             f"map; left as the test wrote it (raw_keys not added)\n")
    for rel, text in (extra or {}).items():
        (user / rel).parent.mkdir(parents=True, exist_ok=True)
        (user / rel).write_text(text, encoding="utf-8")
    return user


@dataclass
class Snapshot:
    """What the user would see after a key sequence."""
    input: str
    preedit: str
    preview: str
    candidates: list[tuple[str, str]] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    highlighted: int = 0
    ascii_mode: bool = False
    composing: bool = False
    committed: str = ""

    @property
    def top(self) -> str:
        return self.candidates[0][0] if self.candidates else ""


class Rime:
    def __init__(self, user_dir: Path, log_name: str = "harness", shared_data: Path | None = None):
        """shared_data: default the install's data/; for a user dir staged by
        this harness, that data without DaoHui's product layer (stock_data_dir)."""
        root = weasel_root()
        if shared_data is None:
            shared_data = stock_data_dir(root) if _under_harness(Path(user_dir)) else root / "data"
        self.shared_data = shared_data
        self.dll = C.CDLL(str(rime_dll(root)))
        self.dll.rime_get_api.restype = _P(RimeApi)
        self.api = self.dll.rime_get_api().contents
        log_dir = _fresh_log_dir(log_name)
        self.log_dir = log_dir
        # Keep references alive for the lifetime of librime.
        self._strings = [str(shared_data).encode(), str(user_dir).encode(),
                         str(log_dir).encode()]
        t = RimeTraits()
        t.data_size = C.sizeof(RimeTraits) - C.sizeof(C.c_int)
        t.shared_data_dir, t.user_data_dir, t.log_dir = self._strings
        t.distribution_name = b"Rime Harness"
        t.distribution_code_name = b"harness"
        t.distribution_version = b"0.1"
        t.app_name = f"rime.{log_name}".encode()
        # WARNING and up: the tests only look for errors, and INFO logs of a
        # long eval grew to hundreds of GB under %TEMP%. (RIME_LOG_LEVEL=0 for
        # a short debugging session, e.g. with asus_lang/debug: true.)
        t.min_log_level = int(os.environ.get("RIME_LOG_LEVEL", "1"))
        self.traits = t
        self.api.setup(C.byref(t))
        self.api.initialize(C.byref(t))
        if self.api.start_maintenance(1):
            self.api.join_maintenance_thread()
        self.session = self.api.create_session()
        self.committed: list[str] = []
        self._typed: list[str] = []  # keys since the last clear(), for the watchdog
        self._deadline: float | None = None
        threading.Thread(target=self._watchdog, daemon=True).start()

    def _watchdog(self) -> None:
        while True:
            time.sleep(0.5)
            deadline = self._deadline
            if deadline is not None and time.monotonic() > deadline:
                # Only the shape of the keys: held-out sets must not be shown.
                shape = re.sub(r"[a-z]", "a", re.sub(r"[A-Z]", "A", re.sub(r"[0-9]", "0", "".join(self._typed))))
                sys.stderr.write(f"\nrime_harness: process_key did not return within {KEY_TIMEOUT:g} s "
                                 f"(key {len(self._typed)} of this input, shape {shape!r}); "
                                 f"librime is stuck, giving up. Logs: {self.log_dir}\n")
                sys.stderr.flush()
                os._exit(KEY_TIMEOUT_EXIT)

    @property
    def version(self) -> str:
        return self.api.get_version().decode()

    def select_schema(self, schema_id: str) -> bool:
        return bool(self.api.select_schema(self.session, schema_id.encode()))

    def current_schema(self) -> str:
        buf = C.create_string_buffer(256)
        self.api.get_current_schema(self.session, buf, 256)
        return buf.value.decode()

    # -- input -------------------------------------------------------------
    def key(self, name_or_char: str, mask: int = 0) -> bool:
        code = XK.get(name_or_char)
        if code is None:
            assert len(name_or_char) == 1, name_or_char
            code = ord(name_or_char)
        if not mask & RELEASE_MASK:
            self._typed.append(name_or_char if len(name_or_char) == 1 else f"<{name_or_char}>")
        self._deadline = time.monotonic() + KEY_TIMEOUT
        handled = bool(self.api.process_key(self.session, code, mask))
        self._deadline = None
        self._drain_commit()
        return handled

    def tap(self, name: str, hold_ms: float = 30) -> None:
        """Press and release a key (used for modifier taps)."""
        mask = SHIFT_MASK if name.startswith("Shift") else (
            CONTROL_MASK if name.startswith("Control") else 0)
        self.key(name, 0)
        time.sleep(hold_ms / 1000)
        self.key(name, mask | RELEASE_MASK)

    def double_tap(self, first: str = "Shift_L", second: str = "Shift_L", gap_ms: float = 0) -> str:
        """Tap Shift twice, quickly; returns how long that took. The scripts
        go by the real clock (300 ms for a tap, 400 ms from one to the next):
        on a computer whose processors are all taken, two taps took up to a
        second and were rightly not one double tap (2026-12-24, while
        something was being compiled). So this thread goes before the others
        for that moment, and taps that were too slow all the same, and
        changed nothing, are made again."""
        before = self.get_option("ascii_mode")
        k32 = C.WinDLL("kernel32")
        k32.GetCurrentThread.restype = C.c_void_p
        k32.GetThreadPriority.argtypes = [C.c_void_p]
        k32.SetThreadPriority.argtypes = [C.c_void_p, C.c_int]
        thread = k32.GetCurrentThread()
        priority, times = k32.GetThreadPriority(thread), []
        while len(times) < 8:
            k32.SetThreadPriority(thread, 15)  # THREAD_PRIORITY_TIME_CRITICAL
            start = time.perf_counter()
            self.tap(first)
            time.sleep(gap_ms / 1000)
            self.tap(second)
            times.append((time.perf_counter() - start) * 1000)
            k32.SetThreadPriority(thread, priority)
            if times[-1] <= 300 or self.get_option("ascii_mode") != before:
                break
            time.sleep(0.6)
        return "taps took " + ", ".join(f"{t:.0f}" for t in times) + " ms"

    def type(self, keys: str) -> None:
        """Type printable ASCII keys one by one (space included)."""
        for ch in keys:
            self.key(ch)

    def clear(self) -> None:
        self.api.clear_composition(self.session)
        self.committed.clear()
        self._typed.clear()

    def caret(self) -> int:
        return int(self.api.get_caret_pos(self.session))

    def set_option(self, name: str, value: bool) -> None:
        self.api.set_option(self.session, name.encode(), int(value))

    def get_option(self, name: str) -> bool:
        return bool(self.api.get_option(self.session, name.encode()))

    def set_property(self, name: str, value: str) -> None:
        self.api.set_property(self.session, name.encode(), value.encode("utf-8"))

    def get_property(self, name: str, size: int = 1 << 16) -> str:
        buf = C.create_string_buffer(size)
        if not self.api.get_property(self.session, name.encode(), buf, size):
            return ""
        return buf.value.decode("utf-8")

    def _drain_commit(self) -> None:
        commit = RimeCommit()
        commit.data_size = C.sizeof(RimeCommit) - C.sizeof(C.c_int)
        if self.api.get_commit(self.session, C.byref(commit)):
            self.committed.append(commit.text.decode())
            self.api.free_commit(C.byref(commit))

    # -- output ------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        ctx = RimeContext()
        ctx.data_size = C.sizeof(RimeContext) - C.sizeof(C.c_int)
        status = RimeStatus()
        status.data_size = C.sizeof(RimeStatus) - C.sizeof(C.c_int)
        snap = Snapshot(input=(self.api.get_input(self.session) or b"").decode(),
                        preedit="", preview="", committed="".join(self.committed))
        if self.api.get_context(self.session, C.byref(ctx)):
            comp, menu = ctx.composition, ctx.menu
            snap.preedit = (comp.preedit or b"").decode()
            snap.preview = (ctx.commit_text_preview or b"").decode()
            snap.highlighted = menu.highlighted_candidate_index
            for i in range(menu.num_candidates):
                c = menu.candidates[i]
                snap.candidates.append(((c.text or b"").decode(), (c.comment or b"").decode()))
                if ctx.select_labels:
                    snap.labels.append(ctx.select_labels[i].decode())
            self.api.free_context(C.byref(ctx))
        if self.api.get_status(self.session, C.byref(status)):
            snap.ascii_mode = bool(status.is_ascii_mode)
            snap.composing = bool(status.is_composing)
            self.api.free_status(C.byref(status))
        return snap

    def close(self) -> None:
        self.api.destroy_session(self.session)
        self.api.finalize()
        _report_errors()


def sync_user_data(user_dir: Path, log_name: str = "harness-sync") -> tuple[bool, Path]:
    """librime's own sync (RimeSyncUserData) on user_dir, without a session,
    as DaoHuiDeployer /sync and Squirrel --sync do: backs up the user dicts
    (*.userdb) and config files to <sync_dir>/<installation_id>/ and merges
    every <sync_dir>/*/<dict>.userdb.txt. Once per process, like Rime().
    Returns (started, log dir)."""
    root = weasel_root()
    shared = stock_data_dir(root) if _under_harness(Path(user_dir)) else root / "data"
    dll = C.CDLL(str(rime_dll(root)))
    dll.rime_get_api.restype = _P(RimeApi)
    api = dll.rime_get_api().contents
    log_dir = _fresh_log_dir(log_name)
    strings = [str(shared).encode(), str(user_dir).encode(), str(log_dir).encode()]
    t = RimeTraits()
    t.data_size = C.sizeof(RimeTraits) - C.sizeof(C.c_int)
    t.shared_data_dir, t.user_data_dir, t.log_dir = strings
    t.distribution_name, t.distribution_code_name, t.distribution_version = b"Rime Harness", b"harness", b"0.1"
    t.app_name = f"rime.{log_name}".encode()
    t.min_log_level = int(os.environ.get("RIME_LOG_LEVEL", "1"))
    api.setup(C.byref(t))
    api.initialize(C.byref(t))
    if api.start_maintenance(1):
        api.join_maintenance_thread()
    ok = bool(api.sync_user_data())
    api.join_maintenance_thread()
    api.finalize()
    _report_errors()
    return ok, log_dir


def open_rime(name: str = "default", config: str = "project",
              schema: str = "asus_zhuyin", with_userdb: bool = False,
              exclude: tuple[str, ...] = (), extra: dict[str, str] | None = None) -> Rime:
    user = stage_user_dir(name, config, with_userdb, exclude, extra)
    rime = Rime(user, log_name=name)
    if not rime.select_schema(schema) or rime.current_schema() != schema:
        raise RuntimeError(f"schema {schema!r} not available (got {rime.current_schema()!r}); "
                           f"see {rime.log_dir}")
    return rime


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", choices=["project", "stock"], default="project")
    ap.add_argument("--schema", default="asus_zhuyin")
    ap.add_argument("--keys", action="append", default=[], help="key sequence; repeatable")
    ap.add_argument("--expand", action="store_true", help="press Down after typing")
    args = ap.parse_args()
    rime = open_rime(f"cli-{args.config}", args.config, args.schema)
    print(f"librime {rime.version}, schema {rime.current_schema()}")
    for keys in args.keys:
        rime.clear()
        rime.type(keys)
        if args.expand:
            rime.key("Down")
        print(json.dumps(rime.snapshot().__dict__, ensure_ascii=False))
    rime.close()


if __name__ == "__main__":
    main()
