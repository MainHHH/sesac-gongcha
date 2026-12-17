-- 이용패턴 따릉이·버스·지하철 시간대 이용 (세 줄을 색으로 나누려고 kind로 펼친다)
WITH bounds AS (SELECT max(month_start) AS last_m FROM gongcha_dev_mart.station_month)
SELECT date_diff('month', t.month_start, b.last_m) AS months_back, date_format(t.month_start, '%Y-%m') AS ym,
  d.gu_name || ' ' || d.dong_name AS dong_label,
  CAST(t.hour AS integer) AS hour, k.kind, k.cnt
FROM gongcha_dev_mart.dong_transit_month t
CROSS JOIN bounds b
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = t.dong_code
CROSS JOIN UNNEST(ARRAY['따릉이 이용량', '버스 이용량', '지하철 이용량'], ARRAY[t.use_count, t.bus_count, t.metro_count]) AS k(kind, cnt)
