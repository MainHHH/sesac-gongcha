#!/bin/bash
# 공통 함수. env.sh 다음에 불러온다: source "$HERE/lib.sh"

log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

# 공통 태그 (이름 규칙 8장). 인자: component owner
# s3api put-bucket-tagging 형식
s3_tagset() {
  printf '{"TagSet":[{"Key":"project","Value":"%s"},{"Key":"env","Value":"%s"},{"Key":"component","Value":"%s"},{"Key":"owner","Value":"%s"},{"Key":"managed-by","Value":"%s"}]}' \
    "$TAG_PROJECT" "$TAG_ENV" "$1" "$2" "$TAG_MANAGED_BY"
}
# iam create-role --tags 형식
iam_tags() {
  printf '[{"Key":"project","Value":"%s"},{"Key":"env","Value":"%s"},{"Key":"component","Value":"%s"},{"Key":"owner","Value":"%s"},{"Key":"managed-by","Value":"%s"}]' \
    "$TAG_PROJECT" "$TAG_ENV" "$1" "$2" "$TAG_MANAGED_BY"
}
# glue/logs 형식 (key=value 객체)
map_tags() {
  printf '{"project":"%s","env":"%s","component":"%s","owner":"%s","managed-by":"%s"}' \
    "$TAG_PROJECT" "$TAG_ENV" "$1" "$2" "$TAG_MANAGED_BY"
}

# 정책 JSON의 자리표시자를 실제 값으로 바꿔 출력한다.
render() {
  sed -e "s/__ACCOUNT_ID__/$ACCOUNT_ID/g" -e "s/__REGION__/$REGION/g" \
      -e "s/__BUCKET_RAW__/$BUCKET_RAW/g" -e "s/__BUCKET_OPS__/$BUCKET_OPS/g" \
      -e "s/__BUCKET_ANALYTICS__/$BUCKET_ANALYTICS/g" -e "s/__BUCKET_MAP__/$BUCKET_MAP/g" -e "s/__BUCKET_WEB__/$BUCKET_WEB/g" "$1"
}

bucket_exists() { aws s3api head-bucket --bucket "$1" >/dev/null 2>&1; }

# Athena 쿼리를 실행하고 끝날 때까지 기다린다. 성공하면 쿼리 ID를 출력하고, 실패하면 이유를 출력하고 1을 돌려준다.
# 인자: SQL [데이터베이스]. 작업 그룹은 ATHENA_WORKGROUP(기본 gongcha-dev가 없으면 primary).
athena_sql() {
  local wg="${ATHENA_WORKGROUP:-}" id state
  local ctx=()
  [ -n "${2:-}" ] && ctx=(--query-execution-context "Database=$2")
  if [ -z "$wg" ]; then
    wg=primary
    aws athena get-work-group --work-group "${PREFIX}" >/dev/null 2>&1 && wg="${PREFIX}"
  fi
  id=$(aws athena start-query-execution --work-group "$wg" --query-string "$1" \
        "${ctx[@]}" \
        --result-configuration "OutputLocation=s3://${BUCKET_OPS}/athena-results/" \
        --query QueryExecutionId --output text) || return 1
  while :; do
    state=$(aws athena get-query-execution --query-execution-id "$id" --query QueryExecution.Status.State --output text)
    case "$state" in
      SUCCEEDED) echo "$id"; return 0 ;;
      FAILED|CANCELLED)
        aws athena get-query-execution --query-execution-id "$id" \
          --query QueryExecution.Status.StateChangeReason --output text >&2
        return 1 ;;
    esac
    sleep 1
  done
}
