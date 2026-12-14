-- Silver 원천에서 15시 판단용 학습 행을 직접 만든다. Gold 프로필은 사용하지 않는다.
-- {{from_date}}, {{to_date}}, {{output_uri}}는 export.py가 검증 후 치환한다.
UNLOAD (
WITH anchors AS (
  SELECT station_id, date(obs_ts) AS obs_date, max(bike_count) AS bikes,
         max(rack_count) AS rack_count, max(latitude) AS latitude,
         max(longitude) AS longitude
  FROM gongcha_dev_analytics_cleaned.stock_hourly
  WHERE dt BETWEEN '{{from_date}}' AND '{{to_date}}'
    AND date(obs_ts) BETWEEN date '{{from_date}}' AND date '{{to_date}}'
    AND hour(obs_ts) = 15 AND minute(obs_ts) = 0
    AND station_id IS NOT NULL AND bike_count >= 0
  GROUP BY 1, 2
  HAVING count(*) = 1
),
trips AS (
  SELECT rent_station_id AS station_id, date(rent_dt) AS obs_date,
         hour(rent_dt) AS hr, count(*) AS rents, 0 AS return_events
  FROM gongcha_dev_analytics_cleaned.rent
  WHERE dt BETWEEN '{{from_date}}' AND '{{to_date}}'
    AND rent_dt IS NOT NULL AND rent_station_id IS NOT NULL
    AND date(rent_dt) BETWEEN date '{{from_date}}' AND date '{{to_date}}'
    AND hour(rent_dt) BETWEEN 11 AND 18
  GROUP BY 1, 2, 3
  UNION ALL
  SELECT return_station_id, date(rtn_dt), hour(rtn_dt), 0, count(*)
  FROM gongcha_dev_analytics_cleaned.rent
  WHERE dt BETWEEN '{{return_lookback}}' AND '{{to_date}}'
    AND rtn_dt IS NOT NULL AND return_station_id IS NOT NULL
    AND date(rtn_dt) BETWEEN date '{{from_date}}' AND date '{{to_date}}'
    AND hour(rtn_dt) BETWEEN 11 AND 18
  GROUP BY 1, 2, 3
),
trip_features AS (
  SELECT station_id, obs_date,
    sum(IF(hr = 14, rents, 0)) AS recent_rent_1,
    sum(IF(hr BETWEEN 13 AND 14, rents, 0)) AS recent_rent_2,
    sum(IF(hr BETWEEN 11 AND 14, rents, 0)) AS recent_rent_4,
    sum(IF(hr = 14, return_events, 0)) AS recent_return_1,
    sum(IF(hr BETWEEN 13 AND 14, return_events, 0)) AS recent_return_2,
    sum(IF(hr BETWEEN 11 AND 14, return_events, 0)) AS recent_return_4,
    sum(IF(hr = 15, rents, 0)) AS rent_h1,
    sum(IF(hr BETWEEN 15 AND 16, rents, 0)) AS rent_h2,
    sum(IF(hr BETWEEN 15 AND 17, rents, 0)) AS rent_h3,
    sum(IF(hr BETWEEN 15 AND 18, rents, 0)) AS rent_h4,
    sum(IF(hr = 15, return_events, 0)) AS return_h1,
    sum(IF(hr BETWEEN 15 AND 16, return_events, 0)) AS return_h2,
    sum(IF(hr BETWEEN 15 AND 17, return_events, 0)) AS return_h3,
    sum(IF(hr BETWEEN 15 AND 18, return_events, 0)) AS return_h4
  FROM trips GROUP BY 1, 2
),
future_stock AS (
  SELECT station_id, date(obs_ts) AS obs_date,
    max(IF(hour(obs_ts) = 16, bike_count, NULL)) AS stock_h1,
    max(IF(hour(obs_ts) = 17, bike_count, NULL)) AS stock_h2,
    max(IF(hour(obs_ts) = 18, bike_count, NULL)) AS stock_h3,
    max(IF(hour(obs_ts) = 19, bike_count, NULL)) AS stock_h4
  FROM gongcha_dev_analytics_cleaned.stock_hourly
  WHERE dt BETWEEN '{{from_date}}' AND '{{to_date}}'
    AND date(obs_ts) BETWEEN date '{{from_date}}' AND date '{{to_date}}'
    AND hour(obs_ts) BETWEEN 16 AND 19 AND minute(obs_ts) = 0
  GROUP BY 1, 2
)
SELECT a.station_id, a.obs_date, day_of_week(a.obs_date) AS day_of_week,
       month(a.obs_date) AS month, a.bikes, a.rack_count, a.latitude, a.longitude,
       coalesce(t.recent_rent_1, 0) AS recent_rent_1,
       coalesce(t.recent_rent_2, 0) AS recent_rent_2,
       coalesce(t.recent_rent_4, 0) AS recent_rent_4,
       coalesce(t.recent_return_1, 0) AS recent_return_1,
       coalesce(t.recent_return_2, 0) AS recent_return_2,
       coalesce(t.recent_return_4, 0) AS recent_return_4,
       coalesce(t.rent_h1, 0) AS rent_h1,
       coalesce(t.rent_h2, 0) AS rent_h2,
       coalesce(t.rent_h3, 0) AS rent_h3,
       coalesce(t.rent_h4, 0) AS rent_h4,
       coalesce(t.return_h1, 0) AS return_h1,
       coalesce(t.return_h2, 0) AS return_h2,
       coalesce(t.return_h3, 0) AS return_h3,
       coalesce(t.return_h4, 0) AS return_h4,
       f.stock_h1, f.stock_h2, f.stock_h3, f.stock_h4
FROM anchors a
LEFT JOIN trip_features t ON a.station_id = t.station_id AND a.obs_date = t.obs_date
LEFT JOIN future_stock f ON a.station_id = f.station_id AND a.obs_date = f.obs_date
)
TO '{{output_uri}}'
WITH (format = 'PARQUET', compression = 'SNAPPY')
