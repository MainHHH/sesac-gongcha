-- 폐쇄 검토: 지금 운영 대여소마다 고른 기간 지표, 폐쇄 후보 여부, 선택한 대여소와 그 대안 (Athena 직접 조회, Quick 데이터 세트 매개변수)
-- @include closure_base.sql
,
-- 선택한 후보의 대안: closure_base.sql의 nb와 같은 규칙 (반경 안, 이용이 적은 곳 제외). 그래서 대안에는 폐쇄 후보가 없다
sel AS (
  SELECT n.neighbor_station_id AS station_id, n.distance_m
  FROM gongcha_dev_mart.station_neighbor n CROSS JOIN pick p
  LEFT JOIN r x ON x.station_id = n.neighbor_station_id
  WHERE n.station_id = p.sid AND n.distance_m <= <<$pRadius>> AND NOT coalesce(x.low, false)
)
-- 지금 운영 대여소 전부를 낸다. 고른 기간에 운영하지 않은 곳은 지표가 NULL(대안 목록의 '–')
SELECT si.station_id, si.station_name, d.gu_name, d.dong_name,
  si.station_name || ' (' || coalesce(d.dong_name, '') || ')' AS station_label,
  si.station_name || ' (' || coalesce(d.gu_name || ' ', '') || coalesce(d.dong_name, '') || ')' AS station_label_gu,
  si.lat, si.lon, si.rack_count,
  IF(si.open_date < date '2023-08-01', '2023-07 이전', date_format(si.open_date, '%Y-%m-%d')) AS open_label,
  date_format(g.m_from, '%Y-%m') AS period_from, date_format(g.m_to, '%Y-%m') AS period_to,
  date_format(g.m_from, '%Y-%m') || ' ~ ' || date_format(g.m_to, '%Y-%m') AS period_label,
  r.od AS operating_days, r.use_day,
  CAST(r.rc AS double) / r.od AS rent_day, CAST(r.tc AS double) / r.od AS return_day,
  r.low_pct, r.zero_pct, r.zero_pct_median,
  IF(r.soh > 0, CAST(r.bs AS double) / r.soh, NULL) AS bikes_avg,
  IF(r.soh > 0 AND r.od > 0, 100.0 * r.soh / (r.od * 24), NULL) AS obs_pct,
  IF(r.a_obs > 0, CAST(r.a_bikes AS double) / r.a_obs, NULL) AS alt_bikes_avg,
  r.a_rent AS alt_rent_in_obs,
  IF(r.a_rent > 0, 100.0 * r.a_le0 / r.a_rent, NULL) AS alt_le0_pct,
  IF(r.a_rent > 0, 100.0 * r.a_le2 / r.a_rent, NULL) AS alt_le2_pct,
  IF(r.a_rent > 0, 100.0 * r.a_le5 / r.a_rent, NULL) AS alt_le5_pct,
  r.alt_count, r.alt_min_m, an.station_name AS alt_near_name,
  round(r.alt_min_m * 1.3 / 67) AS alt_walk_min,
  CAST(coalesce(r.cand, false) AS integer) AS is_candidate,
  r.cand_rank, r.cand_count, r.pct_use_max,
  CAST(coalesce(si.station_id = p.sid, false) AS integer) AS is_selected,
  CAST(sel.station_id IS NOT NULL AS integer) AS is_alt,
  sel.distance_m AS sel_dist_m,
  round(sel.distance_m * 1.3 / 67) AS sel_walk_min,
  -- 지도 색: 폐쇄 후보와 대안은 겹치지 않는다 (closure_base.sql 머리말)
  CASE WHEN si.station_id = p.sid THEN '선택한 후보'
       WHEN sel.station_id IS NOT NULL THEN '대안 대여소 (선택한 후보)'
       WHEN r.cand THEN '폐쇄 후보' END AS map_role
FROM gongcha_dev_mart.station_info si
LEFT JOIN r ON r.station_id = si.station_id
LEFT JOIN gongcha_dev_mart.dong_info d ON d.dong_code = si.dong_code
LEFT JOIN gongcha_dev_mart.station_info an ON an.station_id = r.alt_near_id
LEFT JOIN sel ON sel.station_id = si.station_id
CROSS JOIN rng g
CROSS JOIN pick p
