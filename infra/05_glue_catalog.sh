#!/bin/bash
# 원본 확인용 Glue 데이터베이스 gongcha_dev_raw와 테이블(catalog/<테이블>.sql). 여러 번 실행해도 안전하다.
#   테이블은 지울 때 메타데이터만 지워지는 외부 테이블이다. 정의를 바꾸면 지우고 다시 만든다.
#   파티션은 projection으로 계산하므로 새로 수집된 파티션을 등록할 필요가 없다(MSCK REPAIR 불필요).
#   일부 테이블만: bash 05_glue_catalog.sh rent stock_hourly
#   행정동 경계(dong_boundaries)는 연도별 GeoJSON 한 덩어리라 JSON 줄 단위 테이블로 읽을 수 없어 뺐다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

DB="${PROJECT}_${ENV}_raw"
if aws glue get-database --name "$DB" >/dev/null 2>&1; then
  log "데이터베이스 있음: $DB"
else
  aws glue create-database --database-input "{\"Name\":\"$DB\",\"Description\":\"Gongcha raw source tables: JSON lines, string columns\"}" \
    --tags "$(map_tags catalog 조우현)"
  log "데이터베이스 생성: $DB"
fi

SELECTED="$*"
for f in "$HERE"/catalog/*.sql; do
  table=$(basename "$f" .sql)
  [ -z "$SELECTED" ] || [[ " $SELECTED " == *" $table "* ]] || continue
  athena_sql "DROP TABLE IF EXISTS \`$table\`" "$DB" >/dev/null
  athena_sql "$(render "$f")" "$DB" >/dev/null
  log "테이블: $DB.$table"
done
