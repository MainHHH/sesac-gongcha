"""Gongcha realtime collector (AWS Lambda, invoked by EventBridge Scheduler). One source per invocation.

Event: {"source": "station_live" | "city_data" | "weather_grid", "scheduled_time": "<aws.scheduler.scheduled-time>"}

One round = one file of raw API records:
    raw/live/<source>/dt=YYYY-MM-DD/hour=HH/<round>.jsonl.gz        round = YYYYMMDDTHHMM (KST)
    object metadata: collected-at, round, rows
    raw/live_status/<source>/latest.json                            last saved round (used by the next round's checks)
    raw/live_status/<source>/failed/dt=YYYY-MM-DD/<round>.json      a round that was not saved (결측 기록)

Records are stored as the API returns them:
    station_live  every row of bikeList (no source timestamp exists; the round and collected-at are the time)
    city_data     one line per place, the CITYDATA sections used by the plan (population, subway, bus, bikes,
                  weather), unmodified. Source times are inside (PPLTN_TIME, WEATHER_TIME, ...)
    weather_grid  every nowcast row for the 34 Seoul grids at the round's base hour (baseDate, baseTime)

Checks before saving (기획안 4장 실시간 수집의 확인 항목). A round that fails a check is not saved.
    station_live  normal result code, no repeated station ID, page sequence complete, station count within 5% of
                  the previous round, parkingBikeTotCnt a non-negative integer
    city_data     every place returned with its name and the expected sections
    weather_grid  every grid returned all categories for the requested base hour

Missed rounds: station_live and city_data have no history, so a missed round stays missing (재시도 0).
weather_grid is requested by base hour, so after a saved round the previous WEATHER_BACKFILL_HOURS rounds
without a data file are fetched again (object metadata backfilled=true).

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
PLACES = ('광화문·덕수궁', '잠실종합운동장', '올림픽공원', '서울숲공원')
CITY_SECTIONS = ('AREA_NM', 'AREA_CD', 'LIVE_PPLTN_STTS', 'LIVE_SUB_PPLTN', 'LIVE_BUS_PPLTN',
                 'SBIKE_STTS', 'WEATHER_STTS')
# Seoul's 427 administrative-dong reference points fall in 30 KMA grids; bike stations add 4 more (2026-11-29).
GRIDS = [(57, 125), (57, 126), (57, 127), (58, 124), (58, 125), (58, 126), (58, 127), (59, 124), (59, 125),
         (59, 126), (59, 127), (59, 128), (59, 129), (60, 124), (60, 125), (60, 126), (60, 127), (60, 128),
         (60, 129), (61, 124), (61, 125), (61, 126), (61, 127), (61, 128), (61, 129), (62, 124), (62, 125),
         (62, 126), (62, 127), (62, 128), (62, 129), (63, 125), (63, 126), (63, 127)]
INTERVAL_MINUTES = {'station_live': 5, 'city_data': 5, 'weather_grid': 60}
WEATHER_BACKFILL_HOURS = 3                            # earlier weather rounds re-fetched when their file is missing

_keys = None
_s3 = None


def keys():
    global _keys
    if _keys is None:
        if os.environ.get('SEOUL_OPEN_DATA_KEY') and os.environ.get('DATA_GO_KR_KEY'):
            _keys = {'seoul_open_data': os.environ['SEOUL_OPEN_DATA_KEY'], 'data_go_kr': os.environ['DATA_GO_KR_KEY']}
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


def collect_city_data():
    rows = []
    for place in PLACES:
        data = api.citydata(keys()['seoul_open_data'], place)
        missing = [section for section in CITY_SECTIONS if section not in data]
        if missing:
            raise api.CollectionError(f'{place}: sections missing {missing}')
        rows.append({section: data[section] for section in CITY_SECTIONS})
    return rows


def collect_weather_grid(round_at):
    return list(api.nowcast_rows(keys()['data_go_kr'], round_at, GRIDS))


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
    if source == 'weather_grid':
        result['backfilled'] = backfill_weather(round_at, context)
    return result


def data_key(source, round_at):
    return (f'raw/live/{source}/dt={round_at.strftime("%Y-%m-%d")}/hour={round_at.strftime("%H")}/'
            f'{round_at.strftime("%Y%m%dT%H%M")}.jsonl.gz')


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


def backfill_weather(round_at, context=None):
    """After a saved weather round, fetch the WEATHER_BACKFILL_HOURS earlier rounds that have no data file.
    The nowcast is requested by base date and time, so a late fetch stores the values of that hour
    (unlike station_live and city_data, which only have a "now"). Failures here are logged, not raised:
    the round itself was saved and the failure record of the missed round already exists."""
    done = []
    for back in range(1, WEATHER_BACKFILL_HOURS + 1):
        if context is not None and context.get_remaining_time_in_millis() < 20000:
            break                                     # leave time to finish inside the Lambda timeout
        earlier = round_at - timedelta(hours=back)
        if exists(data_key('weather_grid', earlier)):
            continue
        try:
            saved = collect_round('weather_grid', earlier, update_latest=False, record_failure=False,
                                  extra_metadata={'backfilled': 'true'})
            done.append(saved['round'])
        except Exception as error:
            print(json.dumps({'source': 'weather_grid', 'round': earlier.strftime('%Y%m%dT%H%M'),
                              'outcome': 'backfill failed', 'error': f'{type(error).__name__}: {error}'},
                             ensure_ascii=False))
    return done


def collect_round(source, round_at, update_latest=True, record_failure=True, extra_metadata=None):
    stamp = round_at.strftime('%Y%m%dT%H%M')
    day = round_at.strftime('%Y-%m-%d')
    status_key = f'raw/live_status/{source}/latest.json'
    collected_at = datetime.now(KST).isoformat(timespec='seconds')
    try:
        if source == 'station_live':
            rows = collect_station_live(get_json(status_key))
        elif source == 'city_data':
            rows = collect_city_data()
        else:
            rows = collect_weather_grid(round_at)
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
