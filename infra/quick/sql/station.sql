-- 지금 운영 대여소 기본 정보 + 반경별 지하철역 이름 (재배치 그래프 설명용)
SELECT si.station_id, si.station_name, d.gu_name, d.dong_name, si.rack_count,
  si.nearest_metro_name, si.nearest_metro_m,
  m.names_300 AS metro_names_300, m.names_500 AS metro_names_500, m.names_1000 AS metro_names_1000
FROM gongcha_dev_mart.station_info si
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = si.dong_code
LEFT JOIN (
  SELECT station_id, max(metro_station_names_300) AS names_300, max(metro_station_names_500) AS names_500,
    max(metro_station_names_1000) AS names_1000
  FROM gongcha_dev_mart.station_metro_hour GROUP BY station_id
) m ON m.station_id = si.station_id
