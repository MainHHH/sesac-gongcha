-- 기상청 AWS 매분자료(서울 AWS 27곳 + ASOS 108), 5분 회차. 결측은 -99.x. 강수 감지 RE는 대부분 결측이라 강수 여부는 rn_15m/rn_60m으로 본다
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계).
CREATE EXTERNAL TABLE `kma_aws_minute` (
  `yymmddhhmi` string,
  `stn` string,
  `wd1` string,
  `ws1` string,
  `wds` string,
  `wss` string,
  `wd10` string,
  `ws10` string,
  `ta` string,
  `re` string,
  `rn_15m` string,
  `rn_60m` string,
  `rn_12h` string,
  `rn_day` string,
  `hm` string,
  `pa` string,
  `ps` string,
  `td` string
)
COMMENT '기상청 AWS 매분자료(서울 AWS 27곳 + ASOS 108), 5분 회차. 결측은 -99.x. 강수 감지 RE는 대부분 결측이라 강수 여부는 rn_15m/rn_60m으로 본다'
PARTITIONED BY (`dt` string, `hour` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
WITH SERDEPROPERTIES ('mapping.yymmddhhmi'='YYMMDDHHMI', 'mapping.stn'='STN', 'mapping.wd1'='WD1', 'mapping.ws1'='WS1', 'mapping.wds'='WDS', 'mapping.wss'='WSS', 'mapping.wd10'='WD10', 'mapping.ws10'='WS10', 'mapping.ta'='TA', 'mapping.re'='RE', 'mapping.rn_15m'='RN-15m', 'mapping.rn_60m'='RN-60m', 'mapping.rn_12h'='RN-12H', 'mapping.rn_day'='RN-DAY', 'mapping.hm'='HM', 'mapping.pa'='PA', 'mapping.ps'='PS', 'mapping.td'='TD')
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/live/kma_aws_minute/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.dt.type'='date', 'projection.dt.format'='yyyy-MM-dd', 'projection.dt.range'='2026-12-04,NOW+1DAYS', 'projection.dt.interval'='1', 'projection.dt.interval.unit'='DAYS', 'projection.hour.type'='integer', 'projection.hour.range'='0,23', 'projection.hour.digits'='2')
