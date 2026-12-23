"""조회 API의 처리 함수 (로컬 개발 서버와 나중의 조회 Lambda가 함께 쓴다).

  quick_user_arn(user_name)                      로그인 사용자 이름 → Quick 사용자 ARN
  embed_urls(sheet, visuals, user_arn, domains)  Quick 그래프 단위 임베드 주소
  closure_list(params)                           폐쇄 검토: 고른 조건의 대여소별 지표와 폐쇄 후보 (Athena)
  map_object(key)                                지도 버킷 파일 (/api/map/… 경로, 로그인한 운영자만)
  http_error(e, debug)                           예외 → (HTTP 상태, 화면에 보일 문구)

boto3만 쓴다. 자격증명은 실행 환경의 것(로컬: aws CLI 로그인, Lambda: 실행 역할).
API Gateway는 29초에 응답을 끊으므로, 한 요청이 그 안에 끝나도록 대기 시간에 상한을 둔다.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import logging
import os
import random
import re
import threading
import time

import boto3
from botocore.exceptions import ClientError

log = logging.getLogger(__name__)

# 환경 값. Lambda에서는 환경 변수로 넘기고, 없으면 개발 계정 값을 쓴다
REGION = os.environ.get('GONGCHA_REGION', 'ap-northeast-2')
ACCOUNT = os.environ.get('GONGCHA_ACCOUNT_ID') or boto3.client('sts', region_name=REGION).get_caller_identity()['Account']
DASHBOARD = os.environ.get('QUICK_DASHBOARD_ID', 'gongcha-ops-dashboard')
QUICK_NAMESPACE = os.environ.get('QUICK_NAMESPACE', 'default')
WORKGROUP = os.environ.get('ATHENA_WORKGROUP', 'gongcha-dev')
MART_DB = os.environ.get('MART_DB', 'gongcha_dev_mart')
MAP_BUCKET = os.environ.get('MAP_BUCKET', f'gongcha-dev-map-{ACCOUNT}')
HERE = os.path.dirname(os.path.abspath(__file__))
# 폐쇄 검토 후보 SQL은 infra/quick/sql/closure_base.sql (Lambda로 묶을 때 함께 복사하고 QUICK_SQL_DIR로 위치를 준다)
QUICK_SQL = os.environ.get('QUICK_SQL_DIR', os.path.join(HERE, '..', '..', '..', 'infra', 'quick', 'sql'))
if not re.fullmatch(r'[a-z_][a-z0-9_]*', MART_DB):
    raise RuntimeError('MART_DB는 영문 소문자·숫자·밑줄만')

ATHENA_TIMEOUT = 20      # 초. 넘으면 조회를 멈추고 504 (API Gateway 29초 안)
EMBED_TRIES = 5          # 발급 요청 제한에 걸렸을 때 시도 횟수 (대기 0.5+1+2+4초)
CACHE_MAX = 64           # 폐쇄 후보 결과를 들고 있는 조건 수 (한 결과 수백 KB)
CACHE_TTL = 600          # 초. 골드는 하루 한 번 바뀐다
MONTH_MIN = '2023-07'    # 대여 자료 첫 달

# 웹이 가져다 쓰는 그래프만 허용한다 (시트 ID → 그래프 ID)
VISUALS = {
    'relocation': {'rel_line', 'rel_zbar', 'rel_week'},
    'closure': {'cls_trend', 'cls_hour', 'cls_near', 'cls_zero', 'cls_alts'},
    'pattern': {'pat_month', 'pat_tmin', 'pat_tmin_stat', 'pat_tdst', 'pat_tdst_stat', 'pat_transit', 'pat_dist',
                'pat_dist_n', 'pat_wtemp', 'pat_wrain', 'pat_rainbox'},
}
# 지도 버킷에서 내줄 수 있는 파일 (fullmatch로만 쓴다)
MAP_KEYS = re.compile(r'live/latest\.json|base/latest\.json|base/[0-9]{8}T[0-9]{6}/(stations|neighbors|usage)\.json\.gz')

# 세션 하나를 함께 쓴다. 스레드마다 세션을 만들면 로그인 토큰을 각자 갱신하다 요청 제한에 걸린다(boto3 클라이언트는 스레드에 안전)
_session = boto3.session.Session()
_clients, _clients_lock = {}, threading.Lock()


def client(name):
    with _clients_lock:
        if name not in _clients:
            _clients[name] = _session.client(name, region_name=REGION)
        return _clients[name]


class BadRequest(ValueError):
    pass


class Timeout(RuntimeError):
    pass


def http_error(e, debug=False):
    """예외 → (상태, 문구). 운영에서는 내부 오류 내용을 응답에 싣지 않고 로그에만 남긴다."""
    if isinstance(e, BadRequest):
        return 400, str(e)
    if isinstance(e, Timeout):
        return 504, '조회가 오래 걸려 멈췄습니다. 잠시 뒤 다시 시도해 주세요'
    log.exception('조회 API 오류')
    return 502, f'{type(e).__name__}: {str(e)[:300]}' if debug else '서버 오류'


# ---------------------------------------------------------------- Quick 임베드 주소
def quick_user_arn(user_name):
    """로그인 사용자 이름(Lambda에서는 Cognito 토큰의 사용자 이름) → Quick 사용자 ARN.
    Quick에 같은 이름으로 등록된 사용자여야 한다. 브라우저가 보낸 값은 쓰지 않는다."""
    if not isinstance(user_name, str) or not re.fullmatch(r'[A-Za-z0-9._@+=,/-]{1,128}', user_name):
        raise BadRequest('사용자 이름이 올바르지 않음')
    return f'arn:aws:quicksight:{REGION}:{ACCOUNT}:user/{QUICK_NAMESPACE}/{user_name}'


def _embed_one(sheet, visual, user_arn, domains):
    exp = {'DashboardVisual': {'InitialDashboardVisualId': {
        'DashboardId': DASHBOARD, 'SheetId': sheet, 'VisualId': visual}}}
    for n in range(EMBED_TRIES):
        try:
            return client('quicksight').generate_embed_url_for_registered_user(
                AwsAccountId=ACCOUNT, UserArn=user_arn, SessionLifetimeInMinutes=60,
                AllowedDomains=domains, ExperienceConfiguration=exp)['EmbedUrl']
        except ClientError as e:
            # 발급 API는 초당 호출 수 제한이 낮아 여러 개를 한꺼번에 부르면 ThrottlingException이 난다
            if e.response['Error']['Code'] != 'ThrottlingException' or n == EMBED_TRIES - 1:
                raise
            time.sleep(0.5 * 2 ** n + random.random() * 0.5)


def embed_urls(sheet, visuals, user_arn, domains, pool=3):
    # 같은 그래프를 여러 번 넣어 발급 API를 많이 부르지 못하게 중복을 빼고, 시트의 그래프 수를 넘지 않게 한다
    visuals = list(dict.fromkeys(visuals or []))
    if sheet not in VISUALS or not visuals or len(visuals) > len(VISUALS[sheet]) \
            or any(v not in VISUALS[sheet] for v in visuals):
        raise BadRequest('허용하지 않은 시트나 그래프')
    with ThreadPoolExecutor(pool) as ex:
        return dict(zip(visuals, ex.map(lambda v: _embed_one(sheet, v, user_arn, domains), visuals)))


# ---------------------------------------------------------------- 폐쇄 검토 후보
CLOSURE_SELECT = f"""
SELECT r.station_id, r.od, round(r.use_day, 3) AS use_day,
  round(CAST(r.rc AS double) / r.od, 3) AS rent_day, round(CAST(r.tc AS double) / r.od, 3) AS return_day,
  round(r.low_pct, 2) AS low_pct, round(r.zero_pct, 2) AS zero_pct,
  IF(r.soh > 0, round(CAST(r.bs AS double) / r.soh, 2)) AS bikes_avg,
  r.alt_count, r.alt_min_m, r.alt_near_id,
  CAST(coalesce(r.cand, false) AS integer) AS cand, r.cand_rank, r.cand_count, r.pct_use_max,
  CAST(coalesce(r.low, false) AS integer) AS low,
  round(r.zero_pct_median, 2) AS zero_pct_median,
  date_format(g.m_from, '%Y-%m') AS period_from, date_format(g.m_to, '%Y-%m') AS period_to,
  (SELECT date_format(min(month_start), '%Y-%m') FROM {MART_DB}.station_month) AS first_m,
  date_format(b.last_m, '%Y-%m') AS last_m,
  IF(si.open_date < date '2023-08-01', '2023-07 이전', date_format(si.open_date, '%Y-%m-%d')) AS open_label
