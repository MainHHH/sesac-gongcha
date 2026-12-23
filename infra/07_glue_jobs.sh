#!/bin/bash
# Glue 작업 (이름 규칙 6장). 여러 번 실행해도 안전하다: 스크립트를 다시 올리고 작업 설정을 맞춘다.
#   gongcha-dev-collect : 주기 수집 (Python Shell 3.9). 원천과 기간은 실행할 때 인자로 준다.
# 앞 단계: 01_s3.sh(ops 버킷), 02_iam_roles.sh(gongcha-dev-glue-collect-role)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

JOB="${PREFIX}-collect"
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${PREFIX}-glue-collect-role"
SCRIPT="s3://$BUCKET_OPS/glue-scripts/collect/collect.py"
COMMON="s3://$BUCKET_OPS/glue-scripts/common/gongcha_openapi.py"
STATE_URI="s3://$BUCKET_OPS/state/last_published.json"

# 1) 스크립트 올리기
aws s3 cp "$REPO/src/glue/collect/collect.py" "$SCRIPT" --only-show-errors
aws s3 cp "$REPO/src/common/gongcha_openapi.py" "$COMMON" --only-show-errors
log "스크립트 업로드: $SCRIPT, $COMMON"

# 2) 재처리 기준 상태: 없을 때만 초기값을 둔다. 초기값은 최초 적재의 마지막 날짜다.
#    2026-12-14부터 골드 작업(build_mart.py --state-uri)이 게시에 성공할 때마다 이 파일을 덮어쓰고, 일 단위 원천은 이 날짜를 재처리 기준으로 쓴다.
if ! aws s3api head-object --bucket "$BUCKET_OPS" --key state/last_published.json >/dev/null 2>&1; then
  printf '{"last_published_date": "%s", "note": "seed: last date of the initial load"}\n' "${SEED_DATE:-2026-11-25}" \
    | aws s3 cp - "$STATE_URI" --only-show-errors
  log "상태 초기값 기록: $STATE_URI (${SEED_DATE:-2026-11-25})"
fi

# 3) 작업 만들기 또는 고치기
DEFAULT_ARGS=$(printf '{"--raw_bucket":"%s","--secret_id":"gongcha/%s/source-api-keys","--state_uri":"%s","--extra-py-files":"%s"}' \
  "$BUCKET_RAW" "$ENV" "$STATE_URI" "$COMMON")
COMMAND=$(printf '{"Name":"pythonshell","ScriptLocation":"%s","PythonVersion":"3.9"}' "$SCRIPT")
if aws glue get-job --job-name "$JOB" >/dev/null 2>&1; then
  aws glue update-job --job-name "$JOB" --job-update "$(printf '{"Role":"%s","Command":%s,"DefaultArguments":%s,"MaxCapacity":0.0625,"Timeout":60,"MaxRetries":0,"ExecutionProperty":{"MaxConcurrentRuns":6},"Description":"Gongcha periodic batch collection"}' \
    "$ROLE_ARN" "$COMMAND" "$DEFAULT_ARGS")" >/dev/null
  log "작업 설정을 다시 맞췄습니다: $JOB"
else
  aws glue create-job --name "$JOB" --role "$ROLE_ARN" --command "$COMMAND" \
    --default-arguments "$DEFAULT_ARGS" --max-capacity 0.0625 --timeout 60 --max-retries 0 \
    --execution-property MaxConcurrentRuns=6 --description "Gongcha periodic batch collection" \
    --tags "$(map_tags batch 조우현)" >/dev/null
  log "작업을 만들었습니다: $JOB"
fi

# 4) 로그 보존 14일 (Glue Python Shell 기본 로그 그룹)
#    권한(logs:CreateLogGroup, logs:PutRetentionPolicy)이 없으면 경고만 남긴다. 로그 그룹은 첫 실행 때 Glue가 만든다.
for group in /aws-glue/python-jobs/output /aws-glue/python-jobs/error; do
  aws logs create-log-group --log-group-name "$group" 2>/dev/null || true
  if aws logs put-retention-policy --log-group-name "$group" --retention-in-days 14 2>/dev/null; then
    log "로그 보존 14일: $group"
  else
    log "경고: 로그 보존 기간을 설정하지 못했습니다(권한 또는 그룹 없음): $group"
  fi
done
