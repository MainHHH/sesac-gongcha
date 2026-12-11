-- 대여소 정제본 (전처리 단계). 최신 실시간 목록(station_live)의 지금 운영 대여소와
-- 위치로 정해지는 연결(가장 가까운 지하철역·버스 정류소·기상 관측 지점)을 한 행에 둔다.
-- 거리는 위경도 직선거리(m, 지구 반지름 6,371km). 마트 구축 실행기(src/glue/etl/build_mart.py)가 실행한다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_base` (
  `station_id` string,
  `station_name` string,
  `lat` double,
  `lon` double,
  `rack_count` int,
  `nearest_metro_name` string,
  `nearest_metro_m` double,
  `nearest_bus_stop_id` string,
  `nearest_bus_m` double,
  `aws_stn_id` int,
  `aws_m` double,
  `live_snapshot` string
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_base`
WITH live AS (
  SELECT
    stationid AS station_id,
    stationname AS station_name,
    TRY_CAST(stationlatitude AS double) AS lat,
    TRY_CAST(stationlongitude AS double) AS lon,
    TRY_CAST(racktotcnt AS integer) AS rack_count,
    row_number() OVER (PARTITION BY stationid ORDER BY "$path" DESC) AS rn
  FROM gongcha_dev_raw.station_live
  WHERE dt = '{{live_dt}}' AND hour = '{{live_hour}}'
),
s AS (
  SELECT station_id, station_name, lat, lon, rack_count
  FROM live
  WHERE rn = 1 AND station_id LIKE 'ST-%' AND lat BETWEEN 37 AND 38 AND lon BETWEEN 126 AND 128
),
metro AS (
  SELECT sttn, max_by(lat, ym) AS lat, max_by(lot, ym) AS lon
  FROM {{cleaned}}.metro_monthly
  WHERE ym = '{{transit_ym}}'
  GROUP BY sttn, sbwy_rout_ln_nm
),
bus AS (
  SELECT stops_id, max(lat) AS lat, max(lot) AS lon
  FROM {{cleaned}}.bus_monthly
  WHERE ym = '{{transit_ym}}'
  GROUP BY stops_id
),
aws AS (
  SELECT CAST(stn_id AS integer) AS stn_id, max_by(latitude, obs_date) AS lat, max_by(longitude, obs_date) AS lon
  FROM {{cleaned}}.aws
  WHERE ym = '{{weather_ym}}'
  GROUP BY stn_id
),
nm AS (
  SELECT station_id, min_by(sttn, d) AS name, min(d) AS d
  FROM (
    SELECT s.station_id, m.sttn,
      2 * 6371000 * asin(sqrt(power(sin(radians(m.lat - s.lat) / 2), 2)
        + cos(radians(s.lat)) * cos(radians(m.lat)) * power(sin(radians(m.lon - s.lon) / 2), 2))) AS d
    FROM s CROSS JOIN metro m
  )
  GROUP BY station_id
),
nb AS (
  SELECT station_id, min_by(stops_id, d) AS stop_id, min(d) AS d
  FROM (
    SELECT s.station_id, b.stops_id,
      2 * 6371000 * asin(sqrt(power(sin(radians(b.lat - s.lat) / 2), 2)
        + cos(radians(s.lat)) * cos(radians(b.lat)) * power(sin(radians(b.lon - s.lon) / 2), 2))) AS d
    FROM s CROSS JOIN bus b
    WHERE abs(b.lat - s.lat) < 0.03 AND abs(b.lon - s.lon) < 0.04
  )
  GROUP BY station_id
),
na AS (
  SELECT station_id, min_by(stn_id, d) AS stn_id, min(d) AS d
  FROM (
    SELECT s.station_id, a.stn_id,
      2 * 6371000 * asin(sqrt(power(sin(radians(a.lat - s.lat) / 2), 2)
        + cos(radians(s.lat)) * cos(radians(a.lat)) * power(sin(radians(a.lon - s.lon) / 2), 2))) AS d
    FROM s CROSS JOIN aws a
  )
  GROUP BY station_id
)
SELECT
  s.station_id, s.station_name, s.lat, s.lon, s.rack_count,
  nm.name, round(nm.d, 1),
  nb.stop_id, round(nb.d, 1),
  na.stn_id, round(na.d, 1),
  '{{live_dt}} {{live_hour}}h'
FROM s
LEFT JOIN nm ON nm.station_id = s.station_id
LEFT JOIN nb ON nb.station_id = s.station_id
LEFT JOIN na ON na.station_id = s.station_id

-- @validate
SELECT IF(n < 2000 OR n > 4000, fail('station_base 행 수 이상: ' || CAST(n AS varchar)),
       IF(dup > 0, fail('station_base PK 중복'),
       IF(nulls > 0, fail('station_base 가까운 역·정류소·기상 지점 빈 값 ' || CAST(nulls AS varchar)), 'ok')))
FROM (
  SELECT count(*) AS n, count(*) - count(DISTINCT station_id) AS dup,
    count_if(nearest_metro_m IS NULL OR nearest_bus_m IS NULL OR aws_stn_id IS NULL OR rack_count IS NULL) AS nulls
  FROM `{{db}}`.`station_base`
)