FROM r CROSS JOIN rng g CROSS JOIN bounds b
LEFT JOIN {MART_DB}.station_info si ON si.station_id = r.station_id
"""
PERIODS = ('최근 3개월', '최근 12개월', '직접 고름')
MONTH = re.compile(r'20[0-9]{2}-(0[1-9]|1[0-2])')


def _this_month():
    """한국 시간 기준 이번 달 (Lambda는 UTC로 돌아 매달 1일 00~09시에 지난달로 보이는 것을 막는다)."""
    return time.strftime('%Y-%m', time.gmtime(time.time() + 9 * 3600))
_cache, _cache_lock = OrderedDict(), threading.Lock()   # 조건 → (시각, 결과), 오래 안 쓴 것부터 버림
_inflight = {}                                          # 조회 중인 조건 → Event (같은 조건 동시 요청은 한 번만 조회)


def _closure_sql(p):
    """검증한 조건(_closure_params)만 받는다. 값마다 형식을 한 번 더 확인하고 넣는다."""
    if not (p['period'] in PERIODS and MONTH.fullmatch(p['from']) and MONTH.fullmatch(p['to'])
            and p['pct'] in (5, 10, 20) and p['radius'] in (300, 500)
            and isinstance(p['zero'], int) and 0 <= p['zero'] <= 100):
        raise BadRequest('허용하지 않은 조건')     # assert는 python -O에서 빠지므로 직접 검사
    with open(os.path.join(QUICK_SQL, 'closure_base.sql'), encoding='utf-8') as f:
        base = f.read().replace('gongcha_dev_mart.', f'{MART_DB}.')
    lit = lambda v: "'" + str(v).replace("'", "''") + "'"
    values = {'pPeriod': lit(p['period']), 'pFrom': lit(p['from']), 'pTo': lit(p['to']), 'pPct': str(p['pct']),
              'pZeroMax': str(p['zero']), 'pRadius': str(p['radius']), 'pStation': lit('1위')}
    return re.sub(r'<<\$(\w+)>>', lambda m: values[m.group(1)], base) + CLOSURE_SELECT


def _closure_params(q):
    def num(k, d):
        v = str(q.get(k, d))
        if not re.fullmatch(r'[0-9]{1,3}', v):
            raise BadRequest('숫자가 아닌 값')
        return int(v)
    p = {'period': q.get('period', '최근 12개월'), 'from': q.get('from', '2025-12'), 'to': q.get('to', '2026-11'),
         'pct': num('pct', 10), 'zero': num('zero', 30), 'radius': num('radius', 300)}
    if p['period'] not in PERIODS or p['pct'] not in (5, 10, 20) or p['radius'] not in (300, 500) \
            or not 0 <= p['zero'] <= 100 or p['zero'] % 5:          # 화면 슬라이더는 5% 간격
        raise BadRequest('허용하지 않은 조건')
    if p['period'] == '직접 고름':
        if not (isinstance(p['from'], str) and isinstance(p['to'], str)
                and MONTH.fullmatch(p['from']) and MONTH.fullmatch(p['to'])
                and MONTH_MIN <= p['from'] <= p['to'] <= _this_month()):
            raise BadRequest('기간이 올바르지 않음 (YYYY-MM, 시작 ≤ 끝)')
    else:                                   # 직접 고름이 아니면 시작·끝은 쓰지 않으므로 캐시 키에서 뺀다
        p['from'] = p['to'] = '2025-12'
    return p


def _athena(sql, timeout=ATHENA_TIMEOUT):
    ath = client('athena')
    qid = ath.start_query_execution(QueryString=sql, WorkGroup=WORKGROUP)['QueryExecutionId']
    deadline = time.time() + timeout
    while True:
        ex = ath.get_query_execution(QueryExecutionId=qid)['QueryExecution']
        st = ex['Status']
        if st['State'] in ('SUCCEEDED', 'FAILED', 'CANCELLED'):
            break
        if time.time() > deadline:
            try:
                ath.stop_query_execution(QueryExecutionId=qid)   # 응답을 못 줄 조회는 멈춰 비용을 아낀다
            except ClientError:
                pass
            raise Timeout(f'Athena {timeout}초 초과')
        time.sleep(0.4)
    if st['State'] != 'SUCCEEDED':
        raise RuntimeError(f"Athena {st['State']}: {st.get('StateChangeReason', '')[:200]}")
    # 결과는 Athena가 작업 그룹 결과 위치에 써 둔 CSV 파일을 한 번에 읽는다. get_query_results는 1,000행씩 나눠 주고
    # 값마다 형식 정보를 붙여, 256MB Lambda에서 폐쇄 후보 2,700여 행을 받고 푸는 데 2.5초쯤 걸렸다(12-17 배포 기록, 중간값).
    # CSV에서는 빈 값(NULL)이 빈 글자로 오므로 None으로 바꾼다. 12-17 2,734행을 두 방식으로 받아 비교했을 때 모든 칸이 같았다.
    loc = ex.get('ResultConfiguration', {}).get('OutputLocation', '')
    if loc.startswith('s3://') and loc.endswith('.csv'):
        bucket, key = loc[5:].split('/', 1)
        text = client('s3').get_object(Bucket=bucket, Key=key)['Body'].read().decode('utf-8')
        table = [[v if v != '' else None for v in r] for r in csv.reader(io.StringIO(text))]
        return (table[0], table[1:]) if table else (None, [])
    # 결과 파일 위치를 못 받으면(작업 그룹을 관리형 결과로 바꾼 경우 등) 예전처럼 API로 나눠 받는다
    rows, cols = [], None
    for page in ath.get_paginator('get_query_results').paginate(QueryExecutionId=qid):
        for r in page['ResultSet']['Rows']:
            vals = [c.get('VarCharValue') for c in r['Data']]
            if cols is None:
                cols = vals
            else:
                rows.append(vals)
    return cols, rows


def _cache_get(key):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        _cache.move_to_end(key)
        return hit[1]
    return None


def closure_list(q):
    """고른 조건의 대여소별 지표. 같은 조건은 CACHE_TTL초 동안 다시 조회하지 않는다."""
    p = _closure_params(q)
    key = tuple(sorted(p.items()))
    with _cache_lock:
        out = _cache_get(key)
        if out is not None:
            return out
        ev = _inflight.get(key)
        owner = ev is None
        if owner:
            ev = _inflight[key] = threading.Event()
    if not owner:
        # 같은 조건을 다른 요청이 조회 중이면 그 결과를 기다린다 (실패했으면 직접 조회)
        ev.wait(ATHENA_TIMEOUT + 5)
        with _cache_lock:
            out = _cache_get(key)
        if out is not None:
            return out
    try:
        out = _closure_query(p)
        with _cache_lock:
            _cache[key] = (time.time(), out)
            _cache.move_to_end(key)
            while len(_cache) > CACHE_MAX:
                _cache.popitem(last=False)
        return out
    finally:
        if owner:
            with _cache_lock:
                _inflight.pop(key, None)
            ev.set()


def _closure_query(p):
    t0 = time.time()
    cols, rows = _athena(_closure_sql(p))
    num = lambda v: None if v is None or v == '' else float(v)
    i = {c: k for k, c in enumerate(cols)}
    meta_cols = ('cand_count', 'pct_use_max', 'zero_pct_median', 'period_from', 'period_to', 'first_m', 'last_m')
    meta = {c: rows[0][i[c]] for c in meta_cols} if rows else {}
    for c in ('cand_count', 'pct_use_max', 'zero_pct_median'):
        meta[c] = num(meta.get(c))
    st_cols = ['station_id', 'od', 'use_day', 'rent_day', 'return_day', 'low_pct', 'zero_pct', 'bikes_avg',
               'alt_count', 'alt_min_m', 'alt_near_id', 'cand', 'cand_rank', 'low', 'open_label']
    text = {'station_id', 'alt_near_id', 'open_label'}
    return {'params': p, 'meta': meta, 'columns': st_cols, 'ms': int((time.time() - t0) * 1000),
            'rows': [[r[i[c]] if c in text else num(r[i[c]]) for c in st_cols] for r in rows]}


# ---------------------------------------------------------------- 지도 버킷
def map_object(key):
    """(본문, Content-Type, Content-Encoding). 지도 버킷의 gzip 파일은 그대로 넘겨 브라우저가 푼다."""
    if not isinstance(key, str) or not MAP_KEYS.fullmatch(key):
        raise BadRequest('허용하지 않은 파일')
    r = client('s3').get_object(Bucket=MAP_BUCKET, Key=key)
    enc = r.get('ContentEncoding') or ('gzip' if key.endswith('.gz') else None)
    return r['Body'].read(), 'application/json; charset=utf-8', enc
