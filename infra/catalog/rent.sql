-- 따릉이 건별 대여·반납 (tbCycleRentData). dt = 대여일
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `rent` (
  `rent_dt` string,
  `rent_hold` string,
  `rtn_dt` string,
  `rtn_hold` string,
  `use_min` string,
  `use_dst` string,
  `usr_cls_cd` string,
  `rent_station_id` string,
  `return_station_id` string,
  `start_index` string,
  `end_index` string,
  `rnum` string,
  `bike_id` string,
  `rent_id` string,
  `rent_nm` string,
  `rtn_id` string,
  `rtn_nm` string,
  `sex_cd` string,
  `bike_se_cd` string,
  `birth_year` string
)
COMMENT '따릉이 건별 대여·반납 (tbCycleRentData). dt = 대여일'
PARTITIONED BY (`dt` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/rent/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.dt.type'='date', 'projection.dt.format'='yyyy-MM-dd', 'projection.dt.range'='2015-09-01,NOW+1DAYS', 'projection.dt.interval'='1', 'projection.dt.interval.unit'='DAYS')
