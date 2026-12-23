# 재배치 지도 기준 시간(1~4시간) 백테스트 — 로컬 DuckDB
# 사용: uv run -q --with duckdb python run.py <data_dir> <mode>
#   mode = repro : 전체 기간 평균으로 전체 기간 채점(이전 Athena 결과 재현 확인)
#   mode = oos   : 앞 기간(~train_end) 평균으로 뒤 기간 채점(표본 밖)
# data_dir 준비(2026-12-18 실행 기준):
#   sh/      = s3://gongcha-dev-analytics-{account_id}/cleaned/station_hour/_versions/20261217T182207/data/ (ym=*/)
#   si/      = s3://gongcha-dev-analytics-{account_id}/mart/station_info/20261217T182207/
#   aws.tsv  = Athena: SELECT CAST(stn_id AS integer) stn, obs_date, ta_day, rn_day FROM gongcha_dev_analytics_cleaned.aws
#              WHERE ta_day IS NOT NULL AND rn_day IS NOT NULL
# repro 결과는 horizon.sql(Athena)과 같음: 55,642,989건, 적중 비율 40.2 / 51.3 / 56.9%.
# 결과 파일: result_oos_topk.tsv(상위 K곳 중 정답 창 안 0대 수, 시각당 평균),
#           result_oos_maplist.tsv(지도 규칙 목록 길이·적중·놓친 비율), result_oos_paired.tsv(날짜별 짝 비교)
import sys, duckdb, time
D, MODE = sys.argv[1], sys.argv[2]
TRAIN_END = '2025-07-31'
TEST_START, TEST_END = '2025-08-01', '2026-09-30'
c = duckdb.connect(f'{D}/hz.duckdb')
t0 = time.time()
def q(sql, show=False):
    r = c.sql(sql)
    if show and r is not None: print(r.df().to_string(index=False)); print(f'-- {time.time()-t0:.0f}s', flush=True)
    return r

# 1) 기본 테이블 (한 번만)
if 'sh' not in [r[0] for r in c.execute('show tables').fetchall()]:
    q(f"""CREATE TABLE sh AS SELECT station_id, obs_date, CAST(hour AS INT) AS hour,
          coalesce(rent_count,0) - coalesce(return_count,0) net, bikes
        FROM read_parquet('{D}/sh/*/*', hive_partitioning=true)""")
    q(f"CREATE TABLE si AS SELECT station_id, aws_stn_id, open_date FROM read_parquet('{D}/si/*') WHERE aws_stn_id IS NOT NULL AND open_date IS NOT NULL")
    q(f"CREATE TABLE aws AS SELECT * FROM read_csv('{D}/aws.tsv', delim='\t', header=true)")
    # 대여소·날짜별 조건(평일·주말, 비 1mm, 기온 구간, 옆 구간)
    q("""CREATE TABLE dd AS
      SELECT si.station_id, a.obs_date,
        IF(isodow(a.obs_date) IN (6,7), '주말', '평일') day_type,
        a.rn_day >= 1 rain,
        CASE WHEN a.ta_day < 5 THEN 0 WHEN a.ta_day < 15 THEN 1 WHEN a.ta_day < 25 THEN 2 ELSE 3 END band,
        a.ta_day ta
      FROM si JOIN aws a ON a.stn = si.aws_stn_id AND a.obs_date >= si.open_date""")
    q("""ALTER TABLE dd ADD COLUMN ob INT""")
    q("""UPDATE dd SET ob = CASE WHEN band = 0 THEN 1 WHEN band = 3 THEN 2
          WHEN [5,15,25][band+1] - ta < ta - [5,15,25][band] THEN band + 1 ELSE band - 1 END""")
    # 정각 단위: 지금 재고 b0, 1~4시간 뒤 재고(시간이 비면 NULL)
    q("""CREATE TABLE u AS SELECT station_id, obs_date, hour AS h, bikes AS b0,
          IF(lead(hour,1) OVER w = hour+1, lead(bikes,1) OVER w, NULL) b1,
          IF(lead(hour,2) OVER w = hour+2, lead(bikes,2) OVER w, NULL) b2,
          IF(lead(hour,3) OVER w = hour+3, lead(bikes,3) OVER w, NULL) b3,
          IF(lead(hour,4) OVER w = hour+4, lead(bikes,4) OVER w, NULL) b4
        FROM sh WHERE bikes IS NOT NULL
        WINDOW w AS (PARTITION BY station_id, obs_date ORDER BY hour)""")
    print('base built', f'{time.time()-t0:.0f}s', flush=True)

if MODE == 'repro':
    slot_end, d0, d1 = '2026-09-30', '2023-07-23', '2026-09-30'
else:
    slot_end, d0, d1 = TRAIN_END, TEST_START, TEST_END

