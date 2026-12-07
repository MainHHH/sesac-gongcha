-- 서울 문화행사 스냅샷
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `culture_events` (
  `codename` string,
  `guname` string,
  `cgg_cd` string,
  `title` string,
  `date` string,
  `place` string,
  `org_name` string,
  `use_trgt` string,
  `use_fee` string,
  `inquiry` string,
  `player` string,
  `program` string,
  `etc_desc` string,
  `org_link` string,
  `main_img` string,
  `rgstdate` string,
  `ticket` string,
  `strtdate` string,
  `end_date` string,
  `themecode` string,
  `lot` string,
  `lat` string,
  `is_free` string,
  `hmpg_addr` string,
  `pro_time` string
)
COMMENT '서울 문화행사 스냅샷'
PARTITIONED BY (`snapshot` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/unused/batch/culture_events/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.snapshot.type'='date', 'projection.snapshot.format'='yyyy-MM-dd', 'projection.snapshot.range'='2026-11-19,NOW+1DAYS', 'projection.snapshot.interval'='1', 'projection.snapshot.interval.unit'='DAYS')
