"""OpenAPI helpers shared by the Gongcha collectors (Glue batch now, Lambda realtime later).

Ported from 데이터검증/scripts/collect_project_history.py, which collected the full 2015~2026 history
that was loaded into S3. Standard library only, Python 3.9 compatible (AWS Glue Python Shell).
"""

from http.client import HTTPException
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen

SEOUL = 'http://openapi.seoul.go.kr:8088'
ASOS = 'https://apis.data.go.kr/1360000/AsosHourlyInfoService/getWthrDataList'
ULTRA_NOWCAST = 'https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst'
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


def asos_rows(key, first, last, station='108'):
    """Hourly ASOS observations of one station between two dates (inclusive), page by page."""
    params = dict(serviceKey=unquote(key), numOfRows=999, pageNo=1, dataType='JSON',
                  dataCd='ASOS', dateCd='HR', stnIds=station, startDt=first.strftime('%Y%m%d'),
                  endDt=last.strftime('%Y%m%d'), startHh='00', endHh='23')
    received = 0
    previous_time = None
    while True:
        total, rows = response_rows(fetch(ASOS + '?' + urlencode(params)))
        for row in rows:
            timestamp = row['tm']
            if str(row['stnId']) != station or not str(first) <= timestamp[:10] <= str(last):
                raise CollectionError('ASOS response disagrees with requested station or dates')
            if previous_time and timestamp <= previous_time:
                raise CollectionError('ASOS timestamp repeated or unordered')
            previous_time = timestamp
            yield row
        received += len(rows)
        if received == total:
            return
        if received > total or not rows:
            raise CollectionError(f'ASOS received {received}; expected {total}')
        params['pageNo'] += 1


def citydata(key, place):
    """One place of Seoul real-time City Data (JSON). Raises if the place is not returned."""
    payload = fetch(f'{SEOUL}/{quote(key, safe="")}/json/citydata/1/5/{quote(place, safe="")}', timeout=20)
    code = (payload.get('RESULT') or {}).get('RESULT.CODE') or (payload.get('RESULT') or {}).get('CODE')
    if code in SEOUL_FATAL:
        raise FatalError(f'Seoul OpenAPI result {code}')
    data = payload.get('CITYDATA')
    if code != 'INFO-000' or not isinstance(data, dict) or data.get('AREA_NM') != place:
        raise CollectionError(f'City Data for {place} is not available ({code})')
    return data


def nowcast_rows(key, base_time, grids):
    """KMA ultra-short-term nowcast (observed) for every (nx, ny) grid at one base hour (KST datetime)."""
    params = dict(serviceKey=unquote(key), pageNo=1, numOfRows=100, dataType='JSON',
                  base_date=base_time.strftime('%Y%m%d'), base_time=base_time.strftime('%H%M'))
    for nx, ny in grids:
        total, rows = response_rows(fetch(ULTRA_NOWCAST + '?' + urlencode(dict(params, nx=nx, ny=ny))))
        categories = {row['category'] for row in rows}
        if not rows or len(rows) != total or len(categories) != total:
            raise CollectionError(f'incomplete nowcast at ({nx}, {ny})')
        for row in rows:
            if ((int(row['nx']), int(row['ny'])) != (nx, ny) or str(row['baseDate']) != params['base_date']
                    or str(row['baseTime']).zfill(4) != params['base_time']):
                raise CollectionError(f'nowcast disagrees with the requested grid or time at ({nx}, {ny})')
            yield row