# 2) 비슷한 날 프로필(마트 station_weather_slot과 같은 규칙, slot_end까지의 날로만)
q(f"""CREATE OR REPLACE TEMP TABLE slot AS
  WITH d AS (SELECT * FROM dd WHERE obs_date <= DATE '{slot_end}'),
  cnt AS (SELECT station_id, day_type, rain, band, count(*) dc FROM d GROUP BY ALL),
  agg AS (SELECT d.station_id, d.day_type, d.rain, d.band, s.hour, sum(s.net) net
          FROM d JOIN sh s USING (station_id, obs_date) GROUP BY ALL)
  SELECT c.station_id, c.day_type, c.rain, c.band, hr AS hour, c.dc, coalesce(a.net,0) net
  FROM cnt c CROSS JOIN range(24) t(hr)
  LEFT JOIN agg a ON a.station_id=c.station_id AND a.day_type=c.day_type AND a.rain=c.rain AND a.band=c.band AND a.hour=hr""")
# 채점 날짜마다 시간대 평균 순유출(5일 미만이면 옆 기온 구간을 더함), 1~4칸 누적
q(f"""CREATE OR REPLACE TEMP TABLE prof AS
  WITH p AS (
    SELECT d.station_id, d.obs_date, s1.hour,
      IF(s1.dc < 5, (s1.net + coalesce(s2.net,0)) / (s1.dc + coalesce(s2.dc,0)), s1.net / s1.dc) pn,
      IF(s1.dc < 5, s1.dc + coalesce(s2.dc,0), s1.dc) AS days
    FROM dd d
    JOIN slot s1 ON s1.station_id=d.station_id AND s1.day_type=d.day_type AND s1.rain=d.rain AND s1.band=d.band
    LEFT JOIN slot s2 ON s2.station_id=d.station_id AND s2.day_type=d.day_type AND s2.rain=d.rain AND s2.band=d.ob AND s2.hour=s1.hour
    WHERE d.obs_date BETWEEN DATE '{d0}' AND DATE '{d1}')
  SELECT station_id, obs_date, hour, days,
    sum(pn) OVER (w ROWS BETWEEN CURRENT ROW AND 0 FOLLOWING) c1,
    sum(pn) OVER (w ROWS BETWEEN CURRENT ROW AND 1 FOLLOWING) c2,
    sum(pn) OVER (w ROWS BETWEEN CURRENT ROW AND 2 FOLLOWING) c3,
    sum(pn) OVER (w ROWS BETWEEN CURRENT ROW AND 3 FOLLOWING) c4
  FROM p WINDOW w AS (PARTITION BY station_id, obs_date ORDER BY hour)""")

# 3) 채점 대상: 정각 0~20시, 지금 재고 > 0, 1~3시간 뒤 재고가 모두 있는 곳
q(f"""CREATE OR REPLACE TEMP TABLE x AS
  SELECT u.station_id, u.obs_date, u.h, d.day_type, month(u.obs_date) mon, u.b0,
    least(u.b1) m1, least(u.b1,u.b2) m2, least(u.b1,u.b2,u.b3) m3, u.b4,
    u.b0 e0, u.b0 - p.c1 e1, u.b0 - p.c2 e2, u.b0 - p.c3 e3, u.b0 - p.c4 e4
  FROM u JOIN prof p ON p.station_id=u.station_id AND p.obs_date=u.obs_date AND p.hour=u.h
  JOIN dd d ON d.station_id=u.station_id AND d.obs_date=u.obs_date
  WHERE p.days >= 5 AND u.h <= 20 AND u.b0 > 0
    AND u.b1 IS NOT NULL AND u.b2 IS NOT NULL AND u.b3 IS NOT NULL
    AND u.obs_date BETWEEN DATE '{d0}' AND DATE '{d1}'""")
print('x rows', c.execute('select count(*) from x').fetchall()[0][0], f'{time.time()-t0:.0f}s', flush=True)

if MODE == 'repro':
    # 이전 Athena 방식(목록 = 반올림 예상 재고 < 0, 정답 창 = 기준 시간과 같은 길이)
    q("""SELECT g, count(*) n,
      round(100*count_if(round(e1,1)<0 AND m1=0)/count_if(round(e1,1)<0),1) r1,
      round(100*count_if(round(e2,1)<0 AND m2=0)/count_if(round(e2,1)<0),1) r2,
      round(100*count_if(round(e3,1)<0 AND m3=0)/count_if(round(e3,1)<0),1) r3,
      round(count_if(round(e2,1)<0)/count(DISTINCT (obs_date,h)),1) list2_per_slot
    FROM (SELECT *, day_type g FROM x UNION ALL SELECT *, '전체' g FROM x) GROUP BY g ORDER BY g""", True)
    sys.exit()

