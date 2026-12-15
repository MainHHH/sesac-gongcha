"""Compare an all-hours baseline with daily rain and temperature on identical rows."""
import argparse
import json
import os
from pathlib import Path

import joblib
import pandas as pd
from sklearn.base import clone
from sklearn.metrics import mean_absolute_error

import train as base

WEATHER_FEATURES = ["rain_ge_1mm", "temp_band"]


def load_station_map(directory):
    mapping = pd.concat((pd.read_parquet(path) for path in base.channel_files(directory)), ignore_index=True)
    required = {"station_id", "aws_stn_id"}
    if missing := required - set(mapping.columns):
        raise ValueError(f"Station-to-weather mapping columns missing: {sorted(missing)}")
    if mapping.station_id.duplicated().any():
        raise ValueError("Duplicate station mapping")
    return mapping[["station_id", "aws_stn_id"]]


def load_daily_rain(directory):
    rain = pd.concat((pd.read_parquet(path) for path in base.channel_files(directory)), ignore_index=True)
    required = {"aws_stn_id", "obs_date", "rn_day", "ta_day"}
    if missing := required - set(rain.columns):
        raise ValueError(f"Daily rain columns missing: {sorted(missing)}")
    rain["obs_date"] = pd.to_datetime(rain["obs_date"]).dt.date
    if rain.duplicated(["aws_stn_id", "obs_date"]).any():
        raise ValueError("Duplicate weather station/day")
    rain["rn_day"] = pd.to_numeric(rain["rn_day"], errors="coerce")
    rain["ta_day"] = pd.to_numeric(rain["ta_day"], errors="coerce")
    rain["rain_ge_1mm"] = (rain["rn_day"] >= 1.0).astype("int8")
    rain["temp_band"] = pd.cut(rain["ta_day"], bins=[-float("inf"), 5, 15, 25, float("inf")],
                               labels=[0, 1, 2, 3], right=False).astype("Int8")
    return rain[["aws_stn_id", "obs_date", "rn_day", "ta_day", "rain_ge_1mm", "temp_band"]]


def join_daily_rain(frame, mapping, rain):
    merged = frame.copy()
    merged["obs_date"] = pd.to_datetime(merged["obs_date"]).dt.date
    merged = merged.merge(mapping, on="station_id", how="left", validate="many_to_one")
    merged = merged.merge(rain, on=["aws_stn_id", "obs_date"], how="left", validate="many_to_one")
    # Missing daily weather stays unknown; never silently label it dry or temperate.
    merged = merged.dropna(subset=["rn_day", "ta_day", "temp_band"]).copy()
    merged["temp_band"] = merged["temp_band"].astype("int8")
    merged["is_weekend"] = (merged.day_of_week >= 6).astype("int8")
    return merged


def compare_variant(train, valid, horizon, features, seed, search_iterations):
    target = f"rent_h{horizon}"
    returns = f"return_h{horizon}"
    y_train = (train[target] - train[returns]).to_numpy(dtype=float)
    y_valid = (valid[target] - valid[returns]).to_numpy(dtype=float)
    results = {}
    models = base.candidates(seed)
    for name, model in models.items():
        model.fit(base.model_input(train, name, features), y_train)
        pred = model.predict(base.model_input(valid, name, features))
        results[name] = {"net_flow_mae": float(mean_absolute_error(y_valid, pred))}
    searches = {}
    ranked = sorted(base.SEARCH_SPACES, key=lambda name: results[name]["net_flow_mae"])
    for name in ranked[:2]:
        model, detail = base.randomized_search(name, models[name], train, y_train, seed,
                                                search_iterations, features)
        tuned = name + "_tuned"
        pred = model.predict(base.model_input(valid, name, features))
        results[tuned] = {"net_flow_mae": float(mean_absolute_error(y_valid, pred))}
        searches[tuned] = detail
    winner = min(results, key=lambda name: results[name]["net_flow_mae"])
    return {"best_model": winner, "best_validation_mae": results[winner]["net_flow_mae"],
            "validation": results, "search": searches}


def run(base_dir, rain_dir, map_dir, output_dir, train_end, validation_end,
        test_end="2026-09-30", train_cap=50_000, eval_cap=50_000,
        seed=42, search_iterations=3):
    (train, valid, test), manifest = base.sampled_date_splits(
        base_dir, train_end, validation_end, train_cap, eval_cap, seed)
    rain = load_daily_rain(rain_dir)
    mapping = load_station_map(map_dir)
    train_w = join_daily_rain(train, mapping, rain)
    valid_w = join_daily_rain(valid, mapping, rain)
    test_w = join_daily_rain(test, mapping, rain)
    if train_w.empty or valid_w.empty:
        raise ValueError("No weather-matched training or validation rows")
    print(f"RAIN_MATCH train={len(train_w)}/{len(train)} valid={len(valid_w)}/{len(valid)} test={len(test_w)}/{len(test)}", flush=True)
    report = {"source": "Silver rent + stock_hourly + Raw KMA AWS daily rainfall and daily mean temperature",
              "split": manifest, "matched_rows": {"train": len(train_w), "validation": len(valid_w), "test": len(test_w)},
              "weather_features": WEATHER_FEATURES + ["is_weekend"], "horizons": {},
              "weather_rule": "station-day rn_day >= 1mm; temperature ta_day bands <5, 5-<15, 15-<25, >=25C; missing weather excluded; final daily values are retrospective and not real-time available during that day",
              "test_scored": False}
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    for h in base.HORIZONS:
        print(f"HORIZON_START h={h}", flush=True)
        # Both variants use the exact same weather-complete rows.
        without = compare_variant(train_w, valid_w, h, base.FEATURES, seed, search_iterations)
        with_weather = compare_variant(
            train_w, valid_w, h, base.FEATURES + WEATHER_FEATURES + ["is_weekend"], seed, search_iterations)
        report["horizons"][str(h)] = {"without_weather": without, "with_daily_weather": with_weather,
                                      "mae_delta": with_weather["best_validation_mae"] - without["best_validation_mae"]}
        print(f"HORIZON_DONE h={h} baseline_mae={without['best_validation_mae']:.4f} weather_mae={with_weather['best_validation_mae']:.4f}", flush=True)
    (output / "weather_comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-dir", default=os.environ.get("SM_CHANNEL_TRAIN", "./data"))
    parser.add_argument("--rain-dir", default=os.environ.get("SM_CHANNEL_RAIN", "./rain"))
    parser.add_argument("--map-dir", default=os.environ.get("SM_CHANNEL_MAP", "./map"))
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR", "./model"))
    parser.add_argument("--train-end", default="2025-07-22")
    parser.add_argument("--validation-end", default="2026-03-31")
    parser.add_argument("--test-end", default="2026-09-30")
    parser.add_argument("--max-train-rows", type=int, default=50_000)
    parser.add_argument("--max-eval-rows", type=int, default=50_000)
    parser.add_argument("--search-iterations", type=int, default=3)
    args = parser.parse_args()
    run(args.base_dir, args.rain_dir, args.map_dir, args.output_dir,
        args.train_end, args.validation_end, args.test_end,
        args.max_train_rows, args.max_eval_rows, search_iterations=args.search_iterations)
