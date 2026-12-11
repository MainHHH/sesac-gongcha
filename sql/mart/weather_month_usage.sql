-- weather_month_usage 날씨와 월별 이용량: 월 × 행정동 (2023-07 ~ {{full_ym}}, 지금 운영 대여소가 있는 행정동).
-- 행정동의 기상 지점 = 그 동 대여소들이 가장 많이 쓰는 대응 AWS 지점(같으면 번호가 작은 지점).
-- day_count = 그달 날 수. 비 온 날 = 일강수 1mm 이상, 안 온 날 = 1mm 미만(0 포함). 강수 값이 없는 날은 양쪽에서 빠짐 (2026-12-11 기준 변경).
-- 기상 자료가 없는 달(~{{weather_end}} 이후)은 기상 열이 NULL. seoul_ta_avg·seoul_rain_mm = 서울 AWS 지점별 월 값의 평균.
-- 서울 전체 비 온 날 비교(21판): 달마다 비 온 날과 안 온 날이 다 있는 행정동만 골라
--   seoul_rain_day_use_avg = Σ(그 동 비 온 날 하루 평균), seoul_dry_day_use_avg = Σ(안 온 날 하루 평균),
--   seoul_rain_weight = 그 동들의 비 온 날 수 평균. 그달 행정동 행마다 같은 값이고, 고를 동이 없으면 NULL.
--   달마다 행정동 행 수가 같으므로 Quick에서 sum(a × r) ÷ sum(r)로 바로 가중 평균할 수 있다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`weather_month_usage` (
  `month_start` date,
  `dong_code` string,
  `day_count` int,
  `use_count` bigint,
  `ta_avg` double,
  `rain_mm` double,
  `rain_day_count` int,
  `rain_day_use_count` bigint,
  `dry_day_count` int,
  `dry_day_use_count` bigint,
  `seoul_ta_avg` double,
  `seoul_rain_mm` double,
  `seoul_rain_day_use_avg` double,
  `seoul_dry_day_use_avg` double,
  `seoul_rain_weight` double
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`weather_month_usage`
WITH si AS (SELECT station_id, dong_code, aws_stn_id FROM `{{db}}`.`station_info`),
dstn AS (
  SELECT dong_code, aws_stn_id FROM (
    SELECT dong_code, aws_stn_id,
      row_number() OVER (PARTITION BY dong_code ORDER BY count(*) DESC, aws_stn_id) AS rn
    FROM si WHERE aws_stn_id IS NOT NULL GROUP BY dong_code, aws_stn_id
  ) WHERE rn = 1
),
months AS (
  SELECT m FROM UNNEST(sequence(date '2023-07-01', date '{{full_ym}}-01', INTERVAL '1' MONTH)) AS t(m)
),
duse AS (
  SELECT si.dong_code, h.obs_date, sum(coalesce(h.rent_count, 0) + coalesce(h.return_count, 0)) AS c
  FROM {{cleaned}}.station_hour h JOIN si ON si.station_id = h.station_id
  WHERE h.ym BETWEEN '2023-07' AND '{{full_ym}}'
  GROUP BY 1, 2
),
wx AS (
  SELECT CAST(stn_id AS integer) AS stn, obs_date, ta_day, rn_day
  FROM {{cleaned}}.aws WHERE obs_date <= date '{{full_end}}'
),
wm AS (
  SELECT d.dong_code, date_trunc('month', w.obs_date) AS m,
    avg(w.ta_day) AS ta_avg, sum(w.rn_day) AS rain_mm,
    count_if(w.rn_day >= 1) AS rdc, sum(IF(w.rn_day >= 1, coalesce(u.c, 0), 0)) AS rdu,
    count_if(w.rn_day < 1) AS ddc, sum(IF(w.rn_day < 1, coalesce(u.c, 0), 0)) AS ddu
  FROM dstn d
  JOIN wx w ON w.stn = d.aws_stn_id
  LEFT JOIN duse u ON u.dong_code = d.dong_code AND u.obs_date = w.obs_date
  GROUP BY 1, 2
),
um AS (SELECT dong_code, date_trunc('month', obs_date) AS m, sum(c) AS use_count FROM duse GROUP BY 1, 2),
seoul AS (
  SELECT m, avg(ta) AS seoul_ta_avg, avg(rn) AS seoul_rain_mm FROM (
    SELECT stn, date_trunc('month', obs_date) AS m, avg(ta_day) AS ta, sum(rn_day) AS rn FROM wx GROUP BY 1, 2
  ) GROUP BY m
),
seoul_ab AS (
  SELECT m, sum(rdu / CAST(rdc AS double)) AS a, sum(ddu / CAST(ddc AS double)) AS b, avg(CAST(rdc AS double)) AS r
  FROM wm WHERE rdc > 0 AND ddc > 0 AND m >= date '2023-07-01'
  GROUP BY m
)
SELECT mo.m, d.dong_code,
  CAST(day_of_month(last_day_of_month(mo.m)) AS integer),
  coalesce(um.use_count, 0),
  wm.ta_avg, wm.rain_mm,
  CAST(wm.rdc AS integer), wm.rdu, CAST(wm.ddc AS integer), wm.ddu,
  s.seoul_ta_avg, s.seoul_rain_mm,
  ab.a, ab.b, ab.r
FROM dstn d
CROSS JOIN months mo
LEFT JOIN um ON um.dong_code = d.dong_code AND um.m = mo.m
LEFT JOIN wm ON wm.dong_code = d.dong_code AND wm.m = mo.m
LEFT JOIN seoul s ON s.m = mo.m
LEFT JOIN seoul_ab ab ON ab.m = mo.m

-- @validate
SELECT IF(n = 0, fail('weather_month_usage 비어 있음'),
       IF(dup > 0, fail('weather_month_usage PK 중복'),
       IF(bad > 0, fail('weather_month_usage 값 범위 이상 ' || CAST(bad AS varchar)),
       IF(use_total <> sm, fail('weather_month_usage 이용 합계가 station_month와 다름'),
       IF(wx_last <> least(date '{{weather_ym}}-01', date '{{full_ym}}-01'),
         fail('weather_month_usage 기상 마지막 달이 실버와 다름'),
       IF(seoul_bad > 0, fail('weather_month_usage 서울 비 온 날 열 이상 ' || CAST(seoul_bad AS varchar)),
       IF(seoul_months = 0, fail('weather_month_usage 서울 비 온 날 값이 있는 달이 없음'), 'ok')))))))
FROM (
  SELECT count(*) AS n,
    count(*) - count(DISTINCT CAST(month_start AS varchar) || dong_code) AS dup,
    count_if(day_count NOT BETWEEN 28 AND 31 OR use_count < 0
      OR rain_day_count + dry_day_count > day_count OR rain_day_use_count + dry_day_use_count > use_count
      OR ta_avg NOT BETWEEN -20 AND 35 OR rain_mm < 0) AS bad,
    sum(use_count) AS use_total,
    (SELECT sum(rent_count + return_count) FROM `{{db}}`.`station_month`) AS sm,
    max(IF(ta_avg IS NOT NULL, month_start)) AS wx_last,
    count_if(seoul_rain_day_use_avg < 0 OR seoul_dry_day_use_avg < 0 OR seoul_rain_weight NOT BETWEEN 1 AND 31
      OR (seoul_rain_day_use_avg IS NULL) <> (seoul_rain_weight IS NULL)
      OR (seoul_dry_day_use_avg IS NULL) <> (seoul_rain_weight IS NULL)
      OR (seoul_rain_weight IS NOT NULL AND month_start > date '{{weather_ym}}-01')) AS seoul_bad,
    count(DISTINCT IF(seoul_rain_weight IS NOT NULL, month_start)) AS seoul_months
  FROM `{{db}}`.`weather_month_usage`
)
