#!/usr/bin/env python3
"""마트(골드) 구축 실행기.

순서: 전처리 보조 재료(대여소 정제본·대여소×날짜×시간 집계) → 후보 영역(candidate/{run_id}/)에 골드 전체 계산
→ 검증 SQL(fail()로 실패) → 모두 통과하면 마트 교체(mart/{table}/{run_id}/로 복사 후 Glue UpdateTable로 테이블 위치·열 변경,
  표를 지우지 않으므로 교체 중에도 Quick·Athena가 읽을 수 있음)
→ mart_build_log에 원천별 기간·행 수·결과 기록. 하나라도 떨어지면 교체하지 않고 rejected로 기록한다.
→ (--map-bucket을 주면) 교체한 마트에서 지도 갱신 Lambda가 읽을 기준값 파일과 웹 이용패턴 화면 자료(usage.json.gz)를
  지도 버킷 base/{run_id}/에 쓰고
  base/latest.json을 맨 마지막에 바꾼다. 내보내기가 실패하면 마트는 교체된 채로 두고 작업을 실패로 끝낸다(지도는 직전 기준값을 씀).
→ (--state-uri를 주면) 교체와 내보내기가 모두 끝난 뒤 게시일 기록(ops state/last_published.json)을 쓴다.
  값은 이번 마트에 들어간 대여·재고 마지막 날 중 이른 날이다. 수집 작업(collect.py)은 이 날짜의 3일 전부터 다시 받으므로
  (기획안 4장 재처리 구간), 게시가 실패한 날은 다음 게시가 성공할 때까지 재처리 구간에 남는다.

SQL은 dev/sql/cleaned/*.sql, dev/sql/mart/*.sql에 있다. 파일마다 '-- @ddl', '-- @build', '-- @validate' 구역을 두고
{{이름}} 자리에 실행값을 넣는다. Athena 작업 그룹 gongcha-dev는 CTAS를 막아 두어 DDL + INSERT INTO로 만든다.

사용:
  python build_mart.py                 # 전처리 보조 재료부터 전체
  python build_mart.py --skip-cleaned  # 보조 재료는 지금 것을 그대로 쓰고 골드만
  python build_mart.py --no-publish    # 후보 영역과 검증까지만
  python build_mart.py --keep 0        # 지난 실행본을 지우지 않음 (기본은 최신 3개만 남김)
  python build_mart.py --map-bucket gongcha-dev-map-{계정} --export-only
                                       # 지금 마트로 지도 기준값만 다시 내보냄 (내보내기만 실패했을 때)

정기 실행: Glue Python Shell 작업 gongcha-dev-etl-mart가 매일 실버 실행(gongcha-dev-batch-daily)의 마지막 태스크로 돈다.
작업에는 SQL 파일이 없으므로 --sql-s3로 준 S3 경로(ops 버킷 glue-scripts/mart/sql/)에서 내려받아 쓴다.
검증에 떨어지면 예외로 끝나 작업과 워크플로가 실패로 남고 배치 실패 알림이 간다.
"""
import argparse
import calendar
import csv
import datetime as dt
import gzip
import json
import pathlib
import re
import sys
import tempfile
import time

import boto3

REGION = "ap-northeast-2"
WORKGROUP = "gongcha-dev"
ACCOUNT = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
BUCKET = f"gongcha-dev-analytics-{ACCOUNT}"
RAW_BUCKET = f"gongcha-dev-raw-{ACCOUNT}"
DB_CLEANED = "gongcha_dev_analytics_cleaned"
DB_CAND = "gongcha_dev_candidate"
DB_MART = "gongcha_dev_mart"

_HERE = pathlib.Path(__file__).resolve()
SQL_DIR = _HERE.parents[3] / "sql" if len(_HERE.parents) > 3 else None  # Glue에서는 --sql-s3로 정한다
CLEANED_TABLES = ["station_base", "station_hour"]
HELPERS = ["_dong_geom", "_point_dong"]  # 후보 영역에만 두는 보조 표
GOLD = [
    "station_info", "dong_info", "station_neighbor", "station_weather_slot", "station_metro_hour",
    "station_week_hour", "station_month_hour", "station_month", "dong_transit_month",
    "trip_length_hist", "weather_month_usage",
]
CHUNKED = {"station_hour": "day_year", "station_month": "month_year"}

KST = dt.timezone(dt.timedelta(hours=9))  # Glue는 UTC로 돌므로 날짜·기록 시각은 한국 시각으로 맞춘다
RUN_ID_RE = re.compile(r"\d{8}T\d{6}")

athena = boto3.client("athena", region_name=REGION)
s3 = boto3.client("s3", region_name=REGION)
glue = boto3.client("glue", region_name=REGION)
STATS = {"queries": 0, "scanned_bytes": 0, "exec_ms": 0, "steps": []}


def log(msg):
    print(f"[{dt.datetime.now(KST):%H:%M:%S}] {msg}", flush=True)


