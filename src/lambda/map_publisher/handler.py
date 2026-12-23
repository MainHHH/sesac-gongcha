"""공차 지도 갱신 Lambda (gongcha-dev-map-publisher).

실시간 재고 회차(5분)마다 재배치 지도 JSON을 지도 버킷에 게시한다. 계산 규칙은 docs/프로젝트/골드_테이블_설계.md(21판)의
'재배치' 설정값을 따른다.

입력
  이벤트: 원본 버킷 raw/live/station_live/dt=…/hour=…/<회차>.jsonl.gz 의 S3 ObjectCreated 알림,
          또는 직접 실행 {"round": "YYYYMMDDTHHMM"}
  원본(읽기만): 그 회차 재고 파일, raw/live/kma_aws_minute/ 매분 기상 파일
  지도 버킷 base/latest.json 이 가리키는 기준값(골드 작업이 매일 씀): stations, neighbors, slot/{평일주말}_{비}_{기온 번호}
출력 (지도 버킷)
  live/latest.json                      화면이 읽는 최신 지도(gzip, Content-Encoding gzip). 방금 읽은 게시본의 ETag를
                                        조건으로 덮어쓴다
  live/rounds/dt=YYYY-MM-DD/<회차>.json.gz  회차별 게시본 (수명 규칙 7일)

회차마다 (5분)
  1. 게시 전 확인: 지금 게시본보다 새 회차인가(아니면 버림), 직전 STALE_ROUNDS개 회차와 재고가 모두 같은가(원천이 멈춘 것으로
     보고 게시하지 않음). 기준값에 없는 대여소는 unknown(기준 없음)으로 둔다.
  2. 5분마다 바뀌는 값: 대여소별 지금 재고, 주변 300·500m 안 지금 0대 곳 수와 재고가 관측된 곳 수.
  3. 그 시간의 첫 게시 회차이면 정각 판정을 새로 하고, 아니면 지금 게시본의 판정을 그대로 쓴다.
     지금 게시본의 회수 기준 N 목록(judgment.ns)이나 짝 최소 거리(judgment.pair_min_m)가 코드와 다르면(코드를 바꿔 올린 직후)
     그 회차에서 다시 판정한다.
정각 판정 (그 시간 첫 게시 회차의 재고 = 정각 재고)
  - 오늘 날씨(대응 기상 지점별): 비 = 오늘 0시 뒤 매분 RN-DAY 중 가장 늦은 유효 값이 1mm 이상.
    기온 = 최근 24시간 정각 회차 매분 파일의 TA 평균(결측 -99.x 제외). 기온 구간 5·15·25℃ 경계.
  - 예상 순유출 = 지금 시간 칸과 다음 시간 칸의 (대여 − 반납) ÷ 날 수 합. 다음 칸이 0시이면 다음 날의 평일·주말.
    칸마다 날 수가 5일 미만이면 오늘 기온에 더 가까운 옆 기온 구간을 더하고, 그래도 5일 미만이면 비슷한 날 없음.
  - 2시간 뒤 예상 재고 = round(정각 재고 − 예상 순유출, 1). 보충할 곳 = 예상 재고 < 0,
    회수할 곳(N = 10·15·20) = min(정각 재고, 예상 재고) ≥ N. 비슷한 날 없음·재고 없음·날씨 없음은 판정하지 않는다.
  - 짝: 대여소마다(회수할 곳 제외) 최소 거리 1km·2km × N 10·15·20 여섯 조합에서, 그 거리 이상 떨어진 회수할 곳 중
    가까운 3곳(같은 거리면 ID 순). 가까운 곳은 이용자가 걸어가서 빌리면 되므로 트럭으로 옮길 곳에서 뺀다
    (2026-12-17 '500m·1km 안 예상 재고 많은 순'에서 바꿈). 거리는 기준값 대여소 위경도로 골드 station_neighbor와 같은
    하버사인 식으로 계산한다(1km 넘는 거리는 neighbors에 없음). 화면은 보충할 곳에서 이 값을 쓰고, 다른 대여소를 고를 때도
    그대로 보인다.

환경 변수: RAW_BUCKET, MAP_BUCKET, STALE_ROUNDS(기본 1: 직전 회차와 재고가 하나도 다르지 않으면 게시하지 않음.
          2026-11-29~12-11 실시간 회차 3,287쌍에서 직전 회차와 똑같은 응답은 새벽을 포함해 한 번도 없었음)
"""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import gzip
import hashlib
import json
import math
import os
import re
import time
import urllib.parse

