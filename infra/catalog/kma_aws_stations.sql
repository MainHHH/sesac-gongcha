-- 기상청 방재기상월보 AWS 지점 일람표(전국, 월별). 위경도로 대여소와 가장 가까운 지점을 잇는다
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계).
CREATE EXTERNAL TABLE `kma_aws_stations` (
  `stn_id` string,
  `stn_ko` string,
  `stn_en` string,
  `lat` string,
  `lon` string,
  `ht` string,
  `addr` string
)
COMMENT '기상청 방재기상월보 AWS 지점 일람표(전국, 월별). 위경도로 대여소와 가장 가까운 지점을 잇는다'
PARTITIONED BY (`ym` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/kma_aws_stations/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.ym.type'='date', 'projection.ym.format'='yyyy-MM', 'projection.ym.range'='2010-01,NOW', 'projection.ym.interval'='1', 'projection.ym.interval.unit'='MONTHS')
