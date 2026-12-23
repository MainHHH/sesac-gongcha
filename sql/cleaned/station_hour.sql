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

-- @validate
-- 최근 30일 중 대여나 재고가 비었거나 크게 모자란 날이 있으면 실패한다(2026-12-14). 실버에 하루가 빠지면 합계끼리의
-- 교차 검증은 통과하고 그날이 '이용 0건'으로 마트에 들어가므로 날짜별로 본다. 실패하면 게시하지 않아 게시일도 멈춘다.
-- 기준: 대여가 있는 대여소 1,500곳, 재고 관측(대여소×시간) 40,000칸(약 2,000곳×20시간).
-- 2025년 이후 실제 최소는 2,301곳, 68,376칸(2026-12-14 조회)이라 폭설 같은 날에도 넉넉하다.
WITH cal AS (
  SELECT 'rent' AS k, CAST(t AS date) AS d FROM UNNEST(sequence(date '{{rent_end}}' - INTERVAL '29' DAY, date '{{rent_end}}', INTERVAL '1' DAY)) AS x(t)
  UNION ALL
  SELECT 'stock', CAST(t AS date) FROM UNNEST(sequence(date '{{stock_end}}' - INTERVAL '29' DAY, date '{{stock_end}}', INTERVAL '1' DAY)) AS x(t)
),
day AS (
  SELECT obs_date, count(DISTINCT IF(rent_count > 0, station_id)) AS rs, count_if(bikes IS NOT NULL) AS kc
  FROM `{{db}}`.`station_hour`
  WHERE ym >= date_format(least(date '{{rent_end}}', date '{{stock_end}}') - INTERVAL '29' DAY, '%Y-%m')
  GROUP BY obs_date
)
SELECT IF(count(*) = 0, 'ok',
          fail('station_hour 최근 30일 중 자료가 모자란 날: ' || array_join(array_agg(cal.k || ' ' || CAST(cal.d AS varchar) ORDER BY cal.d), ', ')))
FROM cal LEFT JOIN day ON day.obs_date = cal.d
WHERE (cal.k = 'rent' AND coalesce(day.rs, 0) < 1500) OR (cal.k = 'stock' AND coalesce(day.kc, 0) < 40000)
