"""공차 따릉이 운영지원 Quick 대시보드를 만든다 (데이터 세트, 새로고침 일정, 분석, 대시보드).

사용법 (dev 폴더에서, AWS 자격 증명은 jmlee-user):
  python infra/quick/build_dashboard.py datasets   # 데이터 세트 만들기·고치기 (SQL은 infra/quick/sql/)
  python infra/quick/build_dashboard.py schedules  # SPICE 새로고침 일정 (매일 05:00 KST, 전체 새로고침)
  python infra/quick/build_dashboard.py ingest     # SPICE 지금 한 번 새로고침
  python infra/quick/build_dashboard.py analysis   # 분석 만들기·고치기
  python infra/quick/build_dashboard.py dashboard  # 대시보드 만들기·고치기 + 새 버전 게시
  python infra/quick/build_dashboard.py all        # 위 순서대로 전부

시트 3개: 재배치(골드 그래프 3개만, 웹이 매개변수로 대여소·조건을 넘김), 폐쇄 검토(그래프 5개, 웹이 고른 대여소·대안을 넘김), 이용패턴.
웹은 임베딩 SDK로 시트를 바꾸고 매개변수(rel*, cls*, pat*)를 넘긴다. 데이터 세트 11개는 모두 SPICE다(12-21부터).
"""
import json
import os
import subprocess
import sys
import time

A = subprocess.run(['aws', 'sts', 'get-caller-identity', '--query', 'Account', '--output', 'text'],
                   check=True, capture_output=True, text=True).stdout.strip()
R = 'ap-northeast-2'
U = f'arn:aws:quicksight:{R}:{A}:user/default/jmlee-user'
DSRC = f'arn:aws:quicksight:{R}:{A}:datasource/gongcha-dev-athena'
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get('QUICK_OUT', os.path.join(HERE, 'out'))
DASH_ID = 'gongcha-ops-dashboard'
DASH_NAME = '따릉이 운영지원'

# 팀 색 (메모리 gongcha-team-colors)
BIKE, METRO, BUS, TEMP, RAIN = '#55B649', '#794698', '#D94343', '#E79A4B', '#75B9D6'
RED, GRAY, INK, INK2 = '#D94343', '#B4B8C0', '#18181B', '#6B7280'

S, I, D, T = 'STRING', 'INTEGER', 'DECIMAL', 'DATETIME'

# ---------------------------------------------------------------- 데이터 세트
# key: (이름, SQL 파일, 가져오기 방식, 열, 위경도 열)
DATASETS = {
    # 폐쇄 검토 2개: 후보·선택한 대여소·대안은 웹(/api/closure)이 정해 매개변수로 넘긴다 (12-21 직접 조회 → SPICE)
    'closure': ('폐쇄 검토 대여소와 이웃 (월별)', 'closure_station.sql', 'SPICE', [
        ('station_id', S), ('nb_id', S), ('is_self', I), ('nb_label', S), ('nb_rack', I), ('dist_m', D), ('walk_min', D),
        ('ym_n', I), ('od', I), ('rc', I), ('tc', I), ('soh', I), ('zh', I), ('bs', I),
        ('a3_obs', I), ('a3_bikes', I), ('a3_rent', I), ('a3_le0', I), ('a3_le2', I), ('a3_le5', I),
        ('a5_obs', I), ('a5_bikes', I), ('a5_rent', I), ('a5_le0', I), ('a5_le2', I), ('a5_le5', I)], None),
    'clssel': ('폐쇄 검토 선택한 대여소 그래프', 'closure_sel.sql', 'SPICE', [
        ('part', S), ('station_id', S), ('month_start', T), ('ym_n', I), ('hour', I), ('use_cnt', I), ('od', I),
        ('a_use', I), ('a_od', I)], None),
    'slot': ('재배치 비슷한 날 시간대', 'relocation_slot.sql', 'SPICE', [
        ('station_id', S), ('day_type', S), ('hour', I), ('rain_label', S), ('temp_band', S), ('day_count', I),
        ('use_count', I), ('stock_obs_count', I), ('stock_zero_count', I), ('metro_avg_300', D),
        ('metro_avg_500', D), ('metro_avg_1000', D)], None),
    'week': ('재배치 지난 일주일 재고', 'relocation_week.sql', 'SPICE', [
        ('station_id', S), ('obs_date', T), ('hour', I), ('bikes', I), ('is_zero', I), ('day_label', S)], None),
    'station': ('대여소 기본 정보', 'station.sql', 'SPICE', [
        ('station_id', S), ('station_name', S), ('gu_name', S), ('dong_name', S), ('rack_count', I),
        ('nearest_metro_name', S), ('nearest_metro_m', D), ('metro_names_300', S), ('metro_names_500', S),
        ('metro_names_1000', S)], None),
    'month': ('대여소 월 이용', 'month.sql', 'SPICE', [
        ('station_id', S), ('month_start', T), ('ym', S), ('months_back', I), ('operating_days', I),
        ('use_count', I), ('gu_name', S), ('dong_name', S), ('dong_label', S), ('dong_lat', D), ('dong_lon', D),
        ('days_12', I), ('days_all', I)], ('dong_lat', 'dong_lon')),
    'dist': ('역·정류소 거리 구간별 이용', 'distance_bin.sql', 'SPICE', [
        ('station_id', S), ('months_back', I), ('ym', S), ('dong_label', S), ('kind', S), ('bin_no', I), ('bin_label', S),
        ('operating_days', I), ('use_count', I)], None),
    'trip': ('사용시간·이동거리 분포', 'trip.sql', 'SPICE', [
        ('months_back', I), ('ym', S), ('dong_label', S), ('metric', S), ('bin_no', I), ('bin_label', S),
        ('trip_count', I), ('value_sum', D)], None),
    'transit': ('따릉이·버스·지하철 시간대', 'transit.sql', 'SPICE', [
        ('months_back', I), ('ym', S), ('dong_label', S), ('hour', I), ('kind', S), ('cnt', I)], None),
    'weather': ('기온·강수와 이용', 'weather.sql', 'SPICE', [
        ('month_start', T), ('months_back', I), ('ym', S), ('dong_label', S), ('day_count', I), ('use_count', I),
        ('ta_avg', D), ('rain_mm', D), ('seoul_ta_avg', D), ('seoul_rain_mm', D), ('d_ar', D), ('d_br', D),
        ('d_r', D), ('s_ar', D), ('s_br', D), ('s_r', D)], None),
    'log': ('분석 자료 기간', 'build_log.sql', 'SPICE', [
        ('stock_to', S), ('slot_to', S), ('rent_to', S), ('weather_to', S), ('transit_to', S)], None),
}
DS_ACTS = ['quicksight:DescribeDataSet', 'quicksight:DescribeDataSetPermissions', 'quicksight:PassDataSet',
           'quicksight:DescribeIngestion', 'quicksight:ListIngestions', 'quicksight:UpdateDataSet',
           'quicksight:DeleteDataSet', 'quicksight:CreateIngestion', 'quicksight:CancelIngestion',
           'quicksight:UpdateDataSetPermissions']
AN_ACTS = ['quicksight:RestoreAnalysis', 'quicksight:UpdateAnalysisPermissions', 'quicksight:DeleteAnalysis',
           'quicksight:DescribeAnalysisPermissions', 'quicksight:QueryAnalysis', 'quicksight:DescribeAnalysis',
           'quicksight:UpdateAnalysis']
DB_ACTS = ['quicksight:DescribeDashboard', 'quicksight:ListDashboardVersions',
           'quicksight:UpdateDashboardPermissions', 'quicksight:QueryDashboard', 'quicksight:UpdateDashboard',
           'quicksight:DeleteDashboard', 'quicksight:DescribeDashboardPermissions',
           'quicksight:UpdateDashboardPublishedVersion']


DATASET_TYPES = {(k, c): t for k, v in DATASETS.items() for c, t in v[3]}


def ds_id(k):
    return f'gongcha-dash-{k}'


def ds_arn(k):
    return f'arn:aws:quicksight:{R}:{A}:dataset/{ds_id(k)}'


def aws(cmd, body, ok_exists=False):
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f'{cmd}-{body.get("DataSetId") or body.get("AnalysisId") or body.get("DashboardId")}.json')
    with open(path, 'w') as f:
        json.dump(body, f, ensure_ascii=False, indent=1)
    p = subprocess.run(['aws', 'quicksight', cmd, '--region', R, '--cli-input-json', f'file://{path}',
                        '--output', 'json'], capture_output=True, text=True)
    if p.returncode != 0:
        if ok_exists and ('ResourceExistsException' in p.stderr or 'already exists' in p.stderr):
            return None
        raise SystemExit(f'{cmd} 실패: {p.stderr.strip()[-3000:]}')
    return json.loads(p.stdout) if p.stdout.strip() else {}


def sql_text(fname):
    """'-- @include 파일' 줄은 그 파일 내용으로 바꾼다."""
    out = []
    with open(os.path.join(HERE, 'sql', fname)) as f:
        for line in f:
            if line.startswith('-- @include '):
                out.append(sql_text(line.split()[2]).rstrip('\n') + '\n')
            else:
                out.append(line)
    return ''.join(out)


def dataset_body(k):
    name, fname, mode, cols, geo = DATASETS[k]
    body = {
        'AwsAccountId': A, 'DataSetId': ds_id(k), 'Name': f'대시보드 · {name}', 'ImportMode': mode,
        'PhysicalTableMap': {'p': {'CustomSql': {'DataSourceArn': DSRC, 'Name': k, 'SqlQuery': sql_text(fname),
                                                 'Columns': [{'Name': c, 'Type': t} for c, t in cols]}}},
        'LogicalTableMap': {'l': {'Alias': k, 'Source': {'PhysicalTableId': 'p'}}},
    }
    if geo:
        body['LogicalTableMap']['l']['DataTransforms'] = [
            {'TagColumnOperation': {'ColumnName': geo[0], 'Tags': [{'ColumnGeographicRole': 'LATITUDE'}]}},
            {'TagColumnOperation': {'ColumnName': geo[1], 'Tags': [{'ColumnGeographicRole': 'LONGITUDE'}]}}]
    return body


def build_datasets(keys):
    for k in keys:
        body = dataset_body(k)
        r = aws('create-data-set', {**body, 'Permissions': [{'Principal': U, 'Actions': DS_ACTS}]}, ok_exists=True)
        if r is None:
            r = aws('update-data-set', body)
            print(k, 'updated', r.get('IngestionId', ''))
        else:
            print(k, 'created', r.get('IngestionId', ''))


def spice_keys():
    return [k for k, v in DATASETS.items() if v[2] == 'SPICE']


