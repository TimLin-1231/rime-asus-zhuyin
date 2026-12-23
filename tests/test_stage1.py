"""Stage 1 behaviour tests for the asus_zhuyin schema (run against a staged copy).

    python tests/test_stage1.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from rime_harness import CONTROL_MASK, ERROR_LINE, SHIFT_MASK, open_rime  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    # raw_keys off, also under RIME_TEST_RAW_KEYS=1: the compact bubble checks
    # are of the default display; in raw-keys mode a pending syllable (cj8)
    # shows its reading as the first row and the keys as its comment by design
    # (tests/test_raw_keys.py T1_display_*).
    r = open_rime("stage1", extra={"asus_zhuyin.custom.yaml": "patch:\n  asus_lang/raw_keys: false\n"})

    # Compact bubble ------------------------------------------------------
    r.clear(); r.type("su3cl3"); s = r.snapshot()
    check("compact: one candidate, inline preview",
          len(s.candidates) == 1 and s.top == "你好" and s.preview == "你好",
          f"{s.candidates} preview={s.preview}")

    r.clear(); r.type("cj8"); s = r.snapshot()
    check("compact: pending syllable reading as comment, then the typed keys",
          s.candidates and s.candidates[0][1] == "ㄏㄨㄚ　cj8", f"{s.candidates}")

    r.clear(); r.type("su3cl3"); s = r.snapshot()
    check("compact: no reading once syllable has a tone (an ⇥ autocomplete hint may show)",
          s.candidates and (s.candidates[0][1] == "" or s.candidates[0][1].startswith("⇥")),
          f"{s.candidates}")

    r.clear(); r.type("2k7"); s = r.snapshot()
    check("digits stay Zhuyin keys while composing",
          s.input == "2k7" and s.top == "的", f"input={s.input} top={s.top}")

    # Expanded menu -------------------------------------------------------
    r.clear(); r.type("ru04"); r.key("Down"); s = r.snapshot()
    check("Down expands to a full page with labels 1-9",
          len(s.candidates) == 9 and s.labels == [str(i) for i in range(1, 10)]
          and r.get_option("_asus_expanded"), f"n={len(s.candidates)} labels={s.labels}")
    expanded = [c for c, _ in s.candidates]
    third = expanded[2] if len(expanded) > 2 else None

    r.key("3"); s = r.snapshot()
    # After the commit a next-word prediction may show; the input itself is empty.
    check("expanded: digit picks and commits a completing candidate (no Enter)",
          third is not None and s.committed == third and s.input == "" and not r.get_option("_asus_expanded"),
          f"committed={s.committed!r} want={third} input={s.input!r}")

    # Re-read the page: the commit above was learned and may reorder candidates.
    r.clear(); r.type("ru04"); r.key("Down"); r.key("Down"); s = r.snapshot()
    check("expanded: Down moves the highlight (vertical list)",
          s.highlighted == 1, f"highlighted={s.highlighted}")
    r.key("Up"); s2 = r.snapshot(); r.key("Down")
    check("expanded: Up moves it back", s2.highlighted == 0, f"highlighted={s2.highlighted}")
    want = s.candidates[1][0] if len(s.candidates) > 1 else None
    r.key("space"); s = r.snapshot()
    check("expanded: Space picks and commits the highlighted candidate",
          s.committed == want and not r.get_option("_asus_expanded"),
          f"committed={s.committed!r} want={want}")

    r.clear(); r.type("ru04"); r.key("Down"); first = [c for c, _ in r.snapshot().candidates]
    r.key("Right"); s = r.snapshot()
    check("expanded: Right goes to the next page",
          s.candidates and [c for c, _ in s.candidates] != first and s.highlighted == 0,
          f"{[c for c, _ in s.candidates][:3]} highlighted={s.highlighted}")
    r.key("Left"); s = r.snapshot()
    check("expanded: Left goes back to the previous page",
          [c for c, _ in s.candidates] == first and r.get_option("_asus_expanded"),
          f"{[c for c, _ in s.candidates][:3]}")
    r.key("Left"); s = r.snapshot()
    check("expanded: Left on the first page stays there",
          [c for c, _ in s.candidates] == first and s.composing, f"{[c for c, _ in s.candidates][:3]}")
    for _ in range(len(first)):
        r.key("Down")
    s = r.snapshot()
    check("expanded: Down past the last row continues on the next page",
          s.candidates and [c for c, _ in s.candidates] != first and s.highlighted == 0,
          f"highlighted={s.highlighted}")

    r.clear(); r.type("su3cl3"); r.key("Down"); s = r.snapshot()
    page = [c for c, _ in s.candidates]
    if "你" in page:
        r.key(str(page.index("你") + 1)); s = r.snapshot()
        check("expanded: picking a partial word does not commit",
              s.committed == "" and s.composing and s.preview.startswith("你"),
              f"committed={s.committed!r} preview={s.preview!r}")
    else:
        check("expanded: picking a partial word does not commit", False, f"page={page}")

    r.clear(); r.type("su3cl3"); r.key("Left"); s = r.snapshot()
    # Since stage 6 Left moves an editing cursor by character (asus_edit.lua,
    # tested in test_stage6.py) instead of librime's caret by key.
    check("compact: Left starts the editing cursor, not the highlight",
          s.preview == "你好" and len(s.candidates) == 1 and "｜" in s.candidates[0][1],
          f"preview={s.preview!r} cands={s.candidates}")

    r.clear(); r.type("su3cl3"); r.key("space"); s = r.snapshot()
    check("compact: Space after a toned syllable does not commit",
          s.committed == "", f"committed={s.committed!r}")

    r.clear(); r.type("ru04"); r.key("Down"); r.key("Escape"); s = r.snapshot()
    check("expanded: Esc collapses but keeps composition",
          s.composing and len(s.candidates) == 1 and not r.get_option("_asus_expanded"),
          f"composing={s.composing} n={len(s.candidates)}")

    r.clear(); r.type("ru04"); r.key("Down"); r.type("su3"); s = r.snapshot()
    check("expanded: typing resumes compact mode",
          len(s.candidates) == 1 and not r.get_option("_asus_expanded"), f"n={len(s.candidates)}")

    r.clear(); r.type("ru04"); r.key("Down"); r.clear(); r.type("w96"); s = r.snapshot()
    check("cleared while expanded: next input starts compact (digits stay Zhuyin)",
          s.input == "w96" and len(s.candidates) == 1 and not r.get_option("_asus_expanded"),
          f"input={s.input} n={len(s.candidates)} top={s.top}")

    r.clear(); r.type("ru04"); r.key("Down")
    for _ in range(4):
        r.key("BackSpace")
    r.type("w96"); s = r.snapshot()
    check("BackSpace to empty while expanded: next input starts compact",
          s.input == "w96" and len(s.candidates) == 1, f"input={s.input} n={len(s.candidates)}")

    # Accidental Shift ----------------------------------------------------
    r.clear(); r.type("su3"); r.key("C", SHIFT_MASK); s = r.snapshot()
    check("Shift+letter types a capital (English), per stage-3 decision",
          s.input == "su3C", f"input={s.input}")

    r.clear(); r.type("su3cl3"); r.tap("Shift_L"); s = r.snapshot()
    check("single Shift tap: no mode switch, nothing committed",
          not s.ascii_mode and s.composing and s.committed == "",
          f"ascii={s.ascii_mode} composing={s.composing} committed={s.committed!r}")

    time.sleep(0.6)
    r.clear(); r.type("su3cl3"); r.tap("Shift_L"); time.sleep(0.1); r.tap("Shift_R"); s = r.snapshot()
    check("double Shift tap: commits Chinese, switches to ascii",
          s.ascii_mode and s.committed == "你好" and not s.composing,
          f"ascii={s.ascii_mode} committed={s.committed!r}")
    time.sleep(0.6)
    r.clear(); r.tap("Shift_L"); time.sleep(0.1); r.tap("Shift_L"); s = r.snapshot()
    check("double Shift tap again: back to Chinese", not s.ascii_mode, f"ascii={s.ascii_mode}")

    time.sleep(0.6)
    r.clear(); r.tap("Shift_L"); time.sleep(0.7); r.tap("Shift_L"); s = r.snapshot()
    check("slow double tap (700 ms gap) is ignored", not s.ascii_mode, f"ascii={s.ascii_mode}")

    time.sleep(0.6)
    r.clear(); r.tap("Shift_L", hold_ms=450); time.sleep(0.05); r.tap("Shift_L", hold_ms=450)
    s = r.snapshot()
    check("held Shift (450 ms) is not a tap", not s.ascii_mode, f"ascii={s.ascii_mode}")

    time.sleep(0.6)
    r.clear(); r.tap("Shift_L"); r.type("a"); r.key("BackSpace"); r.tap("Shift_L"); s = r.snapshot()
    check("Shift, key, Shift is not a double tap", not s.ascii_mode, f"ascii={s.ascii_mode}")

    r.set_option("ascii_mode", False)
    r.clear(); r.type("su3cl3"); r.key("space", CONTROL_MASK); s = r.snapshot()
    check("Ctrl+Space: commits Chinese, switches to ascii",
          s.ascii_mode and s.committed == "你好", f"ascii={s.ascii_mode} committed={s.committed!r}")
    r.clear(); r.key("space", CONTROL_MASK); s = r.snapshot()
    check("Ctrl+Space again: back to Chinese", not s.ascii_mode, f"ascii={s.ascii_mode}")

    # Punctuation still works -------------------------------------------
    r.set_option("ascii_mode", False)
    r.clear(); r.type("su3cl3"); r.key("<", SHIFT_MASK); s = r.snapshot()
    check("Shift+, commits text and outputs full-width comma",
          s.committed + s.preview in ("你好，", "你好，，") or s.committed.startswith("你好，")
          or (s.committed == "你好" and s.top == "，"),
          f"committed={s.committed!r} preview={s.preview!r} top={s.top!r}")

    r.close()
    # A Lua runtime error makes the processor a silent no-op, which could let
    # negative tests pass vacuously, so any Lua error fails the run.
    lua_errors = [line for f in r.log_dir.glob("*.log*")
                  for line in f.read_text(encoding="utf-8", errors="replace").splitlines()
                  if ERROR_LINE.match(line) and "lua" in line.lower()]
    check("no Lua runtime errors in librime log", not lua_errors,
          lua_errors[0] if lua_errors else "")
    width = max(len(n) for n, _, _ in RESULTS)
    failed = 0
    for name, ok, detail in RESULTS:
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {'' if ok else detail}")
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
