#!/bin/bash
# raw_row_counts.sql을 테이블마다 실행해 결과를 표로 보여 준다. 실패한 대조가 있으면 1로 끝난다.
#   rent는 22GB라 쿼리 스캔 한도(10GB)를 넘으므로 기본 범위를 2025년으로 둔다: RENT_FROM, RENT_TO로 바꾼다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
INFRA="$HERE/../../infra"
source "$INFRA/env.sh" >/dev/null
source "$INFRA/lib.sh"
DB="${PROJECT}_${ENV}_raw"
spec() {   # 테이블 -> "파티션열 시작 끝"
  case "$1" in
    rent) echo "dt ${RENT_FROM:-2025-01-01} ${RENT_TO:-2025-12-31}" ;;
    stock_hourly) echo "dt 0000 9999" ;;
    asos|bus_monthly|metro_monthly|living_population) echo "ym 0000 9999" ;;
    *) echo "snapshot 0000 9999" ;;
  esac
}
TABLES="${*:-rent stock_hourly asos bus_monthly metro_monthly living_population station bus_stop_locations metro_station_master culture_events work resident dong_code_history dong_code_links}"
bad=0
printf '%-22s %8s %14s %14s %6s %6s %8s\n' table parts status_rows athena_rows diff unrec scanned
for t in $TABLES; do
  read -r key from to <<<"$(spec "$t")"
  sql=$(sed -e "s/__TABLE__/$t/g" -e "s/__KEY__/$key/g" -e "s/__FROM__/$from/g" -e "s/__TO__/$to/g" "$HERE/raw_row_counts.sql")
  if ! id=$(athena_sql "$sql" "$DB"); then echo "$t 실패"; bad=1; continue; fi
  row=$(aws athena get-query-results --query-execution-id "$id" --query 'ResultSet.Rows[1].Data[].VarCharValue' --output text)
  gb=$(aws athena get-query-execution --query-execution-id "$id" --query 'QueryExecution.Statistics.DataScannedInBytes' --output text)
  read -r _ parts srows arows diff unrec <<<"$row"
  printf '%-22s %8s %14s %14s %6s %6s %7.2fG\n' "$t" "$parts" "$srows" "$arows" "$diff" "$unrec" "$(echo "$gb/1073741824" | bc -l)"
  [ "$diff" = 0 ] && [ "$unrec" = 0 ] || bad=1
done
exit $bad
