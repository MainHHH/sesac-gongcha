-- 지도 판정 기준 시간(1·2·3시간) 전체 기간 비교 (2026-12-17, 읽기 전용, Athena 0.44GB·111초)
-- 기간: 2023-07-23(재고 시작) ~ 2026-09-30(일별 기상 끝). 지금 운영 대여소(마트 station_info)만.
-- 정각 h(0~20시)에 재고 > 0이고 h+1~h+3시 재고가 모두 있는 대여소-시간을 세 기준의 같은 대상으로 쓴다.
-- 예상 재고 = 정각 재고 − 비슷한 날(그날 실제 평일·주말, 일강수 1mm, 일평균기온 4구간) 평균 순유출을 h부터 H칸 합.
--   5일 미만이면 옆 기온 구간을 더하고, 그래도 5일 미만이면 뺀다(지도 Lambda와 같은 규칙). 보충할 곳 = round(예상, 1) < 0.
-- 맞힘 = 보충할 곳 중 h+1~h+H시 정각 재고에 0대가 있음. z = 판정과 상관없이 실제로 0대가 된 곳.
-- 주의: 비슷한 날 값(station_weather_slot)이 시험 기간 자체를 포함한 표본 안 시험이다. 그사이 재배치로 채워진 곳은 못 맞힘으로 센다.
WITH si AS (
  SELECT station_id, aws_stn_id, open_date FROM gongcha_dev_mart.station_info
  WHERE aws_stn_id IS NOT NULL AND open_date IS NOT NULL
),
wx AS (
  SELECT si.station_id, a.obs_date,
    IF(day_of_week(a.obs_date) IN (6, 7), '주말', '평일') AS day_type,
    a.rn_day >= 1 AS rain,
    CASE WHEN a.ta_day < 5 THEN 0 WHEN a.ta_day < 15 THEN 1 WHEN a.ta_day < 25 THEN 2 ELSE 3 END AS band,
    a.ta_day AS ta
  FROM si JOIN gongcha_dev_analytics_cleaned.aws a
    ON CAST(a.stn_id AS integer) = si.aws_stn_id AND a.obs_date >= si.open_date
  WHERE a.ta_day IS NOT NULL AND a.rn_day IS NOT NULL
    AND a.obs_date BETWEEN date '2023-07-23' AND date '2026-09-30'
),
w AS (
  SELECT wx.*,
    CASE WHEN band = 0 THEN 1 WHEN band = 3 THEN 2
         WHEN element_at(ARRAY[5e0, 15e0, 25e0], band + 1) - ta < ta - element_at(ARRAY[5e0, 15e0, 25e0], band)
         THEN band + 1 ELSE band - 1 END AS ob
  FROM wx
),
slot AS (
  SELECT station_id, day_type, is_rain_day, hour, day_count, rent_count - return_count AS net,
    CASE temp_band WHEN '5℃ 미만' THEN 0 WHEN '5~15℃' THEN 1 WHEN '15~25℃' THEN 2 ELSE 3 END AS band
  FROM gongcha_dev_mart.station_weather_slot
),
prof AS (   -- 대여소·날짜별 시간대 평균 순유출(지도 Lambda와 같은 규칙: 5일 미만이면 옆 기온 구간을 더함)
  SELECT w.station_id, w.obs_date, w.day_type,
    map_agg(s1.hour, CAST(IF(s1.day_count < 5, s1.net + coalesce(s2.net, 0), s1.net) AS double)
                      / IF(s1.day_count < 5, s1.day_count + coalesce(s2.day_count, 0), s1.day_count)) AS pnet,
    max(IF(s1.day_count < 5, s1.day_count + coalesce(s2.day_count, 0), s1.day_count)) AS days
  FROM w
  JOIN slot s1 ON s1.station_id = w.station_id AND s1.day_type = w.day_type AND s1.is_rain_day = w.rain AND s1.band = w.band
  LEFT JOIN slot s2 ON s2.station_id = w.station_id AND s2.day_type = w.day_type AND s2.is_rain_day = w.rain
    AND s2.band = w.ob AND s2.hour = s1.hour
  GROUP BY 1, 2, 3
),
stk AS (
  SELECT h.station_id, h.obs_date, map_agg(h.hour, h.bikes) AS b
  FROM gongcha_dev_analytics_cleaned.station_hour h
  JOIN si ON si.station_id = h.station_id
  WHERE h.ym BETWEEN '2023-07' AND '2026-09' AND h.bikes IS NOT NULL
    AND h.obs_date BETWEEN date '2023-07-23' AND date '2026-09-30'
  GROUP BY 1, 2
),
x AS (      -- 정각 h(0~20시): 지금 재고 > 0이고 h+1~h+3시 재고가 모두 있는 곳만. 세 기준을 같은 대상으로 비교
  SELECT p.day_type, p.obs_date, t.h,
    element_at(k.b, t.h) AS b0,
    least(element_at(k.b, t.h + 1)) AS m1,
    least(element_at(k.b, t.h + 1), element_at(k.b, t.h + 2)) AS m2,
    least(element_at(k.b, t.h + 1), element_at(k.b, t.h + 2), element_at(k.b, t.h + 3)) AS m3,
    element_at(k.b, t.h) - element_at(p.pnet, t.h) AS e1,
    element_at(k.b, t.h) - element_at(p.pnet, t.h) - element_at(p.pnet, t.h + 1) AS e2,
    element_at(k.b, t.h) - element_at(p.pnet, t.h) - element_at(p.pnet, t.h + 1) - element_at(p.pnet, t.h + 2) AS e3
  FROM prof p JOIN stk k ON k.station_id = p.station_id AND k.obs_date = p.obs_date
  CROSS JOIN UNNEST(sequence(0, 20)) AS t(h)
  WHERE p.days >= 5
    AND element_at(k.b, t.h) > 0
    AND element_at(k.b, t.h + 1) IS NOT NULL AND element_at(k.b, t.h + 2) IS NOT NULL AND element_at(k.b, t.h + 3) IS NOT NULL
)
SELECT g, count(*) AS n, count(DISTINCT (obs_date, h)) AS slots,
  count_if(round(e1, 1) < 0) AS f1, count_if(round(e1, 1) < 0 AND m1 = 0) AS h1, count_if(m1 = 0) AS z1,
  count_if(round(e2, 1) < 0) AS f2, count_if(round(e2, 1) < 0 AND m2 = 0) AS h2, count_if(m2 = 0) AS z2,
  count_if(round(e3, 1) < 0) AS f3, count_if(round(e3, 1) < 0 AND m3 = 0) AS h3, count_if(m3 = 0) AS z3
FROM (SELECT x.*, day_type AS g FROM x UNION ALL SELECT x.*, '전체' AS g FROM x)
GROUP BY g ORDER BY g
