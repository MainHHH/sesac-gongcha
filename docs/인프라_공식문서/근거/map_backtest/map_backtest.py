"""3단계 시험: Lambda 판정 코드(handler.judge)와 Athena SQL 판정을 같은 입력(정각 재고·오늘 날씨)으로 비교한다.
원본은 읽기만 한다. 결과: 같은 회차·대여소의 상태·2시간 뒤 예상 재고가 같은지, 시간별 보충할 곳 수, 맞힘(2시간 안에 0대).
"""
import csv, datetime as dt, functools, json, os, sys, time
sys.path.insert(0, "/Users/mainh/Desktop/Main/sesac_2026/sesac-final-project/dev/src/lambda/map_publisher")
os.environ.update(RAW_BUCKET=f"gongcha-dev-raw-{os.environ['ACCOUNT_ID']}", MAP_BUCKET=f"gongcha-dev-map-{os.environ['ACCOUNT_ID']}")
import boto3
import handler as H

H.read_raw = functools.lru_cache(maxsize=None)(H.read_raw)   # 같은 원본 파일을 여러 번 읽지 않게
OUT = os.path.dirname(os.path.abspath(__file__)) + "/backtest"
os.makedirs(OUT, exist_ok=True)
DAYS = [dt.date(2026, 12, d) for d in (6, 7, 8, 9, 10)]

base = H.load_base()
stations = {str(a) for a in base["aws"].values() if a is not None}
py, wx_rows, stock_at = {}, [], {}
for day in DAYS:
    for hr in range(24):
        at = dt.datetime(day.year, day.month, day.day, hr, tzinfo=H.KST)
        stock, _, _ = H.read_stock(at)
        if stock is None:
            print("재고 없음", at); continue
        stock_at[at] = stock
        weather, _ = H.today_weather(at, at, stations)
        for s, w in weather.items():
            if w["rain"] is not None and w["band"] is not None:
                wx_rows.append((day.isoformat(), hr, int(s), w["rain"], w["band"], w["ta24"]))
        j = H.judge(at, stock, base, weather)
        for sid, r in j["stations"].items():
            if r["state"] in ("judged", "no_similar"):
                py[(H.stamp(at), sid)] = (r["state"], r.get("exp"))
print("판정", len(stock_at), "시간,", len(py), "대여소-시간, 날씨 행", len(wx_rows))

