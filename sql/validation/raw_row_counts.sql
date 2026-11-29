-- 원본 테이블의 파티션별 행 수가 수집 완료 기록(batch_status.rows)과 같은지 대조한다.
-- 자리표시자: __TABLE__ 테이블(= 원천 키), __KEY__ 파티션 열(dt|ym|snapshot), __FROM__ / __TO__ 파티션 값 범위.
-- 실행: bash sql/validation/run_raw_counts.sh [테이블 ...]
-- 결과 한 줄: 기록된 파티션 수, 기록상 행 수, Athena 행 수, 행 수가 다른 파티션 수, 기록 없이 자료만 있는 파티션 수
WITH counted AS (
  SELECT __KEY__ AS p, count(*) AS n
  FROM __TABLE__
  WHERE __KEY__ BETWEEN '__FROM__' AND '__TO__'
  GROUP BY __KEY__
), recorded AS (
  SELECT "partition" AS p, "rows" AS n
  FROM batch_status
  WHERE src = '__TABLE__' AND "partition" BETWEEN '__FROM__' AND '__TO__'
)
SELECT '__TABLE__' AS tbl,
       count(r.p) AS status_partitions,
       sum(r.n) AS status_rows,
       sum(c.n) AS athena_rows,
       count_if(r.p IS NOT NULL AND coalesce(c.n, 0) <> r.n) AS mismatched,
       count_if(r.p IS NULL) AS unrecorded
FROM recorded r
FULL OUTER JOIN counted c ON r.p = c.p
