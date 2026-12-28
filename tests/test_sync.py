"""Multi-device sync of the learned data (lua/asus_sync.lua, lua/asus_learn.lua).

Three staged devices, used one after another (each step in its own process:
librime initialises once per process), one sync folder under
D:\\.rime-harness\\sync-test (never a real cloud folder). Its name is Chinese, as
Google Drive's is on a Chinese Windows: installation.yaml has it in UTF-8,
io.open wants the system's encoding.
  A, B  installation.yaml with sync_dir (installation_id dev-a, dev-b)
  C     no sync_dir (dev-c; librime 1.18+ then writes <user dir>/sync, and the
        user dir has Chinese in its path too); at the end it is given one, with
        a plain name, while the input method runs
  D     a folder of its own, where a made-up device (dev-z) has about a year's
        learning: taken in a little at each key press, never while composing
The settings app's part is played by the test: it makes the device folders
and writes daohui_sync_request (a new first line + the other devices' ids).

    python tests/test_sync.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import rime_harness as rh  # noqa: E402
from eval_learn import Typist  # noqa: E402
from profile_lua import cpu_clock  # noqa: E402
from rime_harness import CONTROL_MASK, SHIFT_MASK, XK  # noqa: E402
from zhuyin import reading_keys  # noqa: E402

XK["Delete"] = 0xFFFF
XK["F20"] = 0xFFD1  # the dumper below
XK["F19"] = 0xFFD0  # does nothing: a key press for asus_sync.lua to work at
SYNC = Path(r"D:\.rime-harness\sync-test\test_sync\我的雲端硬碟")
SYNC_C = Path(r"D:\.rime-harness\sync-test\test_sync_c")
SYNC_D = Path(r"D:\.rime-harness\sync-test\test_sync_d")
DEVICES = {"a": "dev-a", "b": "dev-b", "c": "dev-c", "d": "dev-d"}
REQUEST = "daohui_sync_request"
RECEIPT = "daohui_learn_status"
APP, TEACH = "請重新啟動應用程式", "我把程式碼上傳到伺服器了"
HALF_LIFE = 90 * 86400
BIG, PAIRS = 20000, 300  # dev-z's words, and its corrections that it forgets later
MAX_KEY_MS = 150         # CPU time of any key press; in one go D's import takes over 500 ms

# Test only: F20 writes all of asus_learn.userdb to <user>/dbdump.txt
# (control characters escaped, the real tab separates key and value).
DUMPER = r'''
local function esc(s)
  return (s:gsub("[%z\1-\31\\]", function(c)
    if c == "\t" then return "\\t" end
    return string.format("\\x%02x", c:byte())
  end))
end
local function func(key, env)
  if key.keycode ~= 0xffd1 or key:release() then return 2 end
  local db = require("asus_learn").db()
  local f = io.open(rime_api.get_user_data_dir() .. "/dbdump.txt", "wb")
  if db then
    local q = db:query("")
    for k, v in q:iter() do f:write(esc(k), "\t", esc(v), "\n") end
    q = nil
    collectgarbage()
  end
  f:close()
  return 1
end
return { func = func }
'''


def keys(text: str) -> str:
    return "".join(reading_keys(text)[0])


def user(dev: str) -> Path:
    return rh.HARNESS_DIR / f"sync-{dev}" / "user"


def snapshot_path(dev: str) -> Path:
    return SYNC / "daohui" / DEVICES[dev] / "asus_learn.txt"


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


def lines_of(text: str) -> dict[str, str]:
    """Snapshot lines: key -> value (split at the last tab)."""
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#") and "\t" in line:
            k, v = line.rsplit("\t", 1)
            out[k] = v
    return out


def unescape(s: str) -> str:
    return re.sub(r"\\(t|x[0-9a-f]{2})", lambda m: "\t" if m.group(1) == "t" else chr(int(m.group(1)[1:], 16)), s)


def dump_rows(text: str) -> dict[str, str]:
    """The dumper's lines: key -> value, with the real control characters."""
    out = {}
    for line in text.splitlines():
        if "\t" in line:
            k, v = line.split("\t", 1)
            out[unescape(k)] = unescape(v)
    return out


