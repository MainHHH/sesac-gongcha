"""The shared job preserves the working rent reconciliation policy."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pyspark.sql import SparkSession

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src/glue/silver"))
from rent_transform import transform_rent


@pytest.fixture(scope="module")
def spark():
    session=(SparkSession.builder.master("local[1]").appName("rent-shared-job")
             .config("spark.ui.enabled","false").config("spark.sql.shuffle.partitions","1")
             .config("spark.sql.session.timeZone","Asia/Seoul").getOrCreate())
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()


def test_ambiguous_rent_is_quarantined(spark,tmp_path):
    day="2023-09-23";snap="2023-06-30"
    base=dict(BIKE_ID="SPB-66929",RENT_DT="2023-09-23 08:47:29",
              RENT_ID="03582",RENT_NM="화양동 우체국",RENT_STATION_ID="ST-2321",
              RTN_DT="2023-09-23 08:48:01",USE_DST="0",USE_MIN="1")
    raw=[dict(base,RTN_ID="00516",RTN_NM="광진메디칼 앞",RETURN_STATION_ID="ST-114"),
         dict(base,RTN_ID="03582",RTN_NM="화양동 우체국",RETURN_STATION_ID="ST-2321",USE_MIN="0"),
         dict(base,BIKE_ID="SPB-10000",RENT_DT="2023-09-23 09:00:00",
              RTN_DT="2023-09-23 09:10:00",RTN_ID="00516",RTN_NM="광진메디칼 앞",
              RETURN_STATION_ID="ST-114",USE_MIN="10")]
    station=[dict(RENT_NO="03582",RENT_ID="ST-2321",STA_ADD1="서울특별시 광진구"),
             dict(RENT_NO="00516",RENT_ID="ST-114",STA_ADD1="서울특별시 광진구")]
    paths={f"raw/batch/rent/dt={day}/data.jsonl.gz":tmp_path/"rent.jsonl",
           f"raw/batch/station/snapshot={snap}/data.jsonl.gz":tmp_path/"station.jsonl"}
    for key,rows in ((list(paths)[0],raw),(list(paths)[1],station)):
        paths[key].write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in rows))
    inputs=SimpleNamespace(bucket="raw",record=lambda bucket,key:str(paths[key]))
    output,rejects,quality=transform_rent(spark,inputs,day,snap)
    assert quality["input"]==3 and quality["rejected_rows"]==2
    assert output.count()==1 and rejects.count()==2
