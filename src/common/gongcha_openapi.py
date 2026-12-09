"""OpenAPI helpers shared by the Gongcha collectors (Glue batch and Lambda realtime).

Ported from 데이터검증/scripts/collect_project_history.py, which collected the full 2015~2026 history
that was loaded into S3. Standard library only, Python 3.9 compatible (AWS Glue Python Shell).
The ASOS, City Data and KMA nowcast helpers were removed on 2026-12-02 when those sources left the plan.
response_rows still reads both response shapes (Seoul Open Data and data.go.kr).
"""

from http.client import HTTPException
from datetime import timedelta
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen

SEOUL = 'http://openapi.seoul.go.kr:8088'
SEOUL_PAGE_SIZE = 1000

# Codes that mean the key or the request itself is wrong. Retrying other dates will not help.
SEOUL_FATAL = ('INFO-100', 'INFO-300', 'ERROR-300', 'ERROR-301', 'ERROR-310', 'ERROR-331', 'ERROR-332',
               'ERROR-333', 'ERROR-334', 'ERROR-335', 'ERROR-336')
DATA_GO_KR_FATAL = ('20', '22', '30', '31', '32')


class CollectionError(Exception):
    """One unit (a day, a month, a snapshot) could not be collected. Other units can continue."""


class FatalError(CollectionError):
    """The key, the quota or the request format is wrong. Stop the whole run."""


def fetch(request, timeout=35, attempts=3):
    """GET (or POST a Request) and parse JSON. Retries only on gateway errors and network faults."""
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=timeout) as response:
                body = response.read()
        except HTTPError as error:
            if error.code in (401, 403, 429):
                raise FatalError(f'HTTP {error.code}') from None
            if error.code not in (502, 503, 504) or attempt == attempts - 1:
                raise CollectionError(f'HTTP {error.code}') from None
        except (URLError, TimeoutError, OSError, HTTPException) as error:
            # HTTPException covers a body cut off mid-read (IncompleteRead) and bad status lines,
            # which are not OSError and would otherwise skip the retry.
            if attempt == attempts - 1:
                raise CollectionError(type(error).__name__) from None
        else:
            try:
                return json.loads(body)
            except ValueError:
                text = body[:500].decode('utf-8', 'replace')
                # Both providers answer key problems with an XML body even when JSON was requested.
                # Seoul: <RESULT><CODE>INFO-100</CODE>…   data.go.kr: …SERVICE_KEY_IS_NOT_REGISTERED_ERROR…
                code = re.search(r'<CODE>\s*([A-Z]+-\d+)\s*</CODE>', text)
                if code and code.group(1) in SEOUL_FATAL:
                    raise FatalError(f'Seoul OpenAPI result {code.group(1)}') from None
                if 'SERVICE_KEY' in text or 'LIMITED_NUMBER' in text:
                    raise FatalError('data.go.kr key or quota error') from None
                if attempt == attempts - 1:
                    raise CollectionError('response is not JSON') from None
        time.sleep(1 + attempt)
    raise CollectionError('no response')


def response_rows(payload):
    """Return (reported total, rows) for both Seoul Open Data and data.go.kr response shapes."""
    if 'response' in payload:
        response = payload['response']
        code = str(response.get('header', {}).get('resultCode'))
        if code in ('03', 'NODATA_ERROR'):
            return 0, []
        if code in DATA_GO_KR_FATAL:
            raise FatalError(f'OpenAPI result {code}')
        if code not in ('0', '00'):
            raise CollectionError(f'OpenAPI result {code}')
        body = response.get('body', {})
        items = body.get('items') or {}
        rows = items if isinstance(items, list) else (items.get('item') or [])
        if isinstance(rows, dict):
            rows = [rows]
        return int(body.get('totalCount', 0)), rows

    code = (payload.get('RESULT') or payload).get('CODE')
    if code == 'INFO-200':
        return 0, []
    if code in SEOUL_FATAL:
        raise FatalError(f'Seoul OpenAPI result {code}')
    for data in payload.values():
        if isinstance(data, dict) and 'list_total_count' in data:
            code = data.get('RESULT', {}).get('CODE')
            if code in SEOUL_FATAL:
                raise FatalError(f'Seoul OpenAPI result {code}')
            if code not in (None, 'INFO-000'):
                raise CollectionError(f'Seoul OpenAPI result {code}')
            return int(data['list_total_count']), data.get('row') or []
    raise CollectionError(f'Seoul OpenAPI result {code or "unrecognized response"}')


