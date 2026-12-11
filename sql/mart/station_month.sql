-- station_month 대여소 월별 이용·재고: 대여소 × 월 (문 연 달부터 다 찬 달 {{full_ym}}까지).
-- 운영한 날 = 그달 중 문 연 날 이후의 모든 날. 이용·재고는 문 연 날 이후만 센다.
-- alt300_·alt500_ = 반경 안 지금 운영 대여소(station_neighbor)를 대안 전체로 본 값.
--   시간 = 대상과 대안 1곳 이상이 관측된 정시, 반경 안 재고 합계 = 그 시각에 관측된 대안 재고의 합.
--   빌린 건은 빌린 시각 직전 정시(같은 시각 칸)의 반경 안 재고와 비교한다. 반경 안 대안이 없으면 NULL.
-- 실행기가 연 단위로 나눠 {{chunk_ym_from}}~{{chunk_ym_to}}마다 INSERT한다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_month` (
  `station_id` string,
  `month_start` date,
  `operating_days` int,
  `rent_count` bigint,
  `return_count` bigint,
  `stock_obs_hours` bigint,
  `zero_hours` bigint,
  `bikes_sum` bigint,
  `alt300_obs_hours` bigint,
  `alt300_bikes_total_sum` bigint,
  `alt300_rent_in_obs` bigint,
  `alt300_rent_le0` bigint,
  `alt300_rent_le2` bigint,
  `alt300_rent_le5` bigint,
  `alt500_obs_hours` bigint,
  `alt500_bikes_total_sum` bigint,
  `alt500_rent_in_obs` bigint,
  `alt500_rent_le0` bigint,
  `alt500_rent_le2` bigint,
  `alt500_rent_le5` bigint
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_month`
WITH si AS (SELECT station_id, open_date FROM `{{db}}`.`station_info` WHERE open_date IS NOT NULL),
h AS (
  SELECT h.station_id, h.obs_date, h.hour, coalesce(h.rent_count, 0) AS rent_count,
    coalesce(h.return_count, 0) AS return_count, h.bikes
  FROM {{cleaned}}.station_hour h
  JOIN si ON si.station_id = h.station_id AND h.obs_date >= si.open_date
  WHERE h.ym BETWEEN '{{chunk_ym_from}}' AND '{{chunk_ym_to}}'
),
nb AS (SELECT station_id, neighbor_station_id, distance_m FROM `{{db}}`.`station_neighbor` WHERE distance_m <= 500),
nbc AS (SELECT station_id, count_if(distance_m <= 300) AS n300, count(*) AS n500 FROM nb GROUP BY station_id),
slot AS (
  SELECT t.station_id, t.obs_date, max(t.rent_count) AS rent_count,
    count(CASE WHEN n.distance_m <= 300 THEN o.bikes END) AS c300,
    sum(CASE WHEN n.distance_m <= 300 THEN o.bikes END) AS s300,
    count(o.bikes) AS c500,
    sum(o.bikes) AS s500
  FROM h t
  JOIN nb n ON n.station_id = t.station_id
  JOIN h o ON o.station_id = n.neighbor_station_id AND o.obs_date = t.obs_date AND o.hour = t.hour
  WHERE t.bikes IS NOT NULL AND o.bikes IS NOT NULL
  GROUP BY t.station_id, t.obs_date, t.hour
),
altm AS (
  SELECT station_id, date_trunc('month', obs_date) AS m,
    count_if(c300 > 0) AS a3_obs,
    sum(IF(c300 > 0, s300, 0)) AS a3_sum,
    sum(IF(c300 > 0, rent_count, 0)) AS a3_rent,
    sum(IF(c300 > 0 AND s300 <= 0, rent_count, 0)) AS a3_le0,
    sum(IF(c300 > 0 AND s300 <= 2, rent_count, 0)) AS a3_le2,
    sum(IF(c300 > 0 AND s300 <= 5, rent_count, 0)) AS a3_le5,
    count(*) AS a5_obs,
    sum(s500) AS a5_sum,
    sum(rent_count) AS a5_rent,
    sum(IF(s500 <= 0, rent_count, 0)) AS a5_le0,
    sum(IF(s500 <= 2, rent_count, 0)) AS a5_le2,
    sum(IF(s500 <= 5, rent_count, 0)) AS a5_le5
  FROM slot GROUP BY 1, 2
),
base AS (
  SELECT station_id, date_trunc('month', obs_date) AS m,
    sum(rent_count) AS rent_count, sum(return_count) AS return_count,
    count(bikes) AS stock_obs_hours, count_if(bikes = 0) AS zero_hours, sum(bikes) AS bikes_sum
  FROM h GROUP BY 1, 2
),
months AS (
  SELECT si.station_id, si.open_date, t.m
  FROM si CROSS JOIN UNNEST(sequence(date '{{chunk_ym_from}}-01', date '{{chunk_ym_to}}-01', INTERVAL '1' MONTH)) AS t(m)
  WHERE t.m >= date_trunc('month', si.open_date)
)
SELECT
  mo.station_id, mo.m,
  CAST(date_diff('day', greatest(mo.m, mo.open_date), mo.m + INTERVAL '1' MONTH) AS integer),
  coalesce(b.rent_count, 0), coalesce(b.return_count, 0),
  coalesce(b.stock_obs_hours, 0), coalesce(b.zero_hours, 0), coalesce(b.bikes_sum, 0),
  IF(nc.n300 > 0, coalesce(a.a3_obs, 0)), IF(nc.n300 > 0, coalesce(a.a3_sum, 0)),
  IF(nc.n300 > 0, coalesce(a.a3_rent, 0)), IF(nc.n300 > 0, coalesce(a.a3_le0, 0)),
  IF(nc.n300 > 0, coalesce(a.a3_le2, 0)), IF(nc.n300 > 0, coalesce(a.a3_le5, 0)),
  IF(nc.n500 > 0, coalesce(a.a5_obs, 0)), IF(nc.n500 > 0, coalesce(a.a5_sum, 0)),
  IF(nc.n500 > 0, coalesce(a.a5_rent, 0)), IF(nc.n500 > 0, coalesce(a.a5_le0, 0)),
  IF(nc.n500 > 0, coalesce(a.a5_le2, 0)), IF(nc.n500 > 0, coalesce(a.a5_le5, 0))
