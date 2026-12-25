"""Where the time of a keystroke goes, by Lua component, on the test double;
and what the Lua heap and librime-lua's garbage collections cost.

tools/latency.py times process_key alone. The real server also asks for the
context after every key (the candidate page, the preedit), and librime fills
the page lazily: the filters run while the page is built. So this times what
a front end waits for: process_key plus the context and status.

The project config is staged with tools/profile_shim.lua as rime.lua, which
wraps every Lua component in the schema's engine list (and the notifier
callbacks their init connects) and charges the time to whoever runs. librime
itself is the rest: measured total minus the Lua components. The shim also
counts full Lua collection cycles: the librime-lua of DaoHui's Windows
rime.dll (librime 1.13.1) runs one whenever a Lua translator's translation is
destroyed, and each walks the whole Lua heap (see lua/asus_translate.lua).

Types the dev sets (sentences, mixed, numbers) like tools/latency.py, commits
each input with Enter (charged to its own phase), prints a table per phase.
Like the user's own config, raw_keys is on unless --no-raw-keys.

    python tools/profile_lua.py [--limit N] [--userdb] [--sessions N]
                                [--no-raw-keys] [--ballast-mb N] [--json out.json]

--sessions N opens N more sessions first and types a few inputs in each: the
server keeps one session per application window (15 to 143 at once on the
user's computer), and every one of them is on the Lua heap.

Two clocks: "ms" is what the user waits; "CPU" is the processor time this
thread really used (cpu_clock()), which other programs on a busy computer
hardly change. Compare versions by CPU. The slowest keys are listed with both.

Drives librime: run it with a timeout (see CLAUDE.md). tests/test_lua_heap.py
uses profile() for its checks.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_ime import build_sets  # noqa: E402
from rime_harness import HARNESS_DIR, RAW_KEYS_ENV, ROOT, SHIFT_MASK, Rime, stage_user_dir  # noqa: E402

SCHEMA = ROOT / "rime" / "asus_zhuyin.schema.yaml"
SHIM = Path(__file__).resolve().parent / "profile_shim.lua"
COMPONENT = re.compile(r"^\s*-\s*lua_(processor|segmentor|translator|filter)@\*(\w+)(?:\*(\w+))?")
HEAP_NOTE = re.compile(r"^heap (.*): (\d+) KB$")
KNOWN_NOTE = re.compile(r"^known (.*): (-?\d+) sessions, (-?\d+) with caches$")
DEFAULT_SETS = "dev,mixed,numbers,numbers_more"


def components(schema_text: str) -> list[tuple[str, str, str | None]]:
    out = []
    in_engine = False
    for line in schema_text.splitlines():
        if line.startswith("engine:"):
            in_engine = True
            continue
        if in_engine and line and not line[0].isspace():
            break
        m = COMPONENT.match(line) if in_engine else None
        if m:
            out.append((m.group(1), m.group(2), m.group(3)))
    return out


def shim_text(schema_text: str, ballast_mb: int = 0, gc_mode: str | None = None, init_heap: bool = True) -> str:
    items = ", ".join(
        "{kind=%s, module=%s%s}" % (json.dumps(k), json.dumps(m), f", sub={json.dumps(s)}" if s else "")
        for k, m, s in components(schema_text))
    return (SHIM.read_text(encoding="utf-8")
            .replace("__COMPONENTS__", "{" + items + "}")
            .replace("__BALLAST_MB__", str(int(ballast_mb)))
            .replace("__GC_MODE__", json.dumps(gc_mode) if gc_mode else "nil")
            .replace("__INIT_HEAP__", "true" if init_heap else "false"))


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p / 100 * len(xs)))] if xs else 0.0


def cpu_clock():
    """A function returning the CPU milliseconds this thread has used.

    time.thread_time() moves in steps of 15.6 ms on Windows, too coarse for a
    key, so there it is QueryThreadCycleTime, scaled by a short spin."""
    if sys.platform != "win32":
        return lambda: time.thread_time() * 1000
    import ctypes as C
    k32 = C.WinDLL("kernel32")
    k32.GetCurrentThread.restype = C.c_void_p
    k32.QueryThreadCycleTime.argtypes = [C.c_void_p, C.POINTER(C.c_uint64)]
    me, value = k32.GetCurrentThread(), C.c_uint64()

    def cycles() -> int:
        k32.QueryThreadCycleTime(me, C.byref(value))
        return value.value

    t0, c0 = time.thread_time(), cycles()
    while time.thread_time() - t0 < 1.0:
        sum(range(20000))
    per_ms = (cycles() - c0) / ((time.thread_time() - t0) * 1000)
    return lambda: cycles() / per_ms


def summary(xs: list[float]) -> dict:
    return {"n": len(xs), "total_ms": sum(xs), "mean": statistics.mean(xs),
            "p50": pct(xs, 50), "p95": pct(xs, 95), "p99": pct(xs, 99), "max": max(xs),
            "over_ms": {str(ms): sum(x >= ms for x in xs) for ms in (10, 20, 50, 100)}}


def ascii_dir(name: str) -> Path:
    """A directory for the dump whose path is ASCII (Lua's io.open is not
    UTF-8 aware on Windows): .harness resolved through its link."""
    d = (HARNESS_DIR / name).resolve()
    if not str(d).isascii():
        d = Path(os.environ.get("TEMP", "C:/Windows/Temp")) / "rime-profile" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_dump(path: Path):
    meta: dict[str, str] = {}
    table: dict[str, dict[str, tuple[float, int]]] = {}
    inits: dict[str, tuple[float, int]] = {}
    heap: dict[str, int] = {}
    known: dict[str, tuple[int, int]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if line.startswith("#init\t"):
            inits[parts[1]] = (float(parts[2]), int(parts[3]))
            continue
        if line.startswith("#note\t") and HEAP_NOTE.match(parts[1]):
            m = HEAP_NOTE.match(parts[1])
            heap[m.group(1)] = int(m.group(2))
            continue
        if line.startswith("#note\t") and KNOWN_NOTE.match(parts[1]):
            m = KNOWN_NOTE.match(parts[1])
            known[m.group(1)] = (int(m.group(2)), int(m.group(3)))
            continue
        if line.startswith("#"):
            key = parts[0][1:]
            meta[key] = (meta[key] + "; " if key in meta else "") + "\t".join(parts[1:])
            continue
        ph, name, sec, calls = parts
        table.setdefault(ph, {})[name] = (float(sec), int(calls))
    return meta, table, inits, heap, known


def drop_entries(schema_text: str, drop: list[str]) -> str:
    """The schema without these engine entries (e.g. lua_translator@*asus_shortcuts)."""
    lines = schema_text.splitlines(keepends=True)
    kept = [ln for ln in lines
            if not any(re.match(r"\s*-\s*" + re.escape(d) + r"(\s|$)", ln) for d in drop)]
    if len(lines) - len(kept) != len(drop):
        raise ValueError(f"drop: {len(lines) - len(kept)} engine lines matched, expected {len(drop)}")
    return "".join(kept)


def newest_backup() -> Path:
    backups = sorted(p for p in (ROOT / "backups" / "learn").glob("*/rime")
                     if p.is_dir() and re.fullmatch(r"\d{8}-\d{6}", p.parent.name))
    if not backups:
        raise FileNotFoundError("no backups/learn/<yyyymmdd-hhmmss>/rime")
    return backups[-1]


def profile(cases: list[tuple[str, str]], name: str = "profile", *, sessions: int = 0,
            userdb: bool = False, raw_keys: bool = True, shim: bool = True,
            ballast_mb: int = 0, gc_mode: str | None = None, schema_text: str | None = None,
            repeat: int = 1, warmup: int = 40, session_inputs: int = 5, churn: int = 0,
            extra_files: dict[str, str] | None = None, init_heap: bool = True, say=print) -> dict:
    """Type `cases` (keys, _) in a staged test double and return the numbers:
    {"typing"/"enter": {n, mean, p50, p95, p99, max, total_ms, over_ms, gc_cycles_per_key,
                        "cpu": {the same, in CPU time}}, "slowest": [[phase, input, key, CPU ms, ms]],
     "heap_kb": {label: KB}, "known": {label: (sessions, of those with caches)},
     "init_kb": {component: (KB, sessions)},
     "components": {...}, "rounds": {...}, "meta": {...}}.
    schema_text: stage this instead of rime/asus_zhuyin.schema.yaml.
    extra_files: more files to stage, {path in the user dir: text}.
    churn: first open this many sessions, type in each, close them all, with
    heap marks "before churn" / "half churn" / "after churn" (what closing
    leaves behind; what still grows in the second half goes on growing).
    init_heap: False leaves out "init_kb" (each one takes several full collections)."""
    if raw_keys:
        os.environ[RAW_KEYS_ENV] = "1"
    else:
        os.environ.pop(RAW_KEYS_ENV, None)
    # (\n only: the harness writes extra files in text mode)
    text = (schema_text if schema_text is not None
            else SCHEMA.read_text(encoding="utf-8")).replace("\r\n", "\n")
    extra = {"rime.lua": shim_text(text, ballast_mb, gc_mode, init_heap)} if shim else {}
    if schema_text is not None:
        extra[SCHEMA.name] = text
    extra.update(extra_files or {})
    t0 = time.perf_counter()
    user = stage_user_dir(name, "project", False, (), extra)
    if userdb:
        src = newest_backup()
        for db in src.glob("*.userdb"):
            shutil.copytree(db, user / db.name, ignore=shutil.ignore_patterns("LOCK"))
        say(f"learned data from backups/learn/{src.parent.name}")
    rime = Rime(user, log_name=name)
    if not rime.select_schema("asus_zhuyin"):
        raise RuntimeError(f"schema not available; see {rime.log_dir}")
    say(f"startup (deploy + session): {time.perf_counter() - t0:.2f} s; "
        f"raw_keys={'on' if raw_keys else 'off'}, userdb={'yes' if userdb else 'no'}, "
        f"shim={'on' if shim else 'off'}, ballast={ballast_mb} MB, sessions=1+{sessions}")
    dump = ascii_dir(name) / "profile.tsv"
    if dump.exists():
        dump.unlink()

    cpu = cpu_clock()
    typing: list[float] = []
    enters: list[float] = []
    typing_cpu: list[float] = []
    enters_cpu: list[float] = []
    keys_timed: list[tuple] = []  # (phase, input number, key number, CPU ms, ms)

    def type_input(keys: str, number: int | None = None) -> None:
        """number: the input's number in the measured pass, None: not measured."""
        rime.clear()
        for i, ch in enumerate(keys):
            t, c = time.perf_counter(), cpu()
            rime.key(ch, SHIFT_MASK if ch.isupper() else 0)
            rime.snapshot()
            if number is not None:
                typing_cpu.append(cpu() - c)
                typing.append((time.perf_counter() - t) * 1000)
                keys_timed.append(("typing", number, i, typing_cpu[-1], typing[-1]))

    # A first pass that is not measured: dictionaries, the language model
    # and the Lua caches warm up (the server runs for days).
    rime.set_property("_prof_phase", "warmup")
    for keys, _ in cases[:warmup]:
        type_input(keys)
        if rime.snapshot().composing:
            rime.key("Return")
            rime.snapshot()
    main_session = rime.session

    def open_sessions(count: int, session_inputs: int = session_inputs) -> list[int]:
        opened = []
        for i in range(count):
            rime.session = rime.api.create_session()
            opened.append(rime.session)
            if not rime.select_schema("asus_zhuyin"):
                raise RuntimeError("could not select the schema in an extra session")
            start = (i * session_inputs) % max(1, len(cases))
            for keys, _ in (cases[start:] + cases[:start])[:session_inputs]:
                type_input(keys)
                if rime.snapshot().composing:
                    rime.key("Return")
        rime.session = main_session
        return opened

    if churn:
        # Two rounds: the first evicts the main session's LM caches (only the
        # most recent sessions keep theirs, lua/asus_shared.lua), so the
        # second shows only what closed sessions leave behind.
        for sid in open_sessions(min(churn, 12)):
            rime.api.destroy_session(sid)
        rime.set_property("_prof_heap", "before churn")
        for label in ("half churn", "after churn"):
            for sid in open_sessions(churn // 2, min(session_inputs, 2)):
                rime.api.destroy_session(sid)
            rime.set_property("_prof_heap", label)
    rime.set_property("_prof_heap", "1 session")
    extra_sessions = open_sessions(sessions)
    if extra_sessions:
        rime.set_property("_prof_heap", f"{1 + len(extra_sessions)} sessions")
    rime.set_property("_prof_reset", "1")
    for rep in range(repeat):
        for number, (keys, _) in enumerate(cases, rep * len(cases)):
            rime.set_property("_prof_phase", "type")
            type_input(keys, number)
            if rime.snapshot().composing:
                rime.set_property("_prof_phase", "enter")
                t, c = time.perf_counter(), cpu()
                rime.key("Return")
                rime.snapshot()
                enters_cpu.append(cpu() - c)
                enters.append((time.perf_counter() - t) * 1000)
                keys_timed.append(("enter", number, len(keys), enters_cpu[-1], enters[-1]))
    rime.set_property("_prof_phase", "close")  # (not Enter's cost)
    if extra_sessions:
        rime.set_property("_prof_heap", "before closing the extra sessions")
        for sid in extra_sessions:
            rime.api.destroy_session(sid)
        rime.set_property("_prof_heap", "after closing the extra sessions")
    rime.set_property("_prof_dump", str(dump))
    rime.close()

    result: dict = {"typing": {}, "enter": {}, "components": {}, "version": rime.version}
    for label, xs, cs in (("typing", typing, typing_cpu), ("enter", enters, enters_cpu)):
        if xs:
            result[label] = {**summary(xs), "cpu": summary(cs)}
    result["slowest"] = [list(k) for k in sorted(keys_timed, key=lambda k: -k[3])[:8]]
    if not shim:
        return result
    if not dump.exists():
        raise RuntimeError(f"no profile dump (did the shim load? see {rime.log_dir})")
    meta, table, inits, heap, known = read_dump(dump)
    result.update(meta=meta, init_kb=inits, heap_kb=heap, known=known)
    for ph, label in (("type", "typing"), ("enter", "enter")):
        rows = table.get(ph, {})
        if not result[label]:
            continue
        n = result[label]["n"]
        result[label]["gc_cycles_per_key"] = rows.get("(gc cycles)", (0.0, 0))[1] / n
        result[label]["lua_ms"] = sum(sec * 1000 for nm, (sec, _) in rows.items()
                                      if nm != "C" and not nm.startswith("("))
        result["components"][label] = {nm: {"ms_per_key": sec * 1000 / n, "calls": calls}
                                       for nm, (sec, calls) in rows.items()
                                       if nm != "C" and not nm.startswith("(")}
        rounds = {nm[8:]: calls for nm, (_, calls) in rows.items() if nm.startswith("(round) ")}
        if rounds:
            result.setdefault("rounds", {})[label] = rounds
    return result


def report(result: dict) -> None:
    for label in ("typing", "enter"):
        r = result.get(label)
        if r:
            gc = f", {r['gc_cycles_per_key']:.2f} Lua collection cycles/key" if "gc_cycles_per_key" in r else ""
            over = ", ".join(f">={ms} ms: {n}" for ms, n in r.get("over_ms", {}).items())
            print(f"{label}: n={r['n']} mean={r['mean']:.2f} p50={r['p50']:.2f} p95={r['p95']:.2f} "
                  f"p99={r['p99']:.2f} max={r['max']:.1f} ms{gc}; keys {over}")
            c = r["cpu"]
            print(f"  CPU: mean={c['mean']:.2f} p50={c['p50']:.2f} p95={c['p95']:.2f} p99={c['p99']:.2f} "
                  f"max={c['max']:.1f} ms; keys " + ", ".join(f">={ms} ms: {n}" for ms, n in c["over_ms"].items()))
    if result.get("slowest"):
        print("slowest by CPU: " + "; ".join(f"{ph} input {i} key {k}: {c:.0f} ms CPU, {w:.0f} ms"
                                             for ph, i, k, c, w in result["slowest"][:5]))
    for k, v in result.get("meta", {}).items():
        print(f"  {k}: {v}")
    for label, kb in result.get("heap_kb", {}).items():
        print(f"  Lua heap, {label}: {kb} KB")
    inits = result.get("init_kb") or {}
    if inits:
        total = sum(kb for kb, _ in inits.values())
        sessions = max(n for _, n in inits.values())
        print(f"\nheap left by init over {sessions} session(s): {total:.0f} KB "
              f"({total / sessions:.0f} KB/session); largest:")
        for name, (kb, n) in sorted(inits.items(), key=lambda kv: -kv[1][0])[:10]:
            print(f"  {name:40s} {kb / n:8.1f} KB/session")
    for label in ("typing", "enter"):
        r = result.get(label)
        comp = result["components"].get(label)
        if not r or not comp:
            continue
        n = r["n"]
        print(f"\n{label}: {r['mean']:.2f} ms/key measured; Lua {r['lua_ms'] / n:.2f} ms/key, "
              f"librime, its collections and the rest {(r['total_ms'] - r['lua_ms']) / n:.2f} ms/key")
        print(f"  {'component':40s} {'ms/key':>8s} {'share':>6s} {'calls':>9s} {'us/call':>8s}")
        for name, c in sorted(comp.items(), key=lambda kv: -kv[1]["ms_per_key"]):
            if c["ms_per_key"] < 0.01:
                continue
            ms = c["ms_per_key"] * n
            print(f"  {name:40s} {c['ms_per_key']:8.3f} {100 * ms / r['total_ms']:5.1f}% {c['calls']:9d} "
                  f"{(1000 * ms / c['calls']) if c['calls'] else 0:8.1f}")
        rounds = result.get("rounds", {}).get(label)
        if rounds:
            print("  Lua translators with candidates, per translation round:")
            for combo, calls in sorted(rounds.items(), key=lambda kv: -kv[1]):
                print(f"    {calls:7d}  {combo}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--name", default="profile")
    ap.add_argument("--userdb", action="store_true",
                    help="copy the learned data of the newest backup (backups/learn/*/rime/*.userdb, "
                         "taken while the server was stopped) into the test double")
    ap.add_argument("--no-raw-keys", action="store_true")
    ap.add_argument("--no-shim", action="store_true", help="time only (no rime.lua): the shim's own cost")
    ap.add_argument("--ballast-mb", type=int, default=0,
                    help="keep N MB of idle Lua objects alive (does each call pay for the heap size?)")
    ap.add_argument("--gc-mode", choices=["incremental", "generational"],
                    help="switch the Lua collector in rime.lua before any component loads")
    ap.add_argument("--drop", action="append", default=[],
                    help="leave this engine entry out of the staged schema "
                         "(e.g. lua_translator@*asus_translate); repeatable")
    ap.add_argument("--sessions", type=int, default=0,
                    help="first open N more sessions and type in each (the server keeps one per application)")
    ap.add_argument("--sets", default=DEFAULT_SETS,
                    help="comma-separated eval sets (tools/eval_ime.py), 'list' to list them")
    ap.add_argument("--limit", type=int, default=0, help="only the first N inputs")
    ap.add_argument("--json", help="write the numbers here")
    args = ap.parse_args()

    sets = build_sets()
    names = [s for s in args.sets.split(",") if s]
    if names == ["list"]:
        print(", ".join(s for s in sets if "test" not in s))
        return
    held_out = [s for s in names if "test" in s]
    if held_out:
        sys.exit(f"--sets: held-out sets are not for profiling: {', '.join(held_out)}")
    cases = [case for s in names for case in sets.get(s, [])]
    if args.limit:
        cases = cases[:args.limit]
    schema_text = None
    if args.drop:
        schema_text = drop_entries(SCHEMA.read_text(encoding="utf-8").replace("\r\n", "\n"), args.drop)
    result = profile(cases, args.name, sessions=args.sessions, userdb=args.userdb,
                     raw_keys=not args.no_raw_keys, shim=not args.no_shim, ballast_mb=args.ballast_mb,
                     gc_mode=args.gc_mode, schema_text=schema_text, repeat=args.repeat)
    report(result)
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
