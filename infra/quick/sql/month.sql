-- 대여소 × 월 이용 (이용패턴 숫자·월별·행정동 순위)
-- months_back: 다 찬 마지막 달에서 몇 달 전인지 (0 = 마지막 달). days_12·days_all: 최근 12개월·전체 기간의 날 수
-- 운영 대여소가 없는 행정동도 순위표에 '–'로 나오도록 달마다 이용 0인 행 하나를 둔다 (station_id 없음)
WITH bounds AS (SELECT max(month_start) AS last_m, min(month_start) AS first_m FROM gongcha_dev_mart.station_month),
dc AS (SELECT dong_code, avg(lat) AS dong_lat, avg(lon) AS dong_lon FROM gongcha_dev_mart.station_info GROUP BY dong_code),
months AS (SELECT DISTINCT month_start FROM gongcha_dev_mart.station_month)
SELECT sm.station_id, sm.month_start, date_format(sm.month_start, '%Y-%m') AS ym,
  date_diff('month', sm.month_start, b.last_m) AS months_back,
  sm.operating_days, sm.rent_count + sm.return_count AS use_count,
  d.gu_name, d.dong_name, d.gu_name || ' ' || d.dong_name AS dong_label, dc.dong_lat, dc.dong_lon,
  date_diff('day', date_add('month', -11, b.last_m), date_add('month', 1, b.last_m)) AS days_12,
  date_diff('day', b.first_m, date_add('month', 1, b.last_m)) AS days_all
FROM gongcha_dev_mart.station_month sm
CROSS JOIN bounds b
JOIN gongcha_dev_mart.station_info si ON si.station_id = sm.station_id
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = si.dong_code
LEFT JOIN dc ON dc.dong_code = si.dong_code
WHERE sm.operating_days > 0
UNION ALL
SELECT CAST(NULL AS varchar), mo.month_start, date_format(mo.month_start, '%Y-%m'),
  date_diff('month', mo.month_start, b.last_m), 0, 0,
  d.gu_name, d.dong_name, d.gu_name || ' ' || d.dong_name, CAST(NULL AS double), CAST(NULL AS double),
  date_diff('day', date_add('month', -11, b.last_m), date_add('month', 1, b.last_m)),
  date_diff('day', b.first_m, date_add('month', 1, b.last_m))
FROM gongcha_dev_mart.dong_info d
CROSS JOIN months mo
CROSS JOIN bounds b
WHERE NOT EXISTS (SELECT 1 FROM gongcha_dev_mart.station_info si WHERE si.dong_code = d.dong_code)
