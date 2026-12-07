-- 행정동별 상주인구(분기) 스냅샷
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `resident` (
  `stdr_yyqu_cd` string,
  `adstrd_cd` string,
  `adstrd_cd_nm` string,
  `tot_repop_co` string,
  `ml_repop_co` string,
  `fml_repop_co` string,
  `agrde_10_repop_co` string,
  `agrde_20_repop_co` string,
  `agrde_30_repop_co` string,
  `agrde_40_repop_co` string,
  `agrde_50_repop_co` string,
  `agrde_60_above_repop_co` string,
  `mag_10_repop_co` string,
  `mag_20_repop_co` string,
  `mag_30_repop_co` string,
  `mag_40_repop_co` string,
  `mag_50_repop_co` string,
  `mag_60_above_repop_co` string,
  `fag_10_repop_co` string,
  `fag_20_repop_co` string,
  `fag_30_repop_co` string,
  `fag_40_repop_co` string,
  `fag_50_repop_co` string,
  `fag_60_above_repop_co` string,
  `tot_hshld_co` string,
  `apt_hshld_co` string,
  `non_apt_hshld_co` string
)
COMMENT '행정동별 상주인구(분기) 스냅샷'
PARTITIONED BY (`snapshot` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/unused/batch/resident/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.snapshot.type'='date', 'projection.snapshot.format'='yyyy-MM-dd', 'projection.snapshot.range'='2026-11-19,NOW+1DAYS', 'projection.snapshot.interval'='1', 'projection.snapshot.interval.unit'='DAYS')