def fetch_sql(uri):
    """s3://버킷/경로/ 아래 *.sql을 임시 폴더에 같은 구조로 내려받아 SQL_DIR로 쓴다."""
    global SQL_DIR
    bucket, prefix = uri[len("s3://"):].split("/", 1)
    root = pathlib.Path(tempfile.mkdtemp(prefix="gongcha_sql_"))
    n = 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            if o["Key"].endswith(".sql"):
                dst = root / o["Key"][len(prefix):]
                dst.parent.mkdir(parents=True, exist_ok=True)
                s3.download_file(bucket, o["Key"], str(dst))
                n += 1
    if n == 0:
        raise RuntimeError(f"SQL 파일이 없습니다: {uri}")
    SQL_DIR = root
    log(f"SQL {n}개 내려받음: {uri}")


def run_sql(sql, label, fetch=False):
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=WORKGROUP)["QueryExecutionId"]
    while True:
        q = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = q["Status"]["State"]
        if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(0.5)  # 쿼리 대부분이 1초 안에 끝난다. 2초 간격이면 쿼리마다 평균 1초를 기다렸다(2026-12-14)
    st = q.get("Statistics", {})
    STATS["queries"] += 1
    STATS["scanned_bytes"] += st.get("DataScannedInBytes", 0)
    STATS["exec_ms"] += st.get("EngineExecutionTimeInMillis", 0)
    STATS["steps"].append({"label": label, "state": state, "qid": qid,
                           "scanned_gb": round(st.get("DataScannedInBytes", 0) / 1e9, 3),
                           "sec": round(st.get("EngineExecutionTimeInMillis", 0) / 1000, 1)})
    if state != "SUCCEEDED":
        raise RuntimeError(f"{label}: {state} {q['Status'].get('StateChangeReason', '')} (qid {qid})")
    log(f"  {label}: {st.get('EngineExecutionTimeInMillis', 0) / 1000:.1f}s, "
        f"{st.get('DataScannedInBytes', 0) / 1e9:.2f} GB")
    if not fetch:
        return None
    rows, token = [], None
    while True:
        kw = {"QueryExecutionId": qid, "MaxResults": 1000}
        if token:
            kw["NextToken"] = token
        r = athena.get_query_results(**kw)
        rows += [[c.get("VarCharValue") for c in row["Data"]] for row in r["ResultSet"]["Rows"]]
        token = r.get("NextToken")
        if not token:
            break
    return rows[1:]  # 머리글 제외


def scalar(sql, label):
    return run_sql(sql, label, fetch=True)[0][0]


def render(text, params):
    def sub(m):
        if m.group(1) not in params:
            raise KeyError(f"SQL 자리 값 없음: {m.group(1)}")
        return str(params[m.group(1)])
    return re.sub(r"\{\{(\w+)\}\}", sub, text)


def sections(name, folder):
    text = (SQL_DIR / folder / f"{name}.sql").read_text(encoding="utf-8")
    out = []
    for part in re.split(r"^-- @(\w+)\s*$", text, flags=re.M)[1:]:
        out.append(part)
    return [(out[i], out[i + 1].strip()) for i in range(0, len(out), 2)]


def month_add(ym, k):
    y, m = map(int, ym.split("-"))
    m += k
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def month_end(ym):
    y, m = map(int, ym.split("-"))
    return dt.date(y, m, calendar.monthrange(y, m)[1])


def ensure_db(name, desc):
    try:
        glue.get_database(Name=name)
    except glue.exceptions.EntityNotFoundException:
        glue.create_database(DatabaseInput={"Name": name, "Description": desc})
        log(f"Glue 데이터베이스 생성: {name}")


