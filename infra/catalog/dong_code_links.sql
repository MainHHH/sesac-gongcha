-- 행정동·법정동 코드 연계표 스냅샷
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `dong_code_links` (
  `sido_nm` string,
  `sgg_nm` string,
  `adstrd_nm` string,
  `admi_nm` string,
  `legal_dong_nm` string,
  `kssc_cd` string,
  `admi_cd` string,
  `admi_crtr_de` string,
  `legal_dong_cd` string,
  `legal_dong_split` string,
  `admi_eng_nm` string,
  `note` string
)
COMMENT '행정동·법정동 코드 연계표 스냅샷'
PARTITIONED BY (`snapshot` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/dong_code_links/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.snapshot.type'='date', 'projection.snapshot.format'='yyyy-MM-dd', 'projection.snapshot.range'='2026-10-01,NOW+1DAYS', 'projection.snapshot.interval'='1', 'projection.snapshot.interval.unit'='DAYS')
