-- 지하철 역별 시간대 승하차 (CardSubwayTime). ym = 사용 월
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `metro_monthly` (
  `use_mm` string,
  `sbwy_rout_ln_nm` string,
  `sttn` string,
  `hr_4_get_on_nope` string,
  `hr_4_get_off_nope` string,
  `hr_5_get_on_nope` string,
  `hr_5_get_off_nope` string,
  `hr_6_get_on_nope` string,
  `hr_6_get_off_nope` string,
  `hr_7_get_on_nope` string,
  `hr_7_get_off_nope` string,
  `hr_8_get_on_nope` string,
  `hr_8_get_off_nope` string,
  `hr_9_get_on_nope` string,
  `hr_9_get_off_nope` string,
  `hr_10_get_on_nope` string,
  `hr_10_get_off_nope` string,
  `hr_11_get_on_nope` string,
  `hr_11_get_off_nope` string,
  `hr_12_get_on_nope` string,
  `hr_12_get_off_nope` string,
  `hr_13_get_on_nope` string,
  `hr_13_get_off_nope` string,
  `hr_14_get_on_nope` string,
  `hr_14_get_off_nope` string,
  `hr_15_get_on_nope` string,
  `hr_15_get_off_nope` string,
  `hr_16_get_on_nope` string,
  `hr_16_get_off_nope` string,
  `hr_17_get_on_nope` string,
  `hr_17_get_off_nope` string,
  `hr_18_get_on_nope` string,
  `hr_18_get_off_nope` string,
  `hr_19_get_on_nope` string,
  `hr_19_get_off_nope` string,
  `hr_20_get_on_nope` string,
  `hr_20_get_off_nope` string,
  `hr_21_get_on_nope` string,
  `hr_21_get_off_nope` string,
  `hr_22_get_on_nope` string,
  `hr_22_get_off_nope` string,
  `hr_23_get_on_nope` string,
  `hr_23_get_off_nope` string,
  `hr_0_get_on_nope` string,
  `hr_0_get_off_nope` string,
  `hr_1_get_on_nope` string,
  `hr_1_get_off_nope` string,
  `hr_2_get_on_nope` string,
  `hr_2_get_off_nope` string,
  `hr_3_get_on_nope` string,
  `hr_3_get_off_nope` string,
  `job_ymd` string
)
COMMENT '지하철 역별 시간대 승하차 (CardSubwayTime). ym = 사용 월'
PARTITIONED BY (`ym` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/metro_monthly/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.ym.type'='date', 'projection.ym.format'='yyyy-MM', 'projection.ym.range'='2015-01,NOW', 'projection.ym.interval'='1', 'projection.ym.interval.unit'='MONTHS')