def collect_params(run_id):
    log("실행값 조회")
    today = dt.datetime.now(KST).date()
    since = (today - dt.timedelta(days=20)).isoformat()
    live = run_sql(
        f"SELECT dt, hour FROM gongcha_dev_raw.station_live WHERE dt >= '{(today - dt.timedelta(days=3)).isoformat()}' "
        "GROUP BY dt, hour HAVING count(DISTINCT stationid) > 2000 ORDER BY dt DESC, hour DESC LIMIT 1",
        "최신 실시간 대여소 목록", fetch=True)[0]
    rent_end = dt.date.fromisoformat(scalar(f"SELECT max(dt) FROM {DB_CLEANED}.rent WHERE dt >= '{since}'", "대여 끝 날"))
    stock_end = dt.date.fromisoformat(
        scalar(f"SELECT max(dt) FROM {DB_CLEANED}.stock_hourly WHERE dt >= '{since}'", "재고 끝 날"))
    weather_end = dt.date.fromisoformat(scalar(f"SELECT CAST(max(obs_date) AS varchar) FROM {DB_CLEANED}.aws", "기상 끝 날"))
    bus_ym = scalar(f"SELECT max(ym) FROM {DB_CLEANED}.bus_monthly WHERE ym >= '{month_add(today.strftime('%Y-%m'), -6)}'", "버스 끝 달")
    metro_ym = scalar(f"SELECT max(ym) FROM {DB_CLEANED}.metro_monthly WHERE ym >= '{month_add(today.strftime('%Y-%m'), -6)}'", "지하철 끝 달")
    years = [p["Prefix"].split("year=")[1].strip("/") for p in s3.list_objects_v2(
        Bucket=RAW_BUCKET, Prefix="raw/batch/dong_boundaries/", Delimiter="/").get("CommonPrefixes", [])]

    full_ym = rent_end.strftime("%Y-%m") if rent_end == month_end(rent_end.strftime("%Y-%m")) \
        else month_add(rent_end.strftime("%Y-%m"), -1)
    transit_ym = min(bus_ym, metro_ym)
    tm_ym = min(transit_ym, full_ym)
    m12_from = month_add(transit_ym, -11)
    slot_end = min(rent_end, weather_end)
    hour_onoff = "ARRAY[" + ", ".join(
        f"coalesce(hr_{h}_get_on_nope, 0) + coalesce(hr_{h}_get_off_nope, 0)" for h in range(24)) + "]"
    p = {
        "run_id": run_id, "cleaned": DB_CLEANED, "raw_bucket": RAW_BUCKET,
        "live_dt": live[0], "live_hour": live[1],
        "rent_end": rent_end.isoformat(), "stock_end": stock_end.isoformat(),
        "data_end": max(rent_end, stock_end).isoformat(),
        "weather_end": weather_end.isoformat(), "weather_ym": weather_end.strftime("%Y-%m"),
        "transit_ym": transit_ym, "m12_from": m12_from,
        "m12_days": (month_end(transit_ym) - dt.date.fromisoformat(m12_from + "-01")).days + 1,
        "full_ym": full_ym, "full_end": month_end(full_ym).isoformat(),
        "tm_ym": tm_ym, "tm_end": month_end(tm_ym).isoformat(),
        "tm_months": (int(tm_ym[:4]) - 2023) * 12 + int(tm_ym[5:]) - 7 + 1,
        "slot_end": slot_end.isoformat(), "slot_ym": slot_end.strftime("%Y-%m"),
        "ym_90d": (stock_end - dt.timedelta(days=89)).strftime("%Y-%m"),
        "ym_7d": (stock_end - dt.timedelta(days=6)).strftime("%Y-%m"),
        "boundary_year": max(years), "hour_onoff": hour_onoff,
    }
    log("실행값: " + json.dumps({k: v for k, v in p.items() if k != "hour_onoff"}, ensure_ascii=False))
    return p


def chunks(kind, p):
    """연 단위 구간."""
    out = []
    if kind == "day_year":
        end = dt.date.fromisoformat(p["data_end"])
        for y in range(2023, end.year + 1):
            a = max(dt.date(2023, 7, 1), dt.date(y, 1, 1))
            b = min(end, dt.date(y, 12, 31))
            out.append({"chunk_from": a.isoformat(), "chunk_to": b.isoformat(),
                        "chunk_from_lookback": (a - dt.timedelta(days=7)).isoformat()})
    else:
        last = p["full_ym"]
        for y in range(2023, int(last[:4]) + 1):
            out.append({"chunk_ym_from": max("2023-07", f"{y}-01"), "chunk_ym_to": min(last, f"{y}-12")})
    return out


def create_and_fill(name, folder, db, location, p):
    secs = sections(name, folder)
    for kind, sql in secs:
        if kind != "ddl":
            continue
        table = re.search(r"TABLE (?:IF NOT EXISTS )?`[^`]+`\.`([^`]+)`", sql).group(1)
        run_sql(f"DROP TABLE IF EXISTS `{db}`.`{table}`", f"{table} 지움")
        run_sql(render(sql, {**p, "db": db, "location": location}), f"{table} 정의")
    for kind, sql in secs:
        if kind != "build":
            continue
        sql = sql.replace("`", '"')
        parts = chunks(CHUNKED[name], p) if name in CHUNKED else [{}]
        for c in parts:
            label = f"{name} 채움" + (f" {list(c.values())[0]}~{list(c.values())[1]}" if c else "")
            run_sql(render(sql, {**p, **c, "db": db, "location": location}), label)


def validate(name, p, folder="mart", db=DB_CAND):
    for kind, sql in sections(name, folder):
        if kind == "validate":
            r = run_sql(render(sql.replace("`", '"'), {**p, "db": db}), f"{name} 검증", fetch=True)
            if r[0][0] != "ok":
                raise RuntimeError(f"{name} 검증 결과 {r}")


