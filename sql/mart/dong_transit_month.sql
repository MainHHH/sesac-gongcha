-- dong_transit_month 행정동 대중교통과 따릉이: 행정동 × 월 × 시간대 (2023-07 ~ {{tm_ym}}).
-- 따릉이 = 그 행정동 지금 운영 대여소의 대여+반납, 버스·지하철 = 그 행정동 안 정류소·역(호선별 좌표)의 승차+하차.
-- 버스·지하철 자료가 있는 다 찬 달까지만 넣는다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`dong_transit_month` (
  `month_start` date,
  `dong_code` string,
  `hour` tinyint,
  `use_count` bigint,
  `bus_count` bigint,
  `metro_count` bigint
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`dong_transit_month`
WITH si AS (SELECT station_id, dong_code FROM `{{db}}`.`station_info`),
bike AS (
  SELECT date_trunc('month', h.obs_date) AS m, si.dong_code, CAST(h.hour AS integer) AS h,
    sum(coalesce(h.rent_count, 0) + coalesce(h.return_count, 0)) AS c
  FROM {{cleaned}}.station_hour h JOIN si ON si.station_id = h.station_id
  WHERE h.ym BETWEEN '2023-07' AND '{{tm_ym}}'
  GROUP BY 1, 2, 3
),
bus AS (
  SELECT CAST(date_parse(b.ym || '-01', '%Y-%m-%d') AS date) AS m, p.dong_code, t.h, sum(t.c) AS c
  FROM {{cleaned}}.bus_monthly b
  JOIN `{{db}}`.`point_dong` p ON p.kind = 'bus' AND p.id = b.stops_id
  CROSS JOIN UNNEST(sequence(0, 23), {{hour_onoff}}) AS t(h, c)
  WHERE b.ym BETWEEN '2023-07' AND '{{tm_ym}}'
  GROUP BY 1, 2, 3
),
metro AS (
  SELECT CAST(date_parse(s.ym || '-01', '%Y-%m-%d') AS date) AS m, p.dong_code, t.h, sum(t.c) AS c
  FROM {{cleaned}}.metro_monthly s
  JOIN `{{db}}`.`point_dong` p ON p.kind = 'metro' AND p.id = s.sttn || '|' || s.sbwy_rout_ln_nm
  CROSS JOIN UNNEST(sequence(0, 23), {{hour_onoff}}) AS t(h, c)
  WHERE s.ym BETWEEN '2023-07' AND '{{tm_ym}}'
  GROUP BY 1, 2, 3
),
u AS (
  SELECT m, dong_code, h, c AS bike, CAST(0 AS bigint) AS bus, CAST(0 AS bigint) AS metro FROM bike
  UNION ALL SELECT m, dong_code, h, 0, c, 0 FROM bus
  UNION ALL SELECT m, dong_code, h, 0, 0, c FROM metro
)
SELECT m, dong_code, CAST(h AS tinyint), sum(bike), sum(bus), sum(metro)
FROM u GROUP BY m, dong_code, h

-- @validate
SELECT IF(n = 0, fail('dong_transit_month 비어 있음'),
       IF(dup > 0, fail('dong_transit_month PK 중복'),
       IF(bad > 0, fail('dong_transit_month 값 범위 이상'),
       IF(months <> {{tm_months}}, fail('dong_transit_month 달 수가 다름: ' || CAST(months AS varchar)),
       IF(bike <> sm, fail('dong_transit_month 따릉이 합계가 station_month와 다름'),
       IF(orphan > 0, fail('dong_transit_month 행정동이 dong_info에 없음'), 'ok'))))))
FROM (
  SELECT count(*) AS n, count(DISTINCT month_start) AS months,
    count(*) - count(DISTINCT CAST(month_start AS varchar) || dong_code || '|' || CAST(hour AS varchar)) AS dup,
    count_if(use_count < 0 OR bus_count < 0 OR metro_count < 0 OR hour NOT BETWEEN 0 AND 23) AS bad,
    sum(use_count) AS bike,
    (SELECT sum(rent_count + return_count) FROM `{{db}}`.`station_month` WHERE month_start <= date '{{tm_ym}}-01') AS sm,
    (SELECT count(*) FROM `{{db}}`.`dong_transit_month` x
      WHERE NOT EXISTS (SELECT 1 FROM `{{db}}`.`dong_info` d WHERE d.dong_code = x.dong_code)) AS orphan
  FROM `{{db}}`.`dong_transit_month`
)
