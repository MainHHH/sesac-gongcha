-- station_info 대여소 기준: 지금 운영 대여소 1곳 = 1행 (최신 실시간 목록의 ST 코드).
-- 문 연 날 = 대여소×날짜×시간 집계에 대여 또는 반납이 처음 나온 날.
-- 0대 요인 = 재고 자료 끝 날({{stock_end}})까지 최근 30·90일(문 연 날 이후만). 빈 날 = 하루에 0대가 1시간 이상.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_info` (
  `station_id` string,
  `station_name` string,
  `lat` double,
  `lon` double,
  `dong_code` string,
  `rack_count` int,
  `open_date` date,
  `nearest_metro_name` string,
  `nearest_metro_m` double,
  `nearest_bus_m` double,
  `aws_stn_id` int,
  `zero_hours_30d` int,
  `obs_hours_30d` int,
  `zero_hours_90d` int,
  `obs_hours_90d` int,
  `empty_days_30d` int,
  `obs_days_30d` int,
  `empty_days_90d` int,
  `obs_days_90d` int
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_info`
WITH b AS (SELECT * FROM {{cleaned}}.station_base),
od AS (
  SELECT h.station_id, min(h.obs_date) AS open_date
  FROM {{cleaned}}.station_hour h
  WHERE coalesce(h.rent_count, 0) + coalesce(h.return_count, 0) > 0
  GROUP BY h.station_id
),
w AS (
  SELECT h.station_id, h.obs_date, h.bikes,
    h.obs_date > date '{{stock_end}}' - INTERVAL '30' DAY AS in30
  FROM {{cleaned}}.station_hour h
  JOIN od ON od.station_id = h.station_id AND h.obs_date >= od.open_date
  WHERE h.ym >= '{{ym_90d}}'
    AND h.obs_date > date '{{stock_end}}' - INTERVAL '90' DAY
    AND h.obs_date <= date '{{stock_end}}'
),
zh AS (
  SELECT station_id,
    count_if(in30 AND bikes = 0) AS zero_hours_30d,
    count_if(in30 AND bikes IS NOT NULL) AS obs_hours_30d,
    count_if(bikes = 0) AS zero_hours_90d,
    count(bikes) AS obs_hours_90d
  FROM w GROUP BY station_id
),
zd AS (
  SELECT station_id,
    count_if(in30 AND empty) AS empty_days_30d,
    count_if(in30 AND observed) AS obs_days_30d,
    count_if(empty) AS empty_days_90d,
    count_if(observed) AS obs_days_90d
  FROM (
    SELECT station_id, obs_date, bool_or(in30) AS in30,
      count(bikes) > 0 AS observed, count_if(bikes = 0) > 0 AS empty
    FROM w GROUP BY station_id, obs_date
  )
  GROUP BY station_id
)
SELECT
  b.station_id, b.station_name, b.lat, b.lon,
  pd.dong_code,
  b.rack_count,
  od.open_date,
  b.nearest_metro_name, b.nearest_metro_m, b.nearest_bus_m, b.aws_stn_id,
  CAST(coalesce(zh.zero_hours_30d, 0) AS integer),
  CAST(coalesce(zh.obs_hours_30d, 0) AS integer),
  CAST(coalesce(zh.zero_hours_90d, 0) AS integer),
  CAST(coalesce(zh.obs_hours_90d, 0) AS integer),
  CAST(coalesce(zd.empty_days_30d, 0) AS integer),
  CAST(coalesce(zd.obs_days_30d, 0) AS integer),
  CAST(coalesce(zd.empty_days_90d, 0) AS integer),
  CAST(coalesce(zd.obs_days_90d, 0) AS integer)
FROM b
LEFT JOIN `{{db}}`.`point_dong` pd ON pd.kind = 'station' AND pd.id = b.station_id
LEFT JOIN od ON od.station_id = b.station_id
LEFT JOIN zh ON zh.station_id = b.station_id
LEFT JOIN zd ON zd.station_id = b.station_id

-- @validate
SELECT IF(n < 2000 OR n > 4000, fail('station_info 행 수 이상: ' || CAST(n AS varchar)),
       IF(n <> nb, fail('station_info 행 수가 대여소 정제본과 다름'),
       IF(dup > 0, fail('station_info PK 중복'),
       IF(nulls > 0, fail('station_info 좌표·행정동·역·기상 지점 빈 값 ' || CAST(nulls AS varchar)),
       IF(bad > 0, fail('station_info 0대 시간·빈 날이 관측보다 큼'),
       IF(no_open > 10, fail('station_info 문 연 날 없는 대여소가 많음 ' || CAST(no_open AS varchar)), 'ok'))))))
FROM (
  SELECT count(*) AS n,
    (SELECT count(*) FROM {{cleaned}}.station_base) AS nb,
    count(*) - count(DISTINCT station_id) AS dup,
    count_if(lat IS NULL OR lon IS NULL OR dong_code IS NULL OR nearest_metro_m IS NULL
      OR nearest_bus_m IS NULL OR aws_stn_id IS NULL) AS nulls,
    count_if(zero_hours_30d > obs_hours_30d OR zero_hours_90d > obs_hours_90d OR obs_hours_30d > obs_hours_90d
      OR empty_days_30d > obs_days_30d OR empty_days_90d > obs_days_90d OR obs_days_90d > 90
      OR obs_hours_90d > 90 * 24) AS bad,
    count_if(open_date IS NULL) AS no_open
  FROM `{{db}}`.`station_info`
)
