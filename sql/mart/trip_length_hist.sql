-- trip_length_hist 이용시간·거리 분포: 월 × 빌린 대여소의 행정동 × 지표 × 구간 (2023-07 ~ {{full_ym}}).
-- 사용시간(use_min, 분) 10분 폭, 120분 이상 한 칸(bin 12). 이동거리(use_dst, m) 500m 폭, 10km 이상 한 칸(bin 20).
-- 마지막 칸의 bin_end는 NULL(끝 없음). 값이 비어 있는 건은 그 지표에서만 빠진다(전처리 팀 기준).
-- 대여가 있는 월·행정동마다 두 지표의 모든 구간(13 + 21칸)을 두고, 건수가 없는 구간은 0건이다
-- (Quick 막대에서 빈 구간이 가로축에서 빠지지 않게. 21판).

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
-- 두 지표를 UNNEST로 한 번에 센다. agg는 아래에서 두 번 쓰여 대여를 두 번 읽는다(지표마다 따로 세면 네 번).
agg AS (
  SELECT r.m, r.dong_code, t.metric, CAST(least(floor(t.v / t.w), t.mx) AS integer) AS b,
    count(*) AS c, sum(t.v) AS s
  FROM r
  CROSS JOIN UNNEST(ARRAY['use_min', 'use_dst'], ARRAY[CAST(r.use_min AS double), CAST(r.use_dst AS double)],
                    ARRAY[10.0E0, 500.0E0], ARRAY[12, 20]) AS t(metric, v, w, mx)
  WHERE t.v IS NOT NULL AND t.v >= 0
  GROUP BY 1, 2, 3, 4
),
md AS (SELECT DISTINCT m, dong_code FROM agg),
bins AS (
  SELECT 'use_min' AS metric, b, CAST(b * 10 AS double) AS b0, IF(b = 12, NULL, CAST((b + 1) * 10 AS double)) AS b1
  FROM UNNEST(sequence(0, 12)) AS t(b)
  UNION ALL
  SELECT 'use_dst', b, CAST(b * 500 AS double), IF(b = 20, NULL, CAST((b + 1) * 500 AS double))
  FROM UNNEST(sequence(0, 20)) AS t(b)
)
SELECT md.m, md.dong_code, bins.metric, bins.b, bins.b0, bins.b1, coalesce(a.c, 0), coalesce(a.s, 0)
FROM md
CROSS JOIN bins
LEFT JOIN agg a ON a.m = md.m AND a.dong_code = md.dong_code AND a.metric = bins.metric AND a.b = bins.b

-- @validate
SELECT IF(n = 0, fail('trip_length_hist 비어 있음'),
       IF(dup > 0, fail('trip_length_hist PK 중복'),
       IF(bad > 0, fail('trip_length_hist 구간 범위 이상'),
       IF(n <> md * 34, fail('trip_length_hist 월·행정동마다 34칸이 아님'),
       IF(trips > rents OR trips < rents * 0.95, fail('trip_length_hist 사용시간 건수가 station_month 대여 건수와 맞지 않음'),
       IF(dst_trips = 0 OR dst_trips > rents, fail('trip_length_hist 이동거리 건수 이상'), 'ok'))))))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT CAST(month_start AS varchar) || dong_code || metric || '|' || CAST(bin_no AS varchar)) AS dup,
    count(DISTINCT CAST(month_start AS varchar) || dong_code) AS md,
    count_if(metric NOT IN ('use_min', 'use_dst') OR bin_no < 0
      OR (metric = 'use_min' AND bin_no > 12) OR (metric = 'use_dst' AND bin_no > 20)
      OR trip_count < 0 OR value_sum < 0 OR (trip_count = 0 AND value_sum <> 0)
      OR month_start > date '{{full_ym}}-01') AS bad,
    sum(IF(metric = 'use_min', trip_count, 0)) AS trips,
    sum(IF(metric = 'use_dst', trip_count, 0)) AS dst_trips,
    (SELECT sum(rent_count) FROM `{{db}}`.`station_month`) AS rents
  FROM `{{db}}`.`trip_length_hist`
)