def seoul_page(service, key, start, end, filters=()):
    prefix = f'{SEOUL}/{quote(key, safe="")}/json/{service}/'
    suffix = ''.join('/' + quote(value, safe='') for value in filters)
    return response_rows(fetch(f'{prefix}{start}/{end}{suffix}/'))


def seoul_rows(service, key, filters=(), *, inventory=False, expected=None):
    """Yield every row of a Seoul Open Data query, page by page, checking the reported total.

    inventory: hourly stock snapshots. The reported total is not trusted; pages end when one is short,
               and a station ID may appear only once.
    expected:  (field, stamp). Every row's field must start with the stamp (date or hour asked for).
    """
    previous_endpoints = None
    seen_stations = set()
    received = 0
    reported = None
    while True:
        start = received + 1
        total, rows = seoul_page(service, key, start, start + SEOUL_PAGE_SIZE - 1, filters)
        if reported is None:
            reported = total
        elif not inventory and total != reported:
            raise CollectionError('source row count changed during pagination')
        if len(rows) > SEOUL_PAGE_SIZE:
            raise CollectionError('response exceeds page size')
        if not rows:
            if not inventory and received != reported:
                raise CollectionError(f'empty page at {start}; expected {reported}')
            return
        endpoints = rows[0], rows[-1]
        if endpoints == previous_endpoints:
            raise CollectionError(f'page repeated at {start}')
        previous_endpoints = endpoints
        for row in rows:
            if expected:
                field, stamp = expected
                actual = str(row.get(field, '')).replace('-', '').replace(' ', '').replace(':', '')
                if not actual.startswith(stamp):
                    raise CollectionError(f'{field} disagrees with the requested period')
            if inventory:
                station = row['stationId']
                if station in seen_stations:
                    raise CollectionError('station ID repeated within the snapshot')
                seen_stations.add(station)
            yield row
        received += len(rows)
        if inventory and len(rows) < SEOUL_PAGE_SIZE:
            return
        if not inventory and received >= reported:
            if received != reported:
                raise CollectionError(f'received {received}; expected {reported}')
            return


# ---- 기상청 API허브 (apihub.kma.go.kr) ------------------------------------------------------------------
# One authKey for every API, but each API needs its own 활용신청 (HTTP 403 until then, handled as fatal in fetch).
# Daily limit for a general member: 20,000 calls and 5GB (2026-12-04, apiInfo.do).
KMA_HUB = 'https://apihub.kma.go.kr/api'
KMA_AWS_MONTHLY = KMA_HUB + '/typ02/openApi/AwsMtlyInfoService/'
KMA_AWS_MINUTE = KMA_HUB + '/typ01/cgi-bin/url/nph-aws2_min'
KMA_FATAL = ('20', '22', '30', '31', '32')        # access denied, daily quota, key unknown/expired, IP


class KmaNotPublished(CollectionError):
    """The monthly report (방재기상월보) for that month is not published yet (result code 99)."""


def kma_monthly(operation, key, year, month, **params):
    """One call to the AWS monthly report service. Returns the first item of the body, or raises."""
    query = dict(pageNo=1, numOfRows=1000, dataType='JSON', year=f'{year:04d}', month=f'{month:02d}',
                 authKey=key, **params)
    payload = fetch(KMA_AWS_MONTHLY + operation + '?' + urlencode(query), timeout=60)
    header = payload.get('response', {}).get('header', {})
    code, message = str(header.get('resultCode')), str(header.get('resultMsg'))
    if code in KMA_FATAL:
        raise FatalError(f'KMA API Hub result {code} {message}')
    if code == '99' and '발간' in message:
        raise KmaNotPublished(f'{year:04d}-{month:02d} {message}')
    if code == '03':
        return None
    if code != '00':
        raise CollectionError(f'KMA API Hub result {code} {message}')
    items = payload['response']['body']['items']['item']
    if not isinstance(items, list) or len(items) != 1:
        raise CollectionError(f'KMA {operation}: expected one item, got {items!r:.80}')
    return items[0]


