-- 대여소 × 날짜 × 시간 집계 (전처리 단계). 실제 날짜·시각(0~24시) 기준.
-- 대여 건수는 빌린 시각, 반납 건수는 반납 시각으로 센다. 재고는 정시 재고(bikes, 없으면 NULL)와 거치대 수.
-- 닫은 대여소도 들어 있다(전처리 단계는 화면 규칙과 무관). 마트가 지금 운영 대여소로 거른다.
-- 실행기가 기간을 연 단위로 나눠 {{chunk_from}}~{{chunk_to}}마다 INSERT한다.
-- 반납은 며칠 뒤에 들어오는 건이 있어 대여 파티션을 7일 앞({{chunk_from_lookback}})부터 읽는다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_hour` (
  `station_id` string,
  `obs_date` date,
  `hour` tinyint,
  `rent_count` int,
  `return_count` int,
  `bikes` int,
  `rack_count` int
)
PARTITIONED BY (`ym` string)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_hour`
WITH r AS (
  SELECT rent_station_id AS station_id, date(rent_dt) AS d, hour(rent_dt) AS h, count(*) AS c
  FROM {{cleaned}}.rent
  WHERE dt BETWEEN '{{chunk_from}}' AND '{{chunk_to}}'
    AND rent_station_id IS NOT NULL AND rent_dt IS NOT NULL
    AND date(rent_dt) BETWEEN date '{{chunk_from}}' AND date '{{chunk_to}}'
  GROUP BY 1, 2, 3
),
t AS (
  SELECT return_station_id AS station_id, date(rtn_dt) AS d, hour(rtn_dt) AS h, count(*) AS c
  FROM {{cleaned}}.rent
  WHERE dt BETWEEN '{{chunk_from_lookback}}' AND '{{chunk_to}}'
    AND return_station_id IS NOT NULL AND rtn_dt IS NOT NULL
    AND date(rtn_dt) BETWEEN date '{{chunk_from}}' AND date '{{chunk_to}}'
  GROUP BY 1, 2, 3
),
k AS (
  SELECT station_id, date(obs_ts) AS d, hour(obs_ts) AS h, bike_count AS b, rack_count AS rk
  FROM {{cleaned}}.stock_hourly
  WHERE dt BETWEEN '{{chunk_from}}' AND '{{chunk_to}}'
    AND station_id IS NOT NULL AND obs_ts IS NOT NULL
    AND date(obs_ts) BETWEEN date '{{chunk_from}}' AND date '{{chunk_to}}'
),
u AS (
  SELECT station_id, d, h, c AS rc, 0 AS tc, CAST(NULL AS integer) AS b, CAST(NULL AS integer) AS rk FROM r
  UNION ALL
  SELECT station_id, d, h, 0, c, NULL, NULL FROM t
  UNION ALL
  SELECT station_id, d, h, 0, 0, b, rk FROM k
)
SELECT
  station_id,
  d AS obs_date,
  CAST(h AS tinyint) AS hour,
  CAST(sum(rc) AS integer) AS rent_count,
  CAST(sum(tc) AS integer) AS return_count,
  max(b) AS bikes,
  max(rk) AS rack_count,
  date_format(d, '%Y-%m') AS ym
FROM u
GROUP BY station_id, d, h

-- @validate
SELECT IF(n = 0, fail('station_hour 비어 있음'),
       IF(dup > 0, fail('station_hour PK 중복 ' || CAST(dup AS varchar)),
       IF(bad > 0, fail('station_hour 음수·시간 범위 이상'),
       IF(last_d <> date '{{data_end}}', fail('station_hour 마지막 날이 자료 끝 날과 다름'), 'ok'))))
FROM (
  SELECT count(*) AS n, max(obs_date) AS last_d,
    count(*) - count(DISTINCT station_id || '|' || CAST(obs_date AS varchar) || '|' || CAST(hour AS varchar)) AS dup,
    count_if(rent_count < 0 OR return_count < 0 OR bikes < 0 OR hour NOT BETWEEN 0 AND 23) AS bad
  FROM `{{db}}`.`station_hour`
)