def request(dev: str, n: int, *peers: str) -> None:
    (user(dev) / REQUEST).write_bytes(("\n".join([str(n), *peers]) + "\n").encode())


def put_snapshot(root: Path, dev: str, stamp: int, rows: dict[str, str]) -> None:
    """Another device's snapshot, as asus_sync.lua writes it (sorted as LevelDB does)."""
    path = root / "daohui" / dev / "asus_learn.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{k}\t{v}\n" for k, v in sorted(rows.items(), key=lambda kv: kv[0].encode()))
    path.write_bytes(f"#daohui-asus-learn v1\t{dev}\t{stamp}\n{body}#end\t{len(rows)}\n".encode())


def big_rows(now: int) -> dict[str, str]:
    rows = {f"w\t詞{i:05}": f"n 1.500 {now}" for i in range(BIG)}
    for i in range(PAIRS):
        rows[f"c\tzz{i}\t甲"] = f"乙 2.000 {now - 1000}"
        rows[f"r\tzz{i}\t乙"] = "甲"
    return rows


def forgotten_rows(now: int) -> dict[str, str]:
    """Tombstones of the pairs. The marker's is older than the correction: it
    goes because the correction goes, so the order in which they are read counts."""
    rows = {k: v for k, v in big_rows(now).items() if k.startswith("w\t")}
    for i in range(PAIRS):
        rows[f"~\tc\tzz{i}\t甲"] = f"乙 {now}"
        rows[f"~\tr\tzz{i}\t乙"] = f"* {now - 2000}"
    return rows


# --------------------------------------------------------------------- steps
class Step:
    """One device in one process; checks are printed as JSON for main()."""

    def __init__(self, dev: str):
        self.dev = dev
        self.r = rh.Rime(user(dev), log_name=f"sync-{dev}")
        if not self.r.select_schema("asus_zhuyin"):
            raise RuntimeError("schema asus_zhuyin not available")
        self.r.set_option("prediction", False)
        self.t = Typist(self.r, SHIFT_MASK, CONTROL_MASK)
        self.checks: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append((f"{self.dev}: {name}", bool(ok), detail))

    def top(self, text: str) -> tuple[str, str]:
        """(preview, comment of the first candidate) of text's keys."""
        self.t.reset_context()
        self.t.type(keys(text))
        s = self.r.snapshot()
        self.r.clear()
        return s.preview, (s.candidates[0][1] if s.candidates else "")

    def poke(self) -> None:
        """A key press: asus_learn looks at the sync request (check_seconds 0)."""
        self.r.clear()
        self.r.key("Escape")
        self.r.clear()

    def keys_until(self, done, limit: int = 4000) -> tuple[int, float]:
        """Press F19 until done(), with a pause now and then (the folder is only
        written after one): how many times, and the slowest one's CPU ms."""
        cpu, n, slowest = cpu_clock(), 0, 0.0
        while not done() and n < limit:
            c = cpu()
            self.r.key("F19")
            slowest = max(slowest, cpu() - c)
            n += 1
            if n % 150 == 0:
                time.sleep(2.1)
        return n, slowest

    def dump(self, clear: bool = True) -> dict[str, str]:
        if clear:
            self.r.clear()
        self.r.key("F20")
        return dump_rows(read(user(self.dev) / "dbdump.txt"))

    def finish(self, extra: dict | None = None) -> None:
        self.r.close()
        # Every log dir of this step's process (rime_harness.error_lines()).
        # Nothing in these steps provokes an error line.
        errors = rh.error_lines()
        self.check("no error lines in the librime log (any E or F line)", not errors,
                   errors[0] if errors else "")
        print("RESULT " + json.dumps({"checks": self.checks, **(extra or {})}, ensure_ascii=False))