def kma_aws_daily(key, year, month, station):
    """Daily rows of one station and month. Besides days '01'..'31' the report adds 상순/중순/하순 and a
    monthly row (tm 'null'); they are kept as returned. Each row gets stn_id, stn_ko and ym."""
    item = kma_monthly('getDailyAwsData', key, year, month, station=station)
    if item is None:
        return []
    body = item.get('awsmdays') or {}
    if int(body.get('stn_id', -1)) != int(station):
        raise CollectionError(f'KMA daily: asked for station {station}, got {body.get("stn_id")}')
    rows = body.get('info') or []
    days = [row.get('tm') for row in rows if str(row.get('tm', '')).isdigit()]
    if len(days) != len(set(days)):
        raise CollectionError(f'KMA daily {year}-{month:02d} station {station}: repeated days')
    ym = f'{year:04d}-{month:02d}'
    return [dict(row, stn_id=body['stn_id'], stn_ko=body.get('stn_ko'), ym=ym) for row in rows]


def kma_aws_minute(key, first, last, timeout=25, attempts=2):
    """AWS minute observations of every station from first to last (KST datetimes, at most 10 minutes).
    The service answers text (one header line '# YYMMDDHHMI STN ...', then comma-separated rows).
    Missing values are -99.x. Returns dicts keyed by the header names; every minute must be present."""
    if (last - first).total_seconds() > 9 * 60:
        raise ValueError('the minute service returns at most 10 minutes for all stations')
    query = dict(tm1=first.strftime('%Y%m%d%H%M'), tm2=last.strftime('%Y%m%d%H%M'), stn=0, disp=1, help=0,
                 authKey=key)
    body = fetch_text(KMA_AWS_MINUTE + '?' + urlencode(query), timeout=timeout, attempts=attempts)
    columns, rows = None, []
    for line in body.splitlines():
        if line.startswith('#'):
            if columns is None and 'STN' in line:
                columns = line.lstrip('#').split()
            continue
        values = [value.strip() for value in line.split(',')]
        if not values or not values[0]:
            continue
        if columns is None:
            raise CollectionError('KMA minute: no header line')
        rows.append(dict(zip(columns, values[:len(columns)])))
    expected = set()
    moment = first
    while moment <= last:
        expected.add(moment.strftime('%Y%m%d%H%M'))
        moment += timedelta(minutes=1)
    got = {row.get('YYMMDDHHMI') for row in rows}
    if not expected <= got:
        raise CollectionError(f'KMA minute: missing minutes {sorted(expected - got)}')
    return rows


def fetch_text(url, timeout=35, attempts=3):
    """GET a text response (KMA typ01 services, EUC-KR). Same retry and fatal rules as fetch."""
    for attempt in range(attempts):
        try:
            with urlopen(url, timeout=timeout) as response:
                body = response.read()
        except HTTPError as error:
            if error.code in (401, 403, 429):
                raise FatalError(f'HTTP {error.code}') from None
            if error.code not in (502, 503, 504) or attempt == attempts - 1:
                raise CollectionError(f'HTTP {error.code}') from None
        except (URLError, TimeoutError, OSError, HTTPException) as error:
            if attempt == attempts - 1:
                raise CollectionError(type(error).__name__) from None
        else:
            return body.decode('euc-kr', 'replace')
        time.sleep(1 + attempt)
    raise CollectionError('no response')


KMA_STATION_INFO = KMA_HUB + '/typ01/url/stn_inf.php'


