-- One row per station and hourly snapshot. Future events are labels only.
UNLOAD (
WITH anchors AS (
 SELECT station_id, obs_ts, date(obs_ts) AS obs_date, hour(obs_ts) AS obs_hour,
        max(bike_count) AS bikes, max(rack_count) AS rack_count,
        max(latitude) AS latitude, max(longitude) AS longitude
 FROM gongcha_dev_analytics_cleaned.stock_hourly
 WHERE dt BETWEEN '{{from_date}}' AND '{{to_date}}'
   AND date(obs_ts) BETWEEN date '{{from_date}}' AND date '{{to_date}}'
   AND minute(obs_ts)=0 AND station_id IS NOT NULL AND bike_count>=0
   AND obs_ts + interval '4' hour <= timestamp '{{dataset_end}} 23:00:00'
 GROUP BY 1,2,3,4 HAVING count(*)=1
), events AS (
 SELECT rent_station_id AS station_id, date_trunc('hour',rent_dt) AS event_hour, count(*) AS rents, 0 AS returns
 FROM gongcha_dev_analytics_cleaned.rent
 WHERE dt BETWEEN '{{rent_lookback}}' AND '{{next_date}}'
   AND rent_dt >= timestamp '{{rent_lookback}} 00:00:00'
   AND rent_dt < timestamp '{{next_date}} 00:00:00' + interval '1' day
   AND rent_station_id IS NOT NULL
 GROUP BY 1,2
 UNION ALL
 SELECT return_station_id, date_trunc('hour',rtn_dt), 0, count(*)
 FROM gongcha_dev_analytics_cleaned.rent
 WHERE dt BETWEEN '{{return_lookback}}' AND '{{next_date}}'
   AND rtn_dt >= timestamp '{{rent_lookback}} 00:00:00'
   AND rtn_dt < timestamp '{{next_date}} 00:00:00' + interval '1' day
   AND return_station_id IS NOT NULL
 GROUP BY 1,2
), flow AS (
 SELECT a.station_id,a.obs_ts,
   sum(IF(e.event_hour >= a.obs_ts - interval '1' hour AND e.event_hour < a.obs_ts,e.rents,0)) AS recent_rent_1,
   sum(IF(e.event_hour >= a.obs_ts - interval '2' hour AND e.event_hour < a.obs_ts,e.rents,0)) AS recent_rent_2,
   sum(IF(e.event_hour >= a.obs_ts - interval '4' hour AND e.event_hour < a.obs_ts,e.rents,0)) AS recent_rent_4,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '1' hour,e.rents,0)) AS rent_h1,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '2' hour,e.rents,0)) AS rent_h2,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '3' hour,e.rents,0)) AS rent_h3,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '4' hour,e.rents,0)) AS rent_h4,
   sum(IF(e.event_hour >= a.obs_ts - interval '1' hour AND e.event_hour < a.obs_ts,e.returns,0)) AS recent_return_1,
   sum(IF(e.event_hour >= a.obs_ts - interval '2' hour AND e.event_hour < a.obs_ts,e.returns,0)) AS recent_return_2,
   sum(IF(e.event_hour >= a.obs_ts - interval '4' hour AND e.event_hour < a.obs_ts,e.returns,0)) AS recent_return_4,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '1' hour,e.returns,0)) AS return_h1,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '2' hour,e.returns,0)) AS return_h2,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '3' hour,e.returns,0)) AS return_h3,
   sum(IF(e.event_hour >= a.obs_ts AND e.event_hour < a.obs_ts + interval '4' hour,e.returns,0)) AS return_h4
 FROM anchors a LEFT JOIN events e ON a.station_id=e.station_id
   AND e.event_hour BETWEEN a.obs_ts - interval '4' hour AND a.obs_ts + interval '3' hour
 GROUP BY 1,2
), future_stock AS (
 SELECT a.station_id,a.obs_ts,
   max(IF(s.obs_ts=a.obs_ts + interval '1' hour,s.bike_count,NULL)) AS stock_h1,
   max(IF(s.obs_ts=a.obs_ts + interval '2' hour,s.bike_count,NULL)) AS stock_h2,
   max(IF(s.obs_ts=a.obs_ts + interval '3' hour,s.bike_count,NULL)) AS stock_h3,
   max(IF(s.obs_ts=a.obs_ts + interval '4' hour,s.bike_count,NULL)) AS stock_h4
 FROM anchors a LEFT JOIN gongcha_dev_analytics_cleaned.stock_hourly s
   ON a.station_id=s.station_id AND s.dt BETWEEN '{{from_date}}' AND '{{next_date}}'
   AND s.obs_ts BETWEEN a.obs_ts + interval '1' hour AND a.obs_ts + interval '4' hour
   AND minute(s.obs_ts)=0
 GROUP BY 1,2
)
SELECT a.station_id,a.obs_ts,a.obs_date,a.obs_hour,
       day_of_week(a.obs_date) AS day_of_week,month(a.obs_date) AS month,
       a.bikes,a.rack_count,a.latitude,a.longitude,
       coalesce(t.recent_rent_1,0) AS recent_rent_1,
       coalesce(t.recent_rent_2,0) AS recent_rent_2,
       coalesce(t.recent_rent_4,0) AS recent_rent_4,
       coalesce(t.rent_h1,0) AS rent_h1,
       coalesce(t.rent_h2,0) AS rent_h2,
       coalesce(t.rent_h3,0) AS rent_h3,
       coalesce(t.rent_h4,0) AS rent_h4,
       coalesce(t.recent_return_1,0) AS recent_return_1,
       coalesce(t.recent_return_2,0) AS recent_return_2,
       coalesce(t.recent_return_4,0) AS recent_return_4,
       coalesce(t.return_h1,0) AS return_h1,
       coalesce(t.return_h2,0) AS return_h2,
       coalesce(t.return_h3,0) AS return_h3,
       coalesce(t.return_h4,0) AS return_h4,
       f.stock_h1,
       f.stock_h2,
       f.stock_h3,
       f.stock_h4
FROM anchors a
LEFT JOIN flow t ON a.station_id=t.station_id AND a.obs_ts=t.obs_ts
LEFT JOIN future_stock f ON a.station_id=f.station_id AND a.obs_ts=f.obs_ts
)
TO '{{output_uri}}'
WITH (format='PARQUET',compression='SNAPPY')
