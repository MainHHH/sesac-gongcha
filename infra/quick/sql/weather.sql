-- 이용패턴 기온·강수와 비 온 날 비교
-- 행정동: a×r = rain_day_use_count, b×r = dry_day_use_count ÷ dry_day_count × rain_day_count (그달 비 온 날·안 온 날이 다 있을 때만)
-- 서울 전체: 그달 값이 행정동 행마다 같으므로 그달 첫 행에만 넣어(s_*) 더해도 한 번만 세게 한다
WITH bounds AS (SELECT max(month_start) AS last_m FROM gongcha_dev_mart.station_month)
SELECT w.month_start, date_diff('month', w.month_start, b.last_m) AS months_back, date_format(w.month_start, '%Y-%m') AS ym,
  d.gu_name || ' ' || d.dong_name AS dong_label,
  w.day_count, w.use_count, w.ta_avg, w.rain_mm, w.seoul_ta_avg, w.seoul_rain_mm,
  IF(w.rain_day_count > 0 AND w.dry_day_count > 0, w.rain_day_use_count, 0) AS d_ar,
  IF(w.rain_day_count > 0 AND w.dry_day_count > 0, CAST(w.dry_day_use_count AS double) / w.dry_day_count * w.rain_day_count, 0) AS d_br,
  IF(w.rain_day_count > 0 AND w.dry_day_count > 0, w.rain_day_count, 0) AS d_r,
  IF(row_number() OVER (PARTITION BY w.month_start ORDER BY w.dong_code) = 1, coalesce(w.seoul_rain_day_use_avg * w.seoul_rain_weight, 0), 0) AS s_ar,
  IF(row_number() OVER (PARTITION BY w.month_start ORDER BY w.dong_code) = 1, coalesce(w.seoul_dry_day_use_avg * w.seoul_rain_weight, 0), 0) AS s_br,
  IF(row_number() OVER (PARTITION BY w.month_start ORDER BY w.dong_code) = 1, coalesce(w.seoul_rain_weight, 0), 0) AS s_r
FROM gongcha_dev_mart.weather_month_usage w
CROSS JOIN bounds b
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = w.dong_code
