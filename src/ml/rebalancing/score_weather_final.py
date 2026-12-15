"""Score frozen experiment 2 selections on the designated test period."""
import argparse
import json
import os
from pathlib import Path
import pandas as pd
import train as base
from compare_weather import read_parquet_dir, join_daily_weather, WEATHER_FEATURES


def run(data, weather, mapping, selection, output):
    selected = json.loads(Path(selection).read_text())
    (train, valid, test), manifest = base.sampled_date_splits(data, '2025-07-22', '2026-03-31', 50000, 50000, 42)
    wx = read_parquet_dir(weather)
    mp = read_parquet_dir(mapping)
    train = join_daily_weather(train, mp, wx)
    valid = join_daily_weather(valid, mp, wx)
    test = join_daily_weather(test, mp, wx)
    test = test[(test.obs_ts >= '2026-04-01') & (test.obs_ts + pd.Timedelta(hours=4) < pd.Timestamp('2026-10-01'))].copy()
    if train.empty or valid.empty or test.empty:
        raise ValueError('Empty weather-matched split')
    report = {'source':'Silver stock/rent/aws', 'selection':'experiment-003 job 04 validation; fixed before test',
              'test_period':'2026-04-01 to 2026-09-30', 'sample_seed':42,
              'sampled_matched_rows':{'train':len(train),'validation':len(valid),'test':len(test)},
              'limitations':['July–September 2026 overlaps experiment 1 scored period',
                             'Final daily weather values include information unavailable at prediction time'],
              'horizons':{}}
    for h in base.HORIZONS:
        report['horizons'][str(h)] = {}
        for variant, features in [('without_weather',base.FEATURES),('with_daily_weather',base.FEATURES+WEATHER_FEATURES)]:
            choice = selected['horizons'][str(h)][variant]
            winner = choice['best_model']
            name = winner.removesuffix('_tuned')
            model = base.candidates(42)[name]
            if winner.endswith('_tuned'):
                model.set_params(**choice['search'][winner]['selected']['params'])
            ytrain = (train[f'rent_h{h}'] - train[f'return_h{h}']).to_numpy(float)
            model.fit(base.model_input(train,name,features), ytrain)
            yvalid = (valid[f'rent_h{h}'] - valid[f'return_h{h}']).to_numpy(float)
            val = base.metrics(valid,yvalid,model.predict(base.model_input(valid,name,features)),h)
            ytest = (test[f'rent_h{h}'] - test[f'return_h{h}']).to_numpy(float)
            metrics = base.metrics(test,ytest,model.predict(base.model_input(test,name,features)),h)
            report['horizons'][str(h)][variant] = {'model':winner,'validation_mae_reproduced':val['net_flow_mae'],'test':metrics}
            print(f'FINAL_DONE h={h} variant={variant} model={winner} mae={metrics["net_flow_mae"]:.6f}',flush=True)
    dest=Path(output); dest.mkdir(parents=True,exist_ok=True)
    (dest/'final_evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--data',default=os.environ.get('SM_CHANNEL_TRAIN','./data'))
    p.add_argument('--weather',default=os.environ.get('SM_CHANNEL_WEATHER','./weather'))
    p.add_argument('--map',default=os.environ.get('SM_CHANNEL_MAP','./map'))
    p.add_argument('--selection',default=str(Path(__file__).with_name('weather_selection.json')))
    p.add_argument('--output',default=os.environ.get('SM_MODEL_DIR','./model'))
    a=p.parse_args(); run(a.data,a.weather,a.map,a.selection,a.output)
