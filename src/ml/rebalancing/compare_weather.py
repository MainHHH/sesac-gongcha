"""Paired comparison using Silver AWS daily weather and nearest-station map."""
import argparse
import json
import os
from pathlib import Path
import pandas as pd
from sklearn.metrics import mean_absolute_error
import train as base

WEATHER_FEATURES = ["rain_ge_1mm", "temp_band", "is_weekend"]


def read_parquet_dir(directory):
    return pd.concat((pd.read_parquet(p) for p in base.channel_files(directory)), ignore_index=True)


def join_daily_weather(frame, mapping, weather):
    weather = weather.copy()
    mapping = mapping.copy()
    required_map = {"station_id", "aws_stn_id"}
    required_wx = {"stn_id", "obs_date", "rn_day", "ta_day"}
    if required_map - set(mapping.columns) or required_wx - set(weather.columns):
        raise ValueError("Weather or nearest-station map schema mismatch")
    mapping["aws_stn_id"] = mapping.aws_stn_id.astype(str)
    weather["stn_id"] = weather.stn_id.astype(str)
    weather["obs_date"] = pd.to_datetime(weather.obs_date).dt.normalize()
    if mapping.station_id.duplicated().any() or weather.duplicated(["stn_id", "obs_date"]).any():
        raise ValueError("Duplicate station mapping or station-day weather")
    out=frame.copy()
    out["obs_date"]=pd.to_datetime(out.obs_date).dt.normalize()
    out=out.merge(mapping[["station_id","aws_stn_id"]],on="station_id",how="left",validate="many_to_one")
    out=out.merge(weather[["stn_id","obs_date","rn_day","ta_day"]],left_on=["aws_stn_id","obs_date"],right_on=["stn_id","obs_date"],how="left",validate="many_to_one")
    out["rn_day"]=pd.to_numeric(out.rn_day,errors="coerce")
    out["ta_day"]=pd.to_numeric(out.ta_day,errors="coerce")
    out["rain_ge_1mm"]=(out.rn_day>=1.0).astype("int8")
    out["temp_band"]=pd.cut(out.ta_day,bins=[-float("inf"),5,15,25,float("inf")],labels=[0,1,2,3],right=False).astype("Int8")
    out["is_weekend"]=(out.obs_date.dt.dayofweek>=5).astype("int8")
    out=out.dropna(subset=["rn_day","ta_day","temp_band"]).copy()
    out["temp_band"]=out["temp_band"].astype("int8")
    return out


def compare_variant(train,valid,h,features,seed,n_iter):
    ytr=(train[f"rent_h{h}"]-train[f"return_h{h}"]).to_numpy(float)
    yva=(valid[f"rent_h{h}"]-valid[f"return_h{h}"]).to_numpy(float)
    results={}; models=base.candidates(seed)
    for name,model in models.items():
        model.fit(base.model_input(train,name,features),ytr)
        results[name]={"net_flow_mae":float(mean_absolute_error(yva,model.predict(base.model_input(valid,name,features))))}
    searches={}
    for name in sorted(base.SEARCH_SPACES,key=lambda n:results[n]["net_flow_mae"])[:2]:
        tuned,detail=base.randomized_search(name,models[name],train,ytr,seed,n_iter,features)
        key=name+"_tuned"; results[key]={"net_flow_mae":float(mean_absolute_error(yva,tuned.predict(base.model_input(valid,name,features))))}; searches[key]=detail
    best=min(results,key=lambda n:results[n]["net_flow_mae"])
    return {"best_model":best,"best_validation_mae":results[best]["net_flow_mae"],"validation":results,"search":searches}


def run(base_dir,weather_dir,map_dir,output_dir,train_end,validation_end,train_cap=50000,eval_cap=50000,seed=42,search_iterations=3):
    (tr,va,te),manifest=base.sampled_date_splits(base_dir,train_end,validation_end,train_cap,eval_cap,seed)
    weather=read_parquet_dir(weather_dir); mapping=read_parquet_dir(map_dir)
    trw=join_daily_weather(tr,mapping,weather); vaw=join_daily_weather(va,mapping,weather); tew=join_daily_weather(te,mapping,weather)
    if trw.empty or vaw.empty: raise ValueError("No complete Silver AWS matched rows")
    print(f"WEATHER_MATCH train={len(trw)}/{len(tr)} valid={len(vaw)}/{len(va)} test={len(tew)}/{len(te)}",flush=True)
    report={"source":"Silver stock/rent/aws and nearest AWS station mapping","split":manifest,"matched_rows":{"train":len(trw),"validation":len(vaw),"test":len(tew)},"features":WEATHER_FEATURES,"weather_rule":"rn_day >=1mm; ta_day bands <5, 5-<15,15-<25,>=25 C; same complete rows for paired models; daily final values are retrospective","horizons":{},"test_scored":False}
    output=Path(output_dir); output.mkdir(parents=True,exist_ok=True)
    for h in base.HORIZONS:
        plain=compare_variant(trw,vaw,h,base.FEATURES,seed,search_iterations)
        wx=compare_variant(trw,vaw,h,base.FEATURES+WEATHER_FEATURES,seed,search_iterations)
        report["horizons"][str(h)]={"without_weather":plain,"with_daily_weather":wx,"mae_delta":wx["best_validation_mae"]-plain["best_validation_mae"]}
        print(f"HORIZON_DONE h={h} plain={plain['best_validation_mae']:.4f} weather={wx['best_validation_mae']:.4f}",flush=True)
    (output/"weather_comparison.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser(); p.add_argument("--base-dir",default=os.environ.get("SM_CHANNEL_TRAIN","./data")); p.add_argument("--weather-dir",default=os.environ.get("SM_CHANNEL_WEATHER","./weather")); p.add_argument("--map-dir",default=os.environ.get("SM_CHANNEL_MAP","./map")); p.add_argument("--output-dir",default=os.environ.get("SM_MODEL_DIR","./model")); p.add_argument("--train-end",default="2025-07-22"); p.add_argument("--validation-end",default="2026-03-31"); p.add_argument("--max-train-rows",type=int,default=50000); p.add_argument("--max-eval-rows",type=int,default=50000); p.add_argument("--search-iterations",type=int,default=3); a=p.parse_args(); run(a.base_dir,a.weather_dir,a.map_dir,a.output_dir,a.train_end,a.validation_end,a.max_train_rows,a.max_eval_rows,search_iterations=a.search_iterations)
