-- 오차 비교 (2026-12-17, 0.44GB·59초). 대상: 0~20시 정각, h~h+3시 재고가 모두 있는 곳(재고 0 포함). 앞부분(si~stk)은 horizon.sql과 같다.
-- mae = |예상 순유출 − 실제 재고 변화| 평균, naive = 안 바뀐다고 본 경우(|실제 변화| 평균), sm = 예상 재고를 0에서 자른 뒤의 오차. 실제 변화에는 재배치도 들어 있다.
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
x AS (      -- 정각 h(0~20시), h~h+3시 재고가 모두 있는 곳(재고 0인 곳 포함). 실제 변화 = 정각 재고 − H시간 뒤 재고
  SELECT p.day_type, t.h,
    element_at(k.b, t.h) AS b0,
    element_at(k.b, t.h) - element_at(k.b, t.h + 1) AS a1,
    element_at(k.b, t.h) - element_at(k.b, t.h + 2) AS a2,
    element_at(k.b, t.h) - element_at(k.b, t.h + 3) AS a3,
    element_at(p.pnet, t.h) AS p1,
    element_at(p.pnet, t.h) + element_at(p.pnet, t.h + 1) AS p2,
    element_at(p.pnet, t.h) + element_at(p.pnet, t.h + 1) + element_at(p.pnet, t.h + 2) AS p3
  FROM prof p JOIN stk k ON k.station_id = p.station_id AND k.obs_date = p.obs_date
  CROSS JOIN UNNEST(sequence(0, 20)) AS t(h)
  WHERE p.days >= 5 AND element_at(k.b, t.h) IS NOT NULL
    AND element_at(k.b, t.h + 1) IS NOT NULL AND element_at(k.b, t.h + 2) IS NOT NULL AND element_at(k.b, t.h + 3) IS NOT NULL
)
SELECT g, count(*) AS n,
  avg(abs(p1 - a1)) AS mae1, avg(abs(a1)) AS naive1, avg(abs(p1 - a1) / 1) AS _x1,
  avg(abs(p2 - a2)) AS mae2, avg(abs(a2)) AS naive2,
  avg(abs(p3 - a3)) AS mae3, avg(abs(a3)) AS naive3,
  avg(abs(greatest(b0 - p1, 0) - (b0 - a1))) AS sm1,
  avg(abs(greatest(b0 - p2, 0) - (b0 - a2))) AS sm2,
  avg(abs(greatest(b0 - p3, 0) - (b0 - a3))) AS sm3
FROM (SELECT x.*, day_type AS g FROM x UNION ALL SELECT x.*, '전체' AS g FROM x)
GROUP BY g ORDER BY g
