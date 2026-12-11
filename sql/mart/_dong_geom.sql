-- (보조, 후보 영역에만) 행정동 경계. 원본 경계 파일(SGIS, UTM-K 좌표, 연도별 GeoJSON 한 줄)을 바로 읽는다.
-- 행정동 경계는 실버를 거치지 않고 골드가 바로 읽는다(팀 결정). 좌표는 UTM-K(EPSG:5179) 그대로 WKT로 둔다.

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`src_dong_boundaries` (`doc` string)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\001' LINES TERMINATED BY '\n'
STORED AS TEXTFILE
LOCATION 's3://{{raw_bucket}}/raw/batch/dong_boundaries/year={{boundary_year}}/'

-- @ddl
CREATE EXTERNAL TABLE `{{db}}`.`dong_geom` (
  `dong_code` string,
  `dong_name` string,
  `gu_name` string,
  `wkt` string
)
STORED AS PARQUET
LOCATION '{{location}}'
TBLPROPERTIES ('parquet.compression' = 'SNAPPY')

-- @build
INSERT INTO `{{db}}`.`dong_geom`
SELECT
  json_extract_scalar(f, '$.properties.adm_cd') AS dong_code,
  array_join(slice(split(json_extract_scalar(f, '$.properties.adm_nm'), ' '), 3, 10), ' ') AS dong_name,
  element_at(split(json_extract_scalar(f, '$.properties.adm_nm'), ' '), 2) AS gu_name,
  ST_AsText(to_geometry(from_geojson_geometry(json_format(json_extract(f, '$.geometry'))))) AS wkt
FROM `{{db}}`.`src_dong_boundaries`
CROSS JOIN UNNEST(CAST(json_extract(doc, '$.features') AS array(json))) AS t(f)

-- @validate
SELECT IF(n < 400 OR n > 450, fail('dong_geom 행 수 이상: ' || CAST(n AS varchar)),
       IF(dup > 0, fail('dong_geom 코드 중복'),
       IF(bad > 0, fail('dong_geom 이름·도형 빈 값'), 'ok')))
FROM (
  SELECT count(*) AS n, count(*) - count(DISTINCT dong_code) AS dup,
    count_if(dong_name IS NULL OR dong_name = '' OR gu_name IS NULL OR wkt IS NULL) AS bad
  FROM `{{db}}`.`dong_geom`
)
