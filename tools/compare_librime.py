"""Is another rime.dll faster than the installed one? Same keys, side by side.

Starts one process per DLL at the same time (so other programs disturb both
alike), a few rounds, and prints CPU time per key (tools/profile_lua.py,
cpu_clock()): on a busy computer the time on the clock says more about the
other programs than about librime. Nothing here touches rime/ or the server.

Parts:
  stock    the stock bopomofo_tw schema with the learned data of the newest
           backup, each dev sentence typed and committed (librime 1.18.0 got
           slow only after it had learned something)
  daohui   DaoHui itself with learned data and 20 extra sessions
           (profile_lua.py --userdb --sessions 20 --limit 200)

    python tools/compare_librime.py --dll D:/x/rime.dll [--parts stock,daohui]
                                    [--rounds 3] [--json out.json]

Drives librime: run it with a timeout (see CLAUDE.md).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import profile_lua  # noqa: E402
from eval_ime import build_sets  # noqa: E402
from rime_harness import DLL_ENV, HARNESS_DIR, Rime, rime_dll, stage_user_dir  # noqa: E402

CHILD_TIMEOUT = 900  # seconds; each child is killed after this


def dev_cases(limit: int) -> list[tuple[str, str]]:
    sets = build_sets()
    return [c for s in profile_lua.DEFAULT_SETS.split(",") for c in sets.get(s, [])][:limit]


def run_stock(name: str) -> dict:
    user = stage_user_dir(name, "stock")
    db = profile_lua.newest_backup() / "terra_pinyin.userdb"
    shutil.copytree(db, user / db.name, ignore=shutil.ignore_patterns("LOCK"))
    rime = Rime(user, log_name=name)
    if not rime.select_schema("bopomofo_tw") or rime.current_schema() != "bopomofo_tw":
        raise RuntimeError(f"bopomofo_tw not available; see {rime.log_dir}")
    cpu = profile_lua.cpu_clock()
    typing, enters, commits = [], [], 0
    # Letters are typed with Shift in the mixed sets; stock bopomofo has none.
    cases = [k for k, _ in dev_cases(400) if not any(ch.isupper() for ch in k)]
    for i, keys in enumerate(cases):
        rime.clear()
        for ch in keys:
            c = cpu()
            rime.key(ch)
            rime.snapshot()
            if i >= 20:
                typing.append(cpu() - c)
        c = cpu()
        rime.key("Return")
        rime.snapshot()
        if i >= 20:
            enters.append(cpu() - c)
        commits += bool(rime.committed)
    version = rime.version
    rime.close()
    return {"version": version, "commits": commits, "inputs": len(cases),
            "typing": profile_lua.summary(typing), "enter": profile_lua.summary(enters)}


def run_daohui(name: str) -> dict:
    r = profile_lua.profile(dev_cases(200), name, sessions=20, userdb=True, say=lambda *_: None)
    return {"typing": {**r["typing"]["cpu"], "gc": r["typing"]["gc_cycles_per_key"]},
            "enter": {**r["enter"]["cpu"], "gc": r["enter"]["gc_cycles_per_key"]},
            "heap_kb": r["heap_kb"], "slowest": r["slowest"]}


def child(part: str, name: str, dll: str | None, out: Path) -> subprocess.Popen:
    env = {**os.environ, "PYTHONUTF8": "1"}
    env.pop(DLL_ENV, None)
    if dll:
        env[DLL_ENV] = dll
    out.unlink(missing_ok=True)
    return subprocess.Popen([sys.executable, __file__, "--child", part, "--name", name, "--json", str(out)],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dll", help="the rime.dll to compare with the installed one")
    ap.add_argument("--parts", default="stock,daohui")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--json")
    ap.add_argument("--child", help=argparse.SUPPRESS)
    ap.add_argument("--name", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.child:
        r = run_stock(args.name) if args.child == "stock" else run_daohui(args.name)
        r["dll"] = str(rime_dll())
        Path(args.json).write_text(json.dumps(r), encoding="utf-8")
        return
    if not args.dll or not Path(args.dll).is_file():
        sys.exit("--dll: not a file")
    work = (HARNESS_DIR / "compare_librime").resolve()
    work.mkdir(parents=True, exist_ok=True)
    everything: dict[str, list[dict]] = {}
    for part in args.parts.split(","):
        variants = [("installed", None), ("new", args.dll)]
        for rnd in range(args.rounds):
            t0 = time.monotonic()
            running = []
            for i, (label, dll) in enumerate(variants):
                name = f"cmp-{part}-{i}"
                out = work / f"{name}.json"
                running.append((label, out, child(part, name, dll, out)))
            for label, out, proc in running:
                try:
                    _, err = proc.communicate(timeout=CHILD_TIMEOUT)
                except subprocess.TimeoutExpired:
                    for _, _, other in running:
                        other.kill()
                    sys.exit(f"{part}, {label}: no answer in {CHILD_TIMEOUT} s")
                if proc.returncode or not out.exists():
                    sys.exit(f"{part}, {label}: exit {proc.returncode}\n{err.decode('utf-8', 'replace')[-2000:]}")
                r = json.loads(out.read_text(encoding="utf-8"))
                everything.setdefault(f"{part}: {label}", []).append(r)
            print(f"{part}: round {rnd + 1}/{args.rounds} in {time.monotonic() - t0:.0f} s", flush=True)
    print("\nCPU ms per key, median of the rounds (keys over 50 ms: of each round)")
    for label, rs in everything.items():
        print(label + (f" ({rs[0]['version']}, {rs[0]['commits']}/{rs[0]['inputs']} committed)" if "version" in rs[0] else ""))
        for phase in ("typing", "enter"):
            med = {k: statistics.median(r[phase][k] for r in rs) for k in ("mean", "p50", "p95", "p99", "max")}
            print(f"  {phase:6s} n={rs[0][phase]['n']:<5d} " + " ".join(f"{k} {v:6.2f}" for k, v in med.items())
                  + "  >=20 ms: " + ",".join(str(r[phase]["over_ms"]["20"]) for r in rs)
                  + "  >=50 ms: " + ",".join(str(r[phase]["over_ms"]["50"]) for r in rs)
                  + (f"  gc/key {rs[0][phase]['gc']:.2f}" if "gc" in rs[0][phase] else ""))
        if "slowest" in rs[0]:
            print("  slowest: " + " | ".join(
                "; ".join(f"{ph[0]}{i}.{k} {c:.0f} ms" for ph, i, k, c, _ in r["slowest"][:4]) for r in rs))
            print("  heap KB: " + ", ".join(f"{k} {v}" for k, v in rs[0]["heap_kb"].items()))
    if args.json:
        Path(args.json).write_text(json.dumps(everything, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
