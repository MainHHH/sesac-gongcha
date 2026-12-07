-- 행정동별 생활인구(내국인, OA-14991, 수집 종료). ym = 기준 월
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). 컬럼 이름은 원천 필드명의 소문자.
CREATE EXTERNAL TABLE `living_population` (
  `stdr_de_id` string,
  `tmzon_pd_se` string,
  `adstrd_code_se` string,
  `tot_lvpop_co` string,
  `male_f0t9_lvpop_co` string,
  `male_f10t14_lvpop_co` string,
  `male_f15t19_lvpop_co` string,
  `male_f20t24_lvpop_co` string,
  `male_f25t29_lvpop_co` string,
  `male_f30t34_lvpop_co` string,
  `male_f35t39_lvpop_co` string,
  `male_f40t44_lvpop_co` string,
  `male_f45t49_lvpop_co` string,
  `male_f50t54_lvpop_co` string,
  `male_f55t59_lvpop_co` string,
  `male_f60t64_lvpop_co` string,
  `male_f65t69_lvpop_co` string,
  `male_f70t74_lvpop_co` string,
  `female_f0t9_lvpop_co` string,
  `female_f10t14_lvpop_co` string,
  `female_f15t19_lvpop_co` string,
  `female_f20t24_lvpop_co` string,
  `female_f25t29_lvpop_co` string,
  `female_f30t34_lvpop_co` string,
  `female_f35t39_lvpop_co` string,
  `female_f40t44_lvpop_co` string,
  `female_f45t49_lvpop_co` string,
  `female_f50t54_lvpop_co` string,
  `female_f55t59_lvpop_co` string,
  `female_f60t64_lvpop_co` string,
  `female_f65t69_lvpop_co` string,
  `female_f70t74_lvpop_co` string
)
COMMENT '행정동별 생활인구(내국인, OA-14991, 수집 종료). ym = 기준 월'
PARTITIONED BY (`ym` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/unused/batch/living_population/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.ym.type'='date', 'projection.ym.format'='yyyy-MM', 'projection.ym.range'='2017-01,NOW', 'projection.ym.interval'='1', 'projection.ym.interval.unit'='MONTHS')