def kma_station_info(key, kind, moment=None, timeout=70, attempts=3):
    """Stations of one kind (AWS, SFC = ASOS, ...) that existed at `moment` (KST datetime, default now).
    Fixed-width text; the last column (법정동 주소) contains spaces, so columns are split by the header names.
    Returns dicts keyed by the header names (STN_ID, LON, LAT, ..., LAW_ID, BASIN, LAW_ADDR)."""
    query = dict(inf=kind, help=0, authKey=key)
    if moment is not None:
        query['tm'] = moment.strftime('%Y%m%d%H%M')
    # The KMA API Hub has answered 30-50 seconds late (or 504) at times since 2026-12-05; wait longer than fetch's default.
    body = fetch_text(KMA_STATION_INFO + '?' + urlencode(query), timeout=timeout, attempts=attempts)
    columns, rows = None, []
    for line in body.splitlines():
        if line.startswith('#'):
            names = line.lstrip('#').split()
            if columns is None and names[:1] == ['STN'] and 'LAW_ADDR' in names:
                columns = ['STN_ID'] + names[1:]
            continue
        if not line.strip():
            continue
        if columns is None:
            raise CollectionError('KMA station info: no header line')
        # numbers before STN_KO are space separated; STN_KO and STN_EN are 20 bytes each (EUC-KR) and may contain
        # spaces ('한강 *'); then FCT_ID, LAW_ID, BASIN and the address (with spaces) to the end of the line.
        lead = columns.index('STN_KO')
        head = line.split(None, lead)
        if len(head) <= lead:
            raise CollectionError(f'KMA station info: short row {line[:60]!r}')
        rest = head[lead].encode('euc-kr', 'replace')      # the widths are bytes of the EUC-KR original
        names = [rest[:20].decode('euc-kr', 'replace').strip(), rest[21:41].decode('euc-kr', 'replace').strip()]
        tail = rest[41:].decode('euc-kr', 'replace').split(None, 3)
        if len(tail) < 3:
            raise CollectionError(f'KMA station info: short row {line[:60]!r}')
        tail += [''] * (4 - len(tail))
        values = head[:lead] + names + [value.strip() for value in tail]
        rows.append(dict(zip(columns, values)))
    if not rows:
        raise CollectionError(f'KMA station info {kind}: no stations')
    return rows


# KBO 공식 사이트의 웹 요청(KBO 이용 승인 2026-12). 키가 없고, 요청 사이에 KBO_PAUSE초 쉰다.
KBO = 'https://www.koreabaseball.com'
KBO_HEADERS = {'User-Agent': 'Mozilla/5.0 (gongcha-edu-project)', 'X-Requested-With': 'XMLHttpRequest'}
KBO_PAUSE = 2


def kbo_post(endpoint, referer, **form):
    time.sleep(KBO_PAUSE)
    request = Request(KBO + endpoint, data=urlencode(form).encode(), headers=dict(KBO_HEADERS, Referer=KBO + referer))
    return fetch(request, timeout=40)


def kbo_schedule(season, category):
    """일정 화면의 경기 목록. category: '0,9,6'(정규시즌) 또는 '3,4,5,7'(포스트시즌). 응답의 rows(행 원본)."""
    payload = kbo_post('/ws/Schedule.asmx/GetScheduleList', '/Schedule/Schedule.aspx',
                       leId=1, srIdList=category, seasonId=season, gameMonth='', teamId='')
    if not isinstance(payload, dict) or 'rows' not in payload:
        raise CollectionError(f'KBO schedule {season} {category}: no rows field')
    return payload['rows']


def kbo_scoreboard(season, sr_id, game_id):
    """경기 하나의 스코어보드 응답 원본. 경기 구분(srId)이 틀리면 KBO가 code 200을 돌려주므로 None."""
    payload = kbo_post('/ws/Schedule.asmx/GetScoreBoardScroll', '/Schedule/GameCenter/Main.aspx',
                       leId=1, srId=sr_id, seasonId=season, gameId=game_id)
    if isinstance(payload, dict) and payload.get('code') == '100' and payload.get('G_ID') == game_id:
        return payload
    return None
