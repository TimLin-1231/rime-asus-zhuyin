"""Read-only latency feedback from DaoHui's 100 ms slow log.

    python tools/rsi.py [--log PATH] [--check]

JSON contains aggregate counts only. --check returns 1 on a doctor warning,
2 for missing/unusable data. The server logs no total keystroke count, so
changes in volume cannot establish a change in the slow-key rate.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Iterator

SLOW_KEYS_WARN = 30
KEY = re.compile(r"^(\S+ \S+) key .* waited (\d{1,10}) ms for the lock, handled in (\d{1,10}) ms")


def server_log_dir() -> Path | None:
    temps = [Path(os.environ.get("TEMP", "")), Path(os.environ.get("LOCALAPPDATA", "")) / "Temp"]
    return next((t / "rime.daohui" for t in temps if (t / "rime.daohui").is_dir()), None)


def events(lines: Iterable[str]) -> Iterator[tuple[dt.datetime, int, int]]:
    for line in lines:
        m = KEY.match(line)
        if m:
            try:
                timestamp = dt.datetime.fromisoformat(m[1])
            except ValueError:
                continue
            wait, work = int(m[2]), int(m[3])
            if timestamp.tzinfo is None and wait + work >= 100:
                yield timestamp, wait, work


@dataclass
class Window:
    count: int = 0
    ge300: int = 0
    ge500: int = 0
    ge1000: int = 0
    max_ms: int = 0
    lock_ms: int = 0
    handling_ms: int = 0

    def add(self, wait: int, work: int) -> None:
        ms = wait + work
        self.count += 1
        self.ge300 += ms >= 300
        self.ge500 += ms >= 500
        self.ge1000 += ms >= 1000
        self.max_ms = max(self.max_ms, ms)
        self.lock_ms += wait
        self.handling_ms += work


def feedback(path: Path, now: dt.datetime) -> dict:
    start = now - dt.timedelta(days=1)
    baseline = start - dt.timedelta(days=1)
    current, previous = Window(), Window()
    history = False
    with path.open(encoding="utf-8", errors="replace") as lines:
        for t, wait, work in events(lines):
            if t <= baseline:
                history = True
            if start <= t < now:
                current.add(wait, work)
            elif baseline <= t < start:
                previous.add(wait, work)
    status = "insufficient" if not current.count and not previous.count else "ok"
    if current.ge500 or current.count > SLOW_KEYS_WARN:
        status = "warn"
    return {"status": status, "last_24h": asdict(current),
            "previous_24h": asdict(previous) if history else None}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--log", type=Path)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    try:
        directory = server_log_dir()
        path = args.log or (directory / "DaoHuiServer.slow.log" if directory else None)
        if path is None:
            raise FileNotFoundError
        report = feedback(path, dt.datetime.now())
    except OSError:
        report = {"status": "unavailable"}
    print(json.dumps(report))
    if report["status"] in {"unavailable", "insufficient"}:
        return 2
    return int(args.check and report["status"] == "warn")


if __name__ == "__main__":
    raise SystemExit(main())
