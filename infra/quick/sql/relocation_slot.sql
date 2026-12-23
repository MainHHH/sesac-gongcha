-- 재배치 상세 그래프 2개(24시간 따릉이·지하철, 24시간 0대 비율): 비슷한 날 칸 + 대여소 주변 지하철 시간대 평균
-- 지하철 값은 날씨·요일과 무관한 하루 평균이라 같은 (대여소, 시) 행마다 같은 값이 붙는다. 그래프에서는 max로 읽는다.
SELECT s.station_id, s.day_type, CAST(s.hour AS integer) AS hour,
  IF(s.is_rain_day, '비 옴', '비 안 옴') AS rain_label, s.temp_band, s.day_count,
  s.rent_count + s.return_count AS use_count, s.stock_obs_count, s.stock_zero_count,
  IF(m.day_count > 0, CAST(m.metro_count_300 AS double) / m.day_count) AS metro_avg_300,
  IF(m.day_count > 0, CAST(m.metro_count_500 AS double) / m.day_count) AS metro_avg_500,
  IF(m.day_count > 0, CAST(m.metro_count_1000 AS double) / m.day_count) AS metro_avg_1000
FROM gongcha_dev_mart.station_weather_slot s
LEFT JOIN gongcha_dev_mart.station_metro_hour m ON m.station_id = s.station_id AND m.hour = s.hour
