-- 기상청 초단기실황 34개 격자, 매시 회차
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `weather_grid` (
  `basedate` string,
  `basetime` string,
  `category` string,
  `nx` string,
  `ny` string,
  `obsrvalue` string
)
COMMENT '기상청 초단기실황 34개 격자, 매시 회차'
PARTITIONED BY (`dt` string, `hour` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/unused/live/weather_grid/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.dt.type'='date', 'projection.dt.format'='yyyy-MM-dd', 'projection.dt.range'='2026-11-29,NOW+1DAYS', 'projection.dt.interval'='1', 'projection.dt.interval.unit'='DAYS', 'projection.hour.type'='integer', 'projection.hour.range'='0,23', 'projection.hour.digits'='2')
