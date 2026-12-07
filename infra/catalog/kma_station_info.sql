-- 기상청 지상관측 지점정보(AWS 전국, 108 서울·110 김포공항 포함). 그달 1일 09:00(KST) 기준 지점 목록. 위경도로 대여소와 가장 가까운 지점을 잇는다
-- 원본 확인용 테이블: 모든 컬럼을 string으로 둔다(형 변환은 정제 단계). inf = AWS(2026-12-07부터 SFC=ASOS는 받지 않고 기존 적재분에서도 뺐다. 서울의 SFC 지점 108은 AWS에도 있다), tm = 기준 시각 YYYYMMDDHHmm(그달 1일 0900, 정제 명세의 loc_snapshot_tm).
CREATE EXTERNAL TABLE `kma_station_info` (
  `stn_id` string,
  `lon` string,
  `lat` string,
  `stn_sp` string,
  `ht` string,
  `ht_pa` string,
  `ht_ta` string,
  `ht_wd` string,
  `ht_rn` string,
  `lau` string,
  `stn` string,
  `stn_ko` string,
  `stn_en` string,
  `fct_id` string,
  `law_id` string,
  `basin` string,
  `law_addr` string,
  `inf` string,
  `tm` string
)
COMMENT '기상청 지상관측 지점정보(AWS), 월별'
PARTITIONED BY (`ym` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/kma_station_info/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.ym.type'='date', 'projection.ym.format'='yyyy-MM', 'projection.ym.range'='2010-01,NOW', 'projection.ym.interval'='1', 'projection.ym.interval.unit'='MONTHS')
