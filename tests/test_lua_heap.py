"""How much every key pays for librime-lua's garbage collections.

The librime-lua of DaoHui's Windows rime.dll (librime 1.13.1) runs a full Lua
collection whenever a Lua translator's translation is destroyed, and a full
collection walks the whole Lua heap, every session's part of it. On the
user's computer the server kept 15 to 143 sessions at once (2026-12-04..10)
and keys took 100-400 ms. So:

* one Lua translator (lua/asus_translate.lua runs the six), so typing pays
  one full collection per key, not six;
* the heap a session keeps is small (lua/asus_shared.lua keeps LM caches for
  the 4 most recently used sessions only);
* closing sessions gives their heap back: lua/asus_shared.lua forgets them,
  and sessions that come and go do not make the heap grow on and on (on
  librime 1.13.1 each leaves some 3 KB that no Lua table holds; not on
  1.19.0).

Newer librime-lua (librime 1.17+) leaves its garbage for one long collection
in 256 translations instead: there each commit must collect.

Measured with tools/profile_lua.py (its rime.lua shim counts collection
cycles and reports the heap, collected until it no longer shrinks), on the
dev sets.

LUA_HEAP_MUTANT=translators stages the six translators again,
LUA_HEAP_MUTANT=caches lets every session keep its caches,
LUA_HEAP_MUTANT=leak keeps a closed session's state,
LUA_HEAP_MUTANT=nocollect does not collect on commit (librime 1.17+), and
LUA_HEAP_MUTANT=twoparts gives every segment a shortcut candidate (two parts
of the merged translator answer at once), to show that the checks fail when
they should.

    python tests/test_lua_heap.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from eval_ime import build_sets  # noqa: E402
from profile_lua import SCHEMA, profile  # noqa: E402
from rime_harness import RAW_KEYS_ENV, error_lines  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []

SESSIONS, CHURN = 12, 60
# Limits, with room over what the fixed code measured (2026-12-11), and what
# the mutants measured:
TYPING_GC_PER_KEY = 2.0    # fixed 1.20; six translators 6.74
ENTER_GC_PER_KEY = 10.0    # fixed 5.58; six translators 20.58
KB_PER_SESSION = 80        # heap each extra session keeps: fixed 54; caches 131
# Heap that each closed session leaves for good (the second half of CHURN):
KB_PER_CLOSED = 1.0        # librime 1.19.0: fixed 0.0; leak 3.9
KB_PER_CLOSED_OLD = 5.0    # librime 1.13.1: fixed 3.3; leak 7.2
# (The shim counts completed collection cycles. On this rime.dll every one is
# a forced full collection: the automatic collector never finishes a cycle.
# With a newer librime-lua, re-measure: see docs/dev/librime-gotchas.md.)

SIX = """    - lua_translator@*asus_fix*translator
    - punct_translator
    - lua_translator@*asus_symbols*translator
    - lua_translator@*asus_shortcuts
    - lua_translator@*asus_lang*translator
    - lua_translator@*asus_typo*translator
    - lua_translator@*asus_edit*translator
