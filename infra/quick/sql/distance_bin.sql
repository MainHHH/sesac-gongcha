-- 이용패턴 역·정류소 거리별 이용: 대여소 × 월을 지하철역·버스 정류소 거리 구간으로 한 번씩 펼친다
WITH bounds AS (SELECT max(month_start) AS last_m FROM gongcha_dev_mart.station_month)
SELECT sm.station_id, date_diff('month', sm.month_start, b.last_m) AS months_back, date_format(sm.month_start, '%Y-%m') AS ym,
  d.gu_name || ' ' || d.dong_name AS dong_label,
  t.kind,
  CASE WHEN t.dist < 100 THEN 1 WHEN t.dist < 200 THEN 2 WHEN t.dist < 300 THEN 3
       WHEN t.dist < 500 THEN 4 WHEN t.dist < 1000 THEN 5 ELSE 6 END AS bin_no,
  CASE WHEN t.dist < 100 THEN '100m 안' WHEN t.dist < 200 THEN '100~200m' WHEN t.dist < 300 THEN '200~300m'
       WHEN t.dist < 500 THEN '300~500m' WHEN t.dist < 1000 THEN '500m~1km' ELSE '1km 이상' END AS bin_label,
  sm.operating_days, sm.rent_count + sm.return_count AS use_count
FROM gongcha_dev_mart.station_month sm
CROSS JOIN bounds b
JOIN gongcha_dev_mart.station_info si ON si.station_id = sm.station_id
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = si.dong_code
CROSS JOIN UNNEST(ARRAY['지하철역', '버스 정류소'], ARRAY[si.nearest_metro_m, si.nearest_bus_m]) AS t(kind, dist)
WHERE t.dist IS NOT NULL AND sm.operating_days > 0
