-- mart_build_log 마트 생성 기록: 테이블 × 실행 × 원천. 다른 표와 달리 다시 만들지 않고 실행마다 덧붙인다.
-- 화면은 테이블별 최신 published 행의 data_to를 머리의 '○○까지'로 쓴다. 실행기가 행을 넣는다.

-- @ddl
CREATE EXTERNAL TABLE IF NOT EXISTS `{{db}}`.`mart_build_log` (
  `table_name` string,
  `run_id` string,
  `source` string,
  `built_at` timestamp,
  `data_from` date,
  `data_to` date,
  `row_count` bigint,
  `status` string
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')
