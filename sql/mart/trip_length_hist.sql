-- trip_length_hist 이용시간·거리 분포: 월 × 빌린 대여소의 행정동 × 지표 × 구간 (2023-07 ~ {{full_ym}}).
-- 사용시간(use_min, 분) 10분 폭, 120분 이상 한 칸(bin 12). 이동거리(use_dst, m) 500m 폭, 10km 이상 한 칸(bin 20).
-- 마지막 칸의 bin_end는 NULL(끝 없음). 값이 비어 있는 건은 그 지표에서만 빠진다(전처리 팀 기준).

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`trip_length_hist` (
  `month_start` date,
  `dong_code` string,
  `metric` string,
  `bin_no` int,
  `bin_start` double,
  `bin_end` double,
  `trip_count` bigint,
  `value_sum` double
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`trip_length_hist`
WITH si AS (SELECT station_id, dong_code FROM `{{db}}`.`station_info`),
r AS (
  SELECT date_trunc('month', date(r.rent_dt)) AS m, si.dong_code, r.use_min, r.use_dst
  FROM {{cleaned}}.rent r JOIN si ON si.station_id = r.rent_station_id
  WHERE r.dt BETWEEN '2023-07-01' AND '{{full_end}}'
    AND r.rent_dt IS NOT NULL AND date(r.rent_dt) BETWEEN date '2023-07-01' AND date '{{full_end}}'
),
mn AS (
  SELECT m, dong_code, CAST(least(floor(use_min / 10.0), 12) AS integer) AS b, use_min AS v
  FROM r WHERE use_min IS NOT NULL AND use_min >= 0
),
ds AS (
  SELECT m, dong_code, CAST(least(floor(use_dst / 500.0), 20) AS integer) AS b, use_dst AS v
  FROM r WHERE use_dst IS NOT NULL AND use_dst >= 0
)
SELECT m, dong_code, 'use_min', b, CAST(b * 10 AS double), IF(b = 12, NULL, CAST((b + 1) * 10 AS double)),
  count(*), sum(CAST(v AS double))
FROM mn GROUP BY m, dong_code, b
UNION ALL
SELECT m, dong_code, 'use_dst', b, CAST(b * 500 AS double), IF(b = 20, NULL, CAST((b + 1) * 500 AS double)),
  count(*), sum(v)
FROM ds GROUP BY m, dong_code, b

-- @validate
SELECT IF(n = 0, fail('trip_length_hist 비어 있음'),
       IF(dup > 0, fail('trip_length_hist PK 중복'),
       IF(bad > 0, fail('trip_length_hist 구간 범위 이상'),
       IF(trips > rents OR trips < rents * 0.95, fail('trip_length_hist 사용시간 건수가 station_month 대여 건수와 맞지 않음'),
       IF(dst_trips = 0 OR dst_trips > rents, fail('trip_length_hist 이동거리 건수 이상'), 'ok')))))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT CAST(month_start AS varchar) || dong_code || metric || '|' || CAST(bin_no AS varchar)) AS dup,
    count_if(metric NOT IN ('use_min', 'use_dst') OR bin_no < 0
      OR (metric = 'use_min' AND bin_no > 12) OR (metric = 'use_dst' AND bin_no > 20)
      OR trip_count <= 0 OR value_sum < 0 OR month_start > date '{{full_ym}}-01') AS bad,
    sum(IF(metric = 'use_min', trip_count, 0)) AS trips,
    sum(IF(metric = 'use_dst', trip_count, 0)) AS dst_trips,
    (SELECT sum(rent_count) FROM `{{db}}`.`station_month`) AS rents
  FROM `{{db}}`.`trip_length_hist`
)