def build_schedules():
    for k in spice_keys():
        body = {'AwsAccountId': A, 'DataSetId': ds_id(k), 'Schedule': {
            'ScheduleId': 'daily-0500-kst', 'RefreshType': 'FULL_REFRESH',
            'ScheduleFrequency': {'Interval': 'DAILY', 'TimeOfTheDay': '05:00', 'Timezone': 'Asia/Seoul'}}}
        r = aws('create-refresh-schedule', body, ok_exists=True)
        if r is None:
            aws('update-refresh-schedule', body)
            print(k, 'schedule updated')
        else:
            print(k, 'schedule created')


def ingest():
    for k in spice_keys():
        iid = f'manual-{time.strftime("%Y%m%dT%H%M%S")}'
        aws('create-ingestion', {'AwsAccountId': A, 'DataSetId': ds_id(k), 'IngestionId': iid,
                                 'IngestionType': 'FULL_REFRESH'})
        print(k, iid)


# ---------------------------------------------------------------- 정의 도우미
def col(ds, c):
    return {'DataSetIdentifier': ds, 'ColumnName': c}


def cat(fid, ds, c):
    return {'CategoricalDimensionField': {'FieldId': fid, 'Column': col(ds, c)}}


def num_dim(fid, ds, c):
    return {'NumericalDimensionField': {'FieldId': fid, 'Column': col(ds, c)}}


def date_dim(fid, ds, c):
    return {'DateDimensionField': {'FieldId': fid, 'Column': col(ds, c), 'DateGranularity': 'MONTH',
                                   'FormatConfiguration': {'DateTimeFormat': 'YYYY-MM'}}}


def nfmt(dec, suffix=None, sep=True, scale='NONE', null='–'):
    """scale: 'NONE'(그대로, 천 단위 쉼표). 'AUTO'는 축이 K·M 영문 단위로 줄여서 쓰지 않는다. null: 빈 값에 보일 글자."""
    f = {'DecimalPlacesConfiguration': {'DecimalPlaces': dec}, 'NullValueFormatConfiguration': {'NullString': null}, 'NumberScale': scale,
         'SeparatorConfiguration': {'ThousandsSeparator': {'Symbol': 'COMMA', 'Visibility': 'VISIBLE' if sep else 'HIDDEN'}}}
    if suffix:
        f['Suffix'] = suffix
    return {'FormatConfiguration': {'NumberDisplayFormatConfiguration': f}}


def meas(fid, ds, c, agg='SUM', fmt=None):
    m = {'FieldId': fid, 'Column': col(ds, c), 'AggregationFunction': {'SimpleNumericalAggregation': agg}}
    if fmt:
        m['FormatConfiguration'] = fmt
    return {'NumericalMeasureField': m}


def cmeas(fid, ds, c, fmt=None):
    """집계식 계산 필드를 측정값으로 쓴다 (집계 함수는 식 안에 있어 따로 정하지 않음)."""
    m = {'FieldId': fid, 'Column': col(ds, c)}
    if fmt:
        m['FormatConfiguration'] = fmt
    return {'NumericalMeasureField': m}


def count_meas(fid, ds, c):
    return {'CategoricalMeasureField': {'FieldId': fid, 'Column': col(ds, c), 'AggregationFunction': 'DISTINCT_COUNT'}}


def title(t, sub=None):
    o = {'Title': {'Visibility': 'VISIBLE', 'FormatText': {'PlainText': t}}}
    o['Subtitle'] = {'Visibility': 'VISIBLE', 'FormatText': {'PlainText': sub}} if sub else {'Visibility': 'HIDDEN'}
    return o


def palette_by_value(fid, m):
    return {'ColorMap': [{'Element': {'FieldId': fid, 'FieldValue': k}, 'Color': v} for k, v in m.items()]}


def palette_by_field(m):
    """측정값 여러 개의 색: FieldValue에 그 열(계산 필드) 이름을 넣어야 화면에 먹는다."""
    return {'ColorMap': [{'Element': {'FieldId': fid, 'FieldValue': c}, 'Color': v} for fid, (c, v) in m.items()]}


def legend(vis='VISIBLE'):
    return {'Visibility': vis, 'Position': 'TOP', 'Title': {'Visibility': 'HIDDEN'}}


def axis_label(fid, ds, c, text):
    return {'AxisLabelOptions': [{'CustomLabel': text, 'ApplyTo': {'FieldId': fid, 'Column': col(ds, c)}}]}


def yaxis_label(text):
    """선 그래프 세로축 이름은 숨긴다. 측정값이 여러 개면 이름 지정이 먹지 않고 '(Custom)'이 붙어서, 단위는 범례(계산 필드 이름)에 둔다."""
    return {'Visibility': 'HIDDEN'}


def no_scroll():
    return {'ScrollbarOptions': {'Visibility': 'HIDDEN'}}


def ufield(fid, ds, c, label, fmt=None, width=None, hidden=False):
    f = {'FieldId': fid, 'Column': col(ds, c)}
    if fmt:
        f['FormatConfiguration'] = {'NumberFormatConfiguration': fmt}
    elif DATASET_TYPES.get((ds, c)) == S:
        # 문자열 빈 값은 'null' 대신 '–'
        f['FormatConfiguration'] = {'StringFormatConfiguration': {'NullValueFormatConfiguration': {'NullString': '–'}}}
    opt = {'FieldId': fid, 'CustomLabel': label}
    if width:
        opt['Width'] = width
    if hidden:
        opt['Visibility'] = 'HIDDEN'
    return {'UnaggregatedField': f}, opt


def utable(vid, t, sub, ds, fields, sort=None, actions=None, cond=None, big=False, header_h=32):
    wells, opts = zip(*fields)
    v = {'VisualId': vid, **title(t, sub), 'ChartConfiguration': {
        'FieldWells': {'TableUnaggregatedFieldWells': {'Values': [w['UnaggregatedField'] for w in wells]}},
        'FieldOptions': {'SelectedFieldOptions': list(opts)},
        'TableOptions': {'HeaderStyle': {'TextWrap': 'WRAP', 'Height': header_h}},
        'PaginatedReportOptions': {'VerticalOverflowVisibility': 'HIDDEN', 'OverflowColumnHeaderVisibility': 'HIDDEN'}}}
    if sort:
        v['ChartConfiguration']['SortConfiguration'] = {'RowSort': [{'FieldSort': {'FieldId': f, 'Direction': d}} for f, d in sort]}
    if actions:
        v['Actions'] = actions
    if cond:
        v['ConditionalFormatting'] = cond
    if big:
        v['ChartConfiguration']['TableOptions']['CellStyle'] = {
            'FontConfiguration': {'FontSize': {'Relative': 'LARGE'}, 'FontWeight': {'Name': 'BOLD'}}, 'Height': 44}
    return {'TableVisual': v}


def afield(fid, ds, c, label, fmt=None, width=None, agg=None):
    """집계 표의 값 열. agg가 없으면 집계식 계산 필드(cmeas), 있으면 열을 그 함수로 집계(meas)."""
    m = meas(fid, ds, c, agg, fmt) if agg else cmeas(fid, ds, c, fmt)
    opt = {'FieldId': fid, 'CustomLabel': label}
    if width:
        opt['Width'] = width
    return m, opt


def atable(vid, t, sub, values, group=None, sort=None, big=False, header_h=32):
    """집계 표 (utable과 같은 모양). group: [(필드 id, 데이터 세트, 열, 이름, 폭, 숨김)], 없으면 합계 한 줄."""
    groups, gopts = [], []
    for fid, ds, c, label, width, hidden in group or []:
        groups.append({'CategoricalDimensionField': {'FieldId': fid, 'Column': col(ds, c)}})
        o = {'FieldId': fid, 'CustomLabel': label}
        if width:
            o['Width'] = width
        if hidden:
            o['Visibility'] = 'HIDDEN'
        gopts.append(o)
    wells, opts = zip(*values)
    v = {'VisualId': vid, **title(t, sub), 'ChartConfiguration': {
        'FieldWells': {'TableAggregatedFieldWells': {'GroupBy': groups, 'Values': list(wells)}},
        'FieldOptions': {'SelectedFieldOptions': gopts + list(opts)},
        'TableOptions': {'HeaderStyle': {'TextWrap': 'WRAP', 'Height': header_h}},
        'PaginatedReportOptions': {'VerticalOverflowVisibility': 'HIDDEN', 'OverflowColumnHeaderVisibility': 'HIDDEN'}}}
    if sort:
        v['ChartConfiguration']['SortConfiguration'] = {'RowSort': [{'FieldSort': {'FieldId': f, 'Direction': d}} for f, d in sort]}
    if big:
        v['ChartConfiguration']['TableOptions']['CellStyle'] = {
            'FontConfiguration': {'FontSize': {'Relative': 'LARGE'}, 'FontWeight': {'Name': 'BOLD'}}, 'Height': 44}
    return {'TableVisual': v}


def kpi(vid, t, value, sub=None, color=None, size='LARGE'):
    font = {'FontSize': {'Relative': size}}
    if color:
        font['FontColor'] = color
    return {'KPIVisual': {'VisualId': vid, **title(t, sub), 'ChartConfiguration': {
        'FieldWells': {'Values': [value]},
        'KPIOptions': {'PrimaryValueFontConfiguration': font}}}}


def flt_param(fid, ds, c, param):
    return {'CategoryFilter': {'FilterId': fid, 'Column': col(ds, c), 'Configuration': {
        'CustomFilterConfiguration': {'MatchOperator': 'EQUALS', 'ParameterName': param, 'NullOption': 'NON_NULLS_ONLY'}}}}


def flt_eq_num(fid, ds, c, value):
    return {'NumericEqualityFilter': {'FilterId': fid, 'Column': col(ds, c), 'Value': value, 'MatchOperator': 'EQUALS',
                                      'NullOption': 'NON_NULLS_ONLY'}}


def flt_in(fid, ds, c, values):
    return {'CategoryFilter': {'FilterId': fid, 'Column': col(ds, c), 'Configuration': {
        'FilterListConfiguration': {'MatchOperator': 'CONTAINS', 'CategoryValues': values, 'NullOption': 'NON_NULLS_ONLY'}}}}


def fgroup(gid, filters, sheet, visuals=None):
    scope = {'SheetId': sheet, 'Scope': 'SELECTED_VISUALS' if visuals else 'ALL_VISUALS'}
    if visuals:
        scope['VisualIds'] = visuals
    return {'FilterGroupId': gid, 'CrossDataset': 'SINGLE_DATASET', 'Status': 'ENABLED', 'Filters': filters,
            'ScopeConfiguration': {'SelectedSheets': {'SheetVisualScopingConfigurations': [scope]}}}


def tb(i, html):
    return {'SheetTextBoxId': i, 'Content': f'<text-box>{html}</text-box>'}


