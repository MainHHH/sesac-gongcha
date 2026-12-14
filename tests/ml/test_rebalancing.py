"""Smoke test the model comparison on a small Silver-shaped extract."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

import pandas as pd


SCRIPT = Path(__file__).resolve().parents[2] / "src/ml/rebalancing/train.py"
spec = importlib.util.spec_from_file_location("rebalancing_train", SCRIPT)
train = importlib.util.module_from_spec(spec)
spec.loader.exec_module(train)


class RebalancingTest(unittest.TestCase):
    def test_all_hours_and_midnight_boundary(self):
        rows = [{"obs_date": pd.Timestamp(day),
                 "obs_ts": pd.Timestamp(day) + pd.Timedelta(hours=hour),
                 "obs_hour": hour}
                for day in ("2026-01-01", "2026-01-02", "2026-01-03")
                for hour in range(24)]
        train_rows, validation_rows, test_rows = train.split_dates(
            pd.DataFrame(rows), "2026-01-01", "2026-01-02")
        self.assertEqual(set(train_rows.obs_hour), set(range(20)))
        self.assertEqual(set(validation_rows.obs_hour), set(range(20)))
        self.assertEqual(set(test_rows.obs_hour), set(range(24)))

    def test_all_horizons_use_chronological_holdout(self):
        rows = []
        for day in pd.date_range("2026-01-01", periods=40):
            for station in ("A", "B", "C"):
                base = 2 if station == "A" else 4
                row = {"station_id": station, "obs_ts": day + pd.Timedelta(hours=15),
                       "obs_date": day, "obs_hour": 15, "day_of_week": day.day_of_week + 1,
                       "month": day.month, "bikes": 8, "rack_count": 20,
                       "latitude": 37.5, "longitude": 127.0,
                       "recent_rent_1": base, "recent_rent_2": base * 2,
                       "recent_rent_4": base * 4, "recent_return_1": 1,
                       "recent_return_2": 2, "recent_return_4": 4}
                for h in train.HORIZONS:
                    row[f"rent_h{h}"] = base * h
                    row[f"return_h{h}"] = h
                    row[f"stock_h{h}"] = max(0, 8 - (base - 1) * h)
                rows.append(row)
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source"
            output = Path(temp) / "output"
            source.mkdir()
            # Athena UNLOAD gives Parquet objects extensionless keys.
            pd.DataFrame(rows).to_parquet(source / "sample-object", index=False)
            report = train.run(source, output, "2026-01-28", "2026-02-03",
                               max_train_rows=1000, search_iterations=1)
            self.assertEqual(set(report["horizons"]), {"1", "2", "3", "4"})
            self.assertEqual(report["split"]["train"]["last_date"], "2026-01-28")
            self.assertEqual(report["split"]["validation"]["first_date"], "2026-01-29")
            self.assertEqual(report["split"]["test"]["first_date"], "2026-02-04")
            self.assertTrue((output / "model_h4.joblib").exists())
            self.assertTrue((output / "split_manifest.json").exists())
            self.assertIn("seasonal_mean", report["horizons"]["1"]["validation"])
            self.assertEqual(len(report["horizons"]["1"]["search"]), 2)
            folds = list(train.expanding_date_folds(train.read_channel(source).iloc[:84]))
            self.assertTrue(all(max(a) < min(b) for a, b in folds))


if __name__ == "__main__":
    unittest.main()