def publish_table(t, location, p, n):
    """마트 테이블을 지우지 않고 Glue UpdateTable 한 번으로 위치와 열을 바꾼다.
    지웠다 다시 만들면 그 사이 Quick 새로고침이나 조회가 '표 없음'으로 실패할 수 있어서다.
    열은 같은 DDL로 만든 후보 테이블의 열을 쓰므로 열이 바뀐 판도 그대로 반영된다. 마트에 표가 없으면 DDL로 만든다."""
    try:
        cur = glue.get_table(DatabaseName=DB_MART, Name=t)["Table"]
    except glue.exceptions.EntityNotFoundException:
        ddl = [s for s in sections(t, "mart") if s[0] == "ddl"][0][1]
        run_sql(render(ddl, {**p, "db": DB_MART, "location": location}), f"{t} 마트 정의 ({n}개 파일)")
        return
    cand = glue.get_table(DatabaseName=DB_CAND, Name=t)["Table"]["StorageDescriptor"]
    ti = {k: cur[k] for k in ("Name", "Description", "Owner", "Retention", "PartitionKeys", "TableType", "Parameters")
          if k in cur}
    ti["StorageDescriptor"] = dict(cur["StorageDescriptor"], Location=location, Columns=cand["Columns"])
    glue.update_table(DatabaseName=DB_MART, TableInput=ti)
    log(f"  {t} 마트 위치 변경 ({n}개 파일)")


def copy_prefix(src, dst):
    pag = s3.get_paginator("list_objects_v2")
    n = 0
    for page in pag.paginate(Bucket=BUCKET, Prefix=src):
        for o in page.get("Contents", []):
            s3.copy_object(Bucket=BUCKET, Key=dst + o["Key"][len(src):],
                           CopySource={"Bucket": BUCKET, "Key": o["Key"]})
            n += 1
    return n


def delete_prefix(prefix, bucket=BUCKET):
    n, keys = 0, []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys += [{"Key": o["Key"]} for o in page.get("Contents", [])]
    for i in range(0, len(keys), 1000):
        r = s3.delete_objects(Bucket=bucket, Delete={"Objects": keys[i:i + 1000], "Quiet": True})
        if r.get("Errors"):
            raise RuntimeError(f"지우지 못함: {r['Errors'][:3]}")
        n += len(keys[i:i + 1000])
    return n


def cleanup(keep):
    """지난 실행본 정리. 실행 ID 이름의 폴더만 보고, 최신 keep개와 지금 테이블이 가리키는 폴더는 남긴다."""
    in_use = []
    for db, names in ((DB_MART, GOLD), (DB_CLEANED, CLEANED_TABLES)):
        for t in names:
            loc = glue.get_table(DatabaseName=db, Name=t)["Table"]["StorageDescriptor"]["Location"]
            in_use.append(loc.split(f"s3://{BUCKET}/", 1)[1])
    parents = [f"cleaned/{t}/_versions/" for t in CLEANED_TABLES] + [f"mart/{t}/" for t in GOLD] + ["candidate/"]
    removed = 0
    for parent in parents:
        runs = sorted(c["Prefix"] for page in s3.get_paginator("list_objects_v2").paginate(
            Bucket=BUCKET, Prefix=parent, Delimiter="/") for c in page.get("CommonPrefixes", []))
        runs = [r for r in runs if RUN_ID_RE.fullmatch(r[len(parent):].rstrip("/"))]
        for r in runs[:-keep]:
            if any(u.startswith(r) for u in in_use):
                continue
            removed += delete_prefix(r)
            log(f"  지난 실행본 지움: {r}")
    log(f"지난 실행본 정리: 파일 {removed}개 (최신 {keep}개 유지)")


# ---------- 지도 기준값 내보내기 ----------
# 지도 갱신 Lambda(gongcha-dev-map-publisher)는 Athena를 부르지 않고 이 파일들만 읽는다. 화면도 stations.json.gz를 하루 한 번 읽는다.
#   base/{run_id}/stations.json.gz           station_info + dong_info (지금 운영 대여소)
#   base/{run_id}/neighbors.json.gz          station_neighbor (1km 안 대여소 쌍, 대여소별로 가까운 순)
#   base/{run_id}/slot/{평일주말}_{비}_{기온 번호}.json.gz   station_weather_slot을 비슷한 날 조건 16개로 나눔
#                                            (weekday·weekend, rain·dry, 기온 구간 0~3). 대여소마다 [날 수, 시간대별 대여 24, 반납 24]
#   base/latest.json                         지금 쓸 run_id와 원천별 자료 기간. 위 파일을 다 쓴 뒤 맨 마지막에 바꾼다
# .json.gz는 Content-Encoding gzip으로 둔다(브라우저는 그대로 풀어 읽고, Lambda는 gzip을 직접 푼다).
SLOT_DAY = {"평일": "weekday", "주말": "weekend"}
SLOT_BANDS = ["5℃ 미만", "5~15℃", "15~25℃", "25℃ 이상"]  # 파일 이름의 기온 번호 0~3 (station_weather_slot.sql과 같은 이름)
STATION_COLS = [  # (열, 형식) 형식: s 문자열, f 실수, i 정수. 화면 필터·상세 머리에 쓰는 값
    ("station_id", "s"), ("station_name", "s"), ("lat", "f"), ("lon", "f"), ("rack_count", "i"),
    ("dong_code", "s"), ("gu_name", "s"), ("dong_name", "s"), ("nearest_metro_name", "s"), ("nearest_metro_m", "f"),
    ("aws_stn_id", "i"), ("zero_hours_30d", "i"), ("obs_hours_30d", "i"), ("zero_hours_90d", "i"),
    ("obs_hours_90d", "i"), ("empty_days_30d", "i"), ("obs_days_30d", "i"), ("empty_days_90d", "i"), ("obs_days_90d", "i"),
]


