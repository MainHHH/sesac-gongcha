-- 이용패턴 사용시간·이동거리 분포와 평균
WITH bounds AS (SELECT max(month_start) AS last_m FROM gongcha_dev_mart.station_month)
SELECT date_diff('month', h.month_start, b.last_m) AS months_back, date_format(h.month_start, '%Y-%m') AS ym,
  d.gu_name || ' ' || d.dong_name AS dong_label,
  h.metric, h.bin_no,
  CASE WHEN h.metric = 'use_min' THEN IF(h.bin_end IS NULL, '120분 이상', format('%d~%d', CAST(h.bin_start AS integer), CAST(h.bin_end AS integer)))
       ELSE IF(h.bin_end IS NULL, '10km 이상', format('%.1f~%.1f', h.bin_start / 1000, h.bin_end / 1000)) END AS bin_label,
  h.trip_count, h.value_sum
FROM gongcha_dev_mart.trip_length_hist h
CROSS JOIN bounds b
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = h.dong_code