FROM months mo
LEFT JOIN base b ON b.station_id = mo.station_id AND b.m = mo.m
LEFT JOIN altm a ON a.station_id = mo.station_id AND a.m = mo.m
LEFT JOIN nbc nc ON nc.station_id = mo.station_id

-- @validate
SELECT IF(n = 0, fail('station_month 비어 있음'),
       IF(dup > 0, fail('station_month PK 중복'),
       IF(bad > 0, fail('station_month 값 범위 이상 ' || CAST(bad AS varchar)),
       IF(alt > 0, fail('station_month 대안 열 순서 이상 ' || CAST(alt AS varchar)),
       IF(last_m <> date '{{full_ym}}-01', fail('station_month 마지막 달이 다 찬 달이 아님'),
       IF(hourly <> monthly, fail('station_month 이용 합계가 station_month_hour와 다름'), 'ok'))))))
FROM (
  SELECT count(*) AS n, max(month_start) AS last_m,
    count(*) - count(DISTINCT station_id || CAST(month_start AS varchar)) AS dup,
    count_if(operating_days < 1 OR operating_days > day_of_month(last_day_of_month(month_start))
      OR stock_obs_hours > operating_days * 24 OR zero_hours > stock_obs_hours
      OR rent_count < 0 OR return_count < 0 OR bikes_sum < 0) AS bad,
    count_if(alt300_rent_le0 > alt300_rent_le2 OR alt300_rent_le2 > alt300_rent_le5
      OR alt300_rent_le5 > alt300_rent_in_obs OR alt300_rent_in_obs > rent_count
      OR alt500_rent_le0 > alt500_rent_le2 OR alt500_rent_le2 > alt500_rent_le5
      OR alt500_rent_le5 > alt500_rent_in_obs OR alt500_rent_in_obs > rent_count
      OR alt300_obs_hours > alt500_obs_hours OR alt500_obs_hours > stock_obs_hours
      OR (alt300_obs_hours IS NOT NULL AND alt500_obs_hours IS NULL)) AS alt,
    sum(rent_count + return_count) AS monthly,
    (SELECT sum(use_count) FROM `{{db}}`.`station_month_hour`) AS hourly
  FROM `{{db}}`.`station_month`
)