def blk(s, size='14px', color=INK, b=False):
    s = f'<b>{s}</b>' if b else s
    return f'<block align="left"><inline font-size="{size}" color="{color}">{s}</inline></block>'


def grid(rows, width='1600px'):
    """rows: [(높이, [(요소 id, 종류, 칸 수), ...]), ...] 36칸 격자."""
    els, r = [], 0
    for h, items in rows:
        c = 0
        for eid, etype, span in items:
            els.append({'ElementId': eid, 'ElementType': etype, 'ColumnIndex': c, 'ColumnSpan': span,
                        'RowIndex': r, 'RowSpan': h})
            c += span
        r += h
    return [{'Configuration': {'GridLayout': {'Elements': els, 'CanvasSizeOptions': {
        'ScreenCanvasSizeOptions': {'ResizeOption': 'FIXED', 'OptimizedViewPortWidth': width}}}}}]


def dropdown(cid, t, param, values=None, link=None, multi=False, cascade=None):
    """cascade: (기준 고르기 id, 이 목록 데이터 세트에서 그 값과 맞출 열) → 기준에서 고른 값에 해당하는 항목만 보인다."""
    sv = {'Values': values} if values is not None else {'LinkToDataSetColumn': link}
    d = {'ParameterControlId': cid, 'Title': t, 'SourceParameterName': param,
         'Type': 'MULTI_SELECT' if multi else 'SINGLE_SELECT', 'SelectableValues': sv,
         'DisplayOptions': {'SelectAllOptions': {'Visibility': 'HIDDEN'}, 'TitleOptions': {'Visibility': 'VISIBLE'}}}
    if cascade:
        d['CascadingControlConfiguration'] = {'SourceControls': [{'SourceSheetControlId': cascade[0], 'ColumnToMatch': cascade[1]}]}
    return {'Dropdown': d}


def textfield(cid, t, param):
    return {'TextField': {'ParameterControlId': cid, 'Title': t, 'SourceParameterName': param}}


def sparam(name, default, multi=False):
    p = {'ParameterValueType': 'MULTI_VALUED' if multi else 'SINGLE_VALUED', 'Name': name,
         'DefaultValues': {'StaticValues': default if multi else [default]}}
    return {'StringParameterDeclaration': p}


def iparam(name, default):
    return {'IntegerParameterDeclaration': {'ParameterValueType': 'SINGLE_VALUED', 'Name': name,
                                            'DefaultValues': {'StaticValues': [default]}}}


def dparam(name, default):
    return {'DecimalParameterDeclaration': {'ParameterValueType': 'SINGLE_VALUED', 'Name': name,
                                            'DefaultValues': {'StaticValues': [default]}}}


