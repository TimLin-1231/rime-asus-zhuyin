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


def line(t, wait, work):
    return f"{t} key wParam=SECRET session=123: waited {wait} ms for the lock, handled in {work} ms\n"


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
                                          lock_ms=601, handling_ms=1199)
        assert report["status"] == "warn"
        print("PASS half-open windows, lock+handling and inclusive thresholds")
        report = sample(line(start, 0, 100) * 30)
        assert report["status"] == "ok" and report["previous_24h"] is None
        assert sample(line(start, 0, 100) * 31)["status"] == "warn"
        print("PASS volume threshold and missing baseline")

        def check_cli(expected, status):
            p = subprocess.run([sys.executable, str(TOOLS / "rsi.py"), "--log", str(path), "--check"],
                               capture_output=True, text=True, timeout=5)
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
