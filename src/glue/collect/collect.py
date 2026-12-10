"""Gongcha periodic batch collector. Runs as an AWS Glue Python Shell job (Python 3.9) or locally.

Writes the same layout as the initial load (docs/프로젝트/인프라_이름규칙.md 3~4장):
    raw/batch/<source>/<partition key>=<value>/data.jsonl.gz
    raw/batch_status/<source>/<value>.json     (service, partition, rows, bytes, raw_bytes, fetched_at, source, sha256)
A unit that is collected again overwrites the same two objects, unless the new data has clearly fewer rows
than what is already there (see MAX_DECREASE).

Arguments (--name value; Glue's own system arguments are ignored):
    --source        one of SOURCES below
    --start --end   KST dates (YYYY-MM-DD), both inclusive. Give both, or neither.
    --process_date  When --start/--end are not given: the last data date (default: yesterday KST).
                    Daily and observed-month sources start 3 days before a base date (see --window_base),
                    or 3 days before the process date when there is no base yet.
                    Monthly published sources take the two months before the process date's month.
    --window_base   collected (default): the latest partition already in raw/batch_status for the source.
                        Normally the window is 4 days. It also reaches back to the earliest day (or month)
                        within the last GAP_LOOKBACK_DAYS (months: GAP_LOOKBACK_MONTHS) that has no status record, so a day that keeps
                        failing while later days succeed is retried (and keeps alerting) instead of being
                        dropped once it falls out of the 4-day window.
                        Temporary rule until the publish step exists (2026-11-29).
                    published: the last published date read from --state_uri (기획안 4장, after the publish step).
    --state_uri     s3://bucket/key of {"last_published_date": "YYYY-MM-DD"} (for --window_base published)
    --plan_only     "true" to print the window and units and stop (nothing is collected or written)
    --raw_bucket    S3 bucket to write to
    --local_dir     write under this folder instead of S3 (local test)
    --secret_id     Secrets Manager secret with seoul_open_data and kma_apihub (default gongcha/dev/source-api-keys).
                    Locally the keys can come from SEOUL_OPEN_DATA_KEY / KMA_APIHUB_KEY instead.
    --workers       units collected in parallel (default 3)
    --allow_decrease  "true" to overwrite even when the row count drops (manual repair only)
    --kbo_refresh_days  kbo_games: scoreboards of games within this many days before today are fetched again
                    (default KBO_REFRESH_DAYS); older ones are reused from the stored season.
    --cadence       daily | monthly (set by the workflows; quarterly was used by work until 2026-12-10). When the run succeeds, it adds 1 to the
                    CloudWatch metric Gongcha/Batch CollectSucceeded{Cadence}. An alarm (09_alerts.sh) fires
                    when the daily cadence has no success for 26 hours: schedule off, workflow not started, stopped.

Unit kinds:
    day        one KST date (dt=). Up to yesterday.
    obs_month  one month of observations (ym=), always the whole month up to yesterday.
    pub_month  one published month (ym=). A month that is not published yet is skipped, not failed.
    snapshot   the whole dataset as of today (snapshot=<collection date>).
    season     one KBO season (season=YYYY), rebuilt whole every run: the season of the process date, or every
               season from --start to --end. A season with no games yet is skipped, not failed.
The run fails if any unit fails; units that succeeded are kept.
"""

import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile

try:
    import gongcha_openapi as api
except ImportError:                                   # local run from the repository
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'common'))
    import gongcha_openapi as api

KST = timezone(timedelta(hours=9))
REPROCESS_DAYS = 3
GAP_LOOKBACK_DAYS = 14                                # days checked for missing partitions (collected mode)
GAP_LOOKBACK_MONTHS = 2                               # months before the current one checked for obs_month sources
PUBLISHED_MONTHS_BACK = 2
MAX_DECREASE = 0.01                                   # refuse to overwrite when rows drop by more than 1%
DEFAULT_SECRET = 'gongcha/dev/source-api-keys'