def step_a1() -> None:
    s = Step("a")
    snap = read(snapshot_path("a"))
    s.check("IME start with sync on writes a (still empty) snapshot",
            snap.startswith("#daohui-asus-learn v1\tdev-a\t") and snap.endswith("#end\t0\n"), snap[:80])
    before, _ = s.top(APP)
    got, picks = s.t.enter(keys(TEACH), TEACH)
    s.check("teaching a correction", got == TEACH and picks > 0, f"{got} {picks}")
    after, comment = s.top(APP)
    s.check("the correction is applied here (學)", after == APP and comment.startswith("學"), f"{after} {comment}")
    s.check("learning alone does not export yet (every 30 minutes at most)", read(snapshot_path("a")) == snap)
    s.t.english("kubectl")
    request("a", 2, "dev-b")
    s.poke()
    snap = read(snapshot_path("a"))
    rows = lines_of(snap)
    n = sum(1 for line in snap.splitlines() if not line.startswith("#"))
    s.check("a sync request exports the snapshot",
            any(k.startswith("c\t") for k in rows) and snap.endswith(f"#end\t{n}\n"), snap[:200])
    s.check("...with English words", "e\tkubectl" in rows, str([k for k in rows if k.startswith("e\t")]))
    dump = s.dump()
    s.finish({"before": before, "snap": snap, "dump": dump})


def step_b1(before: str) -> None:
    s = Step("b")
    receipt = read(user("b") / RECEIPT).strip().split("\t")
    s.check("a completed learning sync reports the request and checked peers, without words",
            len(receipt) == 6 and receipt[:2] == ["dev-b", "1"] and receipt[4:] == ["1", "0"]
            and receipt[3] == str(len(lines_of(read(snapshot_path("b"))))))
    after, comment = s.top(APP)
    s.check("a correction learned on A applies on B after a sync (學)",
            after == APP and comment.startswith("學") and before != APP, f"{after} {comment} (before {before})")
    s.check("...and A's English word", s.t.preview("kubectl") == "kubectl", s.t.preview("kubectl"))
    s.finish({"snap": read(snapshot_path("b"))})


def step_late() -> None:
    s = Step("b")
    # Drive delivers the file after the request. No new local learning, no
    # new request: an idle check must retry, even if no key was committed.
    request("b", 10, "dev-a", "dev-late")
    s.poke()
    s.check("a missing peer is reported separately", read(user("b") / RECEIPT).endswith("\t1\t1\n"))
    stamp = int(time.time())
    late = SYNC / "daohui" / "dev-late" / "asus_learn.txt"
    put_snapshot(SYNC, "dev-late", stamp, {"e\tlateword": f"lateword 2.000 {stamp}"})
    valid = late.read_bytes()
    late.write_bytes(valid.replace(b"dev-late", b"dev-wrong").replace(b"lateword", b"misplaced"))
    request("b", 11, "dev-a", "dev-late")
    s.poke()
    s.check("a misplaced snapshot is not imported", "e\tmisplaced" not in s.dump())
    late.write_bytes(valid)
    time.sleep(2.1)
    s.poke()
    s.check("idle refresh imports a late snapshot without a new request", "e\tlateword" in s.dump())
    s.check("the retry confirms both peers", read(user("b") / RECEIPT).endswith("\t2\t0\n"))
    s.finish()


def step_a2() -> None:
    s = Step("a")
    snap = read(snapshot_path("a"))
    request("a", 3, "dev-b")
    s.poke()
    s.finish({"snap": snap, "snap2": read(snapshot_path("a")), "dump": s.dump()})


def step_b2() -> None:
    s = Step("b")
    snap = read(snapshot_path("b"))
    s.t.reset_context(); s.t.type(keys(APP))
    handled = s.r.key("Delete", SHIFT_MASK); s.r.clear()
    after, comment = s.top(APP)
    s.check("Shift+Delete on B forgets the rewrite", handled and not comment.startswith("學"), f"{after} {comment}")
    s.check("...not exported before a request or 30 minutes", read(snapshot_path("b")) == snap)
    request("b", 2, "dev-a")
    s.poke()
    s.finish({"snap": read(snapshot_path("b")), "forgotten": after})


