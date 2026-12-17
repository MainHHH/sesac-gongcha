-- 폐쇄 검토 선택한 대여소 그래프: 이용량 추이(전체 기간, part='trend')와 24시간 이용량(고른 기간, part='hour')
-- 선택한 대여소는 closure_station.sql과 같은 규칙(pick)으로 정한다 (Athena 직접 조회, 같은 매개변수)
-- @include closure_base.sql
,
tr AS (
  SELECT sm.month_start,
    sum(IF(sm.station_id = p.sid, sm.rent_count + sm.return_count, 0)) AS s_use,
    sum(IF(sm.station_id = p.sid, sm.operating_days, 0)) AS s_od,
    sum(sm.rent_count + sm.return_count) AS a_use, sum(sm.operating_days) AS a_od
  FROM gongcha_dev_mart.station_month sm CROSS JOIN pick p
  GROUP BY sm.month_start
),
hod AS (
  SELECT sum(sm.operating_days) AS od
  FROM gongcha_dev_mart.station_month sm CROSS JOIN pick p CROSS JOIN rng g
  WHERE sm.station_id = p.sid AND sm.month_start BETWEEN g.m_from AND g.m_to
),
hu AS (
  SELECT mh.hour, sum(mh.use_count) AS u
  FROM gongcha_dev_mart.station_month_hour mh CROSS JOIN pick p CROSS JOIN rng g
  WHERE mh.station_id = p.sid AND mh.month_start BETWEEN g.m_from AND g.m_to
  GROUP BY mh.hour
)
SELECT 'trend' AS part, tr.month_start, CAST(NULL AS integer) AS hour,
  IF(tr.s_od > 0, CAST(tr.s_use AS double) / tr.s_od) AS sel_use,
  IF(tr.a_od > 0, CAST(tr.a_use AS double) / tr.a_od) AS all_use,
  IF(tr.s_od > 0 AND tr.month_start BETWEEN g.m_from AND g.m_to, CAST(tr.s_use AS double) / tr.s_od) AS sel_in,
  CAST(NULL AS double) AS hour_use
FROM tr CROSS JOIN rng g
UNION ALL
-- 24시간: 이용 없는 시간도 0 (분모 Σ운영 일수는 시간마다 같음)
SELECT 'hour', CAST(NULL AS date), h.hour, NULL, NULL, NULL,
  IF(hod.od > 0, CAST(coalesce(hu.u, 0) AS double) / hod.od)
FROM UNNEST(sequence(0, 23)) AS h(hour)
CROSS JOIN hod
LEFT JOIN hu ON hu.hour = h.hour
