-- station_neighbor 가까운 대여소 쌍: 지금 운영 대여소 × 1km 안의 다른 지금 운영 대여소 (A→B, B→A 모두).

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_neighbor` (
  `station_id` string,
  `neighbor_station_id` string,
  `distance_m` double
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_neighbor`
WITH s AS (SELECT station_id, lat, lon FROM `{{db}}`.`station_info`),
p AS (
  SELECT a.station_id, b.station_id AS neighbor_station_id,
    2 * 6371000 * asin(sqrt(power(sin(radians(b.lat - a.lat) / 2), 2)
      + cos(radians(a.lat)) * cos(radians(b.lat)) * power(sin(radians(b.lon - a.lon) / 2), 2))) AS d
  FROM s a CROSS JOIN s b
  WHERE a.station_id <> b.station_id AND abs(a.lat - b.lat) < 0.0095 AND abs(a.lon - b.lon) < 0.012
)
SELECT station_id, neighbor_station_id, round(d, 1) FROM p WHERE round(d, 1) <= 1000

-- @validate
SELECT IF(n < 10000, fail('station_neighbor 행 수가 너무 적음: ' || CAST(n AS varchar)),
       IF(dup > 0, fail('station_neighbor PK 중복'),
       IF(bad > 0, fail('station_neighbor 거리 범위 밖'),
       IF(asym > 0, fail('station_neighbor 역방향 쌍 없음 ' || CAST(asym AS varchar)), 'ok'))))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT station_id || '>' || neighbor_station_id) AS dup,
    count_if(distance_m < 0 OR distance_m > 1000 OR station_id = neighbor_station_id) AS bad,
    (SELECT count(*) FROM `{{db}}`.`station_neighbor` x
      WHERE NOT EXISTS (SELECT 1 FROM `{{db}}`.`station_neighbor` y
        WHERE y.station_id = x.neighbor_station_id AND y.neighbor_station_id = x.station_id)) AS asym
  FROM `{{db}}`.`station_neighbor`
)
