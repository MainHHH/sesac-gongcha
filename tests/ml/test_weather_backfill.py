"""Check KMA minute parsing before a historical backfill job is launched."""
import importlib.util
from datetime import datetime
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "src/ml/rebalancing/weather_backfill.py"
spec = importlib.util.spec_from_file_location("weather_backfill", SCRIPT)
weather = importlib.util.module_from_spec(spec)
spec.loader.exec_module(weather)


class WeatherBackfillTest(unittest.TestCase):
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
