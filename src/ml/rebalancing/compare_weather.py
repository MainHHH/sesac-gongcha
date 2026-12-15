"""Compare the same sampled rows with and without time-valid local weather."""
import argparse
import json
import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

import train as base

WEATHER_FEATURES = ["ta", "temp_band", "rn_today_so_far", "rain_ge_1mm", "rain_detected", "is_weekend"]


def load_weather(directory):
    files = base.channel_files(directory)
    weather = pd.concat((pd.read_parquet(path) for path in files), ignore_index=True)
    required = {"stn_id", "obs_ts", "ta", "rn_today_so_far", "re"}
    if missing := required - set(weather.columns):
        raise ValueError(f"Weather columns missing: {sorted(missing)}")
    weather["obs_ts"] = pd.to_datetime(weather["obs_ts"])
    if weather.duplicated(["stn_id", "obs_ts"]).any():
        raise ValueError("Duplicate weather station/hour")
    return weather[list(required)]


def load_station_map(directory):
    mapping = pd.concat((pd.read_parquet(path) for path in base.channel_files(directory)), ignore_index=True)
    if {"station_id", "aws_stn_id"} - set(mapping.columns):
        raise ValueError("Station-to-weather mapping columns missing")
    if mapping.station_id.duplicated().any():
        raise ValueError("Duplicate station mapping")
    return mapping[["station_id", "aws_stn_id"]]


def join_weather(frame, mapping, weather):
    merged = frame.merge(mapping, on="station_id", how="left", validate="many_to_one")
    merged = merged.merge(weather, left_on=["aws_stn_id", "obs_ts"],
                          right_on=["stn_id", "obs_ts"], how="left", validate="many_to_one")
    merged = merged.dropna(subset=["ta", "rn_today_so_far"]).copy()
    merged["temp_band"] = np.select([merged.ta < 5, merged.ta < 15, merged.ta < 25],
                                     [0, 1, 2], default=3)
    merged["rain_ge_1mm"] = (merged.rn_today_so_far >= 1.0).astype(int)
    merged["rain_detected"] = pd.to_numeric(merged.re, errors="coerce").fillna(-1)
    merged["is_weekend"] = (merged.day_of_week >= 6).astype(int)
    return merged


def compare_variant(train, valid, horizon, features, seed, search_iterations):
    target = f"rent_h{horizon}"
    returns = f"return_h{horizon}"
    y_train = (train[target] - train[returns]).to_numpy(dtype=float)
    y_valid = (valid[target] - valid[returns]).to_numpy(dtype=float)
    results, fitted = {}, {}
    for name, model in base.candidates(seed).items():
        model.fit(base.model_input(train, name, features), y_train)
        pred = model.predict(base.model_input(valid, name, features))
        results[name] = base.metrics(valid, y_valid, pred, horizon)
        fitted[name] = model
        print(f"MODEL_DONE h={horizon} variant={len(features)} model={name} mae={results[name]['net_flow_mae']:.4f}", flush=True)
    searches = {}
    ranked = sorted(base.SEARCH_SPACES, key=lambda name: results[name]["net_flow_mae"])
    for name in ranked[:2]:
        model, detail = base.randomized_search(name, base.candidates(seed)[name],
                                                train, y_train, seed, search_iterations, features)
        tuned_name = name + "_tuned"
        pred = model.predict(base.model_input(valid, name, features))
        results[tuned_name] = base.metrics(valid, y_valid, pred, horizon)
        fitted[tuned_name] = model
        searches[tuned_name] = detail
    winner = min(results, key=lambda name: results[name]["net_flow_mae"])
    return {"best_model": winner, "validation": results, "search": searches}, fitted[winner]


def run(base_dir, weather_dir, map_dir, output_dir, train_end, validation_end,
        train_cap=50_000, eval_cap=50_000, seed=42, search_iterations=3):
    (train, valid, _test), manifest = base.sampled_date_splits(
        base_dir, train_end, validation_end, train_cap, eval_cap, seed)
    weather = load_weather(weather_dir)
    mapping = load_station_map(map_dir)
    train_w = join_weather(train, mapping, weather)
    valid_w = join_weather(valid, mapping, weather)
    if train_w.empty or valid_w.empty:
        raise ValueError("No weather-matched training or validation rows")
    print(f"WEATHER_MATCH train={len(train_w)}/{len(train)} valid={len(valid_w)}/{len(valid)}", flush=True)
    report = {"source": "Silver rent + stock_hourly + historical KMA minute weather",
              "split": manifest, "matched_rows": {"train": len(train_w), "validation": len(valid_w)},
              "weather_features": WEATHER_FEATURES, "horizons": {},
              "note": "Both variants are trained and validated on the same weather-matched rows. Test data is not scored."}
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    for h in base.HORIZONS:
        print(f"HORIZON_START h={h}", flush=True)
        plain, plain_model = compare_variant(train_w, valid_w, h, base.FEATURES, seed, search_iterations)
        enriched, enriched_model = compare_variant(train_w, valid_w, h, base.FEATURES + WEATHER_FEATURES, seed, search_iterations)
        p = plain["validation"][plain["best_model"]]["net_flow_mae"]
        w = enriched["validation"][enriched["best_model"]]["net_flow_mae"]
        report["horizons"][str(h)] = {"without_weather": plain, "with_weather": enriched,
                                      "mae_delta": w - p, "mae_change_percent": 100 * (w - p) / p}
        joblib.dump({"model": enriched_model, "features": base.FEATURES + WEATHER_FEATURES,
                     "horizon_hours": h}, output / f"weather_model_h{h}.joblib")
        print(f"HORIZON_DONE h={h} base_mae={p:.4f} weather_mae={w:.4f}", flush=True)
    (output / "weather_comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-dir", default=os.environ.get("SM_CHANNEL_TRAIN", "./data"))
    parser.add_argument("--weather-dir", default=os.environ.get("SM_CHANNEL_WEATHER", "./weather"))
    parser.add_argument("--map-dir", default=os.environ.get("SM_CHANNEL_MAP", "./map"))
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR", "./model"))
    parser.add_argument("--train-end", required=True)
    parser.add_argument("--validation-end", required=True)
    parser.add_argument("--max-train-rows", type=int, default=50_000)
    parser.add_argument("--max-eval-rows", type=int, default=50_000)
    parser.add_argument("--search-iterations", type=int, default=3)
    args = parser.parse_args()
    run(args.base_dir, args.weather_dir, args.map_dir, args.output_dir,
        args.train_end, args.validation_end, args.max_train_rows,
        args.max_eval_rows, search_iterations=args.search_iterations)