# ---------------------------------------------------------------- 정의
def definition():
    with open(os.path.join(HERE, 'dong_labels.txt')) as f:
        dongs = [l.strip() for l in f if l.strip()]

    params = [
        # 재배치 (웹이 넘김)
        sparam('relStation', 'ST-1197'), sparam('relDayType', '평일'), sparam('relRain', '비 안 옴'),
        sparam('relBands', ['5℃ 미만'], multi=True), iparam('relMetroDist', 500), iparam('relHour', 8),
        # 폐쇄 검토: 웹이 /api/closure 응답으로 정한 값 (선택한 대여소, 대안 목록, 실제 기간, 0대 비율 전체 중앙값)
        # 대여소·대안 기본값 '-'는 없는 ID라 웹이 값을 넘기기 전에는 아무것도 보이지 않는다
        sparam('clsStation', '-'), sparam('clsAlts', ['-'], multi=True), sparam('clsFrom', '2025-12'),
        sparam('clsTo', '2026-11'), iparam('clsRadius', 300), iparam('clsK', 2), dparam('clsZeroMed', 0),
        # 이용패턴
        sparam('patPeriod', '전체'), sparam('patFrom', '2025-12'), sparam('patTo', '2026-11'),
        sparam('patScope', '서울 전체'), sparam('patGu', '강남구'), sparam('patDong', '강남구 역삼1동'),
        sparam('patDist', '사용시간'), sparam('patWeather', '따릉이 – 기온'),
    ]

    # 기간: 최근 12개월 · 전체 · 직접 고름(시작~끝 달). 지역: 서울 전체 또는 고른 행정동
    period = ("ifelse(${patPeriod} = '전체', 1, ${patPeriod} = '최근 12개월', ifelse({months_back} < 12, 1, 0), "
              "ifelse(parseInt(replace({ym}, '-', '')) >= parseInt(replace(${patFrom}, '-', '')) AND "
              "parseInt(replace({ym}, '-', '')) <= parseInt(replace(${patTo}, '-', '')), 1, 0))")
    keep = "ifelse({pat_period} = 1 AND (${patScope} = '서울 전체' OR {dong_label} = ${patDong}), 1, 0)"
    days = ("ifelse(${patPeriod} = '전체', min({days_all}), ${patPeriod} = '최근 12개월', min({days_12}), "
            "dateDiff(parseDate(concat(${patFrom}, '-01'), 'yyyy-MM-dd'), addDateTime(1, 'MM', parseDate(concat(${patTo}, '-01'), 'yyyy-MM-dd')), 'DD'))")

    def median(metric, nbins, width):
        # 구간 건수로 어림한 중앙값: 누적 건수가 절반을 넘는 구간 안에서 직선으로 나눈다 (마지막 열린 구간은 시작값)
        tot = f"sum(ifelse({{metric}} = '{metric}', {{trip_count}}, 0))"
        cum = lambda k: f"sum(ifelse({{metric}} = '{metric}' AND {{bin_no}} <= {k}, {{trip_count}}, 0))"
        cnt = lambda k: f"sum(ifelse({{metric}} = '{metric}' AND {{bin_no}} = {k}, {{trip_count}}, 0))"
        parts = []
        for k in range(nbins - 1):
            before = cum(k - 1) if k else '0'
            parts.append(f"{cum(k)} >= {tot} / 2, {k * width} + ({tot} / 2 - {before}) / {cnt(k)} * {width}")
        return f"ifelse({tot} > 0, ifelse({', '.join(parts)}, {(nbins - 1) * width}), NULL)"
    # 폐쇄 검토 고른 기간: 'YYYY-MM' 매개변수를 SQL의 ym_n(YYYYMM 정수)과 비교한다
    ym_from, ym_to = "parseInt(replace(${clsFrom}, '-', ''))", "parseInt(replace(${clsTo}, '-', ''))"
    in_range = f'{{ym_n}} >= {ym_from} AND {{ym_n}} <= {ym_to}'
    calc = [
        # 재배치
        ('slot', 'rel_use', 'ifelse(sum({day_count}) >= 5, sum({use_count}) / sum({day_count}), NULL)'),
        ('slot', 'rel_now', 'ifelse(sum({day_count}) >= 5 AND min({hour}) = ${relHour}, sum({use_count}) / sum({day_count}), NULL)'),
        ('slot', 'rel_metro_row', 'ifelse(${relMetroDist} = 300, {metro_avg_300}, ${relMetroDist} = 500, {metro_avg_500}, {metro_avg_1000})'),
        # 반경 안에 역이 없으면 rel_metro_row가 이미 NULL이다. 역이 있는 시간의 0명은 그대로 0
        ('slot', 'rel_metro', 'ifelse(sum({day_count}) >= 5, max({rel_metro_row}), NULL)'),
        ('slot', 'rel_zero', 'ifelse(sum({day_count}) >= 5 AND sum({stock_obs_count}) > 0, sum({stock_zero_count}) / sum({stock_obs_count}) * 100, NULL)'),
        ('slot', 'rel_mark', "ifelse({hour} = ${relHour} OR {hour} = mod(${relHour} + 1, 24), '순위 계산 시각', '그 외 시각')"),
        ('station', 'rel_metro_names', "coalesce(ifelse(${relMetroDist} = 300, {metro_names_300}, ${relMetroDist} = 500, {metro_names_500}, {metro_names_1000}), '역 없음')"),
        # 폐쇄 검토 (SPICE 월별 줄을 고른 기간·반경으로 모아 closure_base.sql과 같은 식으로 나눈다)
        ('closure', 'cls_in', f"ifelse(isNull({{ym_n}}), 1, {in_range}, 1, 0)"),
        ('closure', 'cls_a_obs', 'ifelse(${clsRadius} = 300, {a3_obs}, {a5_obs})'),
        ('closure', 'cls_a_bikes', 'ifelse(${clsRadius} = 300, {a3_bikes}, {a5_bikes})'),
        ('closure', 'cls_a_rent', 'ifelse(${clsRadius} = 300, {a3_rent}, {a5_rent})'),
        ('closure', 'cls_a_lek', 'ifelse(${clsRadius} = 300, ifelse(${clsK} = 0, {a3_le0}, ${clsK} = 2, {a3_le2}, {a3_le5}), '
                                 'ifelse(${clsK} = 0, {a5_le0}, ${clsK} = 2, {a5_le2}, {a5_le5}))'),
        ('closure', 'cls_alt_bikes', 'ifelse(sum({cls_a_obs}) > 0, sum({cls_a_bikes}) / sum({cls_a_obs}), NULL)'),
        ('closure', 'cls_le_k', 'ifelse(sum({cls_a_rent}) > 0, 100 * sum({cls_a_lek}) / sum({cls_a_rent}), NULL)'),
        ('closure', 'cls_use_day', 'ifelse(sum({od}) > 0, (sum({rc}) + sum({tc})) / sum({od}), NULL)'),
        ('closure', 'cls_rent_day', 'ifelse(sum({od}) > 0, sum({rc}) / sum({od}), NULL)'),
        ('closure', 'cls_zero_pct', 'ifelse(sum({od}) > 0 AND sum({soh}) > 0, 100 * sum({zh}) / sum({soh}), NULL)'),
        ('closure', 'cls_bikes_avg', 'ifelse(sum({od}) > 0 AND sum({soh}) > 0, sum({bs}) / sum({soh}), NULL)'),
        ('closure', 'cls_obs_pct', 'ifelse(sum({od}) > 0 AND sum({soh}) > 0, 100 * sum({soh}) / (sum({od}) * 24), NULL)'),
        ('closure', 'cls_zero_med', '${clsZeroMed}'),
        # 선택한 대여소 그래프: 추이는 전체 달, 24시간은 고른 기간 (closure_sel.sql 머리말)
        ('clssel', 'cls_hin', f'ifelse({in_range}, 1, 0)'),
        ('clssel', 'cls_sel_use', 'ifelse(sum({od}) > 0, sum({use_cnt}) / sum({od}), NULL)'),
        ('clssel', 'cls_all_use', 'ifelse(max({a_od}) > 0, max({a_use}) / max({a_od}), NULL)'),
        ('clssel', 'cls_sel_in', f"ifelse(sum({{od}}) > 0 AND min({{ym_n}}) >= {ym_from} AND max({{ym_n}}) <= {ym_to}, "
                                 "sum({use_cnt}) / sum({od}), NULL)"),
        ('clssel', 'cls_hour_use', 'ifelse(sum({od}) > 0, sum({use_cnt}) / sum({od}), NULL)'),
        # 이용패턴
        ('month', 'pat_period', period), ('month', 'pat_keep', keep),
        ('month', 'pat_month_avg', 'sum({use_count}) / distinct_count({ym})'),
        ('month', 'pat_month_man', 'sum({use_count}) / 10000'), ('trip', 'pat_trip_man', 'sum({trip_count}) / 10000'),
        ('month', 'pat_dong_day', f'sum({{use_count}}) / {days}'),
        ('month', 'pat_per_station', 'ifelse(sum({operating_days}) > 0, sum({use_count}) / sum({operating_days}), NULL)'),
        ('month', 'pat_is_region', "ifelse(${patScope} = '행정동' AND {dong_label} = ${patDong}, 1, 0)"),
        ('dist', 'pat_period', period), ('dist', 'pat_keep', keep),
        ('dist', 'pat_station_month', 'sum({use_count}) / sum({operating_days}) * 30'),
        ('trip', 'pat_period', period), ('trip', 'pat_keep', keep),
        ('trip', 'pat_med_min', median('use_min', 13, 10)), ('trip', 'pat_med_km', median('use_dst', 21, 0.5)),
        ('trip', 'pat_avg_min', "sum(ifelse({metric} = 'use_min', {value_sum}, 0)) / sum(ifelse({metric} = 'use_min', {trip_count}, 0))"),
        ('trip', 'pat_avg_km', "sum(ifelse({metric} = 'use_dst', {value_sum}, 0)) / sum(ifelse({metric} = 'use_dst', {trip_count}, 0)) / 1000"),
        ('transit', 'pat_period', period), ('transit', 'pat_keep', keep),
        ('transit', 'pat_norm', 'ifelse(maxOver(sum({cnt}), [{kind}], POST_AGG_FILTER) > 0, sum({cnt}) / maxOver(sum({cnt}), [{kind}], POST_AGG_FILTER) * 100, NULL)'),
        ('weather', 'pat_period', period), ('weather', 'pat_keep', keep),
        ('weather', 'pat_day_use', 'sum({use_count}) / max({day_count})'),
        ('weather', 'pat_temp', "ifelse(${patScope} = '서울 전체', avg({seoul_ta_avg}), avg({ta_avg}))"),
        ('weather', 'pat_rain', "ifelse(${patScope} = '서울 전체', avg({seoul_rain_mm}), avg({rain_mm}))"),
        ('weather', 'pat_rain_diff', "ifelse(${patScope} = '서울 전체', ifelse(sum({s_br}) > 0, (1 - sum({s_ar}) / sum({s_br})) * 100, NULL), ifelse(sum({d_br}) > 0, (1 - sum({d_ar}) / sum({d_br})) * 100, NULL))"),
        # 비 온 날·안 온 날 하루 평균 (안 온 날은 같은 달 비 온 날 수로 가중)
        ('weather', 'pat_rain_day', "ifelse(${patScope} = '서울 전체', ifelse(sum({s_r}) > 0, sum({s_ar}) / sum({s_r}), NULL), ifelse(sum({d_r}) > 0, sum({d_ar}) / sum({d_r}), NULL))"),
        ('weather', 'pat_dry_day', "ifelse(${patScope} = '서울 전체', ifelse(sum({s_r}) > 0, sum({s_br}) / sum({s_r}), NULL), ifelse(sum({d_r}) > 0, sum({d_br}) / sum({d_r}), NULL))"),
    ]
    calc_fields = [{'DataSetIdentifier': d, 'Name': n, 'Expression': e} for d, n, e in calc]

    # ---------------- 재배치
    sv = []
    sv.append({'LineChartVisual': {'VisualId': 'rel_line', **title('24시간 따릉이·지하철 이용량', '비슷한 날 하루 평균 · 왼쪽 축 따릉이 (대여+반납, 건) · 오른쪽 축 지하철 (승차+하차, 명) · 지하철은 최근 12개월 평균 (날씨·요일 구분 없음)'),
        'ChartConfiguration': {
            'FieldWells': {'LineChartAggregatedFieldWells': {
                'Category': [num_dim('rel_line_h', 'slot', 'hour')],
                'Values': [cmeas('rel_line_bike', 'slot', 'rel_use', nfmt(1)), cmeas('rel_line_metro', 'slot', 'rel_metro', nfmt(0)),
                           cmeas('rel_line_now', 'slot', 'rel_now', nfmt(1))]}},
            'SortConfiguration': {'CategorySort': [{'FieldSort': {'FieldId': 'rel_line_h', 'Direction': 'ASC'}}]},
            'Series': [
                {'FieldSeriesItem': {'FieldId': 'rel_line_bike', 'AxisBinding': 'PRIMARY_YAXIS', 'Settings': {
                    'LineStyleSettings': {'LineVisibility': 'VISIBLE', 'LineStyle': 'SOLID', 'LineWidth': '3px'},
                    'MarkerStyleSettings': {'MarkerVisibility': 'HIDDEN'}}}},
                {'FieldSeriesItem': {'FieldId': 'rel_line_metro', 'AxisBinding': 'SECONDARY_YAXIS', 'Settings': {
                    'LineStyleSettings': {'LineVisibility': 'VISIBLE', 'LineStyle': 'DASHED', 'LineWidth': '2px'},
                    'MarkerStyleSettings': {'MarkerVisibility': 'HIDDEN'}}}},
                {'FieldSeriesItem': {'FieldId': 'rel_line_now', 'AxisBinding': 'PRIMARY_YAXIS', 'Settings': {
                    'LineStyleSettings': {'LineVisibility': 'HIDDEN'},
                    'MarkerStyleSettings': {'MarkerVisibility': 'VISIBLE', 'MarkerShape': 'CIRCLE', 'MarkerSize': '10px', 'MarkerColor': INK}}}}],
            'VisualPalette': palette_by_field({'rel_line_bike': ('rel_use', BIKE), 'rel_line_metro': ('rel_metro', METRO), 'rel_line_now': ('rel_now', INK)}),
            'Legend': legend(),
            'XAxisDisplayOptions': no_scroll(),
            'XAxisLabelOptions': axis_label('rel_line_h', 'slot', 'hour', '시'),
            'PrimaryYAxisLabelOptions': yaxis_label('따릉이 (건)'),
            'SecondaryYAxisLabelOptions': yaxis_label('지하철 (명)'),
            'Tooltip': {'TooltipVisibility': 'VISIBLE', 'SelectedTooltipType': 'DETAILED'}}}})
    sv.append(utable('rel_metro_names', '지하철역 (고른 거리 안)', '고른 지하철 거리(m) 안의 역 · 역이 없으면 지하철 선이 없습니다', 'station',
                     [ufield('rel_mn', 'station', 'rel_metro_names', '역')]))
    sv.append({'BarChartVisual': {'VisualId': 'rel_zbar', **title('24시간 0대 비율', '비슷한 날 · 빨강 = 순위 계산 시각과 다음 시각'),
        'ChartConfiguration': {
            'FieldWells': {'BarChartAggregatedFieldWells': {
                'Category': [num_dim('rel_zero_h', 'slot', 'hour')],
                'Values': [cmeas('rel_zero_v', 'slot', 'rel_zero', nfmt(0, '%'))],
                'Colors': [cat('rel_zero_c', 'slot', 'rel_mark')]}},
            'SortConfiguration': {'CategorySort': [{'FieldSort': {'FieldId': 'rel_zero_h', 'Direction': 'ASC'}}]},
            'Orientation': 'VERTICAL', 'BarsArrangement': 'STACKED',
            'VisualPalette': palette_by_value('rel_zero_c', {'순위 계산 시각': RED, '그 외 시각': GRAY}),
            'Legend': legend('HIDDEN'), 'CategoryAxis': no_scroll(),
            'CategoryLabelOptions': axis_label('rel_zero_h', 'slot', 'hour', '시'),
            'ValueLabelOptions': axis_label('rel_zero_v', 'slot', 'rel_zero', '0대였던 비율 (%)'),
            'ValueAxis': {'DataOptions': {'NumericAxisOptions': {'Range': {'MinMax': {'Minimum': 0, 'Maximum': 100}}}}}}}})
    sv.append({'HeatMapVisual': {'VisualId': 'rel_week', **title('지난 일주일 0대였던 시간', '빨강 0대 · 회색 1대 이상 · 빈 칸 미관측'),
        'ChartConfiguration': {
            'FieldWells': {'HeatMapAggregatedFieldWells': {
                'Rows': [cat('rel_week_d', 'week', 'day_label')],
                'Columns': [num_dim('rel_week_h', 'week', 'hour')],
                'Values': [meas('rel_week_z', 'week', 'is_zero', 'MAX', nfmt(0))]}},
            'SortConfiguration': {
                'HeatMapRowSort': [{'ColumnSort': {'SortBy': col('week', 'obs_date'), 'Direction': 'ASC',
                                                   'AggregationFunction': {'DateAggregationFunction': 'MIN'}}}],
                'HeatMapColumnSort': [{'FieldSort': {'FieldId': 'rel_week_h', 'Direction': 'ASC'}}],
                'HeatMapRowItemsLimitConfiguration': {'ItemsLimit': 7, 'OtherCategories': 'EXCLUDE'},
                'HeatMapColumnItemsLimitConfiguration': {'ItemsLimit': 24, 'OtherCategories': 'EXCLUDE'}},
            'ColorScale': {'ColorFillType': 'GRADIENT', 'Colors': [{'Color': '#D1D5DB', 'DataValue': 0}, {'Color': RED, 'DataValue': 1}],
                           'NullValueColor': {'Color': '#FFFFFF'}},
            'Legend': legend('HIDDEN'), 'DataLabels': {'Visibility': 'HIDDEN'},
            'ColumnLabelOptions': {'Visibility': 'VISIBLE', 'AxisLabelOptions': [{'CustomLabel': '시', 'ApplyTo': {'FieldId': 'rel_week_h', 'Column': col('week', 'hour')}}]},
            'RowLabelOptions': {'Visibility': 'HIDDEN'}}}})
    sv.append(utable('rel_log', '분석 자료', None, 'log',
                     [ufield('rel_log_s', 'log', 'stock_to', '지난 일주일 (재고)까지', width='200px'),
                      ufield('rel_log_w', 'log', 'slot_to', '비슷한 날 (기상)까지', width='200px')]))
    rel_controls = [
        textfield('c_rel_station', '대여소 ID', 'relStation'),
        dropdown('c_rel_day', '평일·주말', 'relDayType', ['평일', '주말']),
        dropdown('c_rel_rain', '비', 'relRain', ['비 안 옴', '비 옴']),
        dropdown('c_rel_bands', '기온 구간 (합친 구간 포함)', 'relBands', ['5℃ 미만', '5~15℃', '15~25℃', '25℃ 이상'], multi=True),
        dropdown('c_rel_metro', '지하철 거리 (m)', 'relMetroDist', ['300', '500', '1000']),
        dropdown('c_rel_hour', '순위 계산 시각 (시)', 'relHour', [str(h) for h in range(24)]),
    ]
    rel_layout = grid([
        (11, [('rel_line', 'VISUAL', 18), ('rel_zbar', 'VISUAL', 18)]),
        (4, [('rel_metro_names', 'VISUAL', 18), ('rel_log', 'VISUAL', 18)]),
        (9, [('rel_week', 'VISUAL', 36)]),
    ])
    rel_sheet = {'SheetId': 'relocation', 'Name': '재배치', 'Visuals': sv, 'ParameterControls': rel_controls,
                 'Layouts': rel_layout, 'ContentType': 'INTERACTIVE'}

    # ---------------- 폐쇄 검토 (웹 임베드용 그래프 5개)
    # 12-21 데이터 세트를 SPICE로 바꾸면서, 폐쇄 후보 계산이 필요한 지도·순위·후보 수·경계·선택한 대여소 표를 뺐다.
    # 후보·선택한 대여소·대안은 웹(/api/closure)이 정해 매개변수(clsStation, clsAlts)로 넘긴다
    cv = []
    cv.append(utable('cls_log', '분석 자료', None, 'log', [ufield('cls_log_r', 'log', 'rent_to', '분석 자료: 대여 (다 찬 달)까지', width='230px')]))
    cv[-1]['TableVisual']['Title'] = {'Visibility': 'HIDDEN'}  # 왼쪽 칸 높이 2에 맞추려고 제목 대신 열 이름에 적음
    cv.append({'LineChartVisual': {'VisualId': 'cls_trend', **title('이용량 추이: 전체 대여소와 비교 (전체 기간)', '하루 평균 이용 (건)'),
        'ChartConfiguration': {
            'FieldWells': {'LineChartAggregatedFieldWells': {
                'Category': [date_dim('cls_trend_m', 'clssel', 'month_start')],
                'Values': [cmeas('cls_trend_sel', 'clssel', 'cls_sel_use', nfmt(1)), cmeas('cls_trend_all', 'clssel', 'cls_all_use', nfmt(1)),
                           cmeas('cls_trend_in', 'clssel', 'cls_sel_in', nfmt(1))]}},
            'SortConfiguration': {'CategorySort': [{'FieldSort': {'FieldId': 'cls_trend_m', 'Direction': 'ASC'}}]},
            'Series': [{'FieldSeriesItem': {'FieldId': 'cls_trend_sel', 'AxisBinding': 'PRIMARY_YAXIS', 'Settings': {
                           'LineStyleSettings': {'LineVisibility': 'VISIBLE', 'LineWidth': '3px'}}}},
                       {'FieldSeriesItem': {'FieldId': 'cls_trend_all', 'AxisBinding': 'PRIMARY_YAXIS', 'Settings': {
                           'LineStyleSettings': {'LineVisibility': 'VISIBLE', 'LineWidth': '2px'}}}},
                       # Quick은 기간 음영을 못 그려서 고른 기간의 달만 점으로 찍는다
                       {'FieldSeriesItem': {'FieldId': 'cls_trend_in', 'AxisBinding': 'PRIMARY_YAXIS', 'Settings': {
                           'LineStyleSettings': {'LineVisibility': 'HIDDEN'},
                           'MarkerStyleSettings': {'MarkerVisibility': 'VISIBLE', 'MarkerShape': 'CIRCLE', 'MarkerSize': '7px', 'MarkerColor': INK}}}}],
            'VisualPalette': palette_by_field({'cls_trend_sel': ('cls_sel_use', RED), 'cls_trend_all': ('cls_all_use', GRAY), 'cls_trend_in': ('cls_sel_in', INK)}),
            'Legend': legend(), 'XAxisDisplayOptions': no_scroll(),
            'XAxisLabelOptions': axis_label('cls_trend_m', 'clssel', 'month_start', '월'),
            'PrimaryYAxisLabelOptions': yaxis_label('하루 평균 이용 (건)')}}})
    cv.append({'BarChartVisual': {'VisualId': 'cls_hour', **title('24시간 이용량: 대여+반납 (고른 기간 하루 평균)', None),
        'ChartConfiguration': {
            'FieldWells': {'BarChartAggregatedFieldWells': {
                'Category': [num_dim('cls_hour_h', 'clssel', 'hour')],
                'Values': [cmeas('cls_hour_v', 'clssel', 'cls_hour_use', nfmt(2))]}},
            'SortConfiguration': {'CategorySort': [{'FieldSort': {'FieldId': 'cls_hour_h', 'Direction': 'ASC'}}]},
            'Orientation': 'VERTICAL', 'VisualPalette': {'ChartColor': BIKE}, 'CategoryAxis': no_scroll(),
            'CategoryLabelOptions': axis_label('cls_hour_h', 'clssel', 'hour', '시'),
            'ValueLabelOptions': axis_label('cls_hour_v', 'clssel', 'cls_hour_use', '하루 평균 (건)')}}})
    cv.append(atable('cls_near', '근처 대여소가 풍족한가 (고른 반경 안 모든 대여소, 고른 기간)', '이 비율이 클수록 닫으면 근처에서 대신 빌리기 어렵습니다', [
        afield('cls_near_b', 'closure', 'cls_alt_bikes', '반경 안 재고 합계 (평균, 대)', nfmt(1), '150px'),
        afield('cls_near_r', 'closure', 'cls_rent_day', '이 대여소 하루 평균 대여 (건)', nfmt(1), '150px'),
        afield('cls_near_k', 'closure', 'cls_le_k', '빌리기 직전 정시 근처 재고가 고른 기준 이하 (%)', nfmt(1, '%', null='대여 없음'), '200px')],
        big=True, header_h=46))
    # 목업의 가로 막대는 못 넣는다: Quick 표 안 막대(DataBars)는 행 단위 표에서 시각물 오류가 난다 (12-11 확인)
    cv.append(atable('cls_zero', '0대였던 적이 있나 (고른 기간)', '0대가 잦으면 이용이 적은 게 자전거가 없어서일 수 있습니다', [
        afield('cls_zero_p', 'closure', 'cls_zero_pct', '0대 시간 비율', nfmt(1, '%', null='자료 없음'), '110px'),
        afield('cls_zero_m', 'closure', 'cls_zero_med', '전체 중앙값', nfmt(1, '%'), '90px', agg='MAX'),
        afield('cls_zero_b', 'closure', 'cls_bikes_avg', '평균 재고 (대)', nfmt(1, null='자료 없음'), '100px'),
        afield('cls_zero_r', 'closure', 'nb_rack', '거치대 (개)', nfmt(0), '80px', agg='MAX'),
        afield('cls_zero_o', 'closure', 'cls_obs_pct', '재고 관측 (고른 기간 정시 중)', nfmt(0, '%', null='자료 없음'), '120px')],
        big=True, header_h=46))
    cv.append(atable('cls_alts', '주위에서 대신 빌릴 수 있는가 (고른 반경 안 대안)', '가까운 순 · 이용이 적은 곳(폐쇄 후보 포함)은 대안에서 뺌 · 걸어서 = 직선거리로 추정', [
        afield('cls_alts_m', 'closure', 'dist_m', '거리 (m)', nfmt(0), agg='MAX'),
        afield('cls_alts_w', 'closure', 'walk_min', '걸어서 (분)', nfmt(0), agg='MAX'),
        afield('cls_alts_use', 'closure', 'cls_use_day', '하루 평균 이용 (건)', nfmt(1)),
        afield('cls_alts_b', 'closure', 'cls_bikes_avg', '평균 재고 (대)', nfmt(1)),
        afield('cls_alts_r', 'closure', 'nb_rack', '거치대 (개)', nfmt(0), agg='MAX'),
        afield('cls_alts_z', 'closure', 'cls_zero_pct', '0대 시간 비율', nfmt(1, '%'))],
        group=[('cls_alts_id', 'closure', 'nb_id', 'ID', None, True),
               ('cls_alts_name', 'closure', 'nb_label', '대안 대여소 (행정동)', '300px', False)],
        sort=[('cls_alts_m', 'ASC')]))
    # 이 시트를 Quick에서 바로 열 때 쓰는 고르기. 대안 목록(clsAlts)과 0대 비율 중앙값(clsZeroMed)은 웹만 넘긴다
    cls_controls = [
        textfield('c_cls_station', '대여소 ID', 'clsStation'),
        dropdown('c_cls_from', '시작', 'clsFrom', link=col('month', 'ym')),
        dropdown('c_cls_to', '끝', 'clsTo', link=col('month', 'ym')),
        dropdown('c_cls_radius', '근처 대체 대여소 (m 안)', 'clsRadius', ['300', '500']),
        dropdown('c_cls_k', '근처 재고 기준 (대 이하)', 'clsK', ['0', '2', '5']),
    ]
    V, C, T = 'VISUAL', 'PARAMETER_CONTROL', 'TEXT_BOX'
    els = [
        # 왼쪽 필터 (7칸)
        ('cls_tb_filter', T, 0, 0, 7, 3), ('c_cls_station', C, 0, 3, 7, 2), ('c_cls_from', C, 0, 5, 7, 2),
        ('c_cls_to', C, 0, 7, 7, 2), ('c_cls_radius', C, 0, 9, 7, 2), ('c_cls_k', C, 0, 11, 7, 2),
        ('cls_log', V, 0, 13, 7, 2),
        # 오른쪽 그래프 (29칸)
        ('cls_trend', V, 7, 0, 16, 8), ('cls_hour', V, 23, 0, 13, 8),
        ('cls_near', V, 7, 8, 14, 4), ('cls_zero', V, 21, 8, 15, 4),
        ('cls_alts', V, 7, 12, 29, 7),
    ]
    cls_layout = [{'Configuration': {'GridLayout': {'Elements': [
        {'ElementId': e, 'ElementType': t, 'ColumnIndex': c, 'RowIndex': r, 'ColumnSpan': w, 'RowSpan': h}
        for e, t, c, r, w, h in els], 'CanvasSizeOptions': {
        'ScreenCanvasSizeOptions': {'ResizeOption': 'FIXED', 'OptimizedViewPortWidth': '1600px'}}}}}]
    cls_sheet = {'SheetId': 'closure', 'Name': '폐쇄 검토', 'Visuals': cv, 'ParameterControls': cls_controls,
                 'TextBoxes': [tb('cls_tb_filter', blk('필터', '16px', b=True)
                                  + blk('폐쇄 후보와 대안은 웹 화면이 정합니다. 여기서는 대여소 ID를 넣으면 그 대여소의 그래프만 봅니다.', '12px', INK2))],
                 'Layouts': cls_layout, 'ContentType': 'INTERACTIVE'}

    # ---------------- 이용패턴 (목업 Usage.dc.html 배치: 왼쪽 보기 조건 · 오른쪽 숫자 칸, 월별, 분포|시간대·거리, 기온·강수, 행정동 지도|순위)
    pv = []
    pv.append(utable('pat_log', '분석 자료', None, 'log', [
        ufield('pat_log_r', 'log', 'rent_to', '따릉이'), ufield('pat_log_w', 'log', 'weather_to', '기상'),
        ufield('pat_log_t', 'log', 'transit_to', '버스·지하철')]))
    pv.append(kpi('pat_k_total', '기간 이용량 (대여+반납)', meas('pat_k_total_v', 'month', 'use_count', 'SUM', nfmt(0, '건')), size='MEDIUM'))
    pv.append(kpi('pat_k_month', '월평균 이용량', cmeas('pat_k_month_v', 'month', 'pat_month_avg', nfmt(0, '건')), size='MEDIUM'))
    pv.append(kpi('pat_k_st', '운영 대여소', {'CategoricalMeasureField': {
        'FieldId': 'pat_k_st_v', 'Column': col('month', 'station_id'), 'AggregationFunction': 'DISTINCT_COUNT',
        'FormatConfiguration': {'NumericFormatConfiguration': {'NumberDisplayFormatConfiguration': {
            'Suffix': '곳', 'SeparatorConfiguration': {'ThousandsSeparator': {'Symbol': 'COMMA', 'Visibility': 'VISIBLE'}}}}}}}, size='MEDIUM'))
    pv.append(kpi('pat_k_min', '평균 사용시간', cmeas('pat_k_min_v', 'trip', 'pat_avg_min', nfmt(1, '분')), size='MEDIUM'))
    pv.append(kpi('pat_k_km', '평균 이동거리', cmeas('pat_k_km_v', 'trip', 'pat_avg_km', nfmt(2, 'km')), size='MEDIUM'))
    pv.append({'BarChartVisual': {'VisualId': 'pat_month', **title('월별 이용량', '대여+반납 · 지금 운영 중인 대여소 기준 · 세로축 단위 만 건'),
        'ChartConfiguration': {
            'FieldWells': {'BarChartAggregatedFieldWells': {
                'Category': [date_dim('pat_month_m', 'month', 'month_start')],
                'Values': [cmeas('pat_month_v', 'month', 'pat_month_man', nfmt(0))]}},
            'SortConfiguration': {'CategorySort': [{'FieldSort': {'FieldId': 'pat_month_m', 'Direction': 'ASC'}}]},
            'Orientation': 'VERTICAL', 'VisualPalette': {'ChartColor': BIKE}, 'CategoryAxis': no_scroll(),
            'CategoryLabelOptions': axis_label('pat_month_m', 'month', 'month_start', '월'),
            'ValueLabelOptions': axis_label('pat_month_v', 'month', 'pat_month_man', '이용량 (만 건)')}}})
    # 사용시간·이동거리는 목업처럼 한 자리에서 고른다 (고르지 않은 쪽은 배치의 표시 규칙으로 숨김)
    for vid, metric, xl, avg_f, med_f, unit, dec in [
            ('pat_tmin', 'use_min', '사용시간 (분)', 'pat_avg_min', 'pat_med_min', '분', 1),
            ('pat_tdst', 'use_dst', '이동거리 (km)', 'pat_avg_km', 'pat_med_km', 'km', 2)]:
        pv.append({'BarChartVisual': {'VisualId': vid, **title('사용시간·이동거리 분포', '건수 · 빌린 대여소의 행정동 기준'),
            'ChartConfiguration': {
                'FieldWells': {'BarChartAggregatedFieldWells': {
                    'Category': [cat(f'{vid}_b', 'trip', 'bin_label')],
                    'Values': [cmeas(f'{vid}_v', 'trip', 'pat_trip_man', nfmt(0))]}},
                'SortConfiguration': {'CategorySort': [{'ColumnSort': {'SortBy': col('trip', 'bin_no'), 'Direction': 'ASC',
                    'AggregationFunction': {'NumericalAggregationFunction': {'SimpleNumericalAggregation': 'MIN'}}}}],
                    'CategoryItemsLimit': {'OtherCategories': 'EXCLUDE', 'ItemsLimit': 30}},
                'Orientation': 'VERTICAL', 'VisualPalette': {'ChartColor': BIKE}, 'CategoryAxis': no_scroll(),
                'CategoryLabelOptions': axis_label(f'{vid}_b', 'trip', 'bin_label', xl),
                'ValueLabelOptions': axis_label(f'{vid}_v', 'trip', 'pat_trip_man', '건수 (만 건)')}}})
        pv.append({'TableVisual': {'VisualId': f'{vid}_stat', **title('평균 · 중앙값', '중앙값은 구간 건수로 어림한 값'),
            'ChartConfiguration': {
                'FieldWells': {'TableAggregatedFieldWells': {'Values': [
                    cmeas(f'{vid}_avg', 'trip', avg_f, nfmt(dec, unit)), cmeas(f'{vid}_med', 'trip', med_f, nfmt(dec, unit))]}},
                'FieldOptions': {'SelectedFieldOptions': [{'FieldId': f'{vid}_avg', 'CustomLabel': '평균', 'Width': '300px'},
                                                          {'FieldId': f'{vid}_med', 'CustomLabel': '중앙값 (약)', 'Width': '300px'}]},
                'TableOptions': {'HeaderStyle': {'Height': 32}, 'CellStyle': {
                    'FontConfiguration': {'FontSize': {'Relative': 'LARGE'}, 'FontWeight': {'Name': 'BOLD'}}, 'Height': 44}}}}})
    pv.append({'LineChartVisual': {'VisualId': 'pat_transit', **title('따릉이·버스·지하철 이용량', '시간대별 · 요일 구분 없음 · 상대 크기 (각자 가장 큰 값 = 100)'),
        'ChartConfiguration': {
            'FieldWells': {'LineChartAggregatedFieldWells': {
                'Category': [num_dim('pat_transit_h', 'transit', 'hour')],
                'Values': [cmeas('pat_transit_v', 'transit', 'pat_norm', nfmt(0))],
                'Colors': [cat('pat_transit_k', 'transit', 'kind')]}},
            'SortConfiguration': {'CategorySort': [{'FieldSort': {'FieldId': 'pat_transit_h', 'Direction': 'ASC'}}]},
            'VisualPalette': palette_by_value('pat_transit_k', {'따릉이 이용량': BIKE, '버스 이용량': BUS, '지하철 이용량': METRO}),
            'Series': [{'DataFieldSeriesItem': {'FieldId': 'pat_transit_v', 'FieldValue': k, 'AxisBinding': 'PRIMARY_YAXIS', 'Settings': {
                'LineStyleSettings': {'LineVisibility': 'VISIBLE', 'LineStyle': 'DASHED' if k == '지하철 이용량' else 'SOLID', 'LineWidth': '2px'}}}}
                for k in ['따릉이 이용량', '버스 이용량', '지하철 이용량']],
            'PrimaryYAxisDisplayOptions': {'AxisOptions': {'DataOptions': {'NumericAxisOptions': {'Range': {'MinMax': {'Minimum': 0, 'Maximum': 100}}}}}},
            'Legend': legend(), 'XAxisDisplayOptions': no_scroll(),
            'XAxisLabelOptions': axis_label('pat_transit_h', 'transit', 'hour', '시'),
            'PrimaryYAxisLabelOptions': yaxis_label('상대 크기')}}})
    pv.append({'BarChartVisual': {'VisualId': 'pat_dist', **title('지하철역·버스 정류소까지 거리별 대여소당 월평균 이용량', '세로축 월평균 이용 (건) = 하루 평균 × 30'),
        'ChartConfiguration': {
            'FieldWells': {'BarChartAggregatedFieldWells': {
                'Category': [cat('pat_dist_b', 'dist', 'bin_label')],
                'Values': [cmeas('pat_dist_v', 'dist', 'pat_station_month', nfmt(0))],
                'Colors': [cat('pat_dist_k', 'dist', 'kind')]}},
            'SortConfiguration': {'CategorySort': [{'ColumnSort': {'SortBy': col('dist', 'bin_no'), 'Direction': 'ASC',
                'AggregationFunction': {'NumericalAggregationFunction': {'SimpleNumericalAggregation': 'MIN'}}}}],
                'ColorSort': [{'FieldSort': {'FieldId': 'pat_dist_k', 'Direction': 'DESC'}}]},
            'Orientation': 'VERTICAL', 'BarsArrangement': 'CLUSTERED',
            'VisualPalette': palette_by_value('pat_dist_k', {'지하철역': METRO, '버스 정류소': BUS}),
            'Legend': legend(), 'CategoryAxis': no_scroll(),
            'CategoryLabelOptions': axis_label('pat_dist_b', 'dist', 'bin_label', '가장 가까운 역·정류소까지 거리'),
            'ValueLabelOptions': axis_label('pat_dist_v', 'dist', 'pat_station_month', '월평균 이용 (건)')}}})
    pv.append({'PivotTableVisual': {'VisualId': 'pat_dist_n', **title('대여소 수', '대여소가 5곳 미만인 구간은 참고만 하세요'),
        'ChartConfiguration': {
            'FieldWells': {'PivotTableAggregatedFieldWells': {
                'Rows': [cat('pat_dn_k', 'dist', 'kind')], 'Columns': [cat('pat_dn_b', 'dist', 'bin_label')],
                'Values': [{'CategoricalMeasureField': {'FieldId': 'pat_dn_v', 'Column': col('dist', 'station_id'),
                    'AggregationFunction': 'DISTINCT_COUNT', 'FormatConfiguration': {'NumericFormatConfiguration': {
                        'NumberDisplayFormatConfiguration': {'Suffix': '곳', 'NullValueFormatConfiguration': {'NullString': '0곳'}}}}}}]}},
            'SortConfiguration': {'FieldSortOptions': [{'FieldId': 'pat_dn_k', 'SortBy': {'Field': {'FieldId': 'pat_dn_k', 'Direction': 'DESC'}}},
                                                       {'FieldId': 'pat_dn_b', 'SortBy': {'Column': {
                'SortBy': col('dist', 'bin_no'), 'Direction': 'ASC',
                'AggregationFunction': {'NumericalAggregationFunction': {'SimpleNumericalAggregation': 'MIN'}}}}}]},
            'TableOptions': {'SingleMetricVisibility': 'HIDDEN', 'ToggleButtonsVisibility': 'HIDDEN', 'DefaultCellWidth': '82px',
                             'ColumnHeaderStyle': {'TextWrap': 'WRAP', 'Height': 44, 'FontConfiguration': {'FontSize': {'Relative': 'SMALL'}}},
                             'ColumnNamesVisibility': 'HIDDEN', 'RowsLabelOptions': {'Visibility': 'VISIBLE', 'CustomLabel': '대여소 수'}},
            'FieldOptions': {'SelectedFieldOptions': [{'FieldId': 'pat_dn_k', 'CustomLabel': '대여소 수'},
                                                      {'FieldId': 'pat_dn_b', 'CustomLabel': '거리'},
                                                      {'FieldId': 'pat_dn_v', 'CustomLabel': '대여소 수'}]},
            'TotalOptions': {'RowSubtotalOptions': {'TotalsVisibility': 'HIDDEN'}, 'ColumnSubtotalOptions': {'TotalsVisibility': 'HIDDEN'},
                             'RowTotalOptions': {'TotalsVisibility': 'HIDDEN'}, 'ColumnTotalOptions': {'TotalsVisibility': 'HIDDEN'}}}}})
    # 기온·강수도 한 자리에서 고른다
    for vid, fld, color, yl in [('pat_wtemp', 'pat_temp', TEMP, '월평균 기온 (℃)'),
                                ('pat_wrain', 'pat_rain', RAIN, '월 강수량 (mm)')]:
        v = {'VisualId': vid, **title('기온·강수와 이용량 (월별)', f'왼쪽 축 따릉이 하루 평균 이용 (건) · 오른쪽 축 {yl} · 행정동은 가장 가까운 측정소 기준'),
             'ChartConfiguration': {
                 'FieldWells': {'LineChartAggregatedFieldWells': {
                     'Category': [date_dim(f'{vid}_m', 'weather', 'month_start')],
                     'Values': [cmeas(f'{vid}_u', 'weather', 'pat_day_use', nfmt(0, scale='AUTO')), cmeas(f'{vid}_w', 'weather', fld, nfmt(1))]}},
                 'SortConfiguration': {'CategorySort': [{'FieldSort': {'FieldId': f'{vid}_m', 'Direction': 'ASC'}}]},
                 'Series': [{'FieldSeriesItem': {'FieldId': f, 'AxisBinding': ax, 'Settings': {
                                'LineStyleSettings': {'LineVisibility': 'VISIBLE', 'LineWidth': '2px'},
                                'MarkerStyleSettings': {'MarkerVisibility': 'VISIBLE', 'MarkerShape': 'CIRCLE', 'MarkerSize': '6px'}}}}
                            for f, ax in [(f'{vid}_u', 'PRIMARY_YAXIS'), (f'{vid}_w', 'SECONDARY_YAXIS')]],
                 'VisualPalette': palette_by_field({f'{vid}_u': ('pat_day_use', BIKE), f'{vid}_w': (fld, color)}),
                 'Legend': legend(), 'XAxisDisplayOptions': no_scroll(),
                 'XAxisLabelOptions': axis_label(f'{vid}_m', 'weather', 'month_start', '월'),
                 'PrimaryYAxisLabelOptions': yaxis_label('하루 평균 이용 (건)'),
                 'SecondaryYAxisLabelOptions': yaxis_label(yl)}}
        if vid == 'pat_wtemp':
            v['ChartConfiguration']['ReferenceLines'] = [{'Status': 'ENABLED', 'DataConfiguration': {
                'StaticConfiguration': {'Value': 0}, 'AxisBinding': 'SECONDARY_YAXIS'},
                'StyleConfiguration': {'Pattern': 'DASHED', 'Color': TEMP},
                'LabelConfiguration': {'CustomLabelConfiguration': {'CustomLabel': '0℃'}, 'FontColor': INK2,
                                       'HorizontalPosition': 'RIGHT', 'VerticalPosition': 'ABOVE'}}]
        pv.append({'LineChartVisual': v})
    pv.append({'TableVisual': {'VisualId': 'pat_rainbox', **title('비 온 날과 안 온 날', '같은 달끼리 비교 · 가장 가까운 측정소 기준 · 비 온 날 = 일강수 1mm 이상'),
        'ChartConfiguration': {
            'FieldWells': {'TableAggregatedFieldWells': {'Values': [
                cmeas('pat_rb_r', 'weather', 'pat_rain_day', nfmt(0, '건')), cmeas('pat_rb_d', 'weather', 'pat_dry_day', nfmt(0, '건')),
                cmeas('pat_rb_p', 'weather', 'pat_rain_diff', nfmt(0, '% 적음', null='비교 불가'))]}},
            'FieldOptions': {'SelectedFieldOptions': [{'FieldId': 'pat_rb_r', 'CustomLabel': '비 온 날 하루 평균', 'Width': '410px'},
                                                      {'FieldId': 'pat_rb_d', 'CustomLabel': '안 온 날 하루 평균', 'Width': '410px'},
                                                      {'FieldId': 'pat_rb_p', 'CustomLabel': '비 온 날 (안 온 날 대비)', 'Width': '440px'}]},
            'TableOptions': {'HeaderStyle': {'Height': 32}, 'CellStyle': {
                'FontConfiguration': {'FontSize': {'Relative': 'LARGE'}, 'FontWeight': {'Name': 'BOLD'}}, 'Height': 44}}}}})
    # 행정동 지도는 뺐다 (12-11 사용자 결정): Quick이 행정동 경계를 못 그려 원 400여 개가 겹쳤고, 같은 값을 순위표가 보여 준다
    pv.append({'TableVisual': {'VisualId': 'pat_rank', **title('행정동 순위', '이용량이 많은 순 · 하루 평균'),
        'ChartConfiguration': {
            'FieldWells': {'TableAggregatedFieldWells': {
                'GroupBy': [cat('pat_rank_d', 'month', 'dong_label')],
                'Values': [cmeas('pat_rank_u', 'month', 'pat_dong_day', nfmt(0, '건')),
                           {'CategoricalMeasureField': {'FieldId': 'pat_rank_s', 'Column': col('month', 'station_id'),
                               'AggregationFunction': 'DISTINCT_COUNT', 'FormatConfiguration': {'NumericFormatConfiguration': {
                                   'NumberDisplayFormatConfiguration': {'Suffix': '곳'}}}}},
                           cmeas('pat_rank_p', 'month', 'pat_per_station', nfmt(1))]}},
            'SortConfiguration': {'RowSort': [{'FieldSort': {'FieldId': 'pat_rank_u', 'Direction': 'DESC'}}]},
            'FieldOptions': {'SelectedFieldOptions': [
                {'FieldId': 'pat_rank_d', 'CustomLabel': '행정동', 'Width': '420px'},
                {'FieldId': 'pat_rank_u', 'CustomLabel': '이용량 (하루 평균)', 'Width': '280px'},
                {'FieldId': 'pat_rank_s', 'CustomLabel': '대여소', 'Width': '240px'},
                {'FieldId': 'pat_rank_p', 'CustomLabel': '1곳당 (건/일)', 'Width': '280px'}]}},
        'ConditionalFormatting': {'ConditionalFormattingOptions': [{'Row': {'BackgroundColor': {'Solid': {
            'Expression': 'max({pat_is_region}) = 1', 'Color': '#F1F8EE'}}}}]}}})
    gus = sorted({d.split(' ')[0] for d in dongs})
    pat_controls = [
        dropdown('c_pat_period', '기간', 'patPeriod', ['최근 12개월', '전체', '직접 고름']),
        dropdown('c_pat_from', '시작 (직접 고름)', 'patFrom', link=col('month', 'ym')),
        dropdown('c_pat_to', '끝 (직접 고름)', 'patTo', link=col('month', 'ym')),
        dropdown('c_pat_scope', '지역', 'patScope', ['서울 전체', '행정동']),
        dropdown('c_pat_gu', '자치구', 'patGu', gus),
        dropdown('c_pat_dong', '행정동 (지역 = 행정동일 때)', 'patDong', link=col('month', 'dong_label'),
                 cascade=('c_pat_gu', col('month', 'gu_name'))),
        dropdown('c_pat_dist', '보기', 'patDist', ['사용시간', '이동거리']),
        dropdown('c_pat_weather', '보기', 'patWeather', ['따릉이 – 기온', '따릉이 – 강수량']),
    ]
    # 자유 배치(px): 왼쪽 보기 조건 280 · 오른쪽 본문 296~1600
    hide_if = lambda p, v: [{'Expression': f"${{{p}}} = '{v}'", 'ConfigurationOverrides': {'Visibility': 'HIDDEN'}}]
    show_only = lambda p, v: [{'Expression': f"${{{p}}} <> '{v}'", 'ConfigurationOverrides': {'Visibility': 'HIDDEN'}}]
    V, C, T = 'VISUAL', 'PARAMETER_CONTROL', 'TEXT_BOX'
    M, MW = 296, 1304
    els = [
        ('pat_tb_cond', T, 0, 0, 280, 40), ('c_pat_period', C, 0, 40, 280, 88),
        # 시작·끝은 기간이 '직접 고름'일 때만 보인다 (다른 기간에서는 쓰지 않는 값이라)
        ('c_pat_from', C, 0, 128, 280, 88, show_only('patPeriod', '직접 고름')),
        ('c_pat_to', C, 0, 216, 280, 88, show_only('patPeriod', '직접 고름')), ('c_pat_scope', C, 0, 320, 280, 88),
        # 지역이 서울 전체면 자치구·행정동 고르기를 숨긴다
        ('c_pat_gu', C, 0, 408, 280, 88, hide_if('patScope', '서울 전체')),
        ('c_pat_dong', C, 0, 496, 280, 88, hide_if('patScope', '서울 전체')), ('pat_log', V, 0, 600, 280, 120),
    ]
    els += [(k, V, M + i * 263, 0, 252, 120) for i, k in enumerate(['pat_k_total', 'pat_k_month', 'pat_k_st', 'pat_k_min', 'pat_k_km'])]
    els += [
        ('pat_month', V, M, 136, MW, 360),
        ('pat_tmin', V, M, 512, 644, 420, hide_if('patDist', '이동거리')),
        ('pat_tdst', V, M, 512, 644, 420, hide_if('patDist', '사용시간')),
        ('pat_tmin_stat', V, M, 940, 644, 160, hide_if('patDist', '이동거리')),
        ('pat_tdst_stat', V, M, 940, 644, 160, hide_if('patDist', '사용시간')),
        ('pat_transit', V, M + 660, 512, 644, 320), ('pat_dist', V, M + 660, 840, 644, 340),
        ('pat_dist_n', V, M + 660, 1188, 644, 190),
        ('pat_wtemp', V, M, 1394, MW, 380, hide_if('patWeather', '따릉이 – 강수량')),
        ('pat_wrain', V, M, 1394, MW, 380, hide_if('patWeather', '따릉이 – 기온')),
        ('pat_rainbox', V, M, 1782, MW, 160),
        ('pat_rank', V, M, 1958, MW, 560),
        # 그래프 오른쪽 위에 올려 둔 고르기 (목업의 칩 자리)
        ('c_pat_dist', C, M + 644 - 216, 518, 200, 88), ('c_pat_weather', C, M + MW - 236, 1400, 220, 88),
    ]
    pat_els = []
    for e in els:
        eid, et, x, y, w, h = e[:6]
        el = {'ElementId': eid, 'ElementType': et, 'XAxisLocation': f'{x}px', 'YAxisLocation': f'{y}px',
              'Width': f'{w}px', 'Height': f'{h}px'}
        if len(e) > 6:
            el['RenderingRules'] = e[6]
        pat_els.append(el)
    pat_layout = [{'Configuration': {'FreeFormLayout': {'Elements': pat_els, 'CanvasSizeOptions': {
        'ScreenCanvasSizeOptions': {'OptimizedViewPortWidth': '1600px'}}}}}]
    pat_sheet = {'SheetId': 'pattern', 'Name': '이용패턴', 'Visuals': pv, 'ParameterControls': pat_controls,
                 'TextBoxes': [tb('pat_tb_cond', blk('보기 조건', '16px', b=True))],
                 'Layouts': pat_layout, 'ContentType': 'INTERACTIVE'}

    # ---------------- 필터
    fg = [
        fgroup('fg_rel_slot_st', [flt_param('f_rel_st', 'slot', 'station_id', 'relStation')], 'relocation'),
        fgroup('fg_rel_slot_day', [flt_param('f_rel_day', 'slot', 'day_type', 'relDayType')], 'relocation'),
        fgroup('fg_rel_slot_rain', [flt_param('f_rel_rain', 'slot', 'rain_label', 'relRain')], 'relocation'),
        fgroup('fg_rel_slot_band', [flt_param('f_rel_band', 'slot', 'temp_band', 'relBands')], 'relocation'),
        fgroup('fg_rel_week', [flt_param('f_rel_wst', 'week', 'station_id', 'relStation')], 'relocation'),
        fgroup('fg_rel_station', [flt_param('f_rel_sst', 'station', 'station_id', 'relStation')], 'relocation'),
        # 폐쇄 검토: 선택한 대여소(clsStation)의 고른 기간 줄만. 근처·0대 표는 자기 자신 줄, 대안 표는 웹이 넘긴 대안(clsAlts) 줄
        fgroup('fg_cls_st', [flt_param('f_cls_st', 'closure', 'station_id', 'clsStation')], 'closure', ['cls_near', 'cls_zero', 'cls_alts']),
        fgroup('fg_cls_in', [flt_eq_num('f_cls_in', 'closure', 'cls_in', 1)], 'closure', ['cls_near', 'cls_zero', 'cls_alts']),
        fgroup('fg_cls_self', [flt_eq_num('f_cls_self', 'closure', 'is_self', 1)], 'closure', ['cls_near', 'cls_zero']),
        fgroup('fg_cls_alts', [flt_param('f_cls_alt', 'closure', 'nb_id', 'clsAlts')], 'closure', ['cls_alts']),
        fgroup('fg_cls_sst', [flt_param('f_cls_sst', 'clssel', 'station_id', 'clsStation')], 'closure', ['cls_trend', 'cls_hour']),
        fgroup('fg_cls_trend', [flt_in('f_cls_trend', 'clssel', 'part', ['trend'])], 'closure', ['cls_trend']),
        fgroup('fg_cls_hour', [flt_in('f_cls_hour', 'clssel', 'part', ['hour'])], 'closure', ['cls_hour']),
        # 한 필터 그룹 안의 필터들은 '또는'으로 묶이므로(12-21 확인) 조건마다 그룹을 따로 둔다 (그룹끼리는 '그리고')
        fgroup('fg_cls_hin', [flt_eq_num('f_cls_hin', 'clssel', 'cls_hin', 1)], 'closure', ['cls_hour']),
        fgroup('fg_pat_month', [flt_eq_num('f_pat_mk', 'month', 'pat_keep', 1)], 'pattern', ['pat_k_total', 'pat_k_month', 'pat_k_st', 'pat_month']),
        fgroup('fg_pat_dong', [flt_eq_num('f_pat_mp', 'month', 'pat_period', 1)], 'pattern', ['pat_rank']),
        fgroup('fg_pat_dist', [flt_eq_num('f_pat_dk', 'dist', 'pat_keep', 1)], 'pattern'),
        fgroup('fg_pat_trip', [flt_eq_num('f_pat_tk', 'trip', 'pat_keep', 1)], 'pattern'),
        fgroup('fg_pat_tmin', [flt_in('f_pat_tmin', 'trip', 'metric', ['use_min'])], 'pattern', ['pat_tmin']),
        fgroup('fg_pat_tdst', [flt_in('f_pat_tdst', 'trip', 'metric', ['use_dst'])], 'pattern', ['pat_tdst']),
        fgroup('fg_pat_transit', [flt_eq_num('f_pat_xk', 'transit', 'pat_keep', 1)], 'pattern'),
        fgroup('fg_pat_weather', [flt_eq_num('f_pat_wk', 'weather', 'pat_keep', 1)], 'pattern'),
    ]

    out = {
        'DataSetIdentifierDeclarations': [{'Identifier': k, 'DataSetArn': ds_arn(k)} for k in DATASETS],
        'Sheets': [rel_sheet, cls_sheet, pat_sheet],
        'CalculatedFields': calc_fields,
        'ParameterDeclarations': params,
        'FilterGroups': fg,
        'AnalysisDefaults': {'DefaultNewSheetConfiguration': {'InteractiveLayoutConfiguration': {'Grid': {
            'CanvasSizeOptions': {'ScreenCanvasSizeOptions': {'ResizeOption': 'FIXED', 'OptimizedViewPortWidth': '1600px'}}}},
            'SheetContentType': 'INTERACTIVE'}},
    }
    # 범례와 툴팁에는 계산 필드 이름이 그대로 나오므로 화면 이름으로 바꾼다
    text = json.dumps(out, ensure_ascii=False)
    for old, new in SHOW_NAMES.items():
        text = text.replace(f'"{old}"', json.dumps(new, ensure_ascii=False)).replace('{' + old + '}', '{' + new + '}')
    return json.loads(text)


