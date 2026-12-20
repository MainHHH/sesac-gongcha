-- 폐쇄 검토 후보: 고른 기간의 대여소별 지표, 폐쇄 후보 여부와 순위 (조회 Lambda의 /api/closure가 쓴다).
-- Quick 데이터 세트(closure_station.sql·closure_sel.sql)는 12-21부터 SPICE라 이 파일을 쓰지 않는다. 웹이 이 결과로 정한 선택한 대여소·대안을 Quick에 넘긴다.
-- 폐쇄 후보 = 이용이 적은 곳(하위 %·0대 시간 비율 조건) 중 반경 안에 대안이 1곳 이상인 곳.
-- 대안 = 반경 안의 지금 운영 대여소 중 이용이 적은 곳이 아닌 곳. 그래서 폐쇄 후보와 대안은 겹치지 않는다 (12-17 사용자 결정).
-- 매개변수: pPeriod('최근 3개월'·'최근 12개월'·'직접 고름'), pFrom·pTo('YYYY-MM', 직접 고름일 때만), pPct(하위 %), pZeroMax(0대 시간 비율 % 이하),
--           pRadius(300·500), pStation(순위 줄에서 고른 대여소, 기본 '1위')
WITH bounds AS (SELECT max(month_start) AS last_m FROM gongcha_dev_mart.station_month),
rng AS (
  SELECT
    CASE <<$pPeriod>> WHEN '최근 3개월' THEN date_add('month', -2, last_m)
                      WHEN '최근 12개월' THEN date_add('month', -11, last_m)
                      ELSE date(<<$pFrom>> || '-01') END AS m_from,
    CASE WHEN <<$pPeriod>> IN ('최근 3개월', '최근 12개월') THEN last_m ELSE date(<<$pTo>> || '-01') END AS m_to
  FROM bounds
),
agg AS (
  SELECT sm.station_id,
    sum(sm.operating_days) AS od, sum(sm.rent_count) AS rc, sum(sm.return_count) AS tc,
    sum(sm.stock_obs_hours) AS soh, sum(sm.zero_hours) AS zh, sum(sm.bikes_sum) AS bs,
    sum(IF(<<$pRadius>> = 300, sm.alt300_obs_hours, sm.alt500_obs_hours)) AS a_obs,
    sum(IF(<<$pRadius>> = 300, sm.alt300_bikes_total_sum, sm.alt500_bikes_total_sum)) AS a_bikes,
    sum(IF(<<$pRadius>> = 300, sm.alt300_rent_in_obs, sm.alt500_rent_in_obs)) AS a_rent,
    sum(IF(<<$pRadius>> = 300, sm.alt300_rent_le0, sm.alt500_rent_le0)) AS a_le0,
    sum(IF(<<$pRadius>> = 300, sm.alt300_rent_le2, sm.alt500_rent_le2)) AS a_le2,
    sum(IF(<<$pRadius>> = 300, sm.alt300_rent_le5, sm.alt500_rent_le5)) AS a_le5
  FROM gongcha_dev_mart.station_month sm CROSS JOIN rng
  WHERE sm.month_start BETWEEN rng.m_from AND rng.m_to
  GROUP BY sm.station_id
  HAVING sum(sm.operating_days) > 0
),
m AS (
  SELECT a.*,
    CAST(a.rc + a.tc AS double) / a.od AS use_day,
    IF(a.soh > 0, 100.0 * a.zh / a.soh, NULL) AS zero_pct,
    100.0 * cume_dist() OVER (ORDER BY CAST(a.rc + a.tc AS double) / a.od) AS low_pct
  FROM agg a
),
-- low: 이용이 적은 곳 (폐쇄 후보가 될 수 있는 쪽). 나머지만 대안이 된다
lo AS (
  SELECT m.*, (m.low_pct <= <<$pPct>> AND coalesce(m.zero_pct <= <<$pZeroMax>>, false)) AS low
  FROM m
),
-- 대안: 반경 안의 지금 운영 대여소 중 이용이 적은 곳이 아닌 곳 (고른 기간에 운영하지 않아 지표가 없는 곳도 대안으로 센다)
nb AS (
  SELECT n.station_id, count(*) AS alt_count, min(n.distance_m) AS alt_min_m,
    min_by(n.neighbor_station_id, n.distance_m) AS alt_near_id
  FROM gongcha_dev_mart.station_neighbor n
  LEFT JOIN lo x ON x.station_id = n.neighbor_station_id
  WHERE n.distance_m <= <<$pRadius>> AND NOT coalesce(x.low, false)
  GROUP BY n.station_id
),
c AS (
  SELECT lo.*, coalesce(nb.alt_count, 0) AS alt_count, nb.alt_min_m, nb.alt_near_id,
    (lo.low AND coalesce(nb.alt_count, 0) >= 1) AS cand
  FROM lo LEFT JOIN nb ON nb.station_id = lo.station_id
),
r AS (
  SELECT c.*,
    IF(c.cand, rank() OVER (PARTITION BY c.cand ORDER BY c.use_day, c.station_id)) AS cand_rank,
    count_if(c.cand) OVER () AS cand_count,
    max(IF(c.low_pct <= <<$pPct>>, c.use_day)) OVER () AS pct_use_max,
    approx_percentile(c.zero_pct, 0.5) OVER () AS zero_pct_median
  FROM c
),
-- 선택한 대여소: 고른 값이 지금 조건의 폐쇄 후보면 그 대여소, 아니면 순위 1위 (기본값 '1위', 새로고침·필터 변경으로 후보에서 빠진 경우)
pick AS (
  SELECT coalesce(max(IF(r.station_id = <<$pStation>> AND r.cand, r.station_id)), max(IF(r.cand_rank = 1, r.station_id))) AS sid
  FROM r
)