def step_a3(forgotten: str) -> None:
    s = Step("a")
    after, comment = s.top(APP)
    s.check("forgetting on B wins on A after a sync", not comment.startswith("學"), f"{after} {comment}")
    s.check("...A shows what B shows", after == forgotten, f"A {after} / B {forgotten}")
    s.check("...and A still has the corrections B did not forget",
            s.top("我把程式碼寄給你")[0] == "我把程式碼寄給你", s.top("我把程式碼寄給你")[0])
    snap = read(snapshot_path("a"))
    # A third device's snapshot, written by hand: a stale copy of the
    # forgotten pair, entries older / newer than A's, an incomplete file.
    rows = lines_of(snap)
    now = int(time.time())
    w_old, w_new = [k for k in rows if k.startswith("w\t")][1:3]
    crafted = [
        ("c\tt/6g4\t城市", f"程式 5.000 {now - 3600}"),              # older than B's tombstone
        ("c\tzz9\t甲", f"乙 2.000 {now - HALF_LIFE}"),               # new key: 1.0 now
        (w_old, f"n 1.500 {now - 2 * HALF_LIFE}"),                   # 0.375 now: A's 1.0 stays
        (w_new, f"n 3.000 {now - 86400}"),                           # ~2.98 now: wins
        ("e\tzzword", f"Zzword 2.000 {now}"),
    ]
    incomplete = [("c\tyy9\t丙", f"丁 2.000 {now}")]
    for dev, what, tail in (("dev-x", crafted, f"#end\t{len(crafted)}\n"), ("dev-y", incomplete, "")):
        d = SYNC / "daohui" / dev
        d.mkdir(parents=True, exist_ok=True)
        body = "".join(f"{k}\t{v}\n" for k, v in what)
        (d / "asus_learn.txt").write_bytes(f"#daohui-asus-learn v1\t{dev}\t{now}\n{body}{tail}".encode())
    request("a", 4, "dev-b", "dev-x", "dev-y")
    s.poke()
    merged = read(snapshot_path("a"))
    # The same snapshot again under a new header: nothing may change.
    x = SYNC / "daohui" / "dev-x" / "asus_learn.txt"
    x.write_bytes(read(x).replace(f"\tdev-x\t{now}\n", f"\tdev-x\t{now + 1}\n", 1).encode())
    time.sleep(1.1)
    request("a", 5, "dev-b", "dev-x", "dev-y")
    s.poke()
    s.finish({"snap": snap, "merged": merged, "again": read(snapshot_path("a")),
              "w_old": w_old, "w_new": w_new, "crafted": crafted, "dump": s.dump()})


def step_c1() -> None:
    s = Step("c")
    s.t.enter(keys(TEACH), TEACH)
    s.t.reset_context(); s.t.type(keys(APP))
    s.r.key("Delete", SHIFT_MASK); s.r.clear()
    request("c", 2, "dev-a")
    s.poke()
    s.check("no receipt before a sync folder is configured", not (user("c") / RECEIPT).exists())
    dump = s.dump()
    # The settings app sets a folder while the input method runs: librime
    # itself still has the old one.
    path = user("c") / "installation.yaml"
    rows = [line for line in read(path).splitlines() if not line.startswith("sync_dir:")]
    path.write_bytes("\n".join([*rows, f'sync_dir: "{SYNC_C.as_posix()}"', ""]).encode())
    request("c", 3)
    s.poke()
    s.check("a receipt only after opting in", read(user("c") / RECEIPT).startswith("dev-c\t3\t"))
    s.finish({"dump": dump, "late": read(SYNC_C / "daohui" / "dev-c" / "asus_learn.txt")})


def step_d1(now: str) -> None:
    s = Step("d")
    own = SYNC_D / "daohui" / "dev-d" / "asus_learn.txt"
    empty = read(own)
    s.check("a snapshot at the start, with nothing learned yet", empty.endswith("#end\t0\n"), empty[:80])
    put_snapshot(SYNC_D, "dev-z", int(now), big_rows(int(now)))
    request("d", 2, "dev-z")
    cpu = cpu_clock()
    c = cpu()
    s.poke()
    first = cpu() - c
    s.check("a year of another device's learning is not taken in at one key press", read(own) == empty)
    s.t.reset_context()
    s.t.type(keys("你好"))
    shown = s.r.snapshot().preview
    for _ in range(400):  # (all of the snapshot is read meanwhile)
        s.r.key("F19")
    s.check("...nothing of it is stored while the user composes",
            not any(k.startswith("c\tzz") for k in s.dump(clear=False)))
    s.check("...and the composition stays as it was", shown == "你好" == s.r.snapshot().preview, shown)
    got, picks = s.t.enter(keys(TEACH), TEACH)  # learned while the import is at work
    s.check("...nor does it disturb typing and learning", got == TEACH and picks > 0, f"{got} {picks}")
    n, slowest = s.keys_until(lambda: read(own) != empty)
    s.check("...it is done after some more key presses", read(own) != empty, f"{n} key presses")
    s.check(f"...none of them took longer than {MAX_KEY_MS} ms", max(first, slowest) <= MAX_KEY_MS,
            f"the request {first:.0f} ms, the slowest of {n} others {slowest:.0f} ms")
    dump = s.dump()
    # The input method ends in the middle of an export (its query is open).
    request("d", 3)
    s.poke()
    s.finish({"dump": dump})