vals = ",".join(f"(date '{d}', {h}, {s}, {str(r).lower()}, {b}, {t!r})" for d, h, s, r, b, t in wx_rows)
sql = f"""
WITH wx(d, h, stn, rain, band, ta) AS (VALUES {vals}),
stock AS (
  SELECT stationid AS sid, CAST(parkingbiketotcnt AS integer) AS bikes,
    date_parse(regexp_extract("$path", '(\\d{{8}}T\\d{{4}})\\.jsonl\\.gz$', 1), '%Y%m%dT%H%i') AS at
  FROM gongcha_dev_raw.station_live
  WHERE dt BETWEEN '2026-12-06' AND '2026-12-10' AND regexp_like("$path", 'T\\d{{2}}00\\.jsonl\\.gz$')
),
b AS (
  SELECT st.at, si.station_id, st.bikes, w.rain, w.band, w.ta,
    CASE WHEN w.band = 0 THEN 1 WHEN w.band = 3 THEN 2
         WHEN element_at(ARRAY[5e0, 15e0, 25e0], w.band + 1) - w.ta < w.ta - element_at(ARRAY[5e0, 15e0, 25e0], w.band)
         THEN w.band + 1 ELSE w.band - 1 END AS ob
  FROM stock st
  JOIN gongcha_dev_mart.station_info si ON si.station_id = st.sid
  JOIN wx w ON w.d = date(st.at) AND w.h = hour(st.at) AND w.stn = si.aws_stn_id
),
c AS (
  SELECT b.*, date_add('hour', u.k, b.at) AS t, u.k FROM b CROSS JOIN UNNEST(ARRAY[0, 1]) AS u(k)
),
v AS (
  SELECT c.at, c.station_id, c.bikes, c.k,
    coalesce(s1.day_count, 0) AS d1,
    IF(coalesce(s1.day_count, 0) < 5, coalesce(s1.day_count, 0) + coalesce(s2.day_count, 0), s1.day_count) AS days,
    IF(coalesce(s1.day_count, 0) < 5, coalesce(s1.rent_count, 0) + coalesce(s2.rent_count, 0), s1.rent_count)
      - IF(coalesce(s1.day_count, 0) < 5, coalesce(s1.return_count, 0) + coalesce(s2.return_count, 0), s1.return_count) AS net
  FROM c
  LEFT JOIN gongcha_dev_mart.station_weather_slot s1 ON s1.station_id = c.station_id
    AND s1.day_type = IF(day_of_week(c.t) IN (6, 7), '주말', '평일') AND s1.hour = hour(c.t) AND s1.is_rain_day = c.rain
    AND s1.temp_band = element_at(ARRAY['5℃ 미만', '5~15℃', '15~25℃', '25℃ 이상'], c.band + 1)
  LEFT JOIN gongcha_dev_mart.station_weather_slot s2 ON s2.station_id = c.station_id
    AND s2.day_type = IF(day_of_week(c.t) IN (6, 7), '주말', '평일') AND s2.hour = hour(c.t) AND s2.is_rain_day = c.rain
    AND s2.temp_band = element_at(ARRAY['5℃ 미만', '5~15℃', '15~25℃', '25℃ 이상'], c.ob + 1)
)
, g AS (
  SELECT at, station_id, count_if(days < 5) AS short,
    CAST(max(bikes) AS bigint) AS bk,
    CAST(max(IF(k = 0, net)) AS bigint) AS n0, CAST(max(IF(k = 0, days)) AS bigint) AS d0,
    CAST(max(IF(k = 1, net)) AS bigint) AS n1, CAST(max(IF(k = 1, days)) AS bigint) AS d1
  FROM v GROUP BY 1, 2
)
-- 정확한 반올림: 예상 재고 = N / D (N, D 정수), 0.1 단위 반올림은 0에서 먼 쪽 = sign(N) * floor((20|N| + D) / 2D) / 10
SELECT date_format(at, '%Y%m%dT%H%i') AS round, station_id,
  IF(short > 0, 'no_similar', 'judged') AS state,
  IF(short > 0, NULL,
     sign(bk * d0 * d1 - n0 * d1 - n1 * d0)
       * ((20 * abs(bk * d0 * d1 - n0 * d1 - n1 * d0) + d0 * d1) / (2 * d0 * d1)) / 10e0) AS exp
FROM g
"""
print("SQL 길이", len(sql))
ath, s3 = boto3.client("athena", "ap-northeast-2"), boto3.client("s3", "ap-northeast-2")
qid = ath.start_query_execution(QueryString=sql, WorkGroup="gongcha-dev")["QueryExecutionId"]
while True:
    q = ath.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
    if q["Status"]["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
        break
    time.sleep(2)
if q["Status"]["State"] != "SUCCEEDED":
    sys.exit(q["Status"])
print("Athena 스캔 GB", q["Statistics"]["DataScannedInBytes"] / 1e9)
bucket, key = q["ResultConfiguration"]["OutputLocation"][5:].split("/", 1)
rows = list(csv.reader(s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode().splitlines()))[1:]
sq = {(r[0], r[1]): (r[2], float(r[3]) if r[3] else None) for r in rows}

keys = set(py) | set(sq)
diff = [(k, py.get(k), sq.get(k)) for k in sorted(keys) if py.get(k) != sq.get(k)]
print("비교 대여소-시간", len(keys), "다름", len(diff))
for d in diff[:15]:
    print("  ", d)

# 시간별 보충할 곳 수와 맞힘: 정각에 0대가 아니고 보충할 곳인 곳 중 1·2시간 뒤 정각 재고가 0인 곳 (20판 시험과 같은 정의)
stat = []
for at, stock in sorted(stock_at.items()):
    sup = [s for (r, s), (st, e) in py.items() if r == H.stamp(at) and st == "judged" and e < 0]
    nz = [s for s in sup if stock.get(s, 0) > 0]
    later = [stock_at.get(at + dt.timedelta(hours=k)) for k in (1, 2)]
    hit = sum(1 for s in nz if any(l is not None and l.get(s) == 0 for l in later)) if all(l is not None for l in later) else None
    stat.append((H.stamp(at), len(sup), len(nz), hit))
json.dump({"diff": [[list(k), a, b] for k, a, b in diff], "stat": stat}, open(OUT + "/result.json", "w"), ensure_ascii=False)
wd = [x for x in stat if dt.datetime.strptime(x[0], "%Y%m%dT%H%M").weekday() < 5 and x[3] is not None]
print("평일 시간 수", len(wd), "보충할 곳 평균", round(sum(x[1] for x in wd) / len(wd), 1),
      "0대 아닌 보충할 곳 평균", round(sum(x[2] for x in wd) / len(wd), 1),
      "맞힘 평균", round(sum(x[3] for x in wd) / len(wd), 1),
      "맞힌 비율", round(sum(x[3] for x in wd) / max(1, sum(x[2] for x in wd)) * 100, 1))
