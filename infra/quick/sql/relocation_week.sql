-- 재배치 상세: 지난 일주일 0대였던 시간 (7일 × 24시간). is_zero 1 = 0대, 0 = 1대 이상, NULL = 미관측
SELECT station_id, obs_date, CAST(hour AS integer) AS hour, bikes,
  IF(bikes IS NULL, NULL, IF(bikes = 0, 1, 0)) AS is_zero,
  date_format(obs_date, '%m-%d') || ' (' || element_at(ARRAY['월', '화', '수', '목', '금', '토', '일'], day_of_week(obs_date)) || ')' AS day_label
FROM gongcha_dev_mart.station_week_hour
