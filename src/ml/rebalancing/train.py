"""Compare Silver-only net-flow models and horizons in a SageMaker training job."""
import argparse
import json
import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error
from sklearn.base import BaseEstimator, RegressorMixin, clone
from sklearn.model_selection import ParameterSampler


class SeasonalMeanRegressor(BaseEstimator, RegressorMixin):
    """Past mean by station, month and weekday, with a global fallback."""

    def fit(self, X, y):
        data = X[["station_id", "month", "day_of_week", "obs_hour"]].copy()
        data["target"] = np.asarray(y)
        self.means_ = data.groupby(["station_id", "month", "day_of_week", "obs_hour"])["target"].mean()
        self.global_mean_ = float(np.mean(y))
        return self

    def predict(self, X):
        keys = pd.MultiIndex.from_frame(X[["station_id", "month", "day_of_week", "obs_hour"]])
        return self.means_.reindex(keys).fillna(self.global_mean_).to_numpy()


FEATURES = ["obs_hour", "day_of_week", "month", "year_sin", "year_cos", "bikes", "rack_count",
            "latitude", "longitude", "recent_rent_1", "recent_rent_2",
            "recent_rent_4", "recent_return_1", "recent_return_2", "recent_return_4"]
HORIZONS = (1, 2, 3, 4)


def channel_files(directory):
    # Athena UNLOAD Parquet objects often have no .parquet suffix.
    files = sorted(p for p in Path(directory).rglob("*")
                   if p.is_file() and not p.name.startswith("_")
                   and not p.name.endswith((".metadata", "-manifest.csv")))
    if not files:
        raise ValueError(f"No Parquet files in {directory}")
    return files


def normalize_frame(frame):
    required = {"station_id", "obs_ts", "obs_date", *(set(FEATURES) - {"year_sin", "year_cos"})}
    required.update({f"rent_h{h}" for h in HORIZONS})
    required.update({f"return_h{h}" for h in HORIZONS})
    required.update({f"stock_h{h}" for h in HORIZONS})
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")
    frame["obs_date"] = pd.to_datetime(frame["obs_date"])
    frame["obs_ts"] = pd.to_datetime(frame["obs_ts"])
    angle = 2 * np.pi * (frame["obs_date"].dt.day_of_year - 1) / 365.25
    frame["year_sin"] = np.sin(angle)
    frame["year_cos"] = np.cos(angle)
    frame = frame.dropna(subset=["station_id", "obs_date", "bikes"])
    frame = frame[frame["bikes"] >= 0].copy()
    for col in FEATURES:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame[FEATURES] = frame[FEATURES].fillna(-1)
    if frame.duplicated(["station_id", "obs_ts"]).any():
        raise ValueError("Duplicate station/hour training rows")
    return frame.sort_values(["obs_ts", "station_id"]).reset_index(drop=True)


def read_channel(directory):
    return normalize_frame(pd.concat((pd.read_parquet(path) for path in channel_files(directory)),
                                     ignore_index=True))


def split_dates(frame, train_end, validation_end):
    """Use inclusive, explicit date cutoffs; all four targets end on the same day."""
    train_end = pd.Timestamp(train_end).normalize()
    validation_end = pd.Timestamp(validation_end).normalize()
    if train_end >= validation_end:
        raise ValueError("train-end must be earlier than validation-end")
    splits = (frame[(frame.obs_date <= train_end)
                    & (frame.obs_ts + pd.Timedelta(hours=max(HORIZONS))
                       < train_end + pd.Timedelta(days=1))].copy(),
              frame[(frame.obs_date > train_end) & (frame.obs_date <= validation_end)
                    & (frame.obs_ts + pd.Timedelta(hours=max(HORIZONS))
                       < validation_end + pd.Timedelta(days=1))].copy(),
              frame[frame.obs_date > validation_end].copy())
    if any(part.empty for part in splits):
        raise ValueError("Train, validation and test periods must all contain rows")
    if not (splits[0].obs_date.max() < splits[1].obs_date.min()
            and splits[1].obs_date.max() < splits[2].obs_date.min()):
        raise ValueError("Chronological split failed")
    return splits


