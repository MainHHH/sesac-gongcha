-- station_month_hour 대여소 월별 24시간 이용: 대여소 × 월 × 시간대, 대여+반납 (문 연 날 이후, 다 찬 달까지).
-- station_month와 같은 대여소·월(문 연 달 ~ {{full_ym}})마다 24시간 행을 모두 두고, 이용이 없던 시간은 0건이다.
-- (Quick 그래프가 빈 시간을 건너뛰거나 시간대별 분모에서 그달을 빼지 않게. 21판)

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
WITH si AS (SELECT station_id, open_date FROM `{{db}}`.`station_info` WHERE open_date IS NOT NULL),
grid AS (
  SELECT si.station_id, t.m AS month_start, CAST(hr.h AS tinyint) AS hour
  FROM si
  CROSS JOIN UNNEST(sequence(date '2023-07-01', date '{{full_ym}}-01', INTERVAL '1' MONTH)) AS t(m)
  CROSS JOIN UNNEST(sequence(0, 23)) AS hr(h)
  WHERE t.m >= date_trunc('month', si.open_date)
),
cnt AS (
  SELECT h.station_id, date_trunc('month', h.obs_date) AS month_start, h.hour,
    sum(coalesce(h.rent_count, 0) + coalesce(h.return_count, 0)) AS use_count
  FROM {{cleaned}}.station_hour h
  JOIN si ON si.station_id = h.station_id AND h.obs_date >= si.open_date
  WHERE h.ym BETWEEN '2023-07' AND '{{full_ym}}'
  GROUP BY 1, 2, 3
)
SELECT g.station_id, g.month_start, g.hour, coalesce(c.use_count, 0)
FROM grid g
LEFT JOIN cnt c ON c.station_id = g.station_id AND c.month_start = g.month_start AND c.hour = g.hour

-- @validate
SELECT IF(n = 0, fail('station_month_hour 비어 있음'),
       IF(dup > 0, fail('station_month_hour PK 중복'),
       IF(bad > 0, fail('station_month_hour 값 범위 이상'),
       IF(n <> sm * 24, fail('station_month_hour 대여소·월마다 24행이 아님 ' || CAST(n AS varchar) || ' vs ' || CAST(sm * 24 AS varchar)),
       IF(not24 > 0, fail('station_month_hour 24칸이 아닌 대여소·월 ' || CAST(not24 AS varchar)), 'ok')))))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT station_id || CAST(month_start AS varchar) || '|' || CAST(hour AS varchar)) AS dup,
    count_if(use_count < 0 OR hour NOT BETWEEN 0 AND 23 OR month_start > date '{{full_ym}}-01') AS bad,
    (SELECT count(*) FROM `{{db}}`.`station_month` WHERE operating_days > 0) AS sm,
    (SELECT count(*) FROM (SELECT station_id, month_start FROM `{{db}}`.`station_month_hour`
      GROUP BY 1, 2 HAVING count(*) <> 24)) AS not24
  FROM `{{db}}`.`station_month_hour`
)
