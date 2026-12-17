-- 화면 머리 '분석 자료 ○○까지': 표별 마지막 게시본의 자료 끝 날
WITH last AS (
  SELECT table_name, source, max_by(data_to, built_at) AS data_to
  FROM gongcha_dev_mart.mart_build_log WHERE status = 'published' GROUP BY 1, 2
)
SELECT
  max(IF(table_name = 'station_week_hour', date_format(data_to, '%Y-%m-%d'))) AS stock_to,
  max(IF(table_name = 'station_weather_slot' AND source = '기상', date_format(data_to, '%Y-%m-%d'))) AS slot_to,
  max(IF(table_name = 'station_month' AND source = '대여', date_format(data_to, '%Y-%m'))) AS rent_to,
  max(IF(table_name = 'weather_month_usage' AND source = '기상', date_format(data_to, '%Y-%m'))) AS weather_to,
  max(IF(table_name = 'dong_transit_month' AND source = '버스지하철', date_format(data_to, '%Y-%m'))) AS transit_to
FROM last