import boto3
from botocore.exceptions import ClientError

KST = timezone(timedelta(hours=9))
LIVE_PREFIX = "raw/live/station_live/"
KMA_PREFIX = "raw/live/kma_aws_minute/"
ROUND_RE = re.compile(r"(\d{8}T\d{4})\.jsonl\.gz$")
MIN_DAYS = 5                      # 비슷한 날 최소 표본
RAIN_MM = 1.0                     # 비 온 날 = 일강수 1mm 이상 (21판)
BANDS = ["5℃ 미만", "5~15℃", "15~25℃", "25℃ 이상"]
BOUNDS = [5.0, 15.0, 25.0]
PAIR_MIN_M = (1000, 2000)         # 재배치 짝 최소 거리 (2026-12-17 '500m·1km 안'에서 바꿈, 웹 기본 1km)
PAIR_TOP = 3                      # 짝으로 보일 회수할 곳 수
NS = (10, 15, 20)                 # 회수할 곳 기준 N (2026-12-15 3·5·10에서 바꿈, 웹 기본 15)
KMA_LOOKBACK_ROUNDS = 12          # 오늘 비: 최신 매분 파일을 60분 전까지 찾는다

_s3 = None
_base = {}                        # 따뜻한 실행 사이에 기준값을 run_id로 캐시


def s3():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3")
    return _s3


def log(**kw):
    print(json.dumps(kw, ensure_ascii=False, default=str), flush=True)


def stamp(at):
    return at.strftime("%Y%m%dT%H%M")


def iso(at):
    return at.isoformat(timespec="seconds")


def parse_round(s):
    return datetime.strptime(s, "%Y%m%dT%H%M").replace(tzinfo=KST)


def round1(x):
    """소수 첫째 자리 반올림(반은 0에서 먼 쪽, Athena round와 같음). x는 분수라 -0.45 같은 경계도 정확히 -0.5가 된다."""
    v = math.floor(abs(Fraction(x)) * 10 + Fraction(1, 2)) / 10
    return (-v if x < 0 else v) + 0.0


def get(bucket, key):
    """(본문, ETag, 메타데이터). 없으면 (None, None, None)."""
    try:
        r = s3().get_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
            return None, None, None
        raise
    return r["Body"].read(), r["ETag"], r.get("Metadata", {})


def raw_key(prefix, at):
    return f"{prefix}dt={at:%Y-%m-%d}/hour={at:%H}/{stamp(at)}.jsonl.gz"


def read_raw(prefix, at):
    body, _, meta = get(os.environ["RAW_BUCKET"], raw_key(prefix, at))
    if body is None:
        return None, None
    return [json.loads(line) for line in gzip.decompress(body).splitlines() if line.strip()], meta


def read_stock(at):
    rows, meta = read_raw(LIVE_PREFIX, at)
    if rows is None:
        return None, None, None
    return {r["stationId"]: int(r["parkingBikeTotCnt"]) for r in rows}, {r["stationId"]: r for r in rows}, meta


def signature(stock):
    return hashlib.md5(json.dumps(sorted(stock.items())).encode()).hexdigest()


def same_streak(at, sig, limit):
    """지금 회차와 재고가 똑같은 직전 회차가 몇 개 이어지는지 (limit까지만 본다. 빠진 회차에서 멈춤)."""
    n = 0
    for k in range(1, limit + 1):
        prev, _, _ = read_stock(at - timedelta(minutes=5 * k))
        if prev is None or signature(prev) != sig:
            break
        n += 1
    return n


