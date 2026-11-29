-- 지하철 역사 마스터 스냅샷
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `metro_station_master` (
  `bldn_id` string,
  `bldn_nm` string,
  `route` string,
  `lat` string,
  `lot` string
)
COMMENT '지하철 역사 마스터 스냅샷'
PARTITIONED BY (`snapshot` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/metro_station_master/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.snapshot.type'='date', 'projection.snapshot.format'='yyyy-MM-dd', 'projection.snapshot.range'='2026-11-26,NOW+1DAYS', 'projection.snapshot.interval'='1', 'projection.snapshot.interval.unit'='DAYS')
