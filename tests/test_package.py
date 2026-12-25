"""Tests for the package guard of tools/package_daohui_data.py: an OpenCC table
that the Lua files open but the package lacks, or that is empty, must fail
--check, and only a package that passed has a <out>.checked list.

    python tools/run_tests.py tests/test_package.py

No librime, no private lists, no build; about a second.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import package_daohui_data as pkg  # noqa: E402
import rime_harness  # noqa: E402

results: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    results.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  got {detail!r}"))


TABLE = "".join(f"w{i}\tx{i}\n" for i in range(pkg.CC_MIN_ENTRIES))


def package(folder: Path, lua: str, tables: dict[str, str], schema: str = "") -> tuple[Path, dict[Path, str]]:
    """A made-up package: one Lua file, a schema, tables {name: text of the dict}."""
    out = Path(tempfile.mkdtemp(dir=folder))
    pkg.write_lf(out / "lua" / "asus_x.lua", lua)
    pkg.write_lf(out / "asus_zhuyin.schema.yaml", schema)
    texts = {}
    for name, text in tables.items():
        pkg.write_lf(out / "opencc" / f"{name}.json", '{"dict": {"type": "ocd2", "file": "%s.ocd2"}}' % name)
        pkg.write_lf(out / "opencc" / f"{name}.ocd2", "binary")
        texts[out / "opencc" / f"{name}.ocd2"] = text
    for p in out.rglob("*"):
        if p.suffix in (".lua", ".json", ".yaml"):
            texts[p] = p.read_text(encoding="utf-8")
    return out, texts


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="pkg-guard-"))
    try:
        stock = tmp / "stock"
        pkg.write_lf(stock / "opencc" / "t2tw.json", '{"file": "TWVariants.ocd2"}')

        def problems(lua: str, tables: dict[str, str], schema: str = "") -> list[str]:
            out, texts = package(tmp, lua, tables, schema)
            return pkg.opencc_problems(out, texts, stock)

        opens = 'local cc = shared.open_cc("asus_a.json")\n'
        got = problems(opens, {"asus_a": TABLE})
        check("a table that is there: no problem", got == [], got)
        got = problems(opens, {})
        check("a missing table is reported by name", len(got) == 1 and "asus_a.json is missing" in got[0], got)
        got = problems("local cc = Opencc('asus_a.json')\n", {})
        check("...also when librime-lua's Opencc opens it", len(got) == 1 and "asus_a.json" in got[0], got)
        got = problems(opens, {"asus_a": TABLE}, "engine:\nsimplifier:\n  opencc_config: asus_b.json\n")
        check("...and when the schema does", len(got) == 1 and "asus_b.json" in got[0], got)
        got = problems(opens + 'local t = shared.open_cc("t2tw.json")\n', {"asus_a": TABLE})
        check("a table of the stock data is enough", got == [], got)
        got = problems(opens + '-- once: shared.open_cc("old.json")\nfunction M.open_cc(name)\n', {"asus_a": TABLE})
        check("a comment and the definition open nothing", got == [], got)
        got = problems(opens + "local t = shared.open_cc(name)\n", {"asus_a": TABLE})
        check("a name that is not written there is reported", len(got) == 1 and "asus_x.lua:2" in got[0], got)
        for what, text in (("empty", ""), ("nearly empty", "a\tb\n")):
            got = problems(opens, {"asus_a": text})
            check(f"an {what} table is reported" if what == "empty" else f"a {what} table is reported",
                  len(got) == 1 and "asus_a.ocd2 has" in got[0], got)
        out, texts = package(tmp, opens, {"asus_a": TABLE})
        (out / "opencc" / "asus_a.ocd2").unlink()
        got = pkg.opencc_problems(out, texts, stock)
        check("a .json without its dictionary is reported", len(got) == 1 and "asus_a.ocd2 is missing" in got[0], got)
        got = problems("local x = 1\n", {"asus_a": TABLE})
        check("no table opened at all: the check says it is blind", len(got) == 1 and "cannot read" in got[0], got)

        # The two hand-written lists: what rime/lua opens, and CC_NAMES.
        texts = {p: p.read_text(encoding="utf-8") for p in (ROOT / "rime" / "lua").glob("*.lua")}
        texts[ROOT / "rime" / "asus_zhuyin.schema.yaml"] = \
            (ROOT / "rime" / "asus_zhuyin.schema.yaml").read_text(encoding="utf-8")
        opened, unclear = pkg.opened_tables(texts)
        ours = {f"{n}.json" for n in pkg.CC_NAMES}
        # The installed DaoHui has its own tables next to the stock ones: those prove nothing here.
        stock_real = {p.name for p in (rime_harness.weasel_root() / "data" / "opencc").glob("*.json")
                      if not p.name.startswith("asus_")}
        check("every table the real Lua files open is packaged or stock",
              not unclear and set(opened) <= ours | stock_real, (unclear, sorted(set(opened) - ours - stock_real)))
        check("every packaged table is opened by the real Lua files", ours <= set(opened), sorted(ours - set(opened)))

        # <out>.checked: gone as soon as a check starts, whatever comes of it.
        out, _ = package(tmp, opens, {})
        listed = pkg.checked_list(out)
        check("the list is next to the package, not in it", listed.parent == out.parent, listed)
        pkg.write_lf(listed, "old\n")
        try:
            code = pkg.check(out, tmp / "scratch", None, stock)
        except (SystemExit, OSError) as e:
            code = f"stopped: {e}"
        check("a package that fails --check loses its list", code != 0 and not listed.exists(), (code, listed.exists()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
