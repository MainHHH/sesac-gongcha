-- 따릉이 대여소 기준정보 스냅샷
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `station` (
  `rent_no` string,
  `rent_nm` string,
  `sta_loc` string,
  `sta_add1` string,
  `sta_lat` string,
  `sta_long` string,
  `instl_de` string,
  `lcd_hold_num` string,
  `qr_hold_num` string,
  `oper_mthd` string,
  `rent_id` string,
  `rent_id_nm` string,
  `hold_num` string,
  `sta_add2` string,
  `start_index` string,
  `end_index` string,
  `rnum` string
)
COMMENT '따릉이 대여소 기준정보 스냅샷'
PARTITIONED BY (`snapshot` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/station/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.snapshot.type'='date', 'projection.snapshot.format'='yyyy-MM-dd', 'projection.snapshot.range'='2021-01-31,NOW+1DAYS', 'projection.snapshot.interval'='1', 'projection.snapshot.interval.unit'='DAYS')
