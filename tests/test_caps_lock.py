"""Caps Lock does not get in the way of Chinese (rime/lua/asus_caps.lua).

    python tools/run_tests.py tests/test_caps_lock.py

ASUS Smart Input keeps typing Chinese while the Caps Lock light is on, and
the light is shared by every program: one stray press (Caps Lock is right
above the left Shift) used to leave every other DaoHui program in Chinese
mode with each key rejected by ascii_composer (good_old_caps_lock), so
letters and digits went to the program raw while the indicator said 中.

The keys are sent the way the Windows front end sends them with the light
on: letters upper-case (ToUnicodeEx sees the light), lower-case with Shift,
every key with the Lock bit, and a press and a release for each. On the Caps
Lock key itself the front end flips the bit (WeaselTSF/KeyEvent.cpp): the
press that turns the light on carries no Lock bit, its release does. A key
Rime does not take (handled False) goes to the program as it was, so with
the light on a key has to be taken exactly when it is taken with the light
off.

Mutants. A check counts once it has been seen failing (CLAUDE.md), so
CAPS_LOCK_MUTANT=<name> runs every check against the staged copy of the
config broken in one way (MUTANTS below; the live rime/ is never touched)
and says whether the checks that mutant targets failed:

    $env:CAPS_LOCK_MUTANT = "always-accept"
    python tools/run_tests.py tests/test_caps_lock.py   # FAIL is the point
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from rime_harness import CONTROL_MASK, ERROR_LINE, RELEASE_MASK, SHIFT_MASK, open_rime  # noqa: E402

LOCK_MASK = 1 << 1
LUA = ROOT / "rime" / "lua"
PATCH = "patch:\n  asus_learn/enabled: false\n  translator/enable_user_dict: false\n"

RESULTS: list[tuple[str, str, bool, str]] = []


def check(cid: str, name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((cid, name, bool(ok), detail))


# -- mutants ---------------------------------------------------------------------

def edit(name: str, old: str, new: str) -> dict[str, str]:
    """The staged lua/<name> with `old` (which must occur once) replaced."""
    text = (LUA / name).read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"mutant: {old!r} does not occur exactly once in rime/lua/{name}")
    return {f"lua/{name}": text.replace(old, new)}


PARSE = "  local mods, name = key:repr():match"
RESEND = ("  if env.engine:process_key(KeyEvent(mods .. name)) then\n"
          "    return kAccepted\n  end\n  return kRejected\n")
CAPS_KEY = "return kRejected  -- only toggles the light (asus_caps.lua)"
NO_CAPS = ("return { func = function() return 2 end,\n"
           "  ignores_caps = function() return false end, XK_Caps_Lock = 0xffe5 }\n")

# name: (how the copy is broken, its files, extra patch lines, checks that must fail)
MUTANTS = {
    "off": ("no asus_caps: the behaviour before it",
            lambda: {"lua/asus_caps.lua": NO_CAPS}, "",
            ["su3cl3", "caps-key", "shift-letter", "tone-keys"]),
    "eat-caps": ("Chinese mode takes the Caps Lock key instead of passing it on",
                 lambda: edit("asus_shift.lua", CAPS_KEY, "return 1"), "",
                 ["caps-key", "caps-composing", "shift-caps-shift"]),
    "eat-caps-release": ("Chinese mode takes the Caps Lock release only",
                         lambda: edit("asus_shift.lua", CAPS_KEY,
                                      "return key:release() and 1 or kRejected"), "",
                         ["caps-key", "caps-composing", "shift-caps-shift"]),
    "always-accept": ("a re-sent key counts as taken even when nothing took it",
                      lambda: edit("asus_caps.lua", RESEND,
                                   "  env.engine:process_key(KeyEvent(mods .. name))\n"
                                   "  return kAccepted\n"), "",
                      ["not-taken", "ctrl-v"]),
    "printable-only": ("only keys 0x20-0x7e are re-sent",
                       lambda: edit("asus_caps.lua", PARSE,
                                    "  if key.keycode < 0x20 or key.keycode > 0x7e then return kNoop end\n"
                                    + PARSE), "",
                       ["compose:BackSpace", "compose:Escape", "compose:Return", "compose:Left",
                        "compose:Down+2", "compose:Down+space", "compose:Tab"]),
    "alnum-only": ("only letters and digits are re-sent",
                   lambda: edit("asus_caps.lua", PARSE,
                                "  if key.keycode > 0x7e or not string.char(key.keycode):match('^%w$') then\n"
                                "    return kNoop\n  end\n" + PARSE), "",
                   ["compose:Shift+!", "tone-keys"]),
    "english-too": ("English mode keys are re-sent too, case flipped",
                    lambda: edit("asus_caps.lua", 'return WINDOWS and not ctx:get_option("ascii_mode")',
                                 "return WINDOWS"), "",
                    ["en-compose"]),
    "drop-control": ("the re-sent key loses Control",
                     lambda: edit("asus_caps.lua", '  mods = mods:gsub("Lock%+", "", 1)\n',
                                  '  mods = mods:gsub("Lock%+", "", 1)\n'
                                  '  mods = mods:gsub("Control%+", "", 1)\n'), "",
                     ["ctrl-space", "not-taken", "ctrl-v", "compose:Ctrl+A"]),
    "no-flip": ("letters keep the case they arrived in",
                lambda: edit("asus_caps.lua",
                             "    name = name == name:upper() and name:lower() or name:upper()\n", ""), "",
                ["su3cl3"]),
    "order-swapped": ("asus_caps after asus_shift in the schema", dict,
                      "  engine/processors/@0: lua_processor@*asus_shift\n"
                      "  engine/processors/@1: lua_processor@*asus_caps\n",
                      ["double-shift"]),
    "good-old-off": ("ascii_composer/good_old_caps_lock: false", dict,
                     "  ascii_composer/good_old_caps_lock: false\n",
                     ["en-direct", "en-caps-key"]),
    "lua-error": ("asus_caps raises an error on every key it would re-send",
                  lambda: edit("asus_caps.lua", PARSE, PARSE.replace(":match", ":no_such_method")), "",
                  ["lua-errors"]),
    "light-off-too": ("asus_caps also changes a key without the Lock bit (s)",
                      lambda: edit("asus_caps.lua", "or not key:caps()",
                                   "or (not key:caps() and key.keycode ~= 0x73)"), "",
                      ["light-off"]),
}


# -- keys as the Windows front end sends them --------------------------------------

def press(r, key: str, mask: int = 0) -> bool:
    handled = r.key(key, mask)
    r.key(key, mask | RELEASE_MASK)
    return handled


def type_with_light_on(r, keys: str) -> list[bool]:
    return [press(r, ch.upper() if ch.isalpha() else ch, LOCK_MASK) for ch in keys]


def caps_on(r) -> tuple[bool, bool]:
    """Caps Lock turning the light on: (press handled, release handled)."""
    return r.key("Caps_Lock", 0), r.key("Caps_Lock", LOCK_MASK | RELEASE_MASK)


def caps_off(r) -> tuple[bool, bool]:
    return r.key("Caps_Lock", LOCK_MASK), r.key("Caps_Lock", RELEASE_MASK)


def shift_tap(r, mask: int = 0) -> None:
    r.key("Shift_L", mask)
    time.sleep(0.03)
    r.key("Shift_L", mask | SHIFT_MASK | RELEASE_MASK)


def view(r) -> tuple:
    s = r.snapshot()
    return (s.input, s.preview, s.composing, s.ascii_mode, "".join(r.committed))


# (check id, typed first, [(key with the light off, the same key with it on, mask)])
COMPOSING = [
    ("BackSpace", "su3cl3", [("BackSpace", "BackSpace", 0)]),
    ("Escape", "su3cl3", [("Escape", "Escape", 0)]),
    ("Return", "su3cl3", [("Return", "Return", 0)]),
    ("Left", "su3cl3", [("Left", "Left", 0)]),
    ("Down+2", "su3cl3", [("Down", "Down", 0), ("2", "2", 0)]),
    ("Down+space", "su3cl3", [("Down", "Down", 0), ("space", "space", 0)]),
    ("Tab", "ai", [("Tab", "Tab", 0)]),
    ("Ctrl+A", "su3dk3u3", [("a", "A", CONTROL_MASK)]),
    ("Shift+!", "su3", [("!", "!", SHIFT_MASK)]),
]
# Keys Rime leaves to the program when nothing is being typed (or some of them).
NOT_TAKEN = [("BackSpace", "BackSpace", 0), ("Return", "Return", 0), ("Left", "Left", 0),
             ("Escape", "Escape", 0), ("c", "C", CONTROL_MASK), ("KP_2", "KP_2", 0),
             ("v", "V", CONTROL_MASK)]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    mutant = os.environ.get("CAPS_LOCK_MUTANT", "")
    if mutant and mutant not in MUTANTS:
        print(f"unknown CAPS_LOCK_MUTANT={mutant!r}; known: {' '.join(MUTANTS)}")
        return 2
    how, files, patch, targets = MUTANTS[mutant] if mutant else ("", dict, "", [])
    if mutant:
        print(f"MUTANT {mutant}: {how}\n")
    r = open_rime("caps_lock-mutant" if mutant else "caps_lock",
                  extra={"asus_zhuyin.custom.yaml": PATCH + patch, **files()})

    def chinese() -> None:
        r.clear(); r.set_option("ascii_mode", False)

    # The light was turned on elsewhere; this session is in Chinese mode.
    chinese()
    handled = type_with_light_on(r, "su3cl3"); s = r.snapshot()
    check("su3cl3", "light on, Chinese mode: su3cl3 still types 你好",
          s.preview == "你好" and not s.ascii_mode and all(handled),
          f"handled={handled} preview={s.preview!r} input={s.input!r} ascii={s.ascii_mode}")

    # The Caps Lock key itself goes to the program (it toggles the light) and
    # does not leave Chinese mode, on or off. The front end decides from these
    # handled values whether to press Caps Lock again itself.
    chinese()
    on_keys = caps_on(r); on_ascii = r.get_option("ascii_mode")
    type_with_light_on(r, "su3"); preview_on = r.snapshot().preview
    off_keys = caps_off(r); off_ascii = r.get_option("ascii_mode")
    r.type("cl3"); s = r.snapshot()
    check("caps-key", "Caps Lock key in Chinese mode: goes to the program, stays Chinese "
          "with the light on and after it goes off",
          not any(on_keys + off_keys) and not on_ascii and preview_on == "你"
          and not off_ascii and s.preview == "你好",
          f"handled on={on_keys} off={off_keys} ascii after on={on_ascii} preview={preview_on!r} "
          f"ascii after off={off_ascii} preview={s.preview!r}")

    chinese(); r.type("su3")
    keys = caps_on(r); s = r.snapshot()
    check("caps-composing", "Caps Lock while composing: goes to the program, the composition "
          "stays, nothing committed",
          not any(keys) and s.composing and s.input == "su3" and not s.ascii_mode and not r.committed,
          f"handled={keys} input={s.input!r} composing={s.composing} ascii={s.ascii_mode} "
          f"committed={r.committed}")
    caps_off(r)

    # With the light on, Shift+letter arrives lower-case; it must do what
    # Shift+letter does with the light off (taken: otherwise the program would
    # type a lower-case letter).
    chinese(); type_with_light_on(r, "su3")
    h_on = press(r, "a", SHIFT_MASK | LOCK_MASK); with_light = view(r)
    chinese(); r.type("su3")
    h_off = press(r, "A", SHIFT_MASK); without = view(r)
    check("shift-letter", "light on: Shift+letter does what it does with the light off",
          h_on and h_off and with_light == without,
          f"handled on={h_on} off={h_off} with light={with_light} without={without}")

    chinese()
    press(r, "space", CONTROL_MASK | LOCK_MASK); to_en = r.get_option("ascii_mode")
    press(r, "space", CONTROL_MASK | LOCK_MASK); back = r.get_option("ascii_mode")
    check("ctrl-space", "light on: Ctrl+Space still switches to English and back", to_en and not back,
          f"after one={to_en} after two={back}")

    chinese()
    shift_tap(r, LOCK_MASK); shift_tap(r, LOCK_MASK)
    to_en = r.get_option("ascii_mode")
    shift_tap(r, LOCK_MASK); shift_tap(r, LOCK_MASK)
    back = r.get_option("ascii_mode")
    check("double-shift", "light on: double Shift still switches to English and back", to_en and not back,
          f"after one double tap={to_en} after two={back}")

    # Caps Lock between two Shift taps breaks the double tap, as any other key
    # does (asus_shift has to see it before it goes to the program).
    chinese(); r.type("su3")
    shift_tap(r); keys = caps_on(r); shift_tap(r, LOCK_MASK)
    s = r.snapshot()
    check("shift-caps-shift", "Shift, Caps Lock, Shift is not a double Shift; Caps Lock goes to the program",
          not any(keys) and not s.ascii_mode and s.input == "su3" and not r.committed,
          f"handled={keys} ascii={s.ascii_mode} input={s.input!r} committed={r.committed}")
    caps_off(r)

    # Keys Rime does not take with the light off still go to the program with
    # it on (asus_caps passes on what the re-sent key got).
    chinese()
    off = [press(r, k, m) for k, _, m in NOT_TAKEN]
    chinese()
    on = [press(r, k, m | LOCK_MASK) for _, k, m in NOT_TAKEN]
    check("not-taken", "light on, nothing typed: keys Rime leaves alone still go to the program",
          on == off and not all(on) and not r.committed,
          f"on={on} off={off} committed={r.committed}")

    # Ctrl+V while composing commits what is shown and lets the program paste.
    chinese(); r.type("su3dk3u3")
    h = press(r, "v", CONTROL_MASK); off = (h, "".join(r.committed), r.snapshot().composing)
    chinese(); type_with_light_on(r, "su3dk3u3")
    h = press(r, "V", CONTROL_MASK | LOCK_MASK); on = (h, "".join(r.committed), r.snapshot().composing)
    check("ctrl-v", "light on: Ctrl+V while composing commits and goes to the program, as with the light off",
          on == off and not on[0] and on[1] and not on[2], f"on={on} off={off}")

    # Editing, list and punctuation keys while composing: the same with the
    # light on as with it off.
    for cid, typed, keys in COMPOSING:
        runs = []
        for light in (False, True):
            chinese()
            if light:
                type_with_light_on(r, typed)
            else:
                r.type(typed)
            handled = [press(r, lit if light else plain, m | (LOCK_MASK if light else 0))
                       for plain, lit, m in keys]
            runs.append((handled, view(r)))
        check(f"compose:{cid}", f"light on, {typed} then {cid}: as with the light off",
              runs[1] == runs[0], f"on={runs[1]} off={runs[0]}")

    chinese(); type_with_light_on(r, "5j/ "); on = r.snapshot().preview
    chinese(); r.type("5j/ "); off = r.snapshot().preview
    check("tone-keys", "light on: / (ㄥ) and Space (first tone) type as with the light off",
          on == off and bool(on), f"on={on!r} off={off!r}")

    # English mode keeps Caps Lock: capitals, typed straight into the program.
    r.clear(); r.set_option("ascii_mode", True)
    handled = type_with_light_on(r, "ab1"); s = r.snapshot()
    check("en-direct", "English mode, light on: keys go straight to the program (as capitals)",
          not any(handled) and not s.composing and s.ascii_mode,
          f"handled={handled} composing={s.composing} ascii={s.ascii_mode}")
    on_keys = caps_on(r); on_ascii = r.get_option("ascii_mode")
    off_keys = caps_off(r); off_ascii = r.get_option("ascii_mode")
    check("en-caps-key", "English mode: the Caps Lock key goes to the program and does not switch to Chinese",
          not any(on_keys + off_keys) and on_ascii and off_ascii,
          f"handled on={on_keys} off={off_keys} ascii after on={on_ascii} after off={off_ascii}")

    # English mode composing words (asus_en_compose): capitals with the light
    # on, lower-case with Shift, as Windows types them.
    r.clear(); r.set_option("ascii_mode", True); r.set_option("asus_en_compose", True)
    handled = type_with_light_on(r, "ok")
    handled.append(press(r, "o", SHIFT_MASK | LOCK_MASK)); s = r.snapshot()
    check("en-compose", "English mode composing, light on: capitals, lower-case with Shift",
          all(handled) and s.input == "OKo", f"handled={handled} input={s.input!r}")
    r.clear(); r.set_option("asus_en_compose", False)

    chinese(); r.type("su3cl3"); s = r.snapshot()
    check("light-off", "light off, Chinese mode is unchanged", s.preview == "你好", repr(s.preview))

    r.close()
    lua_errors = [line for f in r.log_dir.glob("*.log*")
                  for line in f.read_text(encoding="utf-8", errors="replace").splitlines()
                  if ERROR_LINE.match(line) and "lua" in line.lower()]
    check("lua-errors", "no Lua runtime errors in librime log", not lua_errors,
          lua_errors[0] if lua_errors else "")

    width = max(len(n) for _, n, _, _ in RESULTS)
    failed = [cid for cid, _, ok, _ in RESULTS if not ok]
    for cid, name, ok, detail in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  [{cid}]  {'' if ok else detail}")
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    if mutant:
        known = {cid for cid, _, _, _ in RESULTS}
        unknown = [t for t in targets if t not in known]
        missed = [t for t in targets if t in known and t not in failed]
        print(f"mutant {mutant}: failed {' '.join(failed) or 'nothing'}")
        print(f"mutant {mutant}: " + ("every target check failed" if not (missed or unknown) else
                                      f"TARGETS NOT FAILED: {' '.join(missed + unknown)}"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