def query_csv(sql, label):
    """쿼리 결과 CSV를 S3에서 줄 단위로 읽는다(get_query_results는 1,000행씩이라 100만 행에 느림). 머리글은 뺀다."""
    run_sql(sql, label)
    qid = STATS["steps"][-1]["qid"]
    loc = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["ResultConfiguration"]["OutputLocation"]
    bucket, key = loc[len("s3://"):].split("/", 1)
    body = s3.get_object(Bucket=bucket, Key=key)["Body"]
    rows = csv.reader(line.decode("utf-8") for line in body.iter_lines())
    next(rows)
    return rows


def _typed(v, kind):
    if v == "":
        return None
    return float(v) if kind == "f" else int(v) if kind == "i" else v


def put_gz_json(bucket, key, obj):
    body = gzip.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json", ContentEncoding="gzip")
    return len(body)


def export_usage(m, run_id, srcs):
    """이용패턴 화면이 직접 그리는 숫자 칸·행정동 지도·순위 자료 (웹 js/usage.js가 읽음).
    집계 기준은 Quick 데이터 세트 month.sql·trip.sql과 같다: 지금 대여소 정보(station_info)에 있는 대여소, 운영일수 > 0인 달.
    행정동 배열의 마지막 칸은 행정동 정보가 없는 대여소·대여 몫(서울 전체 숫자에만 더한다)."""
    dongs = [r for r in query_csv(f'SELECT dong_code, gu_name, dong_name FROM "{m}"."dong_info" ORDER BY gu_name, dong_name',
                                  "이용패턴: 행정동")]
    months = [r[0] for r in query_csv(f"SELECT DISTINCT date_format(month_start, '%Y-%m') FROM \"{m}\".\"station_month\" "
                                      "ORDER BY 1", "이용패턴: 달")]
    if not dongs or not months:
        raise RuntimeError("이용패턴 자료: 행정동이나 달이 비어 있음")
    mi = {x: i for i, x in enumerate(months)}
    di = {r[0]: i for i, r in enumerate(dongs)}
    row = lambda code: di.get(code, len(dongs))
    grid = lambda: [[0] * len(months) for _ in range(len(dongs) + 1)]
    use, od = grid(), grid()
    for code, ym, u, d in query_csv(
            f"SELECT si.dong_code, date_format(sm.month_start, '%Y-%m'), sum(sm.rent_count + sm.return_count), "
            f'sum(sm.operating_days) FROM "{m}"."station_month" sm JOIN "{m}"."station_info" si ON si.station_id = sm.station_id '
            "WHERE sm.operating_days > 0 GROUP BY 1, 2", "이용패턴: 행정동 × 달"):
        use[row(code)][mi[ym]] += int(u)
        od[row(code)][mi[ym]] += int(d)
    trip = {"use_min": (grid(), grid()), "use_dst": (grid(), grid())}   # 사용시간(분)·이동거리(m): 건수와 값 합
    for code, ym, metric, n, v in query_csv(
            f"SELECT coalesce(dong_code, ''), date_format(month_start, '%Y-%m'), metric, sum(trip_count), sum(value_sum) "
            f'FROM "{m}"."trip_length_hist" GROUP BY 1, 2, 3', "이용패턴: 사용시간·이동거리"):
        if ym in mi and metric in trip:
            trip[metric][0][row(code)][mi[ym]] += int(n)
            trip[metric][1][row(code)][mi[ym]] += round(float(v))
    stations = []          # [행정동 번호, 운영한 달 '0101…']
    for code, ms in query_csv(
            f"SELECT si.dong_code, array_join(array_agg(date_format(sm.month_start, '%Y-%m')), ' ') "
            f'FROM "{m}"."station_month" sm JOIN "{m}"."station_info" si ON si.station_id = sm.station_id '
            "WHERE sm.operating_days > 0 GROUP BY sm.station_id, si.dong_code", "이용패턴: 대여소별 운영한 달"):
        bits = ["0"] * len(months)
        for x in ms.split(" "):
            bits[mi[x]] = "1"
        stations.append([row(code), "".join(bits)])
    to = {(t, s_): b for t, s_, a, b, _ in srcs}
    return {
        "run_id": run_id, "months": months, "dongs": [list(r) for r in dongs], "use": use, "od": od, "stations": stations,
        "min_n": trip["use_min"][0], "min_sum": trip["use_min"][1], "dst_n": trip["use_dst"][0], "dst_sum": trip["use_dst"][1],
        "data_to": {"rent": to[("station_month", "대여")][:7], "weather": to[("weather_month_usage", "기상")][:7],
                    "transit": to[("dong_transit_month", "버스지하철")][:7]},
        "exported_at": dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
    }


