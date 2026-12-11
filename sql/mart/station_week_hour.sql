-- station_week_hour 지난 7일 시간별 재고: 지금 운영 대여소 × 날짜(재고 자료 끝 날 {{stock_end}}까지 7일) × 시간.
-- 관측되지 않은 칸은 bikes = NULL.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_week_hour` (
  `station_id` string,
  `obs_date` date,
  `hour` tinyint,
  `bikes` int
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_week_hour`
WITH si AS (SELECT station_id FROM `{{db}}`.`station_info`),
dd AS (
  SELECT d FROM UNNEST(sequence(date '{{stock_end}}' - INTERVAL '6' DAY, date '{{stock_end}}', INTERVAL '1' DAY)) AS t(d)
),
h AS (
  SELECT station_id, obs_date, hour, bikes FROM {{cleaned}}.station_hour
  WHERE ym >= '{{ym_7d}}' AND obs_date BETWEEN date '{{stock_end}}' - INTERVAL '6' DAY AND date '{{stock_end}}'
)
SELECT si.station_id, dd.d, CAST(t.hr AS tinyint), h.bikes
FROM si
CROSS JOIN dd
CROSS JOIN UNNEST(sequence(0, 23)) AS t(hr)
LEFT JOIN h ON h.station_id = si.station_id AND h.obs_date = dd.d AND h.hour = t.hr

-- @validate
SELECT IF(n <> st * 7 * 24, fail('station_week_hour 칸 수가 대여소 × 168이 아님'),
       IF(dup > 0, fail('station_week_hour PK 중복'),
       IF(neg > 0, fail('station_week_hour 음수 재고'),
       IF(obs < n * 0.8, fail('station_week_hour 관측 칸이 80% 미만: ' || CAST(obs AS varchar)), 'ok'))))
FROM (
  SELECT count(*) AS n, count(bikes) AS obs, count_if(bikes < 0) AS neg,
    count(*) - count(DISTINCT station_id || CAST(obs_date AS varchar) || CAST(hour AS varchar)) AS dup,
    (SELECT count(*) FROM `{{db}}`.`station_info`) AS st
  FROM `{{db}}`.`station_week_hour`
)
