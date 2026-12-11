-- station_month_hour 대여소 월별 24시간 이용: 대여소 × 월 × 시간대, 대여+반납 (문 연 날 이후, 다 찬 달까지).
-- 이용이 없던 시간은 행이 없다(0건).

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`station_month_hour` (
  `station_id` string,
  `month_start` date,
  `hour` tinyint,
  `use_count` bigint
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`station_month_hour`
WITH si AS (SELECT station_id, open_date FROM `{{db}}`.`station_info` WHERE open_date IS NOT NULL)
SELECT h.station_id, date_trunc('month', h.obs_date), h.hour,
  sum(coalesce(h.rent_count, 0) + coalesce(h.return_count, 0)) AS use_count
FROM {{cleaned}}.station_hour h
JOIN si ON si.station_id = h.station_id AND h.obs_date >= si.open_date
WHERE h.ym BETWEEN '2023-07' AND '{{full_ym}}'
GROUP BY 1, 2, 3
HAVING sum(coalesce(h.rent_count, 0) + coalesce(h.return_count, 0)) > 0

-- @validate
SELECT IF(n = 0, fail('station_month_hour 비어 있음'),
       IF(dup > 0, fail('station_month_hour PK 중복'),
       IF(bad > 0, fail('station_month_hour 값 범위 이상'), 'ok')))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT station_id || CAST(month_start AS varchar) || '|' || CAST(hour AS varchar)) AS dup,
    count_if(use_count <= 0 OR hour NOT BETWEEN 0 AND 23 OR month_start > date '{{full_ym}}-01') AS bad
  FROM `{{db}}`.`station_month_hour`
)
