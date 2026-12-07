"""Representative spec cases; no AWS calls."""
import json
import sys
from pathlib import Path
import pytest
from pyspark.sql import SparkSession, functions as F, types as T

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src/glue/silver"))
import transforms as tx
from kbo_parser import parse_rows


@pytest.fixture(scope="module")
def spark():
    session=(SparkSession.builder.master("local[1]").appName("silver-spec-tests")
             .config("spark.ui.enabled","false").config("spark.sql.shuffle.partitions","1")
             .config("spark.sql.session.timeZone","Asia/Seoul").getOrCreate())
    session.sparkContext.setLogLevel("ERROR")
    yield session
    session.stop()


def test_map_is_complete_and_has_no_header():
    rows=json.loads((ROOT/"config/silver/metro_station_map.json").read_text())
    assert len(rows)==397
    assert len({tuple(x["from"]) for x in rows})==397
    assert len({tuple(x["to"]) for x in rows})==389


def test_stock_zero_capacity_and_overflow_are_retained(spark):
    raw=spark.createDataFrame([dict(stationId="ST-1",stationDt="2023092200",parkingBikeTotCnt="3",
        rackTotCnt="0",stationName=" name ",stationLatitude="0",stationLongitude="0",dt="2023-09-22")])
    station=spark.createDataFrame([dict(RENT_ID="ST-1",STA_ADD1="서울특별시 중구")])
    result=tx.stock_hourly(raw,station).first()
    assert result.bike_count==3 and result.rack_count==0 and result.over_capacity
    assert result.latitude is None and result.longitude is None
    assert result.station_name=="name"


def test_stock_legacy_schema_does_not_invent_ids(spark):
    raw=spark.createDataFrame([dict(stationNo="001",stationDt="2023092200")])
    with pytest.raises(ValueError,match="Missing source columns"):
        tx.stock_hourly(raw,raw)


def test_work_integer_validation_and_name_overrides(spark):
    row=dict(stdr_yyqu_cd="20233",adstrd_cd="11620685",adstrd_cd_nm="신사동")
    row.update({c:"10.0" for c in tx.WORK_VALUES})
    row["ml_wrc_popltn_co"]="10.5";row["fml_wrc_popltn_co"]="-1"
    out=tx.work(spark.createDataFrame([row])).first()
    assert out.adstrd_cd_nm=="관악구_신사동" and out.tot_wrc_popltn_co==10
    assert out.ml_wrc_popltn_co is None and out.fml_wrc_popltn_co is None


def test_weather_filters_summaries_and_missing_values(spark):
    base=dict(ym="2023-09",stn_id="400",stn_ko="강남",tm="01",ta_day="0",ta_min="0",ta_max="1",
              rn_day="0",ws_ins_max="2",ws_day="1")
    rows=[base,dict(base,tm="상순"),dict(base,tm="02",rn_day="null"),
          dict(base, tm="03", **{c: "x" for c in ("ta_day", "ta_max", "ta_min",
                                                 "ws_day", "ws_ins_max", "rn_day")})]
    loc=[dict(ym="2023-09",stn_id=code,lat="37.5",lon="127.0",tm="202309010900",inf="AWS")
         for code in tx.SEOUL_AWS]
    out=tx.aws_weather(spark.createDataFrame(rows),spark.createDataFrame(loc)).collect()
    by_day = {row.tm: row for row in out}
    assert set(by_day) == {"01", "02"}
    assert by_day["01"].rn_day == 0 and by_day["01"].ta_day == 0
    assert by_day["02"].rn_day is None and by_day["02"].ym == "2023-09"


def test_weather_month_end_snapshot_stops(spark):
    raw=spark.createDataFrame([dict(ym="2023-09",stn_id="400",stn_ko="강남",tm="01",
              ta_day="0",ta_min="0",ta_max="1",rn_day="0",ws_ins_max="2",ws_day="1")])
    loc=spark.createDataFrame([dict(ym="2023-09",stn_id="400",lat="37.5",lon="127.0",tm="202309300900",inf="AWS")])
    with pytest.raises(ValueError,match="Weather spec conflict"):
        tx.aws_weather(raw,loc)


def test_bus_uses_hour_one_exception_and_all_month_eligibility(spark):
    row=dict(USE_YM="202307",STOPS_ID="100000001",SBWY_STNS_NM="실제")
    for s in ("ON","OFF"):
        for h in range(24):row[f"HR_{h}_GET_{s}_{'NOPE' if h==1 else 'TNOPE'}"]="2"
    rows=[row,dict(row,USE_YM="202308"),dict(row,STOPS_ID="100000002")]
    loc=spark.createDataFrame([dict(STOPS_NO="100000001",STOPS_NM="정류소",XCRD="127",YCRD="37.5")])
    out=tx.bus(spark.createDataFrame(rows),loc,lambda lon,lat:F.lit(True),last_month="2023-08").collect()
    assert len(out)==2 and all(r.hr_1_get_on_nope==2 for r in out)
    assert {r.stops_id for r in out}=={"100000001"}


def test_metro_nowon_imputation_and_line_aggregation(spark):
    def row(month,route,station,value):
        return dict(use_mm=month,sbwy_rout_ln_nm=route,sttn=station,job_ymd="20261201",**{c:str(value) for c in tx.HOURS})
    raw=spark.createDataFrame([row("202212","4호선","노원",10),row("202312","4호선","노원",999),
                              row("202412","4호선","노원",30),row("202307","경원선","창동",5),row("202307","4호선","창동",7)])
    master=spark.createDataFrame([dict(route="4호선",bldn_nm=s,bldn_id=str(i),lat="37.65",lot="127.05") for i,s in enumerate(("노원","창동"))])
    mapping=[dict(zip(("from","to"),([r,s],["4호선",s]))) for r,s in (("4호선","노원"),("4호선","창동"),("경원선","창동"))]
    out=tx.metro(raw,master,mapping).collect()
    nowon=next(r for r in out if r.use_mm=="202312")
    assert nowon.nowon_imputed and nowon.hr_0_get_on_nope==20
    chang=next(r for r in out if r.sttn=="창동")
    assert chang.hr_0_get_on_nope==12 and "경원선:창동" in chang.src_names


def test_kbo_forward_fill_and_cancelled_games():
    def row(day,link,note=""):
        return {"row":[{"Class":"day","Text":day},{"Class":"time","Text":"18:30"},
            {"Class":"venue","Text":"잠실"},{"Class":"relay","Text":link},{"Class":"note","Text":note}]}
    link='<a href="/game?gameId=G1&amp;gameDate=20230701">중계</a>'
    out,counts=parse_rows([row("07.01(토)",link),row("","","우천취소")],2023,"0_9_6")
    assert len(out)==1 and out[0]["game_id"]=="G1" and counts["cancelled"]==1


def test_kbo_ambiguous_game_does_not_publish():
    with pytest.raises(ValueError,match="needs gameId"):
        parse_rows([{"row":[{"Class":"day","Text":"07.01"},{"Class":"venue","Text":"고척"}]}],2023,"0_9_6")