def sampled_date_splits(directory, train_end, validation_end, train_cap, eval_cap, seed):
    """Stream Parquet batches and retain uniform samples; count every source row."""
    import pyarrow.parquet as pq

    train_end = pd.Timestamp(train_end).normalize()
    validation_end = pd.Timestamp(validation_end).normalize()
    if train_end >= validation_end:
        raise ValueError("train-end must be earlier than validation-end")
    caps = {"train": train_cap, "validation": eval_cap, "test": eval_cap}
    if any(cap < 1 for cap in caps.values()):
        raise ValueError("sample caps must be positive")
    rng = np.random.default_rng(seed)
    samples = {name: pd.DataFrame() for name in caps}
    stats = {name: {"rows": 0, "dates": set()} for name in caps}
    for path in channel_files(directory):
        for batch in pq.ParquetFile(path).iter_batches(batch_size=65_536):
            frame = normalize_frame(batch.to_pandas())
            partitions = {
                "train": frame[(frame.obs_date <= train_end)
                               & (frame.obs_ts + pd.Timedelta(hours=max(HORIZONS))
                                  < train_end + pd.Timedelta(days=1))],
                "validation": frame[(frame.obs_date > train_end)
                                    & (frame.obs_date <= validation_end)
                                    & (frame.obs_ts + pd.Timedelta(hours=max(HORIZONS))
                                       < validation_end + pd.Timedelta(days=1))],
                "test": frame[frame.obs_date > validation_end],
            }
            for name, part in partitions.items():
                if part.empty:
                    continue
                stats[name]["rows"] += len(part)
                stats[name]["dates"].update(part.obs_date.dt.date.unique())
                part = part.copy()
                part["__priority"] = rng.random(len(part))
                samples[name] = pd.concat((samples[name], part), ignore_index=True)
                if len(samples[name]) > caps[name]:
                    samples[name] = samples[name].nlargest(caps[name], "__priority")
    if any(stats[name]["rows"] == 0 for name in caps):
        raise ValueError("Train, validation and test periods must all contain rows")
    manifest = {name: {"first_date": str(min(info["dates"])),
                       "last_date": str(max(info["dates"])),
                       "distinct_dates": len(info["dates"]), "rows": info["rows"],
                       "sampled_rows": len(samples[name])}
                for name, info in stats.items()}
    return tuple(samples[name].drop(columns="__priority").sort_values("obs_ts").reset_index(drop=True)
                 for name in caps), manifest


def candidates(seed):
    from xgboost import XGBRegressor
    result = {
        "seasonal_mean": SeasonalMeanRegressor(),
        "ridge": Ridge(alpha=10.0),
        "random_forest": RandomForestRegressor(n_estimators=100, max_depth=12,
                                                min_samples_leaf=5, n_jobs=-1, random_state=seed),
        "xgboost": XGBRegressor(n_estimators=200, max_depth=6, learning_rate=0.05,
                                 tree_method="hist", n_jobs=4, random_state=seed),
    }
    return result


SEARCH_SPACES = {
    "ridge": {"alpha": [0.1, 1.0, 10.0, 100.0]},
    "random_forest": {"n_estimators": [100, 200], "max_depth": [8, 12, 18],
                      "min_samples_leaf": [3, 5, 10]},
    "xgboost": {"n_estimators": [100, 200, 300], "max_depth": [3, 5, 7],
                "learning_rate": [0.03, 0.05, 0.1]},
}


def model_input(frame, name, features=FEATURES):
    return frame[["station_id", "month", "day_of_week", "obs_hour"]] if name == "seasonal_mean" else frame[features]


def expanding_date_folds(frame, n_folds=3):
    """All stations on one date stay together; only past dates train a fold."""
    dates = np.sort(frame.obs_date.unique())
    if len(dates) < n_folds + 1:
        raise ValueError("Not enough distinct training dates for chronological search")
    boundaries = np.linspace(0, len(dates), n_folds + 2, dtype=int)
    for i in range(1, n_folds + 1):
        train_idx = np.flatnonzero((frame.obs_date.to_numpy() < dates[boundaries[i]])
                                   & (frame.obs_ts.to_numpy() + np.timedelta64(max(HORIZONS), 'h')
                                      < dates[boundaries[i]]))
        valid_idx = np.flatnonzero(np.isin(frame.obs_date.to_numpy(),
                                           dates[boundaries[i]:boundaries[i + 1]]))
        if len(train_idx) and len(valid_idx):
            yield train_idx, valid_idx


