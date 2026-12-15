"""이용패턴 화면 지도의 행정동 경계를 만든다 (행정동 개편이 있을 때만 다시 실행).

결과: web/data/dongs.geojson  행정동 경계 (데모 폴더의 2025 경계를 골드 dong_info의 dong_code로 맞추고 좌표를 줄임)

이용패턴 숫자 칸·지도 색·행정동 순위 자료(usage.json)는 2026-12-14부터 골드 작업(src/glue/etl/build_mart.py
export_usage)이 게시할 때마다 지도 버킷 base/{run_id}/usage.json.gz에 쓰고, 웹은 /map/base/latest.json을 거쳐 읽는다.
그 전에는 이 스크립트가 web/data/usage.json을 만들어 손으로 올렸다.

실행: python3 web/tools/export_usage.py   (aws CLI 자격증명 필요, Athena 읽기만)
"""
import csv
import io
import json
import os
import subprocess
import time

R = 'ap-northeast-2'
WG = 'gongcha-dev'
HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.dirname(HERE)
GEO_SRC = os.path.join(WEB, '..', '..', '데모', 'ttareungi', 'seoul-dongs.geojson')


def aws(*args):
    r = subprocess.run(['aws', *args, '--region', R, '--output', 'json'], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr)
    return json.loads(r.stdout) if r.stdout.strip() else None


def athena(sql):
    qid = aws('athena', 'start-query-execution', '--work-group', WG, '--query-string', sql)['QueryExecutionId']
    while True:
        q = aws('athena', 'get-query-execution', '--query-execution-id', qid)['QueryExecution']
        st = q['Status']['State']
        if st in ('SUCCEEDED', 'FAILED', 'CANCELLED'):
            break
        time.sleep(1.5)
    if st != 'SUCCEEDED':
        raise SystemExit(f"{st}: {q['Status'].get('StateChangeReason')}")
    out = q['ResultConfiguration']['OutputLocation']
    body = subprocess.run(['aws', 's3', 'cp', out, '-', '--region', R], capture_output=True, text=True, check=True).stdout
    return list(csv.DictReader(io.StringIO(body)))


DONGS = """
SELECT dong_code, gu_name, dong_name FROM gongcha_dev_mart.dong_info ORDER BY gu_name, dong_name
"""


def main():
    dongs = athena(DONGS)
    # 경계: 데모 파일은 10자리 행정기관코드라 자치구 + 동 이름으로 dong_code를 붙인다
    # 경계 파일이 옛 이름이거나 합쳐지기 전 동이면 지금 동으로 붙인다 (용신동 = 옛 신설동 + 용두동)
    alias = {('강동구', '상일제1동'): '상일1동', ('강동구', '상일제2동'): '상일2동',
             ('동대문구', '신설동'): '용신동', ('동대문구', '용두동'): '용신동'}
    by_name = {(r['gu_name'], r['dong_name']): r['dong_code'] for r in dongs}
    geo = json.load(open(GEO_SRC))
    rnd = lambda c: [rnd(x) for x in c] if isinstance(c[0], list) else [round(c[0], 5), round(c[1], 5)]
    polys, miss = {}, []
    for ft in geo['features']:
        p = ft['properties']
        key = (p['district'], alias.get((p['district'], p['name']), p['name']))
        code = by_name.get(key)
        if not code:
            miss.append(f"{p['district']} {p['name']}")
            continue
        g = ft['geometry']
        polys.setdefault(code, []).extend([rnd(g['coordinates'])] if g['type'] == 'Polygon' else rnd(g['coordinates']))
    feats = [{'type': 'Feature', 'properties': {'code': c}, 'geometry': {'type': 'MultiPolygon', 'coordinates': ps}}
             for c, ps in polys.items()]
    with open(os.path.join(WEB, 'data', 'dongs.geojson'), 'w') as f:
        json.dump({'type': 'FeatureCollection', 'features': feats}, f, ensure_ascii=False, separators=(',', ':'))

    no_shape = [f"{r['gu_name']} {r['dong_name']}" for r in dongs if r['dong_code'] not in {x['properties']['code'] for x in feats}]
    print(f"행정동 {len(dongs)} · 경계 {len(feats)}개 맞춤 · 경계 파일에만 있는 동 {miss} · 경계 없는 동 {no_shape}")


if __name__ == '__main__':
    main()
