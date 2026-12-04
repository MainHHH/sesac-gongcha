-- 배치 수집 완료 기록 (raw/batch_status/<원천>/<파티션 값>.json). 원본 행 수 대조에 쓴다.
-- src = 원천 키(파티션). 기록 안의 source 필드는 수집 방식(api|file)이다.
CREATE EXTERNAL TABLE `batch_status` (
  `service` string,
  `partition` string,
  `rows` bigint,
  `bytes` bigint,
  `raw_bytes` bigint,
  `fetched_at` string,
  `source` string,
  `sha256` string
)
COMMENT '배치 수집 완료 기록'
PARTITIONED BY (`src` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch_status/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.src.type'='enum', 'projection.src.values'='kma_aws_daily,kma_aws_stations,asos,bus_monthly,bus_stop_locations,culture_events,dong_code_history,dong_code_links,living_population,metro_monthly,metro_station_master,rent,resident,station,stock_hourly,work,dong_boundaries',
  'storage.location.template'='s3://__BUCKET_RAW__/raw/batch_status/${src}/')