# source: (partition key, unit kind, service name)
# asos (ASOS weather) and resident (resident population) were collected until 2026-12-02, culture_events (cultural
# events) until 2026-12-03, work (직장인구, VwsmAdstrdWrcPopltnW) until 2026-12-10; they were then dropped from the plan and
# their partitions were moved to unused/ in the raw bucket. The obs_month kind is kept for a monthly-observation source in the future.
SOURCES = {
    'rent': ('dt', 'day', 'tbCycleRentData'),
    'stock_hourly': ('dt', 'day', 'bikeListHist'),
    'station': ('snapshot', 'snapshot', 'tbCycleStationInfo'),
    'bus_monthly': ('ym', 'pub_month', 'CardBusTimeNew'),
    'metro_monthly': ('ym', 'pub_month', 'CardSubwayTime'),
    'metro_station_master': ('snapshot', 'snapshot', 'subwayStationMaster'),
    'bus_stop_locations': ('snapshot', 'snapshot', 'busStopLocationXyInfo'),
    # 기상청 API허브. kma_station_info: every AWS station (inf=AWS, includes 108 서울 and 110 김포공항) as it stood on the 1st of the month at 09:00 KST
    # (the cleaning spec's loc_snapshot_tm), the station master (lat, lon, 법정동). kma_aws_daily: 방재기상월보 daily rows of the
    # Seoul stations; ym = report month, published about three months late, 2010-01 is the first.
    'kma_station_info': ('ym', 'obs_month', 'stn_inf'),
    'kma_aws_daily': ('ym', 'pub_month', 'getDailyAwsData'),
    # KBO 웹 요청(승인 2026-12). 서울 구장(잠실·고척)의 정규시즌·포스트시즌 일정 행마다 그 경기의 스코어보드 응답을 묶어
    # 한 줄로 둔다(시범경기 제외). 취소 경기는 scoreboard가 null이다. 실버는 경기 날짜·구장·예정 시작·실제 종료·관중 수만 쓴다.
    'kbo_games': ('season', 'season', 'GetScheduleList+GetScoreBoardScroll'),
}
KEYLESS = ('kbo_games',)                              # no API key: the secret is not read
STATUS_SOURCE = {'kbo_games': 'web'}                  # raw_batch_status "source" (default 'api')
KBO_SEOUL = ('잠실', '고척')
KBO_CATEGORIES = {'0,9,6': ('0', '9', '6'), '3,4,5,7': ('3', '4', '5', '7')}   # 정규시즌, 포스트시즌 (시범경기 '1' 제외)
KBO_ROUND_SR = {'WC': '4', '준PO': '3', 'PO': '5', 'KS': '7'}                  # 비고 앞머리 → 스코어보드 srId 첫 시도값
KBO_REFRESH_DAYS = 3                                  # scoreboards of games this recent are fetched again (KBO corrections)
# published months looked back from the process date (default PUBLISHED_MONTHS_BACK)
MONTHS_BACK = {'kma_aws_daily': 4}
KMA_STATION_KINDS = ('AWS',)                          # SFC (ASOS) dropped 2026-12-07: its Seoul station 108 is already in AWS
SEOUL_ADDRESS = '서울'
MONTH_FIELD = {'bus_monthly': 'USE_YM', 'metro_monthly': 'USE_MM'}


class NotPublished(Exception):
    """A published-month source has no data for that month yet."""


def parse_args(argv):
    args = {}
    i = 0
    while i < len(argv):
        if argv[i].startswith('--') and i + 1 < len(argv) and not argv[i + 1].startswith('--'):
            args[argv[i][2:]] = argv[i + 1]
            i += 2
        else:
            i += 1
    return args


def today_kst():
    return datetime.now(KST).date()


def month_start(day):
    return day.replace(day=1)


