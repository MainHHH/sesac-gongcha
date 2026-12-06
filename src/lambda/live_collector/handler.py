"""Gongcha realtime collector (AWS Lambda, invoked by EventBridge Scheduler every 5 minutes).

Event: {"source": "station_live" | "kma_aws_minute", "scheduled_time": "<aws.scheduler.scheduled-time>"}
city_data and weather_grid were collected until 2026-12-02 and then dropped from the plan; their files stay in S3.

One round = one file of raw API records:
    raw/live/<source>/dt=YYYY-MM-DD/hour=HH/<round>.jsonl.gz        round = YYYYMMDDTHHMM (KST)
    object metadata: collected-at, round, rows
    raw/live_status/<source>/latest.json                            last saved round (used by the next round's checks)
    raw/live_status/<source>/failed/dt=YYYY-MM-DD/<round>.json      a round that was not saved (결측 기록)

Records are stored as the API returns them:
    station_live    every row of bikeList (no source timestamp exists; the round and collected-at are the time)
    kma_aws_minute  KMA API Hub AWS minute rows (기온 TA, 강수 감지 RE, 누적 강수 RN-15m/60m/DAY, 풍속 WS1/WS10/WSS,
                    습도, 기압) of the Seoul stations, for the five minutes KMA_LAG_MINUTES before the round (29 stations):
                    round 10:10 holds 10:03..10:07 (the service publishes a minute about 1-2 minutes late).
                    Missing values stay as KMA writes them (-99.x).

Checks before saving (기획안 4장 실시간 수집의 확인 항목). A round that fails a check is not saved.
    station_live    normal result code, no repeated station ID, page sequence complete, station count within 5% of
                    the previous round, parkingBikeTotCnt a non-negative integer
    kma_aws_minute  every one of the five minutes returned, and at least MIN_KMA_STATIONS Seoul stations each minute

Missed rounds: station_live only has "now", so a missed round stays missing (재시도 0). kma_aws_minute keeps
history: after a saved round, up to KMA_BACKFILL_ROUNDS earlier rounds without a data file are fetched again
(object metadata backfilled=true). The KMA API Hub sometimes answers 504 or an empty body for minutes at a time.

Environment: RAW_BUCKET (or LOCAL_DIR for local tests), SECRET_ID (default gongcha/dev/source-api-keys).
"""

from datetime import datetime, timedelta, timezone
import gzip
import json
import os
import sys

try:
    import gongcha_openapi as api
except ImportError:                                   # local run from the repository
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'common'))
    import gongcha_openapi as api

KST = timezone(timedelta(hours=9))
MAX_STATION_CHANGE = 0.05
INTERVAL_MINUTES = {'station_live': 5, 'kma_aws_minute': 5}
# Seoul stations in 지상관측 지점정보 (inf=AWS, 법정동 주소 서울특별시, 2026-12-04): 27 AWS, 108 서울 (ASOS, 종로구
# 송월동) and 110 김포(공) (강서구 공항동).
SEOUL_KMA_STATIONS = {'108', '110', '400', '401', '402', '403', '404', '405', '406', '407', '408', '409', '410', '411',
                      '412', '413', '414', '415', '416', '417', '418', '419', '421', '423', '424', '425', '509',
                      '510', '889'}
MIN_KMA_STATIONS = 25                                 # per minute; a few stations may be down for maintenance
KMA_LAG_MINUTES = 3
KMA_BACKFILL_ROUNDS = 6                               # 30 minutes

_keys = None
_s3 = None


def keys():
    global _keys
    if _keys is None:
        env = {'seoul_open_data': os.environ.get('SEOUL_OPEN_DATA_KEY'),
               'kma_apihub': os.environ.get('KMA_APIHUB_KEY')}
        if any(env.values()):
            _keys = {name: value for name, value in env.items() if value}
        else:
            import boto3
            secret = boto3.client('secretsmanager').get_secret_value(
                SecretId=os.environ.get('SECRET_ID', 'gongcha/dev/source-api-keys'))
            _keys = json.loads(secret['SecretString'])
    return _keys


