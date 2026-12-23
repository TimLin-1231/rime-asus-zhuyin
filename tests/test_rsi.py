"""Synthetic slow-log evidence for the aggregate latency checks."""

import datetime as dt
import json
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
from rsi import feedback  # noqa: E402


def line(t, wait, work, cpu=None):
    tail = "" if cpu is None else f" (cpu {cpu} ms, 7 sessions)"
    return f"{t} key wParam=SECRET session=123: waited {wait} ms for the lock, handled in {work} ms{tail}\n"


def main():
    now = dt.datetime(2026, 12, 13, 12, 0, 0, 500000)
    start = now - dt.timedelta(days=1)
    baseline = start - dt.timedelta(days=1)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "slow.log"

        def sample(data):
            path.write_text(data, encoding="utf-8")
            return feedback(path, now)

        bad = line("invalid time", 100, 100) + line(start, 0, 99) + line(start, 0, 500).replace("key", "clear")
        assert sample(bad)["status"] == "insufficient"
        print("PASS malformed, fast and non-key rows ignored")
        report = sample(bad + line(baseline, 0, 100) + line(start - dt.timedelta(milliseconds=1), 0, 500)
                        + line(start, 201, 99) + line(start, 400, 100) + line(start, 0, 1000)
                        + line(now, 0, 9000))
        assert report["previous_24h"]["count"] == 2
        assert report["last_24h"] == dict(count=3, ge300=3, ge500=2, ge1000=1, max_ms=1000,
                                          lock_ms=601, handling_ms=1199, computed=0, waited=0)
        assert report["cause"] is None  # (servers up to 0.17.4.22 log no CPU time)
        assert report["status"] == "warn"
        print("PASS half-open windows, lock+handling and inclusive thresholds")
        report = sample(line(start, 0, 100) * 30)
        assert report["status"] == "ok" and report["previous_24h"] is None
        assert sample(line(start, 0, 100) * 31)["status"] == "warn"
        print("PASS volume threshold and missing baseline")

        # The CPU time tells a busy computer from slow code.
        waiting = line(start, 0, 300, 20) * 3 + line(start, 200, 100, 100)
        computing = line(start, 0, 300, 290) + line(start, 0, 300, 150)
        report = sample(waiting + computing)
        assert (report["last_24h"]["waited"], report["last_24h"]["computed"]) == (4, 2)
        assert report["cause"] == "waiting"
        assert sample(computing)["cause"] == "computing"
        print("PASS waiting and computing told apart")

        # Finished days in a row at or under the limit; today does not count.
        def day(back, n):
            return line(now - dt.timedelta(days=back), 0, 100) * n

        report = sample(day(4, 31) + day(3, 30) + day(2, 1) + day(1, 30) + day(0, 90))
        assert (report["good_days"], report["days"]) == (3, 4)
        assert sample(day(3, 1) + day(2, 31) + day(1, 1))["good_days"] == 1
        assert sample(day(2, 1) + day(1, 31))["good_days"] == 0
        print("PASS days in a row within the limit")

        def check_cli(expected, status):
            p = subprocess.run([sys.executable, str(TOOLS / "rsi.py"), "--log", str(path), "--check"],
                               capture_output=True, text=True, timeout=60)
            assert p.returncode == expected and json.loads(p.stdout)["status"] == status
            assert not p.stderr and "SECRET" not in p.stdout and str(path) not in p.stdout

        sample(line(dt.datetime.now() - dt.timedelta(minutes=1), 300, 200))
        check_cli(1, "warn")
        sample("")
        check_cli(2, "insufficient")
        path.unlink()
        check_cli(2, "unavailable")
        print("PASS machine-readable warnings and missing data, no raw log output")


if __name__ == "__main__":
    main()