# 4) 표본 밖: 기준 H(0=지금 재고만, 1~4시간)마다 같은 시각 안에서 예상 재고가 낮은 순으로 순위
#    동점은 대여소·날짜·시각 해시로 섞음(모든 기준에 같은 규칙)
q("""CREATE OR REPLACE TEMP TABLE r AS
  SELECT *, hash(station_id, obs_date, h) tb,
    row_number() OVER (PARTITION BY obs_date, h ORDER BY e0, hash(station_id, obs_date, h)) r0,
    row_number() OVER (PARTITION BY obs_date, h ORDER BY e1, hash(station_id, obs_date, h)) r1,
    row_number() OVER (PARTITION BY obs_date, h ORDER BY e2, hash(station_id, obs_date, h)) r2,
    row_number() OVER (PARTITION BY obs_date, h ORDER BY e3, hash(station_id, obs_date, h)) r3,
    row_number() OVER (PARTITION BY obs_date, h ORDER BY e4, hash(station_id, obs_date, h)) r4
  FROM x""")
print('ranked', f'{time.time()-t0:.0f}s', flush=True)

def grp(expr):
    return f"""(SELECT *, {expr} g FROM r)"""
GROUPS = {
  '전체': "'전체'",
  '요일': "day_type",
  '시간대': "CASE WHEN h<=6 THEN '0-6시' WHEN h<=9 THEN '7-9시' WHEN h<=16 THEN '10-16시' WHEN h<=19 THEN '17-19시' ELSE '20시' END",
  '계절': "CASE WHEN mon IN (12,1,2) THEN '겨울' WHEN mon IN (3,4,5) THEN '봄' WHEN mon IN (6,7,8) THEN '여름' ELSE '가을' END",
}
out = []
for win, mcol, extra in [(3, 'm3', ''), (2, 'm2', ''), (4, 'least(m3,b4)', 'AND b4 IS NOT NULL AND h <= 19')]:
    for gname, gexpr in GROUPS.items():
        if win != 3 and gname != '전체' and gname != '요일': continue
        cols = []
        for K in (10, 20, 50):
            for H in range(5):
                cols.append(f"count_if(r{H}<={K} AND {mcol}=0)/count(DISTINCT (obs_date,h)) k{K}_h{H}")
        sql = f"""SELECT {win} win, '{gname}' grp, g, count(DISTINCT (obs_date,h)) slots,
            round(count_if({mcol}=0)/count(DISTINCT (obs_date,h)),1) empties_per_slot, {', '.join(cols)}
          FROM {grp(gexpr)} WHERE 1=1 {extra} GROUP BY g ORDER BY g"""
        df = q(sql).df(); out.append(df)
        print(df.round(2).to_string(index=False), flush=True)
import pandas as pd
pd.concat(out).round(3).to_csv(f'{D}/topk.tsv', sep='\t', index=False)

# 5) 지도 규칙 목록(예상 재고 < 0) 그대로: 기준별 목록 길이와 3시간 안 0대 적중
df = q("""SELECT day_type AS g, count(DISTINCT (obs_date,h)) slots,
   round(count_if(m3=0)/count(DISTINCT (obs_date,h)),1) empties,
   """ + ', '.join(f"round(count_if(round(e{H},1)<0)/count(DISTINCT (obs_date,h)),1) list{H}, round(100*count_if(round(e{H},1)<0 AND m3=0)/count_if(round(e{H},1)<0),1) prec{H}, round(100*count_if(round(e{H},1)<0 AND m3=0)/count_if(m3=0),1) rec{H}" for H in range(1,5)) + """
  FROM (SELECT * FROM x UNION ALL SELECT * REPLACE ('전체' AS day_type) FROM x) GROUP BY day_type ORDER BY day_type""").df()
print(df.to_string(index=False)); df.to_csv(f'{D}/maplist.tsv', sep='\t', index=False)

# 6) 날짜별 짝 비교(정답 창 2·3·4시간, K=20): 2시간 기준이 1·3시간보다 나은 날의 비율과 차이의 95% 구간
rows=[]
for win, mcol, extra in [(2,'m2',''),(3,'m3',''),(4,'least(m3,b4)','AND b4 IS NOT NULL AND h <= 19')]:
    for K in (10,20,50):
        d = q(f"""SELECT obs_date, count(DISTINCT h) n,
              count_if(r1<={K} AND {mcol}=0) a1, count_if(r2<={K} AND {mcol}=0) a2, count_if(r3<={K} AND {mcol}=0) a3
            FROM r WHERE 1=1 {extra} GROUP BY obs_date""").df()
        for o in ('a1','a3'):
            diff = (d['a2']-d[o])/d['n']
            m, se = diff.mean(), diff.std()/len(diff)**0.5
            rows.append(dict(win=win, K=K, vs=o.replace('a','')+'h', diff_per_slot=round(m,3), lo=round(m-1.96*se,3), hi=round(m+1.96*se,3),
                             days=len(d), win_days=int((diff>0).sum()), lose_days=int((diff<0).sum())))
pd.DataFrame(rows).to_csv(f'{D}/paired.tsv', sep='\t', index=False); print(pd.DataFrame(rows).to_string(index=False))
print(f'done {time.time()-t0:.0f}s')