def export_map_base(run_id, map_bucket, keep):
    """교체한 마트(DB_MART)에서 지도 기준값을 내보낸다. 행 수가 마트와 다르면 base/latest.json을 바꾸지 않고 실패한다."""
    log(f"지도 기준값 내보내기: s3://{map_bucket}/base/{run_id}/")
    m, base = DB_MART, f"base/{run_id}/"
    cols = ", ".join(("d." if c in ("gu_name", "dong_name") else "s.") + c for c, _ in STATION_COLS)
    st_rows = [[_typed(v, k) for v, (_, k) in zip(r, STATION_COLS)] for r in query_csv(
        f'SELECT {cols} FROM "{m}"."station_info" s LEFT JOIN "{m}"."dong_info" d ON d.dong_code = s.dong_code '
        f"ORDER BY s.station_id", "지도 기준값: 대여소")]
    sizes = {"stations.json.gz": put_gz_json(map_bucket, base + "stations.json.gz",
                                             {"run_id": run_id, "columns": [c for c, _ in STATION_COLS], "rows": st_rows})}

    nb, pairs = {}, 0
    for sid, other, dist in query_csv(
            f'SELECT station_id, neighbor_station_id, distance_m FROM "{m}"."station_neighbor" ORDER BY 1, 3, 2',
            "지도 기준값: 1km 안 대여소 쌍"):
        nb.setdefault(sid, []).append([other, round(float(dist), 1)])
        pairs += 1
    sizes["neighbors.json.gz"] = put_gz_json(map_bucket, base + "neighbors.json.gz",
                                             {"run_id": run_id, "max_m": 1000, "neighbors": nb})

    slots = {}
    for sid, day_type, rain, band, hour, days, rent, ret in query_csv(
            f'SELECT station_id, day_type, is_rain_day, temp_band, hour, day_count, rent_count, return_count '
            f'FROM "{m}"."station_weather_slot"', "지도 기준값: 비슷한 날 칸"):
        name = f"{SLOT_DAY[day_type]}_{'rain' if rain == 'true' else 'dry'}_{SLOT_BANDS.index(band)}"
        cell = slots.setdefault(name, {}).setdefault(sid, [int(days), [None] * 24, [None] * 24])
        if cell[0] != int(days):
            raise RuntimeError(f"지도 기준값: {sid} {name}의 날 수가 시간대마다 다름")
        cell[1][int(hour)], cell[2][int(hour)] = int(rent), int(ret)
    slot_rows = 0
    for name in (f"{d}_{r}_{b}" for d in ("weekday", "weekend") for r in ("rain", "dry") for b in range(len(SLOT_BANDS))):
        by_station = slots.get(name, {})  # 자료가 없는 조건도 빈 파일로 둔다(Lambda는 '비슷한 날 없음'으로 읽음)
        if any(None in c[1] or None in c[2] for c in by_station.values()):
            raise RuntimeError(f"지도 기준값: {name}에 24시간이 다 있지 않은 대여소가 있음")
        slot_rows += 24 * len(by_station)
        day, rain, b = name.split("_")
        sizes[f"slot/{name}.json.gz"] = put_gz_json(map_bucket, f"{base}slot/{name}.json.gz", {
            "run_id": run_id, "day_type": {"weekday": "평일", "weekend": "주말"}[day], "is_rain_day": rain == "rain",
            "temp_band": SLOT_BANDS[int(b)], "stations": by_station})

    want = run_sql(f'SELECT (SELECT count(*) FROM "{m}"."station_info"), (SELECT count(*) FROM "{m}"."station_neighbor"), '
                   f'(SELECT count(*) FROM "{m}"."station_weather_slot")', "지도 기준값: 마트 행 수", fetch=True)[0]
    got = [len(st_rows), pairs, slot_rows]
    if got != [int(x) for x in want]:
        raise RuntimeError(f"지도 기준값 행 수가 마트와 다름: 내보냄 {got}, 마트 {want}")

    srcs = run_sql(f"SELECT table_name, source, CAST(data_from AS varchar), CAST(data_to AS varchar), "
                   f"CAST(built_at AS varchar) FROM \"{m}\".\"mart_build_log\" WHERE run_id = '{run_id}' "
                   f"AND status = 'published' ORDER BY 1, 2", "지도 기준값: 자료 기간", fetch=True)
    if not srcs:
        raise RuntimeError(f"mart_build_log에 {run_id} published 기록이 없음")
    usage = export_usage(m, run_id, srcs)
    sizes["usage.json.gz"] = put_gz_json(map_bucket, base + "usage.json.gz", usage)
    latest = {"run_id": run_id, "built_at": srcs[0][4][:19],
              "exported_at": dt.datetime.now(KST).strftime("%Y-%m-%dT%H:%M:%S+09:00"),
              "files": {"stations": base + "stations.json.gz", "neighbors": base + "neighbors.json.gz",
                        "slot": base + "slot/{day}_{rain}_{band}.json.gz", "usage": base + "usage.json.gz"},
              "slot_bands": SLOT_BANDS,
              "counts": {"stations": len(st_rows), "neighbor_pairs": pairs, "slot_files": 16},
              "sources": [{"table": t, "source": s_, "from": a, "to": b} for t, s_, a, b, _ in srcs]}
    s3.put_object(Bucket=map_bucket, Key="base/latest.json", ContentType="application/json",
                  Body=json.dumps(latest, ensure_ascii=False, indent=1).encode("utf-8"))
    log(f"  base/latest.json → {run_id} (대여소 {len(st_rows)}, 쌍 {pairs}, 자료가 있는 칸 조건 {len(slots)}/16, "
        f"이용패턴 달 {len(usage['months'])}개, 압축 {sum(sizes.values()) / 1e6:.1f} MB)")

    # 수명 규칙 대신 여기서 지운다: 배치가 여러 날 실패해 latest.json이 오래된 run_id를 가리켜도 그 폴더는 남는다.
    if keep > 0:
        runs = sorted(c["Prefix"] for page in s3.get_paginator("list_objects_v2").paginate(
            Bucket=map_bucket, Prefix="base/", Delimiter="/") for c in page.get("CommonPrefixes", []))
        runs = [r for r in runs if RUN_ID_RE.fullmatch(r[len("base/"):].rstrip("/"))]
        for r in runs[:-keep]:
            if r != base:
                delete_prefix(r, map_bucket)
                log(f"  지난 기준값 지움: {r}")