SHOW_NAMES = {
    'rel_use': '따릉이 이용량 (대여+반납, 건, 왼쪽 축)', 'rel_metro': '지하철 이용량 (승차+하차, 명, 오른쪽 축)', 'rel_now': '지금 시각', 'rel_zero': '0대 비율',
    'cls_sel_use': '이 대여소', 'cls_all_use': '전체 운영 대여소 1곳당 평균', 'cls_sel_in': '고른 기간에 든 달', 'cls_hour_use': '대여+반납',
    'pat_norm': '상대 크기 (가장 큰 값 = 100)', 'pat_month_man': '이용량 (만 건)', 'pat_trip_man': '건수 (만 건)', 'pat_station_month': '1곳당 월평균 이용',
    'pat_day_use': '따릉이 하루 평균 이용 (왼쪽 축)', 'pat_temp': '월평균 기온 (℃, 오른쪽 축)', 'pat_rain': '월 강수량 (mm, 오른쪽 축)', 'pat_dong_day': '하루 평균 이용',
}


def build_analysis():
    body = {'AwsAccountId': A, 'AnalysisId': DASH_ID, 'Name': DASH_NAME, 'Definition': definition()}
    r = aws('create-analysis', {**body, 'Permissions': [{'Principal': U, 'Actions': AN_ACTS}]}, ok_exists=True)
    if r is None:
        r = aws('update-analysis', body)
        # 권한은 만들 때만 주므로, 누가 콘솔에서 지웠으면 다시 실행할 때 되살린다(2026-12-14 권한이 비어 있었음)
        aws('update-analysis-permissions', {'AwsAccountId': A, 'AnalysisId': DASH_ID,
                                            'GrantPermissions': [{'Principal': U, 'Actions': AN_ACTS}]})
    print('analysis', r.get('Status') or r.get('CreationStatus'), r.get('Arn', ''))
    wait_errors('analysis')


