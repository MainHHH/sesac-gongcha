-- 행정동별 직장인구(분기) 스냅샷. 2026-12-10 수집 중단, 자료는 unused/로 옮김
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `work` (
  `stdr_yyqu_cd` string,
  `adstrd_cd` string,
  `adstrd_cd_nm` string,
  `tot_wrc_popltn_co` string,
  `ml_wrc_popltn_co` string,
  `fml_wrc_popltn_co` string,
  `agrde_10_wrc_popltn_co` string,
  `agrde_20_wrc_popltn_co` string,
  `agrde_30_wrc_popltn_co` string,
  `agrde_40_wrc_popltn_co` string,
  `agrde_50_wrc_popltn_co` string,
  `agrde_60_above_wrc_popltn_co` string,
  `mag_10_wrc_popltn_co` string,
  `mag_20_wrc_popltn_co` string,
  `mag_30_wrc_popltn_co` string,
  `mag_40_wrc_popltn_co` string,
  `mag_50_wrc_popltn_co` string,
  `mag_60_above_wrc_popltn_co` string,
  `fag_10_wrc_popltn_co` string,
  `fag_20_wrc_popltn_co` string,
  `fag_30_wrc_popltn_co` string,
  `fag_40_wrc_popltn_co` string,
  `fag_50_wrc_popltn_co` string,
  `fag_60_above_wrc_popltn_co` string
)
COMMENT '행정동별 직장인구(분기) 스냅샷'
PARTITIONED BY (`snapshot` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/unused/batch/work/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.snapshot.type'='date', 'projection.snapshot.format'='yyyy-MM-dd', 'projection.snapshot.range'='2026-11-19,NOW+1DAYS', 'projection.snapshot.interval'='1', 'projection.snapshot.interval.unit'='DAYS')