def log_sources(p):
    d = lambda s: f"date '{s}'"
    first = "2023-07-01"
    stock_first = "2023-07-23"
    stock90 = (dt.date.fromisoformat(p["stock_end"]) - dt.timedelta(days=89)).isoformat()
    week = (dt.date.fromisoformat(p["stock_end"]) - dt.timedelta(days=6)).isoformat()
    live = p["live_dt"]
    by = p["boundary_year"]
    return {
        "station_info": [("재고", stock90, p["stock_end"]), ("대여", first, p["rent_end"]), ("대여소목록", live, live)],
        "dong_info": [("행정동경계", f"{by}-01-01", f"{by}-12-31")],
        "station_neighbor": [("대여소목록", live, live)],
        "station_weather_slot": [("대여", first, p["slot_end"]),
                                 ("재고", stock_first, min(p["stock_end"], p["slot_end"])),
                                 ("기상", first, p["slot_end"])],
        "station_metro_hour": [("버스지하철", p["m12_from"] + "-01", month_end(p["transit_ym"]).isoformat())],
        "station_week_hour": [("재고", week, p["stock_end"])],
        "station_month": [("대여", first, p["full_end"]), ("재고", stock_first, min(p["stock_end"], p["full_end"]))],
        "station_month_hour": [("대여", first, p["full_end"])],
        "dong_transit_month": [("대여", first, p["tm_end"]), ("버스지하철", first, p["tm_end"])],
        "trip_length_hist": [("대여", first, p["full_end"])],
        "weather_month_usage": [("대여", first, p["full_end"]), ("기상", first, min(p["weather_end"], p["full_end"]))],
    }, d


def write_log(p, counts, status, built_at):
    srcs, d = log_sources(p)
    rows = []
    for t in GOLD:
        for src, a, b in srcs[t]:
            rows.append(f"('{t}', '{p['run_id']}', '{src}', timestamp '{built_at}', {d(a)}, {d(b)}, "
                        f"{counts.get(t, 0)}, '{status}')")
    run_sql(f'INSERT INTO "{DB_MART}"."mart_build_log" VALUES ' + ", ".join(rows), f"mart_build_log {status}")


