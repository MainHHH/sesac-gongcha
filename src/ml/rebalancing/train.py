"""Compare Silver-only net-flow models and horizons in a SageMaker training job."""
import argparse
import json
import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error


FEATURES = ["day_of_week", "month", "year_sin", "year_cos", "bikes", "rack_count",
            "latitude", "longitude", "recent_rent_1", "recent_rent_2",
            "recent_rent_4", "recent_return_1", "recent_return_2", "recent_return_4"]
HORIZONS = (1, 2, 3, 4)


def read_channel(directory):
    files = sorted(Path(directory).rglob("*.parquet"))
    if not files:
        raise ValueError(f"No Parquet files in {directory}")
    frame = pd.concat((pd.read_parquet(path) for path in files), ignore_index=True)
    required = {"station_id", "obs_date", *(set(FEATURES) - {"year_sin", "year_cos"})}
    required.update({f"rent_h{h}" for h in HORIZONS})
    required.update({f"return_h{h}" for h in HORIZONS})
    required.update({f"stock_h{h}" for h in HORIZONS})
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")
    frame["obs_date"] = pd.to_datetime(frame["obs_date"])
    angle = 2 * np.pi * (frame["obs_date"].dt.day_of_year - 1) / 365.25
    frame["year_sin"] = np.sin(angle)
    frame["year_cos"] = np.cos(angle)
    frame = frame.dropna(subset=["station_id", "obs_date", "bikes"])
    frame = frame[frame["bikes"] >= 0].copy()
    for col in FEATURES:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame[FEATURES] = frame[FEATURES].fillna(-1)
    if frame.duplicated(["station_id", "obs_date"]).any():
        raise ValueError("Duplicate station/date training rows")
    return frame.sort_values(["obs_date", "station_id"]).reset_index(drop=True)


def split_dates(frame, train_end, validation_end):
    """Use inclusive, explicit date cutoffs; all four targets end on the same day."""
    train_end = pd.Timestamp(train_end).normalize()
    validation_end = pd.Timestamp(validation_end).normalize()
    if train_end >= validation_end:
        raise ValueError("train-end must be earlier than validation-end")
    splits = (frame[frame.obs_date <= train_end].copy(),
              frame[(frame.obs_date > train_end) & (frame.obs_date <= validation_end)].copy(),
              frame[frame.obs_date > validation_end].copy())
    if any(part.empty for part in splits):
        raise ValueError("Train, validation and test periods must all contain rows")
    if not (splits[0].obs_date.max() < splits[1].obs_date.min()
            and splits[1].obs_date.max() < splits[2].obs_date.min()):
        raise ValueError("Chronological split failed")
    return splits


def candidates(seed):
    from xgboost import XGBRegressor
    from lightgbm import LGBMRegressor
    from catboost import CatBoostRegressor
    result = {
        "mean": DummyRegressor(strategy="mean"),
        "ridge": Ridge(alpha=10.0),
        "random_forest": RandomForestRegressor(n_estimators=100, max_depth=12,
                                                min_samples_leaf=5, n_jobs=-1, random_state=seed),
        "hist_gradient_boosting": HistGradientBoostingRegressor(max_iter=150, max_leaf_nodes=31,
                                                                  random_state=seed),
        "xgboost": XGBRegressor(n_estimators=200, max_depth=6, learning_rate=0.05,
                                 tree_method="hist", n_jobs=4, random_state=seed),
        "lightgbm": LGBMRegressor(n_estimators=200, max_depth=8, learning_rate=0.05,
                                   verbosity=-1, n_jobs=4, random_state=seed),
        "catboost": CatBoostRegressor(iterations=200, depth=6, learning_rate=0.05,
                                       verbose=False, thread_count=4, random_seed=seed,
                                       allow_writing_files=False),
    }
    return result


