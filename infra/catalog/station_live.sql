-- 따릉이 실시간 대여소 현황, 5분 회차
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `station_live` (
  `racktotcnt` string,
  `stationname` string,
  `parkingbiketotcnt` string,
  `shared` string,
  `stationlatitude` string,
  `stationlongitude` string,
  `stationid` string
)
COMMENT '따릉이 실시간 대여소 현황, 5분 회차'
PARTITIONED BY (`dt` string, `hour` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/live/station_live/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.dt.type'='date', 'projection.dt.format'='yyyy-MM-dd', 'projection.dt.range'='2026-11-29,NOW+1DAYS', 'projection.dt.interval'='1', 'projection.dt.interval.unit'='DAYS', 'projection.hour.type'='integer', 'projection.hour.range'='0,23', 'projection.hour.digits'='2')
