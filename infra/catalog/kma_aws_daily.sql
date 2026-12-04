-- 기상청 방재기상월보 일별 자료(서울 AWS 27개 지점). tm은 일자(01~31)이고, 상순·중순·하순·월(null) 요약 행도 함께 있다. 결측은 null 문자열
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계).
CREATE EXTERNAL TABLE `kma_aws_daily` (
  `stn_id` string,
  `stn_ko` string,
  `tm` string,
  `ta_day` string,
  `ta_max` string,
  `ta_min` string,
  `ws_day` string,
  `ws_ins_max` string,
  `wd_ins_max` string,
  `rn_day` string
)
COMMENT '기상청 방재기상월보 일별 자료(서울 AWS 27개 지점). tm은 일자(01~31)이고, 상순·중순·하순·월(null) 요약 행도 함께 있다. 결측은 null 문자열'
PARTITIONED BY (`ym` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/kma_aws_daily/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.ym.type'='date', 'projection.ym.format'='yyyy-MM', 'projection.ym.range'='2010-01,NOW', 'projection.ym.interval'='1', 'projection.ym.interval.unit'='MONTHS')