def step_d2() -> None:
    s = Step("d")
    own = SYNC_D / "daohui" / "dev-d" / "asus_learn.txt"
    n, _ = s.keys_until(lambda: "~\tr\tzz0\t" in read(own))
    s.finish({"n": n, "dump": s.dump(), "snap": read(own)})


def step_rime_sync() -> None:
    ok, log_dir = rh.sync_user_data(user("a"), "sync-a-rime")
    errors = rh.error_lines()
    print("RESULT " + json.dumps({"ok": ok, "errors": errors}, ensure_ascii=False))


def step_a4() -> None:
    s = Step("a")
    s.finish({"snap": read(snapshot_path("a")), "dump": s.dump()})


STEPS = {"a1": step_a1, "b1": step_b1, "a2": step_a2, "b2": step_b2, "a3": step_a3, "c1": step_c1,
         "d1": step_d1, "d2": step_d2,
         "rime_sync": step_rime_sync, "a4": step_a4, "late": step_late}


# --------------------------------------------------------------------- main
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def run(step: str, *args: str) -> dict:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.run([sys.executable, __file__, "--step", step, *args], capture_output=True, env=env,
                           timeout=300)
    except subprocess.TimeoutExpired as e:
        check(f"step {step} ran", False, f"timeout: {(e.stderr or b'').decode('utf-8', 'replace')[-1000:]}")
        return {"checks": []}
    out = p.stdout.decode("utf-8", "replace")
    line = next((l for l in reversed(out.splitlines()) if l.startswith("RESULT ")), None)
    if p.returncode or line is None:
        check(f"step {step} ran", False, (out + p.stderr.decode("utf-8", "replace"))[-2000:])
        return {"checks": []}
    res = json.loads(line[7:])
    RESULTS.extend(tuple(c) for c in res.get("checks", []))
    return res


def files(root: Path) -> dict[str, float]:
    return {str(p.relative_to(root)): p.stat().st_mtime for p in root.rglob("*") if p.is_file()} \
        if root.exists() else {}


