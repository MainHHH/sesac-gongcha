-- station_weather_slot 비슷한 날의 시간대 프로필: 대여소 × 평일·주말 × 시간대 × 강수일 × 기온 구간.
-- 날 = 문 연 날 이후이고 대응 기상 지점의 일평균 기온·일강수가 모두 있는 날(~{{slot_end}}).
-- 평일·주말은 토·일 = 주말(공휴일은 평일). 비 온 날 = rn_day 1mm 이상(1mm 미만은 안 온 날, 2026-12-11 기준 변경). 기온 구간 = ta_day 5·15·25℃ 경계.
-- day_count는 24시간 칸 모두 같고, 이용이 없던 시간은 0건이다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_weather_slot` (
  `station_id` string,
  `day_type` string,
  `hour` tinyint,
  `is_rain_day` boolean,
  `temp_band` string,
  `day_count` int,
  `rent_count` bigint,
  `return_count` bigint,
  `stock_obs_count` bigint,
  `stock_zero_count` bigint
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_weather_slot`
WITH si AS (
  SELECT station_id, aws_stn_id, open_date FROM `{{db}}`.`station_info`
  WHERE open_date IS NOT NULL AND aws_stn_id IS NOT NULL
),
wx AS (
  SELECT CAST(stn_id AS integer) AS stn, obs_date, ta_day, rn_day
  FROM {{cleaned}}.aws
  WHERE ta_day IS NOT NULL AND rn_day IS NOT NULL AND obs_date <= date '{{slot_end}}'
),
d AS (
  SELECT si.station_id, wx.obs_date,
    IF(day_of_week(wx.obs_date) IN (6, 7), '주말', '평일') AS day_type,
    wx.rn_day >= 1 AS is_rain_day,
    CASE WHEN wx.ta_day < 5 THEN '5℃ 미만' WHEN wx.ta_day < 15 THEN '5~15℃'
         WHEN wx.ta_day < 25 THEN '15~25℃' ELSE '25℃ 이상' END AS temp_band
  FROM si JOIN wx ON wx.stn = si.aws_stn_id AND wx.obs_date >= si.open_date
),
cnt AS (
  SELECT station_id, day_type, is_rain_day, temp_band, count(*) AS day_count
  FROM d GROUP BY 1, 2, 3, 4
),
agg AS (
  SELECT d.station_id, d.day_type, d.is_rain_day, d.temp_band, h.hour,
    sum(coalesce(h.rent_count, 0)) AS rent_count,
    sum(coalesce(h.return_count, 0)) AS return_count,
    count(h.bikes) AS stock_obs_count,
    count_if(h.bikes = 0) AS stock_zero_count
  FROM d
  JOIN {{cleaned}}.station_hour h ON h.station_id = d.station_id AND h.obs_date = d.obs_date
  WHERE h.ym <= '{{slot_ym}}'
  GROUP BY 1, 2, 3, 4, 5
)
SELECT c.station_id, c.day_type, CAST(t.hr AS tinyint), c.is_rain_day, c.temp_band,
  CAST(c.day_count AS integer),
  coalesce(a.rent_count, 0), coalesce(a.return_count, 0),
  coalesce(a.stock_obs_count, 0), coalesce(a.stock_zero_count, 0)
FROM cnt c
CROSS JOIN UNNEST(sequence(0, 23)) AS t(hr)
LEFT JOIN agg a ON a.station_id = c.station_id AND a.day_type = c.day_type
  AND a.is_rain_day = c.is_rain_day AND a.temp_band = c.temp_band AND a.hour = t.hr

-- @validate
SELECT IF(n = 0, fail('station_weather_slot 비어 있음'),
       IF(dup > 0, fail('station_weather_slot PK 중복'),
       IF(bad > 0, fail('station_weather_slot 값 범위 이상'),
       IF(not24 > 0, fail('station_weather_slot 24칸이 아니거나 day_count가 칸마다 다름 ' || CAST(not24 AS varchar)),
       IF(st < 2000, fail('station_weather_slot 대여소 수가 적음 ' || CAST(st AS varchar)), 'ok')))))
FROM (
  SELECT count(*) AS n, count(DISTINCT station_id) AS st,
    count(*) - count(DISTINCT station_id || '|' || day_type || '|' || CAST(hour AS varchar) || '|'
      || CAST(is_rain_day AS varchar) || '|' || temp_band) AS dup,
    count_if(day_count <= 0 OR rent_count < 0 OR return_count < 0 OR stock_zero_count > stock_obs_count
      OR stock_obs_count > day_count OR hour NOT BETWEEN 0 AND 23
      OR day_type NOT IN ('평일', '주말') OR temp_band NOT IN ('5℃ 미만', '5~15℃', '15~25℃', '25℃ 이상')) AS bad,
    (SELECT count(*) FROM (
      SELECT station_id, day_type, is_rain_day, temp_band
      FROM `{{db}}`.`station_weather_slot`
      GROUP BY 1, 2, 3, 4
      HAVING count(*) <> 24 OR min(day_count) <> max(day_count))) AS not24
  FROM `{{db}}`.`station_weather_slot`
)
