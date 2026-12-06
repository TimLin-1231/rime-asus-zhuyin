"""Regression tests for stability, learning safety, grammar, Taiwan variants,
English-in-Chinese Space handling, raw_keys edge cases, and editing workflow.

    python tests/test_stability_quality.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from eval_learn import Typist  # noqa: E402
from rime_harness import CONTROL_MASK, SHIFT_MASK, XK, error_lines, open_rime  # noqa: E402
from zhuyin import reading_keys  # noqa: E402

XK["Delete"] = 0xFFFF
XK["KP_Enter"] = 0xFF8D
XK["KP_1"] = 0xFFB1
XK["KP_2"] = 0xFFB2
XK["KP_3"] = 0xFFB3

RESULTS: list[tuple[str, bool, str]] = []


def keys(text: str) -> str:
    return "".join(reading_keys(text)[0])


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")

    # 1) Conversion, grammar, Taiwan spellings, English Space, editing (no user_dict)
    r = open_rime("stab_qual_1", extra={"asus_zhuyin.custom.yaml": (
        "patch:\n  asus_learn/enabled: false\n  translator/enable_user_dict: false\n"
        "  asus_lang/raw_keys: false\n")})
    r.set_option("prediction", False)

    def out(k: str) -> str:
        r.clear(); r.key(">", SHIFT_MASK); r.clear()
        for ch in k:
            r.key(ch, SHIFT_MASK if ch.isupper() else 0)
        r.key("Return")
        text = "".join(r.committed)
        r.clear()
        return text

    # Paired punctuation must not trigger librime punctuator.cc:223 errors
    r.clear(); r.key('"', SHIFT_MASK); r.key("'", 0); r.clear()
    punct_errs = [e for e in error_lines() if "punctuator" in e.lower()]
    check("paired punctuation logs no punctuator error", not punct_errs, str(punct_errs[:2]))

    # English-Space hijack & inflections & 4-letter typos in Chinese mode
    for typed, want in (
        ("from ", "from "), ("well ", "well "), ("run ", "run "),
        ("configs ", "configs "), ("refactored ", "refactored "),
        ("usefull ", "useful "), ("happend ", "happened "),
        ("peopel ", "people "), ("taht ", "that "), ("thsi ", "this "), ("jsut ", "just "),
    ):
        r.clear(); r.key(">", SHIFT_MASK); r.clear()
        r.type(typed)
        r.key("Return")
        got = "".join(r.committed)
        r.clear()
        check(f"Chinese mode English+Space: {typed.strip()!r} -> {want.strip()!r}", got == want, repr(got))

    # Grammar: mixed EN+ZH, word_toned, compound noun guards, candidate #2 preserved
    for sent, k_in in (
        ("我用python寫得很快", keys("我用") + "python" + keys("寫") + "2k7" + keys("很快")),
        ("謝謝你說得很清楚", "vu,4vu,7" + keys("你說") + "2k7" + keys("很清楚")),
        ("台灣的好處", "w96j0 2k7" + keys("好處")),
        ("公司的比例", keys("公司") + "2k7" + keys("比例")),
        ("先生在台北", keys("先生") + "y94w961o3"),
        ("完全在掌握中", keys("完全") + "y94" + keys("掌握中")),
    ):
        got = out(k_in)
        check(f"grammar: {sent}", got == sent, repr(got))

    r.clear(); r.key(">", SHIFT_MASK); r.clear()
    r.type(keys("他慢慢") + "2k7" + keys("走進教室"))
    r.key("Home"); r.key("Down")
    cands = [c for c, _ in r.snapshot().candidates]
    r.clear()
    check("grammar keeps original candidate #2 on rewrite",
          len(cands) >= 2 and cands[0] == "他慢慢地走進教室" and "他慢慢的走進教室" in cands[:3], str(cands[:4]))

    # Taiwan spelling variants in asus_tw
    for sent, k_in in (
        ("請把圖表的座標軸標清楚", keys("請把圖表的座標軸標清楚")),
        ("這個月薪水入帳了", keys("這個月薪水入帳了")),
        ("我用figma畫介面", keys("我用") + "figma" + keys("畫介面")),
        ("我的帳戶和帳單", keys("我的帳戶和帳單")),
    ):
        got = out(k_in)
        check(f"Taiwan spelling: {sent}", got == sent, repr(got))

    # Mid-sentence Delete & KP_Enter in asus_edit
    r.clear(); r.key(">", SHIFT_MASK); r.clear()
    r.type(keys("今天天氣很好"))
    r.key("Left"); r.key("Left")  # before 很好
    r.key("Delete")  # deletes 很
    r.key("KP_Enter")
    got = "".join(r.committed)
    r.clear()
    check("mid-composition Delete + KP_Enter removes char right of cursor", got == "今天天氣好", repr(got))

    r.close()

    # 2) raw_keys edge cases: 謝謝+sup (OPEN.md:20) and 5萬d digit-measure
    r2 = open_rime("stab_qual_raw", extra={"asus_zhuyin.custom.yaml": (
        "patch:\n  asus_learn/enabled: false\n  translator/enable_user_dict: false\n"
        "  asus_lang/raw_keys: true\n")})
    r2.set_option("prediction", False)

    r2.clear(); r2.type("vu,4vu,7sup")
    mid = r2.snapshot().preview
    r2.type("6"); r2.key("Return")
    fin = "".join(r2.committed)
    r2.clear()
    check("raw_keys: 謝謝+sup stays raw inline until tone", mid == "謝謝sup" and fin == "謝謝您",
          f"mid={mid!r} fin={fin!r}")

    r2.clear(); r2.type(keys("只要") + "5j04d")
    mid_num = r2.snapshot().preview
    r2.clear()
    check("raw_keys: 只要5萬+d does not truncate 萬", mid_num == "只要5萬d", repr(mid_num))

    r2.close()

    # 3) Self-learning over-rewriting safety & key-based generalization
    r3 = open_rime("stab_qual_learn")
    t = Typist(r3, SHIFT_MASK, CONTROL_MASK)
    r3.set_option("prediction", False)

    # Context-only & boundary safety
    t.enter(keys("你到底在幹") + "+" + keys("嘛"), "你到底在幹+嘛")
    check("learn ctx: 幹+嘛 works", t.preview(keys("他們在幹") + "+" + keys("嘛"), "他們在幹+嘛") == "他們在幹嘛")
    check("learn ctx: 你還好+嗎 stays 嗎", t.preview(keys("你還好") + "+" + keys("嗎"), "你還好+嗎") == "你還好嗎")
    check("learn ctx: 這樣可以+嗎 stays 嗎", t.preview(keys("這樣可以") + "+" + keys("嗎"), "這樣可以+嗎") == "這樣可以嗎")

    t.enter(keys("我忘記吃") + "+" + keys("藥了"), "我忘記吃+藥了")
    check("learn ctx: 吃+藥了嗎 works", t.preview(keys("你今天吃") + "+" + keys("藥了嗎"), "你今天吃+藥了嗎") == "你今天吃藥了嗎")
    check("learn ctx: 不+要了 stays 不要了", t.preview(keys("他已經不") + "+" + keys("要了"), "他已經不+要了") == "他已經不要了")

    t.enter(keys("我晚點") + "+" + keys("再過去"), "我晚點+再過去")
    check("learn ctx: 晚點+再過去 works", t.preview(keys("他晚點") + "+" + keys("再過去"), "他晚點+再過去") == "他晚點再過去")
    check("learn ctx: 問題+在過去 stays 在過去",
          t.preview(keys("這些問題") + "+" + keys("在過去很常見"), "這些問題+在過去很常見") == "這些問題在過去很常見")

    # Grammar committed prefix without breaking relative clauses
    check("grammar ctx: 他們一直+在說話 works",
          t.preview(keys("他們一直") + "+" + keys("在說話"), "他們一直+在說話") == "他們一直在說話")
    check("grammar ctx: 我買+的很便宜 stays 的",
          t.preview(keys("我買") + "+" + "2k7" + keys("很便宜"), "我買+的很便宜") == "我買的很便宜")

    # PMI cohesion protects intact collocated rivals while generalizing probes
    t.enter(keys("我在中壢等你"), "我在中壢等你")
    check("learn: 中壢火車站人很多 generalizes", t.preview(keys("中壢火車站人很多")) == "中壢火車站人很多")
    check("learn: 法官必須保持中立 protected by LM cohesion",
          t.preview(keys("法官必須保持中立")) == "法官必須保持中立")

    t.enter(keys("我打給志豪"), "我打給志豪")
    check("learn: 志豪今天沒來上課 works", t.preview(keys("志豪今天沒來上課")) == "志豪今天沒來上課")
    check("learn: 我跟志豪一起吃飯 un-fuses 根治|豪",
          t.preview(keys("我跟志豪一起吃飯")) == "我跟志豪一起吃飯")

    r3.close()

    # 4) Ctrl+1..3 next-word picking & contextual shortcut hints (asus_hint)
    r4 = open_rime("stab_qual_hints", extra={
        "asus_zhuyin.custom.yaml": (
            "patch:\n"
            "  asus_learn/enabled: false\n"
            "  translator/enable_user_dict: false\n"
            "  asus_english/compose: true\n"
        )
    })
    r4.set_option("prediction", True)

    # Plain Chinese typing without autocomplete: no hint clutter
    r4.clear(); r4.type(keys("你好"))
    s_plain = r4.snapshot()
    h_plain = r4.get_property("asus_hint")
    has_ac = any("⇥" in c for _, c in s_plain.candidates)
    check("hint: plain typing without ⇥ has empty hint (or double-Tab if ⇥)",
          (h_plain == "" and not has_ac) or ("連按兩下 Tab" in h_plain and has_ac),
          f"has_ac={has_ac} hint={h_plain!r}")

    # Expanded candidate list shows selection/paging/forget hint
    r4.key("Down"); r4.snapshot()
    h_exp = r4.get_property("asus_hint")
    check("hint: expanded list shows 1-9 / paging / Shift+Del hint",
          "1-9 選字" in h_exp and "Shift+Del" in h_exp, repr(h_exp))
    r4.key("Escape"); r4.snapshot()

    # Cursor edit mode shows edit hints (closed and expanded)
    r4.key("Left"); r4.snapshot()
    h_edit = r4.get_property("asus_hint")
    check("hint: cursor edit closed shows ↓ / ←→ / Shift+⌫ hint",
          "↓ 選字" in h_edit and "Shift+⌫" in h_edit, repr(h_edit))
    r4.key("Down"); r4.snapshot()
    h_edit_exp = r4.get_property("asus_hint")
    check("hint: cursor edit expanded shows 1-9 / ←→ hint",
          "1-9 選字" in h_edit_exp and "←→ 移字" in h_edit_exp, repr(h_edit_exp))
    r4.clear()

    # Symbol keyboard hint
    r4.key("`"); r4.snapshot()
    h_sym = r4.get_property("asus_hint")
    check("hint: symbol keyboard shows category / Esc hint",
          "切分類" in h_sym and "Esc" in h_sym, repr(h_sym))
    r4.key("Escape"); r4.snapshot()
    check("hint: cleared after closing composition",
          r4.get_property("asus_hint") == "", repr(r4.get_property("asus_hint")))

    # Chinese next-word prediction: Ctrl+1..3 picks 1st/2nd/3rd (including numpad)
    r4.clear(); r4.committed.clear()
    r4.type(keys("今天")); r4.key("Return")
    pred_s = r4.snapshot()
    preds = [c for _, c in pred_s.candidates if c]
    h_pred = r4.get_property("asus_hint")
    check("hint: Chinese prediction shows Tab & Ctrl+1-N hint",
          len(preds) >= 3 and "Tab" in h_pred and "Ctrl+1-3" in h_pred,
          f"preds={preds!r} hint={h_pred!r}")
    if len(preds) >= 3:
        r4.committed.clear()
        handled = r4.key("2", CONTROL_MASK)
        got2 = "".join(r4.committed)
        check("predict: Ctrl+2 commits 2nd Chinese prediction",
              handled and got2 == preds[1], f"handled={handled} got={got2!r} want={preds[1]!r}")

        r4.clear(); r4.committed.clear()
        r4.type(keys("今天")); r4.key("Return")
        preds3 = [c for _, c in r4.snapshot().candidates if c]
        r4.committed.clear()
        handled3 = r4.key("3", CONTROL_MASK)
        got3 = "".join(r4.committed)
        check("predict: Ctrl+3 commits 3rd Chinese prediction",
              handled3 and len(preds3) >= 3 and got3 == preds3[2],
              f"handled={handled3} got={got3!r} want={preds3[2] if len(preds3) >= 3 else None!r}")

        r4.clear(); r4.committed.clear()
        r4.type(keys("今天")); r4.key("Return")
        preds_kp = [c for _, c in r4.snapshot().candidates if c]
        r4.committed.clear()
        handled_kp = r4.key("KP_2", CONTROL_MASK)
        got_kp = "".join(r4.committed)
        check("predict: Ctrl+KP_2 commits 2nd Chinese prediction",
              handled_kp and len(preds_kp) >= 2 and got_kp == preds_kp[1],
              f"handled={handled_kp} got={got_kp!r}")

    # English next-word prediction: Ctrl+2 picks 2nd English prediction
    r4.clear(); r4.set_option("ascii_mode", True); r4.committed.clear()
    r4.type("machine ")
    en_preds = [c for _, c in r4.snapshot().candidates if c]
    h_en_pred = r4.get_property("asus_hint")
    check("hint: English prediction shows Tab & Ctrl+1-N hint",
          len(en_preds) >= 2 and "Ctrl+1-" in h_en_pred, f"en_preds={en_preds!r} hint={h_en_pred!r}")
    if len(en_preds) >= 2:
        r4.committed.clear()
        h_en2 = r4.key("2", CONTROL_MASK)
        got_en2 = "".join(r4.committed)
        check("predict: Ctrl+2 commits 2nd English prediction + space",
              h_en2 and got_en2 == en_preds[1] + " ",
              f"handled={h_en2} got={got_en2!r} want={en_preds[1] + ' '!r}")

    # Chinese mode English word with guesses shows double-Tab hint
    r4.clear(); r4.set_option("ascii_mode", False)
    r4.type("pyth"); r4.snapshot()
    h_en_zh = r4.get_property("asus_hint")
    check("hint: English word in Chinese mode reminds Tab switch & double-Tab complete",
          "Tab 切中文" in h_en_zh and "連按兩下 Tab" in h_en_zh, repr(h_en_zh))
    r4.clear()

    r4.close()

    errs = error_lines()
    check("no error lines in librime logs", not errs, errs[0] if errs else "")

    width = max(len(n) for n, _, _ in RESULTS)
    failed = 0
    for name, ok, detail in RESULTS:
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<{width}}  {'' if ok else detail}")
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