# ---------- 기준값 ----------
def load_base():
    body, _, _ = get(os.environ["MAP_BUCKET"], "base/latest.json")
    if body is None:
        raise RuntimeError("지도 기준값이 없습니다: base/latest.json (골드 작업의 기준값 내보내기를 먼저 돌리세요)")
    latest = json.loads(body)
    if _base.get("run_id") != latest["run_id"]:
        def gz(key):
            b, _, _ = get(os.environ["MAP_BUCKET"], key)
            if b is None:
                raise RuntimeError(f"기준값 파일이 없습니다: {key}")
            return json.loads(gzip.decompress(b))
        st = gz(latest["files"]["stations"])
        cols = st["columns"]
        i_id, i_aws, i_lat, i_lon = (cols.index(c) for c in ("station_id", "aws_stn_id", "lat", "lon"))
        _base.clear()
        _base.update(run_id=latest["run_id"], aws={r[i_id]: r[i_aws] for r in st["rows"]},
                     # 짝 거리 계산용 (위도 라디안, 경도 라디안, cos 위도)
                     pos={r[i_id]: (math.radians(r[i_lat]), math.radians(r[i_lon]), math.cos(math.radians(r[i_lat])))
                          for r in st["rows"] if r[i_lat] is not None and r[i_lon] is not None},
                     neighbors=gz(latest["files"]["neighbors"])["neighbors"], slots={}, gz=gz)
    _base["latest"] = latest
    return _base


def slot(base, day_type, rain, band):
    name = f"{'weekend' if day_type == '주말' else 'weekday'}_{'rain' if rain else 'dry'}_{band}"
    if name not in base["slots"]:
        key = base["latest"]["files"]["slot"].format(day=name.split("_")[0], rain=name.split("_")[1], band=band)
        base["slots"][name] = base["gz"](key)["stations"]
    return base["slots"][name]


# ---------- 오늘 날씨 ----------
def band_of(ta):
    return sum(ta >= b for b in BOUNDS)


def other_band(band, ta):
    """최소 표본이 모자랄 때 더할 옆 기온 구간: 오늘 기온에 더 가까운 쪽 (끝 구간은 한쪽뿐, 같으면 낮은 쪽)."""
    if band == 0:
        return 1
    if band == len(BANDS) - 1:
        return band - 1
    return band + 1 if BOUNDS[band] - ta < ta - BOUNDS[band - 1] else band - 1


def today_weather(at, hour_at, stations):
    """대응 기상 지점별 {rain, rn_day, ta24, ta_hours, band}. 값을 못 정한 지점은 rain 또는 band가 None."""
    midnight = at.strftime("%Y%m%d") + "0000"
    rn, kma_round = {}, None
    for k in range(KMA_LOOKBACK_ROUNDS + 1):
        rows, _ = read_raw(KMA_PREFIX, at - timedelta(minutes=5 * k))
        if rows is None:
            continue
        kma_round = kma_round or stamp(at - timedelta(minutes=5 * k))
        today = [r for r in rows if r["YYMMDDHHMI"] > midnight]
        if not today:                      # 0시 직후: 오늘 분이 아직 없으면 오늘 누적 강수는 0
            for s in stations:
                rn.setdefault(s, 0.0)
            break
        for r in sorted(today, key=lambda r: r["YYMMDDHHMI"], reverse=True):
            v = float(r["RN-DAY"])
            if r["STN"] in stations and r["STN"] not in rn and v >= 0:
                rn[r["STN"]] = v
        if all(s in rn for s in stations):
            break
    ta_sum, ta_n, hours = {}, {}, {}
    for h in range(24):
        rows, _ = read_raw(KMA_PREFIX, hour_at - timedelta(hours=h))
        for r in rows or []:
            v = float(r["TA"])
            if r["STN"] in stations and v > -50:
                ta_sum[r["STN"]] = ta_sum.get(r["STN"], 0.0) + v
                ta_n[r["STN"]] = ta_n.get(r["STN"], 0) + 1
                hours.setdefault(r["STN"], set()).add(h)
    out = {}
    for s in stations:
        ta = round(ta_sum[s] / ta_n[s], 2) if ta_n.get(s) else None
        out[s] = {"rain": None if s not in rn else rn[s] >= RAIN_MM, "rn_day": rn.get(s),
                  "ta24": ta, "ta_hours": len(hours.get(s, ())),
                  "band": None if ta is None else band_of(ta)}
    return out, kma_round


