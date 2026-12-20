-- 폐쇄 검토 대여소 (SPICE, 매일 05:00 새로고침): 대여소마다 자기 자신과 500m 안 이웃 대여소의 월별 지표.
-- 폐쇄 후보·선택한 대여소·대안은 웹이 /api/closure(closure_base.sql)로 정해 Quick 매개변수로 넘긴다
-- (clsStation = 선택한 대여소, clsAlts = 대안 목록, clsZeroMed = 0대 시간 비율 전체 중앙값).
-- 고른 기간(clsFrom~clsTo)과 반경(clsRadius 300·500)은 Quick 계산 필드가 고른다 (build_dashboard.py의 closure 계산 필드).
-- 줄 = (station_id, 그 대여소 자신이나 500m 안 이웃 nb_id) × nb_id의 달.
-- 이웃마다 달이 없는 줄(ym_n NULL)을 하나 더 둔다. 고른 기간에 운영하지 않은 대안도 대안 표에 '–'로 남게 하려는 것이다.
-- 반경 안 재고·대여(alt300_·alt500_)는 자기 자신 줄(is_self = 1)에만 넣는다. 대안 줄에서는 쓰지 않는다.
WITH pair AS (
  SELECT station_id, station_id AS nb_id, 0.0 AS dist_m FROM gongcha_dev_mart.station_info
  UNION ALL
  SELECT station_id, neighbor_station_id, distance_m FROM gongcha_dev_mart.station_neighbor WHERE distance_m <= 500
),
mon AS (
  SELECT station_id, month_start, operating_days, rent_count, return_count, stock_obs_hours, zero_hours, bikes_sum,
    alt300_obs_hours, alt300_bikes_total_sum, alt300_rent_in_obs, alt300_rent_le0, alt300_rent_le2, alt300_rent_le5,
    alt500_obs_hours, alt500_bikes_total_sum, alt500_rent_in_obs, alt500_rent_le0, alt500_rent_le2, alt500_rent_le5
  FROM gongcha_dev_mart.station_month
  UNION ALL
  SELECT station_id, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
    NULL, NULL, NULL, NULL, NULL, NULL
  FROM gongcha_dev_mart.station_info
)
SELECT p.station_id, p.nb_id,
  CAST(p.nb_id = p.station_id AS integer) AS is_self,
  n.station_name || ' (' || coalesce(d.dong_name, '') || ')' AS nb_label,
  n.rack_count AS nb_rack,
  p.dist_m,
  round(p.dist_m * 1.3 / 67) AS walk_min,
  CAST(date_format(m.month_start, '%Y%m') AS integer) AS ym_n,
  m.operating_days AS od, m.rent_count AS rc, m.return_count AS tc,
  m.stock_obs_hours AS soh, m.zero_hours AS zh, m.bikes_sum AS bs,
  IF(p.nb_id = p.station_id, m.alt300_obs_hours) AS a3_obs,
  IF(p.nb_id = p.station_id, m.alt300_bikes_total_sum) AS a3_bikes,
  IF(p.nb_id = p.station_id, m.alt300_rent_in_obs) AS a3_rent,
  IF(p.nb_id = p.station_id, m.alt300_rent_le0) AS a3_le0,
  IF(p.nb_id = p.station_id, m.alt300_rent_le2) AS a3_le2,
  IF(p.nb_id = p.station_id, m.alt300_rent_le5) AS a3_le5,
  IF(p.nb_id = p.station_id, m.alt500_obs_hours) AS a5_obs,
  IF(p.nb_id = p.station_id, m.alt500_bikes_total_sum) AS a5_bikes,
  IF(p.nb_id = p.station_id, m.alt500_rent_in_obs) AS a5_rent,
  IF(p.nb_id = p.station_id, m.alt500_rent_le0) AS a5_le0,
  IF(p.nb_id = p.station_id, m.alt500_rent_le2) AS a5_le2,
  IF(p.nb_id = p.station_id, m.alt500_rent_le5) AS a5_le5
FROM pair p
JOIN gongcha_dev_mart.station_info n ON n.station_id = p.nb_id
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = n.dong_code
JOIN mon m ON m.station_id = p.nb_id
