-- station_metro_hour 반경 안 지하철역 시간대별 이용량: 지금 운영 대여소 × 반경(300·500·1000m) × 시간대.
-- 최근 12개월({{m12_from}}~{{transit_ym}}) 승차+하차 합계. 하루 평균 = metro_count ÷ day_count.
-- 지하철 실버는 환승역 이름을 하나로 맞춰 두었다(sttn). 반경 안 판정은 호선별 좌표로 하고,
-- 반경 안 호선의 승하차를 더한다. 역 이름은 같은 이름을 한 번만, 가까운 순으로 잇는다.
-- 반경 안에 역이 없으면 행이 없다. 거리는 station_info.nearest_metro_m과 같게 0.1m로 반올림해 판정한다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_metro_hour` (
  `station_id` string,
  `radius_m` int,
  `hour` tinyint,
  `metro_station_names` string,
  `day_count` int,
  `metro_count` bigint
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_metro_hour`
WITH si AS (SELECT station_id, lat, lon FROM `{{db}}`.`station_info`),
src AS (
  SELECT * FROM {{cleaned}}.metro_monthly WHERE ym BETWEEN '{{m12_from}}' AND '{{transit_ym}}'
),
pts AS (
  SELECT sttn, sbwy_rout_ln_nm AS line, max_by(lat, ym) AS lat, max_by(lot, ym) AS lon
  FROM src GROUP BY sttn, sbwy_rout_ln_nm
),
cnt AS (
  SELECT sttn, sbwy_rout_ln_nm AS line, t.h, sum(t.c) AS metro_count
  FROM src CROSS JOIN UNNEST(sequence(0, 23), {{hour_onoff}}) AS t(h, c)
  GROUP BY 1, 2, 3
),
near AS (
  SELECT station_id, sttn, line, d FROM (
    SELECT si.station_id, p.sttn, p.line,
      round(2 * 6371000 * asin(sqrt(power(sin(radians(p.lat - si.lat) / 2), 2)
        + cos(radians(si.lat)) * cos(radians(p.lat)) * power(sin(radians(p.lon - si.lon) / 2), 2))), 1) AS d
    FROM si CROSS JOIN pts p
    WHERE abs(p.lat - si.lat) < 0.0095 AND abs(p.lon - si.lon) < 0.012
  ) WHERE d <= 1000
),
r AS (SELECT radius_m FROM (VALUES 300, 500, 1000) AS v(radius_m)),
names AS (
  SELECT station_id, radius_m, array_join(array_agg(sttn ORDER BY d, sttn), ', ') AS metro_station_names
  FROM (
    SELECT n.station_id, r.radius_m, n.sttn, min(n.d) AS d
    FROM near n JOIN r ON n.d <= r.radius_m
    GROUP BY 1, 2, 3
  )
  GROUP BY 1, 2
),
sums AS (
  SELECT n.station_id, r.radius_m, c.h, sum(c.metro_count) AS metro_count
  FROM near n
  JOIN r ON n.d <= r.radius_m
  JOIN cnt c ON c.sttn = n.sttn AND c.line = n.line
  GROUP BY 1, 2, 3
)
SELECT s.station_id, s.radius_m, CAST(s.h AS tinyint), nm.metro_station_names,
  {{m12_days}}, s.metro_count
FROM sums s
JOIN names nm ON nm.station_id = s.station_id AND nm.radius_m = s.radius_m

-- @validate
SELECT IF(n = 0, fail('station_metro_hour 비어 있음'),
       IF(dup > 0, fail('station_metro_hour PK 중복'),
       IF(bad > 0, fail('station_metro_hour 값 범위 이상'),
       IF(not24 > 0, fail('station_metro_hour 24칸이 아님'),
       IF(mono > 0, fail('station_metro_hour 반경이 커졌는데 이용량이 줄어듦 ' || CAST(mono AS varchar)), 'ok')))))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT station_id || '|' || CAST(radius_m AS varchar) || '|' || CAST(hour AS varchar)) AS dup,
    count_if(metro_count < 0 OR day_count < 360 OR day_count > 366 OR radius_m NOT IN (300, 500, 1000)
      OR metro_station_names IS NULL) AS bad,
    (SELECT count(*) FROM (SELECT station_id, radius_m FROM `{{db}}`.`station_metro_hour`
      GROUP BY 1, 2 HAVING count(*) <> 24)) AS not24,
    (SELECT count(*) FROM `{{db}}`.`station_metro_hour` a JOIN `{{db}}`.`station_metro_hour` b
      ON a.station_id = b.station_id AND a.hour = b.hour AND a.radius_m < b.radius_m
      WHERE a.metro_count > b.metro_count) AS mono
  FROM `{{db}}`.`station_metro_hour`
)
