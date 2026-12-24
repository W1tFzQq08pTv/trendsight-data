import unittest
from datetime import datetime
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
from index_history import fill_days

NY = ZoneInfo("America/New_York")
ts = lambda d, h: int(datetime.fromisoformat(f"{d}T{h}:00").replace(tzinfo=NY).timestamp())


class FillDays(unittest.TestCase):
    def setUp(self):
        self.rows = {d: [d, c, c, c, c, 1] for d, c in [("2026-12-21", 100), ("2026-12-23", 104)]}
        self.meta = {"exchangeTimezoneName": "America/New_York", "regularMarketTime": ts("2026-12-23", "11:00"),
                     "regularMarketPrice": 104, "fulldayPrice": 104, "fulldayChange": 2}
        v = [98, 99]
        self.minutes = {"timestamp": [ts("2026-12-22", "09:30"), ts("2026-12-22", "15:59")],
                        "indicators": {"quote": [{"open": v, "high": [101, 100], "low": [97, 98], "close": [99, 101], "volume": [5, None]}]}}

    def test_fills_with_official_close(self):
        rows = fill_days(self.rows, {"2026-12-22"}, self.meta, self.minutes)
        self.assertEqual(list(rows), ["2026-12-21", "2026-12-22", "2026-12-23"])
        self.assertEqual(rows["2026-12-22"], ["2026-12-22", 98, 102, 97, 102, 5])

    def test_holiday_stays_empty(self):
        rows = fill_days(self.rows, {"2026-12-20"}, self.meta, self.minutes)
        self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
