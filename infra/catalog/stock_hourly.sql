-- 따릉이 정시 재고. 2022~2025 파일분은 stationno·stationname·parkingbiketotcnt·stationdt만 있고, 2026~ API분은 stationid·racktotcnt 등이 더 있다
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `stock_hourly` (
  `stationname` string,
  `parkingbiketotcnt` string,
  `stationno` string,
  `stationdt` string,
  `racktotcnt` string,
  `shared` string,
  `stationlatitude` string,
  `stationlongitude` string,
  `stationid` string
)
COMMENT '따릉이 정시 재고. 2022~2025 파일분은 stationno·stationname·parkingbiketotcnt·stationdt만 있고, 2026~ API분은 stationid·racktotcnt 등이 더 있다'
PARTITIONED BY (`dt` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/stock_hourly/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.dt.type'='date', 'projection.dt.format'='yyyy-MM-dd', 'projection.dt.range'='2022-01-01,NOW+1DAYS', 'projection.dt.interval'='1', 'projection.dt.interval.unit'='DAYS')