"""


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def mutated() -> tuple[str | None, dict[str, str]]:
    mutant = os.environ.get("LUA_HEAP_MUTANT", "")
    schema = SCHEMA.read_text(encoding="utf-8").replace("\r\n", "\n")
    if mutant == "translators":
        new, n = re.subn(r"    - punct_translator\n(?:\s*#.*\n)*    - lua_translator@\*asus_translate\n",
                         SIX, schema)
        assert n == 1, "LUA_HEAP_MUTANT=translators: engine list not found"
        return new, {}
    if mutant == "twoparts":  # every segment gets a shortcut too
        text = (ROOT / "rime" / "lua" / "asus_shortcuts.lua").read_text(encoding="utf-8").replace("\r\n", "\n")
        new, n = re.subn(r"local list = env\.map\[input\]\n", 'local list = env.map[input] or { "x" }\n', text)
        assert n == 1, "LUA_HEAP_MUTANT=twoparts: text to change not found"
        return None, {"lua/asus_shortcuts.lua": new}
    if mutant == "nocollect":
        text = (ROOT / "rime" / "lua" / "asus_translate.lua").read_text(encoding="utf-8").replace("\r\n", "\n")
        assert text.count("function() collectgarbage() end") == 1, "LUA_HEAP_MUTANT=nocollect: text not found"
        return None, {"lua/asus_translate.lua": text.replace("function() collectgarbage() end", "function() end")}
    if mutant in ("caches", "leak"):
        shared = (ROOT / "rime" / "lua" / "asus_shared.lua").read_text(encoding="utf-8").replace("\r\n", "\n")
        if mutant == "caches":
            new, n = re.subn(r"local CACHED_SESSIONS = \d+", "local CACHED_SESSIONS = 1000", shared)
        else:  # a closed session's state stays, however many there are
            new, n = re.subn(r"\n    sessions\[sid\] = nil\n    cached\[sid\] = nil\n", "\n", shared)
            new = re.sub(r"local MAX_SESSIONS = \d+", "local MAX_SESSIONS = 100000", new)
        assert n == 1, f"LUA_HEAP_MUTANT={mutant}: text to change not found"
        return None, {"lua/asus_shared.lua": new}
    assert mutant == "", f"unknown LUA_HEAP_MUTANT {mutant!r}"
    return None, {}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    schema_text, extra_files = mutated()
    text = schema_text if schema_text is not None else SCHEMA.read_text(encoding="utf-8")
    translators = re.findall(r"^\s*-\s*(lua_translator@\S+)", text, re.M)
    check("one Lua translator in the engine list", len(translators) == 1, ", ".join(translators))

    sets = build_sets()
    # Sentences long enough to fill the LM caches, some mixed and numbers.
    cases = sets["dev"][:24] + sets["mixed"][:8] + sets["numbers"][:4]
    # Open, type in and close CHURN sessions (the main one idle meanwhile);
    # then open SESSIONS more, keep them, and measure typing in the main one.
    # (raw_keys as tools/run_tests.py --both sets it for this run)
    r = profile(cases, "lua_heap", sessions=SESSIONS, churn=CHURN, warmup=8, session_inputs=6,
                raw_keys=os.environ.get(RAW_KEYS_ENV) == "1",
                schema_text=schema_text, extra_files=extra_files, init_heap=False, say=lambda s: None)

    typing, enter, heap = r["typing"], r["enter"], r["heap_kb"]
    # lua/asus_translate.lua keeps librime's order only while at most one of
    # its parts gives candidates for a segment (21 dev sets: never two).
    rounds = {combo: n for per in r.get("rounds", {}).values() for combo, n in per.items()}
    two = {combo: n for combo, n in rounds.items() if "+" in combo}
    if schema_text is None:
        check("the merged translator reported its parts", bool(rounds), repr(rounds))
        check("no segment got candidates from two Lua translator parts", not two, repr(two))
    check(f"typing: at most {TYPING_GC_PER_KEY} full Lua collections per key",
          typing["gc_cycles_per_key"] <= TYPING_GC_PER_KEY, f"{typing['gc_cycles_per_key']:.2f}")
    check(f"Enter: at most {ENTER_GC_PER_KEY} full Lua collections",
          enter["gc_cycles_per_key"] <= ENTER_GC_PER_KEY, f"{enter['gc_cycles_per_key']:.2f}")
    newer = tuple(int(x) for x in r["version"].split(".")[:2]) >= (1, 17)
    if newer:
        check("a commit collects the garbage that this librime-lua leaves", enter["gc_cycles_per_key"] >= 0.95,
              f"{enter['gc_cycles_per_key']:.2f} collections per commit")
    one, many = heap.get("1 session"), heap.get(f"{1 + SESSIONS} sessions")
    before, half, after = (heap.get(f"{when} churn") for when in ("before", "half", "after"))
    known = r["known"].get("after churn", (-1, -1))
    check("a closed session is forgotten", known[0] == 1 and known[1] in (0, 1),
          f"{known[0]} sessions known with 1 open, {known[1]} with caches")
    check("the shim reported the heap", None not in (one, many, before, half, after), repr(heap))
    if None not in (one, many, before, half, after):
        per = (many - one) / SESSIONS
        check(f"each extra session keeps at most {KB_PER_SESSION} KB of Lua heap",
              per <= KB_PER_SESSION, f"{per:.0f} KB/session ({one} KB -> {many} KB)")
        left, limit = (after - half) / (CHURN // 2), KB_PER_CLOSED if newer else KB_PER_CLOSED_OLD
        check(f"sessions that come and go leave at most {limit} KB each", left <= limit,
              f"{left:.1f} KB/session ({before} KB, {half} KB after {CHURN // 2} sessions, {after} KB after {CHURN})")
    print(f"(typing {typing['mean']:.2f} ms/key, Enter {enter['mean']:.2f} ms; heap {before} KB, "
          f"{after} KB after {CHURN} sessions came and went, {many} KB with {SESSIONS} more open)")

    errs = error_lines()
    check("no error lines in librime logs", not errs, errs[0] if errs else "")

    width = max(len(n) for n, _, _ in RESULTS)
    failed = 0
    for name, ok, detail in RESULTS:
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {detail}")
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
