-- 폐쇄 검토 선택한 대여소 그래프 (SPICE, 매일 05:00 새로고침)
-- part='trend': 이용량 추이. 대여소 × 자료의 모든 달 (자료 없는 달은 이용·운영 일수 NULL). a_use·a_od는 그 달 전체 대여소 합
-- part='hour': 24시간 이용량. 대여소 × 달 × 시간 (이용 없는 시간 0). 시간 줄마다 그 달 운영 일수를 둬서
--              고른 기간의 Σ이용 ÷ Σ운영 일수가 된다
-- 선택한 대여소(clsStation)는 웹이 /api/closure 응답으로 정해 넘기고, 고른 기간(clsFrom~clsTo)은 Quick 계산 필드가 고른다.
WITH months AS (SELECT DISTINCT month_start FROM gongcha_dev_mart.station_month),
tot AS (
  SELECT month_start, sum(rent_count + return_count) AS a_use, sum(operating_days) AS a_od
  FROM gongcha_dev_mart.station_month
  GROUP BY month_start
)
SELECT 'trend' AS part, si.station_id, mo.month_start,
  CAST(date_format(mo.month_start, '%Y%m') AS integer) AS ym_n, CAST(NULL AS integer) AS hour,
  sm.rent_count + sm.return_count AS use_cnt, sm.operating_days AS od, t.a_use, t.a_od
FROM gongcha_dev_mart.station_info si
CROSS JOIN months mo
JOIN tot t ON t.month_start = mo.month_start
LEFT JOIN gongcha_dev_mart.station_month sm ON sm.station_id = si.station_id AND sm.month_start = mo.month_start
UNION ALL
SELECT 'hour', sm.station_id, CAST(NULL AS date),
  CAST(date_format(sm.month_start, '%Y%m') AS integer), h.hour,
  coalesce(mh.use_count, 0), sm.operating_days, NULL, NULL
FROM gongcha_dev_mart.station_month sm
CROSS JOIN UNNEST(sequence(0, 23)) AS h(hour)
LEFT JOIN gongcha_dev_mart.station_month_hour mh
  ON mh.station_id = sm.station_id AND mh.month_start = sm.month_start AND mh.hour = h.hour
