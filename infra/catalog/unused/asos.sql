-- 서울(108) ASOS 시간 자료. ym = 관측 월
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `asos` (
  `tm` string,
  `rnum` string,
  `stnid` string,
  `stnnm` string,
  `ta` string,
  `taqcflg` string,
  `rn` string,
  `rnqcflg` string,
  `ws` string,
  `wsqcflg` string,
  `wd` string,
  `wdqcflg` string,
  `hm` string,
  `hmqcflg` string,
  `pv` string,
  `td` string,
  `pa` string,
  `paqcflg` string,
  `ps` string,
  `psqcflg` string,
  `ss` string,
  `ssqcflg` string,
  `icsr` string,
  `dsnw` string,
  `hr3fhsc` string,
  `dc10tca` string,
  `dc10lmcsca` string,
  `clfmabbrcd` string,
  `lcsch` string,
  `vs` string,
  `gndsttcd` string,
  `dmstmtphno` string,
  `ts` string,
  `tsqcflg` string,
  `m005te` string,
  `m01te` string,
  `m02te` string,
  `m03te` string
)
COMMENT '서울(108) ASOS 시간 자료. ym = 관측 월'
PARTITIONED BY (`ym` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/unused/batch/asos/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.ym.type'='date', 'projection.ym.format'='yyyy-MM', 'projection.ym.range'='1907-10,NOW', 'projection.ym.interval'='1', 'projection.ym.interval.unit'='MONTHS')
