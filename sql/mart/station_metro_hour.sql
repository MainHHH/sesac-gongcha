-- station_metro_hour 반경 안 지하철역 시간대별 이용량: 지금 운영 대여소 × 시간대 (반경 300·500·1000m는 열로 펼침, 21판).
-- 최근 12개월({{m12_from}}~{{transit_ym}}) 승차+하차 합계. 하루 평균 = metro_count_{반경} ÷ day_count.
-- 지하철 실버는 환승역 이름을 하나로 맞춰 두었다(sttn). 반경 안 판정은 호선별 좌표로 하고,
-- 반경 안 호선의 승하차를 더한다. 역 이름은 같은 이름을 한 번만, 가까운 순으로 잇는다.
-- 모든 지금 운영 대여소에 24행이 있고, 그 반경 안에 역이 없으면 그 반경의 이름·이용량 열이 NULL이다.
-- (반경을 행으로 두면 Quick에서 station_weather_slot과 붙인 뒤 반경으로 거를 때 역이 없는 대여소의 따릉이 선까지 빠짐)
-- 거리는 station_info.nearest_metro_m과 같게 0.1m로 반올림해 판정한다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_metro_hour` (
  `station_id` string,
  `hour` tinyint,
  `day_count` int,
  `metro_station_names_300` string,
  `metro_count_300` bigint,
  `metro_station_names_500` string,
  `metro_count_500` bigint,
  `metro_station_names_1000` string,
  `metro_count_1000` bigint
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
  SELECT station_id,
    max(IF(radius_m = 300, nm)) AS n300, max(IF(radius_m = 500, nm)) AS n500, max(IF(radius_m = 1000, nm)) AS n1000
  FROM (
    SELECT station_id, radius_m, array_join(array_agg(sttn ORDER BY d, sttn), ', ') AS nm
    FROM (
      SELECT n.station_id, r.radius_m, n.sttn, min(n.d) AS d
      FROM near n JOIN r ON n.d <= r.radius_m
      GROUP BY 1, 2, 3
    )
    GROUP BY 1, 2
  )
  GROUP BY 1
),
sums AS (
  SELECT station_id, h,
    max(IF(radius_m = 300, c)) AS c300, max(IF(radius_m = 500, c)) AS c500, max(IF(radius_m = 1000, c)) AS c1000
  FROM (
    SELECT n.station_id, r.radius_m, c.h, sum(c.metro_count) AS c
    FROM near n
    JOIN r ON n.d <= r.radius_m
    JOIN cnt c ON c.sttn = n.sttn AND c.line = n.line
    GROUP BY 1, 2, 3
  )
  GROUP BY 1, 2
)
SELECT si.station_id, CAST(hr.h AS tinyint), {{m12_days}},
  nm.n300, IF(nm.n300 IS NOT NULL, s.c300),
  nm.n500, IF(nm.n500 IS NOT NULL, s.c500),
  nm.n1000, IF(nm.n1000 IS NOT NULL, s.c1000)
FROM si
CROSS JOIN UNNEST(sequence(0, 23)) AS hr(h)
LEFT JOIN names nm ON nm.station_id = si.station_id
LEFT JOIN sums s ON s.station_id = si.station_id AND s.h = hr.h

-- @validate
SELECT IF(n = 0, fail('station_metro_hour 비어 있음'),
       IF(dup > 0, fail('station_metro_hour PK 중복'),
       IF(n <> stations * 24, fail('station_metro_hour 대여소마다 24행이 아님'),
       IF(bad > 0, fail('station_metro_hour 값 범위 이상 ' || CAST(bad AS varchar)),
       IF(nest > 0, fail('station_metro_hour 작은 반경에 역이 있는데 큰 반경이 비어 있음 ' || CAST(nest AS varchar)),
       IF(mono > 0, fail('station_metro_hour 반경이 커졌는데 이용량이 줄어듦 ' || CAST(mono AS varchar)),
       IF(with1000 = 0, fail('station_metro_hour 1000m 안에 역이 있는 대여소가 없음'), 'ok')))))))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT station_id || '|' || CAST(hour AS varchar)) AS dup,
    (SELECT count(*) FROM `{{db}}`.`station_info`) AS stations,
    count_if(day_count < 360 OR day_count > 366 OR hour NOT BETWEEN 0 AND 23
      OR metro_count_300 < 0 OR metro_count_500 < 0 OR metro_count_1000 < 0
      OR (metro_station_names_300 IS NULL) <> (metro_count_300 IS NULL)
      OR (metro_station_names_500 IS NULL) <> (metro_count_500 IS NULL)
      OR (metro_station_names_1000 IS NULL) <> (metro_count_1000 IS NULL)) AS bad,
    count_if((metro_station_names_300 IS NOT NULL AND metro_station_names_500 IS NULL)
      OR (metro_station_names_500 IS NOT NULL AND metro_station_names_1000 IS NULL)) AS nest,
    count_if(metro_count_300 > metro_count_500 OR metro_count_500 > metro_count_1000) AS mono,
    count_if(metro_count_1000 IS NOT NULL) AS with1000
  FROM `{{db}}`.`station_metro_hour`
)
