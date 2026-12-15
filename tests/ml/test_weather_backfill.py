"""Check KMA minute parsing before a historical backfill job is launched."""
import importlib.util
from datetime import datetime
from pathlib import Path
import sys
import unittest

import pandas as pd


SCRIPT = Path(__file__).resolve().parents[2] / "src/ml/rebalancing/weather_backfill.py"
spec = importlib.util.spec_from_file_location("weather_backfill", SCRIPT)
weather = importlib.util.module_from_spec(spec)
spec.loader.exec_module(weather)
sys.path.insert(0, str(SCRIPT.parent))
import compare_weather


class WeatherBackfillTest(unittest.TestCase):
    def test_station_specific_rain_threshold_and_temperature_bands(self):
        stamp = pd.Timestamp("2025-07-01 12:00")
        base = pd.DataFrame({"station_id": ["A", "B"], "obs_ts": [stamp, stamp],
                             "day_of_week": [2, 2]})
        mapping = pd.DataFrame({"station_id": ["A", "B"], "aws_stn_id": [108, 400]})
        observed = pd.DataFrame({"stn_id": [108, 400], "obs_ts": [stamp, stamp],
                                 "ta": [4.9, 25.0], "rn_today_so_far": [0.9, 1.0],
                                 "re": [0, 1]})
        joined = compare_weather.join_weather(base, mapping, observed)
        self.assertEqual(joined.temp_band.tolist(), [0, 3])
        self.assertEqual(joined.rain_ge_1mm.tolist(), [0, 1])

    def test_parse_station_minute_and_missing_values(self):
        response = ("# YYMMDDHHMI STN TA RN-DAY RE\n"
                    "202501011155,108,4.5,1.2,1\n"
                    "202501011155,400,-99.0,0.3,0\n"
                    "202501011154,401,8.0,0.0,0\n")
        rows = weather.parse_minute(response, datetime(2025, 1, 1, 11, 55))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["rn_day"], 1.2)
        self.assertEqual(rows[0]["ta"], 4.5)
        self.assertIsNone(rows[1]["ta"])


if __name__ == "__main__":
    unittest.main()
