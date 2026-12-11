-- (보조, 후보 영역에만) 대여소·버스 정류소·지하철역(호선별 좌표)이 속한 행정동.
-- 위경도를 UTM-K(GRS80, 원점 38°N·127.5°E, 축척 0.9996, 가산 1,000,000/2,000,000)로 바꿔 경계와 맞춘다.
-- 경계 밖 대여소는 가장 가까운 행정동에 넣는다(팀 결정). 버스·지하철은 경계 안에 있는 것만 쓴다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`point_dong` (
  `kind` string,
  `id` string,
  `dong_code` string,
  `method` string,
  `dist_m` double
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`point_dong`
WITH pts AS (
  SELECT 'station' AS kind, station_id AS id, lat, lon FROM {{cleaned}}.station_base
  UNION ALL
  SELECT 'bus', stops_id, max_by(lat, ym), max_by(lot, ym)
  FROM {{cleaned}}.bus_monthly WHERE ym BETWEEN '2023-07' AND '{{transit_ym}}' GROUP BY stops_id
  UNION ALL
  SELECT 'metro', sttn || '|' || sbwy_rout_ln_nm, max_by(lat, ym), max_by(lot, ym)
  FROM {{cleaned}}.metro_monthly WHERE ym BETWEEN '2023-07' AND '{{transit_ym}}' GROUP BY sttn, sbwy_rout_ln_nm
),
k AS (
  SELECT kind, id, p, dl * cos(p) AS a,
    6378137.0 / sqrt(1 - 0.006694380022900787 * power(sin(p), 2)) AS n,
    power(tan(p), 2) AS t,
    0.006739496775478957 * power(cos(p), 2) AS c,
    6367449.145908449 * p - 16038.508411773239 * sin(2 * p) + 16.832200893219643 * sin(4 * p)
      - 0.02180076653267305 * sin(6 * p) AS m
  FROM (SELECT kind, id, radians(lat) AS p, radians(lon) - radians(127.5) AS dl FROM pts
        WHERE lat IS NOT NULL AND lon IS NOT NULL)
),
xy AS (
  SELECT kind, id,
    1000000 + 0.9996 * n * (a + (1 - t + c) * power(a, 3) / 6
      + (5 - 18 * t + t * t + 72 * c - 58 * 0.006739496775478957) * power(a, 5) / 120) AS x,
    2000000 + 0.9996 * (m - 4207498.019150324 + n * tan(p) * (a * a / 2
      + (5 - t + 9 * c + 4 * c * c) * power(a, 4) / 24
      + (61 - 58 * t + t * t + 600 * c - 330 * 0.006739496775478957) * power(a, 6) / 720)) AS y
  FROM k
),
g AS (SELECT dong_code, ST_GeometryFromText(wkt) AS geom FROM `{{db}}`.`dong_geom`),
inside AS (
  SELECT xy.kind, xy.id, min(g.dong_code) AS dong_code
  FROM xy JOIN g ON ST_Intersects(g.geom, ST_Point(xy.x, xy.y))
  GROUP BY xy.kind, xy.id
),
outside AS (
  SELECT xy.kind, xy.id,
    min_by(g.dong_code, ST_Distance(g.geom, ST_Point(xy.x, xy.y))) AS dong_code,
    min(ST_Distance(g.geom, ST_Point(xy.x, xy.y))) AS dist_m
  FROM xy
  LEFT JOIN inside i ON i.kind = xy.kind AND i.id = xy.id
  CROSS JOIN g
  WHERE i.id IS NULL AND xy.kind = 'station'
  GROUP BY xy.kind, xy.id
)
SELECT kind, id, dong_code, 'inside', CAST(0 AS double) FROM inside
UNION ALL
SELECT kind, id, dong_code, 'nearest', round(dist_m, 1) FROM outside

-- @validate
SELECT IF(miss > 0, fail('point_dong: 행정동이 없는 대여소 ' || CAST(miss AS varchar)),
       IF(dup > 0, fail('point_dong 중복'),
       IF(near > 20, fail('point_dong: 경계 밖 대여소가 너무 많음 ' || CAST(near AS varchar)), 'ok')))
FROM (
  SELECT
    (SELECT count(*) FROM {{cleaned}}.station_base b
      WHERE NOT EXISTS (SELECT 1 FROM `{{db}}`.`point_dong` p WHERE p.kind = 'station' AND p.id = b.station_id)) AS miss,
    (SELECT count(*) - count(DISTINCT kind || '|' || id) FROM `{{db}}`.`point_dong`) AS dup,
    (SELECT count(*) FROM `{{db}}`.`point_dong` WHERE method = 'nearest') AS near
)