# ---------- 정각 판정 ----------
def similar(base, sid, day_type, rain, band, ta, hour):
    """한 시간 칸의 (하루 평균 순유출(분수), 날 수, 합친 구간 이름 또는 None). 비슷한 날 없음이면 None."""
    c = slot(base, day_type, rain, band).get(sid)
    days, rent, ret = (c[0], c[1][hour], c[2][hour]) if c else (0, 0, 0)
    merged = None
    if days < MIN_DAYS:
        ob = other_band(band, ta)
        c2 = slot(base, day_type, rain, ob).get(sid)
        if c2:
            days, rent, ret = days + c2[0], rent + c2[1][hour], ret + c2[2][hour]
        merged = BANDS[ob]
    if days < MIN_DAYS:
        return None, days, merged
    return Fraction(rent - ret, days), days, merged


def judge(hour_at, stock, base, weather):
    """정각 판정. stock = 그 시간 첫 게시 회차의 재고(정각 재고)."""
    cells = [(hour_at, hour_at.hour), (hour_at + timedelta(hours=1), (hour_at.hour + 1) % 24)]
    day_types = ["주말" if t.weekday() >= 5 else "평일" for t, _ in cells]
    out = {}
    for sid, aws in base["aws"].items():
        if sid not in stock:
            out[sid] = {"state": "no_live"}
            continue
        w = weather.get(str(aws)) if aws is not None else None
        if not w or w["rain"] is None or w["band"] is None:
            out[sid] = {"state": "no_weather", "stock": stock[sid]}
            continue
        net, sim = Fraction(0), None
        for (_, h), day_type in zip(cells, day_types):
            v, days, merged = similar(base, sid, day_type, w["rain"], w["band"], w["ta24"], h)
            sim = sim or [days, merged]
            if v is None:
                net = None
                break
            net += v
        if net is None:
            out[sid] = {"state": "no_similar", "stock": stock[sid], "sim": sim}
            continue
        exp = round1(stock[sid] - net)
        out[sid] = {"state": "judged", "stock": stock[sid], "exp": exp, "supply": exp < 0,
                    "recover": [min(stock[sid], exp) >= n for n in NS], "sim": sim}

    pair_up(out, base["pos"])
    supply = sorted((s for s, j in out.items() if j.get("supply")),
                    key=lambda s: (out[s]["exp"], out[s]["stock"] != 0, s))
    return {"hour_at": iso(hour_at), "ns": list(NS), "pair_min_m": list(PAIR_MIN_M), "day_types": day_types,
            "supply_order": supply, "stations": out}


def dist_m(a, b):
    """두 대여소 거리(m, 소수 첫째 자리). 골드 station_neighbor와 같은 하버사인 식 (지구 반지름 6,371km)."""
    h = math.sin((b[0] - a[0]) / 2) ** 2 + a[2] * b[2] * math.sin((b[1] - a[1]) / 2) ** 2
    return round(2 * 6371000 * math.asin(math.sqrt(h)), 1)


def pair_up(out, pos):
    """짝: 회수할 곳이 아닌 대여소마다 j["pairs"]["{최소 거리}_{N}"] = [[회수할 곳 ID, 거리 m, 예상 재고], …최대 3]."""
    rec = [o for o, j in out.items() if any(j.get("recover", ())) and o in pos]   # 어느 N에서든 회수할 곳
    for sid, j in out.items():
        rec_self = j.get("recover", [False] * len(NS))
        if sid not in pos or all(rec_self):
            continue
        p = pos[sid]
        far = sorted((d, o) for o in rec if (d := dist_m(p, pos[o])) >= PAIR_MIN_M[0])
        pairs = {}
        for m in PAIR_MIN_M:
            for ni, n in enumerate(NS):
                if rec_self[ni]:
                    continue
                top = []
                for d, o in far:
                    if d >= m and out[o]["recover"][ni]:
                        top.append([o, d, out[o]["exp"]])
                        if len(top) == PAIR_TOP:
                            break
                if top:
                    pairs[f"{m}_{n}"] = top
        if pairs:
            j["pairs"] = pairs


def near_zero(stock, base):
    """대여소별 [지금 재고, 300m 안 0대 곳, 300m 안 관측된 곳, 500m 안 0대 곳, 500m 안 관측된 곳]."""
    live = {}
    for sid, bikes in stock.items():
        z3 = n3 = z5 = n5 = 0
        for o, dist in base["neighbors"].get(sid, []):
            if dist > 500:
                break
            if o not in stock:
                continue
            n5 += 1
            z5 += stock[o] == 0
            if dist <= 300:
                n3 += 1
                z3 += stock[o] == 0
        live[sid] = [bikes, z3, n3, z5, n5]
    return live