def metrics(frame, actual_flow, predicted_flow, h, cutoff=5):
    predicted_stock = frame["bikes"].to_numpy() - predicted_flow
    actual_stock = frame[f"stock_h{h}"].to_numpy(dtype=float)
    known = np.isfinite(actual_stock)
    predicted_shortage = predicted_stock < 0
    observed_zero = known & (actual_stock == 0)
    true_positive = int((predicted_shortage & observed_zero).sum())
    return {
        "rows": len(frame),
        "net_flow_mae": float(mean_absolute_error(actual_flow, predicted_flow)),
        "observed_stock_rows": int(known.sum()),
        "observed_zero_recall_proxy": (true_positive / int(observed_zero.sum())
                                        if observed_zero.any() else None),
        "predicted_shortage_count": int(predicted_shortage.sum()),
        "unsafe_recovery_proxy": (float((known & (actual_stock < cutoff)
                                          & (frame["bikes"].to_numpy() >= cutoff)
                                          & (predicted_stock >= cutoff)).sum()) /
                                  max(1, int((known & (frame["bikes"].to_numpy() >= cutoff)
                                              & (predicted_stock >= cutoff)).sum()))),
    }


def run(input_dir, output_dir, train_end, validation_end, max_train_rows=200_000, seed=42):
    frame = read_channel(input_dir)
    train, valid, test = split_dates(frame, train_end, validation_end)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    split_manifest = {
        name: {"first_date": str(part.obs_date.min().date()),
               "last_date": str(part.obs_date.max().date()),
               "distinct_dates": int(part.obs_date.nunique()), "rows": len(part)}
        for name, part in (("train", train), ("validation", valid), ("test", test))
    }
    (output / "split_manifest.json").write_text(
        json.dumps(split_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("DATE_SPLIT " + json.dumps(split_manifest, ensure_ascii=False), flush=True)
    report = {"source": "Silver rent + stock_hourly", "split": split_manifest,
              "horizons": {}, "note": "Observed zero and recovery rates are proxies; historic rebalancing and censored demand limit causal interpretation."}
    if len(train) > max_train_rows:
        train = train.sample(max_train_rows, random_state=seed).sort_values("obs_date")
    report["sampled_train_rows"] = len(train)
    print(f"TRAIN_SAMPLE original={split_manifest['train']['rows']} used={len(train)} seed={seed}", flush=True)
    for h in HORIZONS:
        print(f"HORIZON_START h={h} train={len(train)} validation={len(valid)} test={len(test)}", flush=True)
        target = f"rent_h{h}"
        returns = f"return_h{h}"
        y_train = (train[target] - train[returns]).to_numpy(dtype=float)
        y_valid = (valid[target] - valid[returns]).to_numpy(dtype=float)
        y_test = (test[target] - test[returns]).to_numpy(dtype=float)
        tried = {}
        fitted = {}
        for name, model in candidates(seed).items():
            print(f"MODEL_START h={h} model={name}", flush=True)
            model.fit(train[FEATURES], y_train)
            pred = model.predict(valid[FEATURES])
            tried[name] = metrics(valid, y_valid, pred, h)
            fitted[name] = model
            print(f"MODEL_DONE h={h} model={name} validation_mae={tried[name]['net_flow_mae']:.4f}", flush=True)
        winner = min(tried, key=lambda name: tried[name]["net_flow_mae"])
        test_pred = fitted[winner].predict(test[FEATURES])
        report["horizons"][str(h)] = {"validation": tried, "best_model": winner,
                                       "test": metrics(test, y_test, test_pred, h)}
        joblib.dump({"model": fitted[winner], "features": FEATURES, "horizon_hours": h},
                    output / f"model_h{h}.joblib")
        print(f"HORIZON_DONE h={h} best_model={winner} test_mae={report['horizons'][str(h)]['test']['net_flow_mae']:.4f}", flush=True)
    (output / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", default=os.environ.get("SM_CHANNEL_TRAIN", "./data"))
    parser.add_argument("--output-dir", default=os.environ.get("SM_MODEL_DIR", "./model"))
    parser.add_argument("--max-train-rows", type=int, default=200_000)
    parser.add_argument("--train-end", required=True, help="Last training date, inclusive (YYYY-MM-DD)")
    parser.add_argument("--validation-end", required=True, help="Last validation date, inclusive (YYYY-MM-DD)")
    args = parser.parse_args()
    run(args.input_dir, args.output_dir, args.train_end, args.validation_end, args.max_train_rows)
