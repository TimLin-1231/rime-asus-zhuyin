"""Stage 4 behaviour tests: next-word prediction, autocomplete, grammar rules.

    python tests/test_stage4.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from rime_harness import ERROR_LINE, open_rime  # noqa: E402
from zhuyin import reading_keys  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
JIQI = "ru fu4"  # ㄐㄧ ㄑㄧˋ -> 機器


def marked_keys(marked: str) -> str:
    """Keys for text where {X} means X is typed as ㄉㄜ˙ (as in particles.txt)."""
    text = marked.replace("{", "").replace("}", "")
    keys = reading_keys(text)[0]
    forced, pos = set(), 0
    i = 0
    while i < len(marked):
        if marked[i] == "{":
            forced.add(pos); i += 3; pos += 1
        else:
            i += 1; pos += 1
    return "".join("2k7" if j in forced else k for j, k in enumerate(keys))


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    # Static tables and rules only: with learning on, the accepted predictions
    # below would reorder later ones (that is tested in test_stage5.py).
    r = open_rime("stage4", extra={"asus_zhuyin.custom.yaml": "patch:\n  asus_learn/enabled: false\n"})

    r.clear(); r.type(JIQI); s = r.snapshot()
    check("precondition: ㄐㄧ ㄑㄧˋ converts to 機器", s.preview == "機器", f"{s.preview!r}")

    # Autocomplete while composing --------------------------------------
    check("autocomplete hint shown in the bubble (⇥ continuation)",
          s.candidates and "⇥" in s.candidates[0][1], f"{s.candidates[:1]}")
    # Comment: "⇥<continuation>　<typed keys>"
    hint = s.candidates[0][1].split("⇥")[-1].split("　")[0].strip() if s.candidates else ""
    r.key("Tab"); r.key("Tab"); s = r.snapshot()
    check("double Tab accepts conversion + continuation", s.committed == "機器" + hint and hint,
          f"committed={s.committed!r} hint={hint!r}")

    # Prediction after a commit ------------------------------------------
    r.clear(); r.type(JIQI); r.key("Return"); s = r.snapshot()
    preds = [c for _, c in s.candidates]
    check("after committing 機器, next words are predicted",
          s.committed == "機器" and len(preds) >= 2 and all(t == "" for t, _ in s.candidates),
          f"committed={s.committed!r} cands={s.candidates}")
    check("prediction leaves the inline preview empty", s.preview == "", f"{s.preview!r}")
    # The bubble offers three next words (asus_predict.lua SHOW); which ones
    # is the language model's call.
    check("after committing 機器, exactly three next words are offered", len(preds) == 3,
          f"{len(preds)} predictions: {preds}")

    # Which words: the first three of the last whole word's line in
    # opencc/asus_next_word (built from the language model), not completions
    # of its last character (我今天晚上 used to offer 面 午 升時間, from 上).
    table = {}
    for line in (ROOT / "rime" / "opencc" / "asus_next_word.txt").read_text(encoding="utf-8").splitlines():
        word, _, nexts = line.partition("\t")
        table[word] = nexts.split(" ")
    for keys, text, last in (("rup wu0 ", "今天", "今天"), ("ji3rup wu0 j03g;4", "我今天晚上", "晚上")):
        r.clear(); r.type(keys); r.key("Return"); s = r.snapshot()
        got = [c for _, c in s.candidates]
        check(f"after committing {text}, the next words of {last} are offered",
              s.committed == text and got == table.get(last, [])[:3],
              f"committed={s.committed!r} offered={got} table={table.get(last, [])[:3]}")
    r.clear(); r.type(JIQI); r.key("Return"); s = r.snapshot()

    r.key("Tab"); s = r.snapshot()
    check("Tab accepts the first prediction", len(preds) >= 1 and s.committed == "機器" + preds[0],
          f"committed={s.committed!r} preds={preds}")
    check("predictions chain after an accepted word", s.composing and s.candidates,
          f"composing={s.composing} cands={s.candidates[:2]}")

    r.clear(); r.type(JIQI); r.key("Return"); r.key("Right"); r.key("Right"); s = r.snapshot()
    check("Right after a commit adds no predicted words (it moves the caret in the app)",
          s.committed == "機器" and not s.composing, f"committed={s.committed!r}")

    r.clear(); r.type(JIQI); r.key("Return"); r.type("su3"); s = r.snapshot()
    check("typing dismisses the prediction and starts a new composition",
          s.input == "su3" and s.committed == "機器", f"input={s.input!r} committed={s.committed!r}")

    for key in ("Return", "BackSpace", "Escape", "Left", "Right", "Up", "Down", "Home", "End"):
        r.clear(); r.type(JIQI); r.key("Return")
        handled = r.key(key); s = r.snapshot()
        check(f"{key} dismisses the prediction and goes to the app",
              not handled and not s.composing and s.committed == "機器",
              f"handled={handled} composing={s.composing} committed={s.committed!r}")

    # While composing, with the cursor at the end, Right has nothing to move
    # to: the composition stays exactly as it is (librime used to wrap its
    # caret to the start: ㄨi3cl3).
    r.clear(); r.type(JIQI); before = r.snapshot()
    r.key("Right"); r.key("Right"); s = r.snapshot()
    check("Right at the end of the input changes nothing",
          s.preview == before.preview and s.preedit == before.preedit and s.committed == "",
          f"before={before.preview!r}/{before.preedit!r} after={s.preview!r}/{s.preedit!r}")
    r.key("Left"); r.key("Right"); r.key("Right"); r.key("Return"); s = r.snapshot()
    check("Left, then Right past the end, then Enter commits the text", s.committed == "機器",
          f"committed={s.committed!r}")

    r.clear(); r.type("python"); r.key("space"); s = r.snapshot()
    check("no prediction after English", not s.composing, f"cands={s.candidates}")

    r.set_option("prediction", False)
    r.clear(); r.type(JIQI); r.key("Return"); s = r.snapshot()
    check("prediction switch off: nothing is predicted", not s.composing, f"cands={s.candidates}")
    r.set_option("prediction", True)

    # Grammar rules (asus_grammar.lua), incl. cases that must NOT change.
    # {X}: X typed as ㄉㄜ˙; other characters use their standard readings.
    r.set_option("prediction", False)
    for marked, want, label in [
        ("他跑{得}很快", "他跑得很快", "V + ㄉㄜ˙ + 很 -> 得"),
        ("他慢慢{地}走", "他慢慢地走", "reduplicated adverb + ㄉㄜ˙ + V -> 地"),
        ("真{的}很好", "真的很好", "真的 is a word of its own: keeps 的"),
        ("媽媽{的}書", "媽媽的書", "媽媽的書: no generic AA -> 地 rule"),
        ("認真{的}人", "認真的人", "adverb set + 的 + noun keeps 的"),
        ("我在家", "我在家", "在 + 家 -> 在"),
        ("等一下我再說", "等一下我再說", "等一下…再 -> 再"),
        ("這塊土地", "這塊土地", "地 typed ㄉㄧˋ is never rewritten"),
    ]:
        r.clear(); r.type(marked_keys(marked)); s = r.snapshot()
        check(f"grammar: {label}", s.preview == want, f"preview={s.preview!r}")
    r.set_option("prediction", True)

    r.close()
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