def randomized_search(name, base, train, target, seed, n_iter=6, features=FEATURES):
    """Sample hyperparameters and score each on expanding, date grouped folds."""
    X = model_input(train, name, features)
    y = target
    results = []
    for params in ParameterSampler(SEARCH_SPACES[name], n_iter=n_iter, random_state=seed):
        errors = []
        for train_idx, valid_idx in expanding_date_folds(train):
            fitted = clone(base).set_params(**params).fit(X.iloc[train_idx], y[train_idx])
            errors.append(mean_absolute_error(y[valid_idx], fitted.predict(X.iloc[valid_idx])))
        results.append({"params": params, "cv_mae": float(np.mean(errors))})
    best = min(results, key=lambda item: item["cv_mae"])
    fitted = clone(base).set_params(**best["params"]).fit(X, y)
    return fitted, {"selected": best, "trials": results}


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


def run(input_dir, output_dir, train_end, validation_end, max_train_rows=200_000,
        seed=42, search_iterations=6, max_eval_rows=200_000):
    (train, valid, test), split_manifest = sampled_date_splits(
        input_dir, train_end, validation_end, max_train_rows, max_eval_rows, seed)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "split_manifest.json").write_text(
        json.dumps(split_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("DATE_SPLIT " + json.dumps(split_manifest, ensure_ascii=False), flush=True)
    report = {"source": "Silver rent + stock_hourly", "split": split_manifest,
              "horizons": {}, "note": "Observed zero and recovery rates are proxies; historic rebalancing and censored demand limit causal interpretation."}
    report["sampled_train_rows"] = len(train)
    report["sampled_validation_rows"] = len(valid)
    report["sampled_test_rows"] = len(test)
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
            model.fit(model_input(train, name), y_train)
            pred = model.predict(model_input(valid, name))
            tried[name] = metrics(valid, y_valid, pred, h)
            fitted[name] = model
            print(f"MODEL_DONE h={h} model={name} validation_mae={tried[name]['net_flow_mae']:.4f}", flush=True)
        searches = {}
        ranked = sorted(SEARCH_SPACES, key=lambda name: tried[name]["net_flow_mae"])
        for name in ranked[:2]:
            print(f"SEARCH_START h={h} model={name} iterations={search_iterations}", flush=True)
            tuned, detail = randomized_search(name, candidates(seed)[name], train,
                                              y_train, seed, search_iterations)
            pred = tuned.predict(model_input(valid, name))
            tuned_name = f"{name}_tuned"
            tried[tuned_name] = metrics(valid, y_valid, pred, h)
            fitted[tuned_name] = tuned
            searches[tuned_name] = detail
            print(f"SEARCH_DONE h={h} model={name} validation_mae={tried[tuned_name]['net_flow_mae']:.4f}", flush=True)
        winner = min(tried, key=lambda name: tried[name]["net_flow_mae"])
        test_pred = fitted[winner].predict(model_input(test, winner.removesuffix("_tuned")))
        report["horizons"][str(h)] = {"validation": tried, "best_model": winner,
                                       "search": searches,
                                       "test": metrics(test, y_test, test_pred, h)}
        joblib.dump({"model": fitted[winner], "features":
                     ["station_id", "month", "day_of_week", "obs_hour"] if winner == "seasonal_mean" else FEATURES,
                     "horizon_hours": h},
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
    parser.add_argument("--max-eval-rows", type=int, default=200_000)
    parser.add_argument("--search-iterations", type=int, default=6)
    parser.add_argument("--train-end", required=True, help="Last training date, inclusive (YYYY-MM-DD)")
    parser.add_argument("--validation-end", required=True, help="Last validation date, inclusive (YYYY-MM-DD)")
    args = parser.parse_args()
    run(args.input_dir, args.output_dir, args.train_end, args.validation_end,
        args.max_train_rows, search_iterations=args.search_iterations,
        max_eval_rows=args.max_eval_rows)