def setup() -> None:
    assert str(SYNC).lower().startswith(r"d:\.rime-harness\sync-test"), SYNC
    for folder in (SYNC, SYNC_C, SYNC_D):
        if folder.exists():
            if os.lstat(folder).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise SystemExit(f"{folder} is a junction; not deleting it")
            shutil.rmtree(folder)
    (SYNC_C / "daohui" / "dev-c").mkdir(parents=True)
    # (asus_tw/prefer off: the language model's 應用城市 is the conversion
    # that the correction synced here fixes.)
    custom = ("patch:\n  asus_sync/check_seconds: 0\n  asus_tw/prefer: false\n"
              "  engine/processors/@before 0: lua_processor@*asus_dbdump\n")
    for dev, did in DEVICES.items():
        inst = f'installation_id: "{did}"\n'
        if dev == "a":
            inst += f'sync_dir: "{SYNC.as_posix()}"\n'
        elif dev == "b":  # (a Windows path in YAML's escaped form)
            inst += 'sync_dir: "' + str(SYNC).replace("\\", "\\\\") + '"\n'
        elif dev == "d":
            inst += f'sync_dir: "{SYNC_D.as_posix()}"\n'
        patch = custom + ("  asus_sync/export_minutes: 0\n" if dev == "b" else "")
        rh.stage_user_dir(f"sync-{dev}", "project", extra={
            "installation.yaml": inst, "asus_zhuyin.custom.yaml": patch, "lua/asus_dbdump.lua": DUMPER})
        # (The settings app makes the device folders; also C's, so that a
        # wrong write would land somewhere.)
        (SYNC_D if dev == "d" else SYNC).joinpath("daohui", did).mkdir(parents=True, exist_ok=True)
    request("a", 1, "dev-b")
    request("b", 1, "dev-a")
    request("c", 1, "dev-a")
    request("d", 1)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["--step"]:
        STEPS[sys.argv[2]](*sys.argv[3:])
        return 0
    setup()
    a1 = run("a1")
    b1 = run("b1", a1.get("before", ""))
    def entries(snap: str) -> dict[str, set[str]]:  # (the order inside a value may differ)
        return {k: set(v.split("|")) for k, v in lines_of(snap).items() if k[:2] in ("c\t", "x\t", "r\t")}
    a_c, b_c = entries(a1.get("snap", "")), entries(b1.get("snap", ""))
    check("B's snapshot has A's corrections, entries as A wrote them", a_c and a_c == b_c,
          str([(k, v, b_c.get(k)) for k, v in a_c.items() if b_c.get(k) != v][:3]))

    a2 = run("a2")
    check("round trip A -> B -> A: A's snapshot is not rewritten (nothing grew)",
          a2.get("snap") and a2.get("snap") == a1.get("snap"),
          f"{a1.get('snap', '')[:60]!r} -> {a2.get('snap', '')[:60]!r}")
    check("...nor by another request without changes", a2.get("snap2") == a2.get("snap"))
    a1d, a2d = a1.get("dump", {}), a2.get("dump", {})
    same = {k: v for k, v in a1d.items() if not k.startswith(("\x01", "\x02"))}
    check("...and A's stored values are byte-identical",
          same and all(a2d.get(k) == v for k, v in same.items()),
          str([(k, v, a2d.get(k)) for k, v in same.items() if a2d.get(k) != v][:3]))

    b2 = run("b2")
    b_rows = lines_of(b2.get("snap", ""))
    tombs = [k for k in b_rows if k.startswith("~\t")]
    check("B exports tombstones for what it forgot",
          "~\tc\tt/6g4\t城市" in b_rows and "~\tx\tt/6g4\t城市\t程式" in b_rows and "~\tr\tt/6g4\t程式" in b_rows,
          str(tombs))
    check("...and no longer the forgotten entry", "程式 " not in b_rows.get("c\tt/6g4\t城市", ""),
          b_rows.get("c\tt/6g4\t城市", ""))

    a3 = run("a3", b2.get("forgotten", ""))
    rows, merged, again = lines_of(a3.get("snap", "")), lines_of(a3.get("merged", "")), a3.get("again", "")
    check("A's snapshot after the sync: the forgotten pair is gone, the tombstones kept",
          "程式 " not in rows.get("c\tt/6g4\t城市", "") and "x\tt/6g4\t城市\t程式" not in rows
          and "r\tt/6g4\t程式" not in rows and "~\tc\tt/6g4\t城市" in rows,
          str({k: v for k, v in rows.items() if "t/6g4\t" in k}))
    crafted = dict(a3.get("crafted", []))
    city, new_key = "c\tt/6g4\t城市", "c\tzz9\t甲"
    check("a third device's stale copy (older than the tombstone) does not come back",
          "程式 " not in merged.get(city, ""), merged.get(city, ""))
    check("a new entry is taken as written", merged.get(new_key) == crafted.get(new_key),
          repr(merged.get(new_key)))
    w_old, w_new = a3.get("w_old", ""), a3.get("w_new", "")
    check("merge keeps the larger weight after decay: A's entry stays",
          merged.get(w_old) == rows.get(w_old) and merged.get(w_old) != crafted.get(w_old),
          f"{rows.get(w_old)} + {crafted.get(w_old)} -> {merged.get(w_old)}")
    check("...the other device's heavier entry wins", merged.get(w_new) == crafted.get(w_new),
          f"{rows.get(w_new)} + {crafted.get(w_new)} -> {merged.get(w_new)}")
    check("an incomplete snapshot (no #end line) is skipped", "c\tyy9\t丙" not in merged)
    check("importing the same snapshot again changes nothing (not rewritten)", again == a3.get("merged"),
          f"{len(again)} vs {len(a3.get('merged', ''))}")
    check("...English word imported", merged.get("e\tzzword") == crafted.get("e\tzzword"))

    sync_before, c_before = files(SYNC), set(files(user("c")))
    c1 = run("c1")
    c_new = {f for f in set(files(user("c"))) - c_before
             if not f.startswith(("build", "asus_learn.userdb", "terra_pinyin.userdb")) and f not in
             ("dbdump.txt", "user.yaml", "installation.yaml", RECEIPT)}
    check("no sync_dir: nothing is written to the sync folder", files(SYNC) == sync_before,
          str(set(files(SYNC)) ^ set(sync_before)))
    check("...only the expected files after opting in", not c_new, str(c_new))
    cd = c1.get("dump", {})
    check("...no tombstones, nothing imported",
          cd and not any(k.startswith(("~\t", "\x02")) for k in cd) and "e\tkubectl" not in cd,
          str([k for k in cd if k.startswith(("~", "\x02"))][:5]))
    late = c1.get("late", "")
    check("a folder set while the input method runs is used at the next request",
          late.startswith("#daohui-asus-learn v1\tdev-c\t") and "\nc\t" in late, late[:200])

    now = int(time.time())
    d1 = run("d1", str(now))
    dd, theirs = d1.get("dump", {}), big_rows(now)
    missing = [k for k, v in theirs.items() if dd.get(k) != v]
    check("a large snapshot is taken in whole, as written", dd and not missing, f"{len(missing)}: {missing[:3]}")
    learned = "c\tt/6g4\t城市"
    check("...and what was learned meanwhile is there too", "程式 " in dd.get(learned, ""), dd.get(learned, ""))
    # (D's process ended while it was exporting; dev-z then forgets its pairs.)
    put_snapshot(SYNC_D, "dev-z", now + 1, forgotten_rows(now))
    request("d", 4, "dev-z")
    d2 = run("d2")
    dd, d_rows = d2.get("dump", {}), lines_of(d2.get("snap", ""))
    left = [k for k in dd if k.startswith(("c\tzz", "r\tzz"))]
    check("what the other device forgot goes here as well, the marker of each pair too", dd and not left,
          f"{len(left)} left: {left[:3]}")
    check("...an interrupted sync is made up for at the next start",
          all(k in d_rows for k in forgotten_rows(now)) and "程式 " in d_rows.get(learned, ""),
          f"{len(d_rows)} lines after {d2.get('n')} key presses")

    # librime's own sync (RimeSyncUserData: DaoHuiDeployer /sync, Squirrel
    # --sync) on asus_learn.userdb, twice: backup, then merge of the backup.
    before = a3.get("dump", {})
    for _ in range(2):
        r = run("rime_sync")
        check("librime's own sync runs", r.get("ok"), str(r))
        check("...and logs no error line (any E or F line)", "errors" in r and not r["errors"],
              str(r.get("errors", "no log read"))[:300])
    a4 = run("a4")
    rime_copy = read(SYNC / "dev-a" / "asus_learn.userdb.txt")
    check("librime's own sync backs up asus_learn.userdb (two-field keys only)",
          "\nw\t" in rime_copy and "\nc\t" not in rime_copy, rime_copy[:200])
    after = a4.get("dump", {})
    ours = {k: v for k, v in before.items() if not k.startswith("\x01")}
    junk = [k for k in after if k[1:3] == " \t" and after[k].startswith("c=")]
    check("...its merge adds keys of its own ('w \\t...' = 'c=0 d=0 t=1'), never read by asus_learn",
          junk and all(k not in before for k in junk), str(junk[:3]))
    check("...and leaves every value of asus_learn as it was",
          ours and all(after.get(k) == v for k, v in ours.items()),
          str([(k, v, after.get(k)) for k, v in ours.items() if after.get(k) != v][:3]))
    check("...A's snapshot is unchanged by it", a4.get("snap") == a3.get("again"))
    run("late")

    width = max(len(n) for n, _, _ in RESULTS)
    failed = 0
    for name, ok, detail in RESULTS:
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {'' if ok else detail}")
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
