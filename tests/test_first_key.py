"""No key waits for a table: every OpenCC table is read while a session starts.

OpenCC 1.4 (librime 1.19) reads a table at its first lookup, not when it is
opened. DaoHui's tables then loaded on the first key that needed them: 200 ms
on the second key typed, 290 ms on the h of the first "pyth" (2026-12-23).
lua/asus_shared.lua open_cc() looks something up right after opening.

A rime.lua staged here wraps Opencc and notes which tables were looked up
before the first key, so the check means the same on every librime. (Not
asus_fix's s2tw, opened when the first correction arrives.)

FIRST_KEY_MUTANT=late opens the tables without that lookup: must fail.

    python tests/test_first_key.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from rime_harness import error_lines, open_rime  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []

WRAP = """
local open, tables = Opencc, {}
function Opencc(name)
  local cc = open(name)
  local seen = { name = name }
  tables[#tables + 1] = seen
  return setmetatable({}, { __index = function(_, k)
    local v = cc[k]
    if type(v) ~= "function" then return v end
    return function(_, ...)
      seen.used = true
      return v(cc, ...)
    end
  end })
end
function OPENCC_REPORT()
  local out = {}
  for _, t in ipairs(tables) do out[#out + 1] = t.name .. (t.used and "=read" or "=not_read") end
  return table.concat(out, " ")
end
"""
REPORT = """return {
  init = function(env)
    env.engine.context.property_update_notifier:connect(function(ctx, name)
      if name == "_tables_ask" then ctx:set_property("_tables", OPENCC_REPORT()) end
    end)
  end,
  func = function() return 2 end,
}
"""


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    extra = {"rime.lua": WRAP, "lua/asus_test_tables.lua": REPORT,
             "asus_zhuyin.custom.yaml":
                 "patch:\n  engine/processors/@before 0: lua_processor@*asus_test_tables\n"}
    mutant = os.environ.get("FIRST_KEY_MUTANT", "")
    if mutant:
        assert mutant == "late", f"unknown FIRST_KEY_MUTANT {mutant!r}"
        text = (ROOT / "rime" / "lua" / "asus_shared.lua").read_text(encoding="utf-8").replace("\r\n", "\n")
        line = '  pcall(cc.convert_word, cc, "a")\n'
        assert text.count(line) == 1, "FIRST_KEY_MUTANT=late: text to change not found"
        extra["lua/asus_shared.lua"] = text.replace(line, "")
    r = open_rime("first_key", extra=extra)
    r.set_property("_tables_ask", "1")
    before = dict(t.split("=") for t in r.get_property("_tables").split())
    ours = {t: s for t, s in before.items() if t.startswith("asus_")}
    check("the session opened DaoHui's tables", len(ours) >= 8, " ".join(ours))
    late = [t for t, s in before.items() if s != "read"]
    check("each was read before the first key", not late, " ".join(late))
    r.type("su3cl3")
    check("typing works", r.snapshot().preview == "你好", repr(r.snapshot().preview))
    r.clear()
    r.type("ji3m/4python")
    r.set_property("_tables_ask", "2")
    after = dict(t.split("=") for t in r.get_property("_tables").split())
    opened = [t for t in after if t.startswith("asus_") and t not in before]
    check("no key opened another one", not opened, " ".join(opened))
    r.close()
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