# ---------- 게시 ----------
def put_latest(doc, etag):
    """gzip으로 저장한다(약 1.3MB → 0.23MB, 2026-12-17 짝 최소 거리 1km·2km 기준). Content-Encoding gzip이라 브라우저는 그대로 풀어 읽는다."""
    raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body = gzip.compress(raw)
    cond = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
    s3().put_object(Bucket=os.environ["MAP_BUCKET"], Key="live/latest.json", Body=body,
                    ContentType="application/json", ContentEncoding="gzip", CacheControl="no-cache", **cond)
    return raw, body


def publish(at):
    started = time.time()
    stale_rounds = int(os.environ.get("STALE_ROUNDS", "1"))
    cur_body, etag, _ = get(os.environ["MAP_BUCKET"], "live/latest.json")
    cur = json.loads(gzip.decompress(cur_body)) if cur_body else None
    if cur and cur["round"] >= stamp(at):
        log(status="skipped_not_newer", round=stamp(at), published=cur["round"])
        return {"status": "skipped_not_newer", "round": stamp(at)}
    stock, rows, meta = read_stock(at)
    if stock is None:
        raise RuntimeError(f"재고 파일이 없습니다: {raw_key(LIVE_PREFIX, at)}")
    streak = same_streak(at, signature(stock), stale_rounds)
    if streak >= stale_rounds:
        log(status="skipped_stale", round=stamp(at), same_previous_rounds=streak)
        return {"status": "skipped_stale", "round": stamp(at)}

    base = load_base()
    hour_at = at.replace(minute=0)
    judged = False
    prev = (cur or {}).get("judgment", {})
    if prev.get("hour_at") == iso(hour_at) and prev.get("ns") == list(NS) and prev.get("pair_min_m") == list(PAIR_MIN_M):
        judgment = prev                            # 같은 시간·같은 기준: 정각 판정을 다음 정각까지 유지
    else:
        stations = {str(a) for a in base["aws"].values() if a is not None}
        weather, kma_round = today_weather(at, hour_at, stations)
        judgment = judge(hour_at, stock, base, weather)
        judgment.update(round=stamp(at), base_run_id=base["run_id"], kma_round=kma_round,
                        weather={s: dict(w, band=None if w["band"] is None else BANDS[w["band"]])
                                 for s, w in sorted(weather.items())})
        judged = True

    unknown = {s: {"name": r.get("stationName"), "lat": float(r["stationLatitude"]),
                   "lon": float(r["stationLongitude"]), "rack_count": int(r["rackTotCnt"])}
               for s, r in rows.items() if s not in base["aws"]}
    latest = base["latest"]
    doc = {"schema": 1, "round": stamp(at), "round_at": iso(at), "collected_at": (meta or {}).get("collected-at"),
           "published_at": iso(datetime.now(KST)),
           "base": {"run_id": latest["run_id"], "built_at": latest["built_at"], "sources": latest["sources"]},
           "judgment": judgment, "live": near_zero(stock, base), "unknown": unknown}
    raw, body = put_latest(doc, etag)
    s3().put_object(Bucket=os.environ["MAP_BUCKET"], Key=f"live/rounds/dt={at:%Y-%m-%d}/{stamp(at)}.json.gz",
                    Body=body, ContentType="application/json", ContentEncoding="gzip")
    result = {"status": "published", "round": stamp(at), "judged": judged, "hour_at": judgment["hour_at"],
              "supply": len(judgment["supply_order"]), "bytes": len(raw), "gzip_bytes": len(body),
              "unknown": len(unknown),
              "ms": int((time.time() - started) * 1000)}
    log(**result)
    return result


def rounds_from_event(event):
    if "round" in event:
        return [parse_round(event["round"])]
    out = []
    for rec in event.get("Records", []):
        key = urllib.parse.unquote_plus(rec["s3"]["object"]["key"])
        m = ROUND_RE.search(key)
        if key.startswith(LIVE_PREFIX) and m:
            out.append(parse_round(m.group(1)))
    return sorted(out)


def handler(event, context=None):
    results = [publish(at) for at in rounds_from_event(event)]
    if not results:
        log(status="no_round", event=event)
    return results