def s3():
    global _s3
    if _s3 is None:
        import boto3
        _s3 = boto3.client('s3')
    return _s3


def put(key, body, metadata=None, content_type='application/json'):
    if os.environ.get('LOCAL_DIR'):
        path = os.path.join(os.environ['LOCAL_DIR'], key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as stream:
            stream.write(body)
    else:
        s3().put_object(Bucket=os.environ['RAW_BUCKET'], Key=key, Body=body, ContentType=content_type,
                        Metadata=metadata or {})


def get_json(key):
    if os.environ.get('LOCAL_DIR'):
        path = os.path.join(os.environ['LOCAL_DIR'], key)
        if not os.path.exists(path):
            return None
        with open(path, 'rb') as stream:
            return json.loads(stream.read())
    from botocore.exceptions import ClientError
    try:
        return json.loads(s3().get_object(Bucket=os.environ['RAW_BUCKET'], Key=key)['Body'].read())
    except ClientError as error:
        if error.response['Error']['Code'] in ('NoSuchKey', '404'):
            return None
        raise


def round_time(source, scheduled):
    """The round this invocation belongs to, in KST, floored to the source's interval."""
    moment = datetime.fromisoformat(scheduled.replace('Z', '+00:00')) if scheduled else datetime.now(timezone.utc)
    moment = moment.astimezone(KST)
    minutes = INTERVAL_MINUTES[source]
    return moment.replace(minute=moment.minute - moment.minute % minutes, second=0, microsecond=0)


def collect_station_live(previous):
    rows = list(api.seoul_rows('bikeList', keys()['seoul_open_data'], inventory=True))
    if not rows:
        raise api.CollectionError('no stations returned')
    for row in rows:
        count = str(row.get('parkingBikeTotCnt', ''))
        if not count.isdigit():
            raise api.CollectionError(f'parkingBikeTotCnt is not a non-negative integer at {row.get("stationId")}')
    if previous and previous.get('rows'):
        change = abs(len(rows) - previous['rows']) / previous['rows']
        if change > MAX_STATION_CHANGE:
            raise api.CollectionError(f'station count changed from {previous["rows"]} to {len(rows)}')
    return rows


def collect_kma_aws_minute(round_at):
    last = round_at - timedelta(minutes=KMA_LAG_MINUTES)
    first = last - timedelta(minutes=4)
    rows = [row for row in api.kma_aws_minute(keys()['kma_apihub'], first, last) if row.get('STN') in SEOUL_KMA_STATIONS]
    per_minute = {}
    for row in rows:
        per_minute.setdefault(row['YYMMDDHHMI'], set()).add(row['STN'])
    short = {minute: len(stations) for minute, stations in per_minute.items() if len(stations) < MIN_KMA_STATIONS}
    if len(per_minute) != 5 or short:
        raise api.CollectionError(f'Seoul stations per minute below {MIN_KMA_STATIONS}: {short or per_minute.keys()}')
    if len(rows) != sum(len(stations) for stations in per_minute.values()):
        raise api.CollectionError('a station repeated within a minute')
    return rows


def emit_failed_metric(source, failed):
    """Log one CloudWatch embedded-metric line: Gongcha/Live Failed{Source} = 0 or 1 per round.
    Lambda turns it into a metric without extra permissions; the 09_alerts.sh alarms watch it."""
    print(json.dumps({'_aws': {'Timestamp': int(datetime.now(timezone.utc).timestamp() * 1000),
                               'CloudWatchMetrics': [{'Namespace': 'Gongcha/Live', 'Dimensions': [['Source']],
                                                      'Metrics': [{'Name': 'Failed', 'Unit': 'Count'}]}]},
                      'Source': source, 'Failed': failed}))


def handler(event, context=None):
    source = event.get('source')
    if source not in INTERVAL_MINUTES:
        raise ValueError(f'unknown source {source!r}')
    round_at = round_time(source, event.get('scheduled_time'))
    try:
        result = collect_round(source, round_at)
    except Exception:
        if context is not None:                       # only in Lambda; local runs do not publish metrics
            emit_failed_metric(source, 1)
        raise
    if context is not None:
        emit_failed_metric(source, 0)
    if source == 'kma_aws_minute':
        result['backfilled'] = backfill_kma(round_at, context)
    return result


def exists(key):
    if os.environ.get('LOCAL_DIR'):
        return os.path.exists(os.path.join(os.environ['LOCAL_DIR'], key))
    from botocore.exceptions import ClientError
    try:
        s3().head_object(Bucket=os.environ['RAW_BUCKET'], Key=key)
        return True
    except ClientError as error:
        if error.response['Error']['Code'] in ('404', 'NoSuchKey', 'NotFound'):
            return False
        raise


def backfill_kma(round_at, context=None):
    """Fetch the earlier kma_aws_minute rounds (up to KMA_BACKFILL_ROUNDS) that have no data file.
    Failures are logged, not raised: the round itself was saved and the missed round has a failure record."""
    done = []
    for back in range(1, KMA_BACKFILL_ROUNDS + 1):
        if context is not None and context.get_remaining_time_in_millis() < 40000:
            break
        earlier = round_at - timedelta(minutes=5 * back)
        if exists(data_key('kma_aws_minute', earlier)):
            continue
        try:
            done.append(collect_round('kma_aws_minute', earlier, update_latest=False, record_failure=False,
                                      extra_metadata={'backfilled': 'true'})['round'])
        except Exception as error:
            print(json.dumps({'source': 'kma_aws_minute', 'round': earlier.strftime('%Y%m%dT%H%M'),
                              'outcome': 'backfill failed', 'error': f'{type(error).__name__}: {error}'}))
    return done


def data_key(source, round_at):
    return (f'raw/live/{source}/dt={round_at.strftime("%Y-%m-%d")}/hour={round_at.strftime("%H")}/'
            f'{round_at.strftime("%Y%m%dT%H%M")}.jsonl.gz')


def collect_round(source, round_at, update_latest=True, record_failure=True, extra_metadata=None):
    stamp = round_at.strftime('%Y%m%dT%H%M')
    day = round_at.strftime('%Y-%m-%d')
    status_key = f'raw/live_status/{source}/latest.json'
    collected_at = datetime.now(KST).isoformat(timespec='seconds')
    try:
        if source == 'station_live':
            rows = collect_station_live(get_json(status_key))
        else:
            rows = collect_kma_aws_minute(round_at)
    except Exception as error:                        # any failure leaves a missing-round record (결측 기록)
        failure = {'source': source, 'round': stamp, 'collected_at': collected_at,
                   'error': f'{type(error).__name__}: {error}'}
        if record_failure:
            put(f'raw/live_status/{source}/failed/dt={day}/{stamp}.json',
                (json.dumps(failure, ensure_ascii=False) + '\n').encode('utf-8'))
            print(json.dumps(dict(failure, outcome='not saved'), ensure_ascii=False))
        raise

    body = gzip.compress(b''.join((json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
                                  for row in rows), compresslevel=6)
    key = data_key(source, round_at)
    put(key, body, dict({'collected-at': collected_at, 'round': stamp, 'rows': str(len(rows))}, **(extra_metadata or {})),
        content_type='application/gzip')
    latest = {'source': source, 'round': stamp, 'collected_at': collected_at, 'rows': len(rows),
              'bytes': len(body), 'key': key}
    if update_latest:
        put(status_key, (json.dumps(latest, ensure_ascii=False) + '\n').encode('utf-8'))
    print(json.dumps(dict(latest, outcome='saved' if update_latest else 'backfilled'), ensure_ascii=False))
    return latest


if __name__ == '__main__':                            # local test: python handler.py <source>
    print(handler({'source': sys.argv[1]}))
