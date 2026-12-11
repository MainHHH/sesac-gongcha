-- dong_info 행정동 기준: 행정동 1곳 = 1행. 경계 파일({{boundary_year}}년)의 코드·이름.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`dong_info` (
  `dong_code` string,
  `dong_name` string,
  `gu_name` string
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`dong_info`
SELECT dong_code, dong_name, gu_name FROM `{{db}}`.`dong_geom`

-- @validate
SELECT IF(n < 400 OR n > 450, fail('dong_info 행 수 이상: ' || CAST(n AS varchar)),
       IF(dup > 0, fail('dong_info PK 중복'),
       IF(gu <> 25, fail('dong_info 자치구 수가 25가 아님: ' || CAST(gu AS varchar)),
       IF(orphan > 0, fail('station_info.dong_code가 dong_info에 없음'), 'ok'))))
FROM (
  SELECT count(*) AS n, count(*) - count(DISTINCT dong_code) AS dup, count(DISTINCT gu_name) AS gu,
    (SELECT count(*) FROM `{{db}}`.`station_info` s
      WHERE NOT EXISTS (SELECT 1 FROM `{{db}}`.`dong_info` d WHERE d.dong_code = s.dong_code)) AS orphan
  FROM `{{db}}`.`dong_info`
)