def add_months(first_of_month, count):
    index = first_of_month.year * 12 + first_of_month.month - 1 + count
    return date(index // 12, index % 12 + 1, 1)


def read_state(uri):
    """Last published date from the state object, or None when it does not exist yet."""
    if not uri:
        return None
    import boto3
    from botocore.exceptions import ClientError
    bucket, key = uri[5:].split('/', 1)
    try:
        body = boto3.client('s3').get_object(Bucket=bucket, Key=key)['Body'].read()
    except ClientError as error:
        if error.response['Error']['Code'] in ('NoSuchKey', '404'):
            return None
        raise
    return date.fromisoformat(json.loads(body)['last_published_date'])


def collected_dates(source, target):
    """Data dates already recorded in raw/batch_status for a day or obs_month source.
    A month partition counts as collected up to its last day. Returns {date: partition value}."""
    kind = SOURCES[source][1]
    found = {}
    for value in target.list_status_values(source):
        try:
            if kind == 'day':
                day = date.fromisoformat(value)
            else:
                month = date.fromisoformat(value + '-01')
                day = month.replace(day=calendar.monthrange(month.year, month.month)[1])
        except ValueError:
            continue
        found[day] = value
    return found


def earliest_gap(source, found, last):
    """Earliest day with no status record in the last GAP_LOOKBACK_DAYS up to `last` (day sources), or the
    earliest missing month in the current and GAP_LOOKBACK_MONTHS previous months (obs_month), or None.
    Dates before the first record ever are not gaps."""
    if not found:
        return None
    kind = SOURCES[source][1]
    first_record = min(found)
    start = max(last - timedelta(days=GAP_LOOKBACK_DAYS - 1), first_record)
    if kind == 'day':
        day = start
        while day <= last:
            if day not in found:
                return day
            day += timedelta(days=1)
        return None
    months = set(found.values())
    month = max(add_months(month_start(last), -GAP_LOOKBACK_MONTHS), month_start(first_record))
    while month <= month_start(last):
        if month.strftime('%Y-%m') not in months:
            return month
        month = add_months(month, 1)
    return None


def last_collected(source, target):
    """Latest data date already recorded in raw/batch_status for a day or obs_month source, or None."""
    found = collected_dates(source, target)
    return max(found) if found else None


def window(source, args, target):
    """(first, last) dates of the run, and the base date used. Snapshot sources ignore it."""
    kind = SOURCES[source][1]
    base = None
    if 'start' in args or 'end' in args:
        if not ('start' in args and 'end' in args):
            raise SystemExit('give both --start and --end, or neither')
        first, last = date.fromisoformat(args['start']), date.fromisoformat(args['end'])
    else:
        last = date.fromisoformat(args['process_date']) if 'process_date' in args else today_kst() - timedelta(days=1)
        if kind == 'pub_month':
            first = add_months(month_start(last), -MONTHS_BACK.get(source, PUBLISHED_MONTHS_BACK))
            last = add_months(month_start(last), -1)
        elif kind in ('snapshot', 'season'):
            first = last
        else:
            mode = args.get('window_base', 'collected')
            gap = None
            if mode == 'collected':
                found = collected_dates(source, target)
                base = max(found) if found else None
                gap = earliest_gap(source, found, last)
            elif mode == 'published':
                base = read_state(args.get('state_uri'))
            else:
                raise SystemExit('--window_base must be collected or published')
            first = min(base or last, last) - timedelta(days=REPROCESS_DAYS)
            if gap and gap < first:
                print(json.dumps({'note': f'{source}: missing partition from {gap}; window starts there'}))
                first = gap
    if first > last:
        raise SystemExit(f'empty window {first}..{last}')
    return first, last, base


def units(source, first, last):
    """(partition value, unit argument) for every unit of the run."""
    kind = SOURCES[source][1]
    yesterday = today_kst() - timedelta(days=1)
    if kind == 'snapshot':
        yield today_kst().isoformat(), None
    elif kind == 'season':
        for year in range(first.year, last.year + 1):
            yield str(year), year
    elif kind == 'day':
        if last > yesterday:
            print(json.dumps({'warning': f'{source}: end {last} is clipped to yesterday {yesterday}'}))
            last = yesterday
        day = first
        while day <= last:
            yield day.isoformat(), day
            day += timedelta(days=1)
    elif kind == 'obs_month':                         # always the whole month, up to yesterday
        month = month_start(first)
        while month <= min(last, yesterday):
            month_end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
            yield month.strftime('%Y-%m'), (month, min(month_end, yesterday))
            month = month_end + timedelta(days=1)
    else:                                             # pub_month: never the current month
        month = month_start(first)
        while month <= month_start(last) and month < month_start(today_kst()):
            yield month.strftime('%Y-%m'), month
            month = add_months(month, 1)


def kbo_text(cell):
    return re.sub(r'<[^>]+>', '', cell.get('Text') or '').strip()


def kbo_games(season, previous):
    """One line per Seoul schedule row of the season: the row and its scoreboard response, both as received.
    previous: the lines already stored for the season; their scoreboards are reused except for recent games."""
    reuse = {}
    for line in previous or ():
        board = line.get('scoreboard')
        if board and board.get('G_DT', '') < (today_kst() - timedelta(days=KBO_REFRESH_DAYS)).isoformat():
            reuse[board['G_ID']] = board
    fetched = 0
    for category, sr_ids in KBO_CATEGORIES.items():
        day = None
        for row in api.kbo_schedule(season, category):
            cells = row.get('row') or []
            if cells and cells[0].get('Class') == 'day':
                day = cells[0].get('Text')            # 일정표는 같은 날 첫 행에만 날짜 셀이 있다
                cells = cells[1:]
            if len(cells) < 8 or kbo_text(cells[6]) not in KBO_SEOUL:
                continue
            stadium, note = kbo_text(cells[6]), kbo_text(cells[7])
            found = re.search(r'gameId=(\w+)', ' '.join(c.get('Text') or '' for c in cells))
            game_id = found.group(1) if found else None
            board = None
            if re.search(r'\d+vs\d+', kbo_text(cells[1])):  # 점수가 있으면 치른 경기
                if not game_id or not day:
                    raise api.CollectionError(f'KBO {season}: played game without id or date ({day} {stadium})')
                board = reuse.get(game_id)
                if board is None:
                    first = next((v for k, v in KBO_ROUND_SR.items() if note.startswith(k + ' ')), sr_ids[0])
                    for sr_id in (first,) + tuple(s for s in sr_ids if s != first):
                        board = api.kbo_scoreboard(season, sr_id, game_id)
                        if board:
                            break
                    if board is None:
                        raise api.CollectionError(f'KBO {season}: no scoreboard for {game_id}')
                    fetched += 1
                if board.get('S_NM') != stadium:
                    raise api.CollectionError(f'KBO {game_id}: stadium {board.get("S_NM")} != schedule {stadium}')
                if board.get('G_DT', '').replace('-', '')[4:] != re.sub(r'\D', '', re.sub(r'<[^>]+>', '', day))[:4]:
                    raise api.CollectionError(f'KBO {game_id}: date {board.get("G_DT")} != schedule {day}')
            yield {'season': str(season), 'category': category, 'day': day, 'game_id': game_id,
                   'schedule': row, 'scoreboard': board}
    print(json.dumps({'note': f'kbo_games {season}: {fetched} scoreboards fetched, {len(reuse)} reusable'}))


def records(source, keys, unit, previous=None):
    if source == 'kbo_games':
        yield from kbo_games(unit, previous)
        return
    seoul = keys.get('seoul_open_data')
    if source == 'kma_station_info':
        first, _ = unit
        snapshot = datetime(first.year, first.month, 1, 9, 0)   # same moment whenever the month is collected
        for kind in KMA_STATION_KINDS:
            for row in api.kma_station_info(keys['kma_apihub'], kind, snapshot):
                yield dict(row, INF=kind, TM=snapshot.strftime('%Y%m%d%H%M'))
        return
    if source == 'kma_aws_daily':
        kma = keys['kma_apihub']
        month_end = unit.replace(day=calendar.monthrange(unit.year, unit.month)[1])
        stations = api.kma_station_info(kma, 'AWS', datetime.combine(month_end, datetime.min.time()))
        seoul = sorted({int(s['STN_ID']) for s in stations if s.get('LAW_ADDR', '').startswith(SEOUL_ADDRESS)})
        # A station that is not in that month's report answers the same 99 "발간되지 않은 기간" as a month that
        # is not published yet (2010-11, station 422). Skip such a station; the month is unpublished only when
        # every station says so.
        unpublished = []
        for station in seoul:
            try:
                yield from api.kma_aws_daily(kma, unit.year, unit.month, station)
            except api.KmaNotPublished:
                unpublished.append(station)
        if unpublished and len(unpublished) == len(seoul):
            raise api.KmaNotPublished(f'{unit:%Y-%m} is not published for any Seoul station')
        if unpublished:
            print(json.dumps({'note': f'{source} {unit:%Y-%m}: not in the report: {unpublished}'}))
        return
    if source == 'rent':
        for hour in range(24):
            yield from api.seoul_rows('tbCycleRentData', seoul, (unit.isoformat(), f'{hour:02d}'),
                                      expected=('RENT_DT', unit.strftime('%Y%m%d') + f'{hour:02d}'))
    elif source == 'stock_hourly':
        for hour in range(24):
            stamp = unit.strftime('%Y%m%d') + f'{hour:02d}'
            yield from api.seoul_rows('bikeListHist', seoul, (stamp,), inventory=True, expected=('stationDt', stamp))
    elif source in MONTH_FIELD:
        stamp = unit.strftime('%Y%m')
        yield from api.seoul_rows(SOURCES[source][2], seoul, (stamp,), expected=(MONTH_FIELD[source], stamp))
    else:                                             # snapshots: the whole dataset, no filter
        yield from api.seoul_rows(SOURCES[source][2], seoul)


class Target:
    """Reads and writes objects in S3, or in a local folder for tests.
    Only raw/batch and raw/batch_status can be written."""

    def __init__(self, bucket=None, local_dir=None):
        self.bucket, self.local_dir = bucket, local_dir
        if bucket:
            import boto3
            self.s3 = boto3.client('s3')

    def list_status_values(self, source):
        """Partition values that have a status record, e.g. ['2026-11-27', '2026-11-28']."""
        prefix = f'raw/batch_status/{source}/'
        if self.local_dir:
            folder = os.path.join(self.local_dir, prefix)
            names = os.listdir(folder) if os.path.isdir(folder) else []
        else:
            names = []
            for page in self.s3.get_paginator('list_objects_v2').paginate(Bucket=self.bucket, Prefix=prefix):
                names.extend(item['Key'][len(prefix):] for item in page.get('Contents', []))
        return [name[:-5] for name in names if name.endswith('.json')]

    def read_json(self, key):
        """The JSON object at key, or None when it does not exist."""
        if self.local_dir:
            path = os.path.join(self.local_dir, key)
            if not os.path.exists(path):
                return None
            with open(path, 'rb') as stream:
                return json.loads(stream.read())
        from botocore.exceptions import ClientError
        try:
            return json.loads(self.s3.get_object(Bucket=self.bucket, Key=key)['Body'].read())
        except ClientError as error:
            if error.response['Error']['Code'] in ('NoSuchKey', '404'):
                return None
            raise

    def put_file(self, key, path):
        self._check(key)
        if self.local_dir:
            target = os.path.join(self.local_dir, key)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.replace(path, target)
        else:
            self.s3.upload_file(path, self.bucket, key)

    def put_bytes(self, key, body):
        self._check(key)
        if self.local_dir:
            target = os.path.join(self.local_dir, key)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, 'wb') as stream:
                stream.write(body)
        else:
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType='application/json')

    @staticmethod
    def _check(key):
        if not (key.startswith('raw/batch/') or key.startswith('raw/batch_status/')):
            raise ValueError(f'refusing to write outside raw/batch and raw/batch_status: {key}')

    def read_jsonl_gz(self, key):
        """The rows of a stored data.jsonl.gz, or None when it does not exist."""
        if self.local_dir:
            path = os.path.join(self.local_dir, key)
            if not os.path.exists(path):
                return None
            with open(path, 'rb') as stream:
                body = stream.read()
        else:
            from botocore.exceptions import ClientError
            try:
                body = self.s3.get_object(Bucket=self.bucket, Key=key)['Body'].read()
            except ClientError as error:
                if error.response['Error']['Code'] in ('NoSuchKey', '404'):
                    return None
                raise
        return [json.loads(line) for line in gzip.decompress(body).decode('utf-8').splitlines() if line]