def build_dashboard():
    body = {'AwsAccountId': A, 'DashboardId': DASH_ID, 'Name': DASH_NAME, 'Definition': definition(),
            'DashboardPublishOptions': {'AdHocFilteringOption': {'AvailabilityStatus': 'DISABLED'},
                                        'ExportToCSVOption': {'AvailabilityStatus': 'ENABLED'},
                                        'SheetControlsOption': {'VisibilityState': 'COLLAPSED'}}}
    r = aws('create-dashboard', {**body, 'Permissions': [{'Principal': U, 'Actions': DB_ACTS}]}, ok_exists=True)
    if r is None:
        r = aws('update-dashboard', body)
    ver = int(r['VersionArn'].rsplit('/', 1)[1])
    print('dashboard version', ver, r.get('CreationStatus'))
    wait_errors('dashboard', ver)
    aws('update-dashboard-published-version', {'AwsAccountId': A, 'DashboardId': DASH_ID, 'VersionNumber': ver})
    print('published', ver)


def wait_errors(kind, ver=None):
    for _ in range(60):
        args = ['aws', 'quicksight', f'describe-{kind}', '--region', R, '--aws-account-id', A, f'--{kind}-id', DASH_ID,
                '--output', 'json']
        if ver:
            args += ['--version-number', str(ver)]
        d = json.loads(subprocess.run(args, capture_output=True, text=True).stdout)
        obj = d.get('Analysis') or d.get('Dashboard', {}).get('Version', {})
        st = obj.get('Status')
        if st and not st.endswith('IN_PROGRESS'):
            print(kind, st)
            for e in obj.get('Errors', []):
                print(' ', e.get('Type'), e.get('Message'), e.get('ViolatedEntities', ''))
            return st
        time.sleep(3)


if __name__ == '__main__':
    step = sys.argv[1] if len(sys.argv) > 1 else 'all'
    only = sys.argv[2].split(',') if len(sys.argv) > 2 else list(DATASETS)
    if step in ('datasets', 'all'):
        build_datasets(only)
    if step in ('schedules', 'all'):
        build_schedules()
    if step == 'ingest':
        ingest()
    if step in ('analysis', 'all'):
        build_analysis()
    if step in ('dashboard', 'all'):
        build_dashboard()