def write_published_state(uri, p):
    """게시일 기록. 교체·내보내기가 모두 끝난 뒤에만 부른다."""
    bucket, key = uri[len("s3://"):].split("/", 1)
    day = min(p["rent_end"], p["stock_end"])
    body = {"last_published_date": day, "run_id": p["run_id"], "rent_end": p["rent_end"], "stock_end": p["stock_end"],
            "published_at": dt.datetime.now(KST).strftime("%Y-%m-%dT%H:%M:%S+09:00"), "writer": "build_mart.py"}
    s3.put_object(Bucket=bucket, Key=key, ContentType="application/json",
                  Body=json.dumps(body, ensure_ascii=False).encode())
    log(f"게시일 기록: {day} → {uri}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id")
    ap.add_argument("--skip-cleaned", action="store_true")
    ap.add_argument("--no-publish", action="store_true")
    ap.add_argument("--report")
    ap.add_argument("--sql-s3", help="SQL을 S3에서 내려받아 쓴다 (Glue 작업용)")
    ap.add_argument("--keep", type=int, default=3, help="교체 뒤 남길 실행본 수. 0이면 지우지 않는다")
    ap.add_argument("--map-bucket", default="", help="교체 뒤 지도 기준값을 내보낼 버킷. 비우면 내보내지 않는다")
    ap.add_argument("--export-only", action="store_true", help="지금 마트로 지도 기준값만 내보낸다")
    ap.add_argument("--state-uri", default="", help="게시가 끝나면 게시일을 쓸 S3 위치(s3://ops/state/last_published.json). 비우면 쓰지 않는다")
    a, _ = ap.parse_known_args()  # Glue가 붙이는 --JOB_ID 같은 인자는 무시한다
    if a.export_only:
        if not a.map_bucket:
            raise RuntimeError("--export-only에는 --map-bucket이 필요합니다")
        loc = glue.get_table(DatabaseName=DB_MART, Name="station_info")["Table"]["StorageDescriptor"]["Location"]
        export_map_base(loc.rstrip("/").rsplit("/", 1)[1], a.map_bucket, a.keep)
        return 0
    run_id = a.run_id or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    started = time.time()
    built_at = dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    log(f"실행 ID {run_id}")
    if a.sql_s3:
        fetch_sql(a.sql_s3)
    if SQL_DIR is None or not SQL_DIR.is_dir():
        raise RuntimeError(f"SQL 폴더가 없습니다: {SQL_DIR} (--sql-s3를 주세요)")

    ensure_db(DB_CAND, "Gongcha mart candidates (validated before publish)")
    ensure_db(DB_MART, "Gongcha mart (gold) tables for the dashboard")
    sections_log = [s for s in sections("mart_build_log", "mart") if s[0] == "ddl"][0][1]
    run_sql(render(sections_log, {"db": DB_MART, "location": f"s3://{BUCKET}/mart/mart_build_log/"}),
            "mart_build_log 정의 확인")

    p = collect_params(run_id)

    if not a.skip_cleaned:
        log("전처리 보조 재료")
        for t in CLEANED_TABLES:
            create_and_fill(t, "cleaned", DB_CLEANED, f"s3://{BUCKET}/cleaned/{t}/_versions/{run_id}/data/", p)
    for t in CLEANED_TABLES:  # 보조 재료가 틀리면 골드를 만들지 않는다
        validate(t, p, "cleaned", DB_CLEANED)

    log("후보 영역 계산")
    for t in HELPERS + GOLD:
        create_and_fill(t, "mart", DB_CAND, f"s3://{BUCKET}/candidate/{run_id}/{t.lstrip('_')}/", p)

    counts = {}
    for t in GOLD:
        counts[t] = int(scalar(f'SELECT count(*) FROM "{DB_CAND}"."{t}"', f"{t} 행 수"))
    log("행 수: " + json.dumps(counts))

    log("검증")
    failed = None
    try:
        for t in HELPERS + GOLD:
            validate(t, p)
    except RuntimeError as e:
        failed = str(e)
        log(f"검증 실패: {failed}")

    status = "rejected" if failed or a.no_publish else "published"
    if failed is None and not a.no_publish:
        log("마트 교체")
        for t in GOLD:
            n = copy_prefix(f"candidate/{run_id}/{t}/", f"mart/{t}/{run_id}/")
            publish_table(t, f"s3://{BUCKET}/mart/{t}/{run_id}/", p, n)
    if not a.no_publish or failed:
        write_log(p, counts, status, built_at)
    if status == "published" and a.keep > 0:
        cleanup(a.keep)
    if status == "published" and a.map_bucket:
        export_map_base(run_id, a.map_bucket, a.keep)
    if status == "published" and a.state_uri:
        write_published_state(a.state_uri, p)

    summary = {"run_id": run_id, "status": status, "failed": failed, "params": {k: v for k, v in p.items() if k != "hour_onoff"},
               "row_counts": counts, "queries": STATS["queries"],
               "scanned_gb": round(STATS["scanned_bytes"] / 1e9, 2),
               "athena_exec_min": round(STATS["exec_ms"] / 60000, 1),
               "wall_min": round((time.time() - started) / 60, 1), "steps": STATS["steps"]}
    if a.report:
        pathlib.Path(a.report).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"끝: {status}, 쿼리 {summary['queries']}개, 스캔 {summary['scanned_gb']} GB, "
        f"Athena {summary['athena_exec_min']}분, 전체 {summary['wall_min']}분")
    return 1 if failed else 0


if __name__ == "__main__":
    if main():  # Glue 작업이 실패로 끝나야 워크플로 실패 알림이 간다
        raise RuntimeError("마트 검증 실패: 교체하지 않고 rejected로 기록함")