def collect_unit(source, keys, target, value, unit, allow_decrease=False):
    partition_key, kind, service = SOURCES[source]
    status_key = f'raw/batch_status/{source}/{value}.json'
    data_key = f'raw/batch/{source}/{partition_key}={value}/data.jsonl.gz'
    previous_rows = target.read_jsonl_gz(data_key) if kind == 'season' else None
    handle, path = tempfile.mkstemp(suffix='.jsonl.gz')
    os.close(handle)
    try:
        count = raw_bytes = 0
        with gzip.open(path, 'wb', compresslevel=3) as store:
            for row in records(source, keys, unit, previous_rows):
                raw_bytes += store.write((json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
                                         .encode('utf-8'))
                count += 1
        if count == 0:
            if kind in ('pub_month', 'season'):
                raise NotPublished(f'{source} {value} is not published yet')
            raise api.CollectionError('the source returned no rows; nothing saved')
        previous = target.read_json(status_key)
        if previous and not allow_decrease and count < previous['rows'] * (1 - MAX_DECREASE):
            raise api.CollectionError(f'rows dropped from {previous["rows"]} to {count}; existing data kept')
        digest = hashlib.sha256()
        with open(path, 'rb') as stream:
            for chunk in iter(lambda: stream.read(1 << 20), b''):
                digest.update(chunk)
        size = os.path.getsize(path)
        status = {'service': service, 'partition': value, 'rows': count, 'bytes': size, 'raw_bytes': raw_bytes,
                  'fetched_at': datetime.now(KST).isoformat(timespec='seconds'),
                  'source': STATUS_SOURCE.get(source, 'api'),
                  'sha256': digest.hexdigest()}
        # data first, then the status record: a record always points at data that is already there
        target.put_file(data_key, path)
        target.put_bytes(status_key, (json.dumps(status, ensure_ascii=False) + '\n').encode('utf-8'))
        result = {'source': source, 'partition': value, 'rows': count, 'bytes': size, 'outcome': 'saved'}
        if previous:
            result['previous_rows'] = previous['rows']
        return result
    finally:
        if os.path.exists(path):
            os.remove(path)


def load_keys(args):
    env = {'seoul_open_data': os.environ.get('SEOUL_OPEN_DATA_KEY'), 'kma_apihub': os.environ.get('KMA_APIHUB_KEY')}
    if any(env.values()):
        return {name: value for name, value in env.items() if value}
    import boto3
    secret = boto3.client('secretsmanager').get_secret_value(SecretId=args.get('secret_id', DEFAULT_SECRET))
    return json.loads(secret['SecretString'])


def report_success(args):
    """Heartbeat for the "no successful run" alarm. Never fails the run."""
    cadence = args.get('cadence')
    if not cadence or args.get('local_dir'):
        return
    try:
        import boto3
        boto3.client('cloudwatch').put_metric_data(Namespace='Gongcha/Batch', MetricData=[{
            'MetricName': 'CollectSucceeded', 'Dimensions': [{'Name': 'Cadence', 'Value': cadence}],
            'Value': 1, 'Unit': 'Count'}])
    except Exception as error:
        print(json.dumps({'warning': f'success metric not sent: {type(error).__name__}: {error}'}))


def main(argv):
    args = parse_args(argv)
    source = args.get('source')
    if source not in SOURCES:
        raise SystemExit(f'--source must be one of {", ".join(SOURCES)}')
    if bool(args.get('raw_bucket')) == bool(args.get('local_dir')):
        raise SystemExit('give exactly one of --raw_bucket or --local_dir')
    allow_decrease = args.get('allow_decrease', 'false').lower() == 'true'
    global KBO_REFRESH_DAYS
    KBO_REFRESH_DAYS = int(args.get('kbo_refresh_days', KBO_REFRESH_DAYS))
    target = Target(args.get('raw_bucket'), args.get('local_dir'))
    first, last, base = window(source, args, target)
    todo = list(units(source, first, last))
    print(json.dumps({'source': source, 'window': [str(first), str(last)], 'base': str(base) if base else None,
                      'window_base': args.get('window_base', 'collected'), 'units': [v for v, _ in todo]}))
    if args.get('plan_only', 'false').lower() == 'true':
        return
    if not todo:
        print(json.dumps({'source': source, 'outcome': 'nothing to collect'}))
        report_success(args)
        return

    keys = {} if source in KEYLESS else load_keys(args)
    fatal = []

    def run(item):
        value, unit = item
        if fatal:
            return {'source': source, 'partition': value, 'outcome': 'skipped after fatal error'}
        try:
            return collect_unit(source, keys, target, value, unit, allow_decrease)
        except (NotPublished, api.KmaNotPublished) as note:
            return {'source': source, 'partition': value, 'outcome': 'not published', 'note': str(note)}
        except api.FatalError as error:
            fatal.append(str(error))
            return {'source': source, 'partition': value, 'outcome': f'fatal: {error}'}
        except Exception as error:                    # anything else (S3 ClientError, parsing): record and go on
            return {'source': source, 'partition': value, 'outcome': f'failed: {type(error).__name__}: {error}'}

    failures = []
    with ThreadPoolExecutor(max_workers=int(args.get('workers', 3))) as pool:
        for result in pool.map(run, todo):
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if result['outcome'] not in ('saved', 'not published'):
                failures.append(result)
    if failures:
        raise SystemExit(f'{len(failures)} of {len(todo)} units were not saved')
    report_success(args)


if __name__ == '__main__':
    main(sys.argv[1:])
