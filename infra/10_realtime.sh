#!/bin/bash
# 실시간 수집 (기획안 4장). 여러 번 실행해도 안전하다: 코드를 다시 올리고 일정을 맞춘다.
#   Lambda gongcha-dev-live-collector  (src/lambda/live_collector + src/common)
#   Scheduler 그룹 gongcha-dev, 일정 2개:
#     gongcha-dev-station_live-5min     5분마다 (따릉이 실시간 대여소)
#     gongcha-dev-kma_aws_minute-5min   5분마다 (기상청 AWS 매분자료, 서울 28개 지점. 시크릿에 kma_apihub 키가 있어야 한다)
#   city_data(5분), weather_grid(매시)는 2026-12-02 수집에서 빠졌다. 남아 있으면 일정을 지운다(자료는 S3에 남긴다).
#   경보를 먼저 지운 뒤(09_alerts.sh) 실행한다. 순서가 바뀌면 "기록 없음" 경보가 울린다.
# 앞 단계: 02_iam_roles.sh lambda-collector scheduler
# 일정만 멈추려면: SCHEDULE_STATE=DISABLED bash infra/10_realtime.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

FUNCTION="${PREFIX}-live-collector"
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${PREFIX}-lambda-collector-role"
SCHEDULER_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${PREFIX}-scheduler-role"
GROUP="${PREFIX}"
STATE="${SCHEDULE_STATE:-ENABLED}"

# 1) 배포 묶음: handler.py + gongcha_openapi.py
WORK="$(mktemp -d)"
cp "$REPO/src/lambda/live_collector/handler.py" "$REPO/src/common/gongcha_openapi.py" "$WORK/"
(cd "$WORK" && zip -q -X package.zip handler.py gongcha_openapi.py)
ENVIRONMENT="Variables={RAW_BUCKET=$BUCKET_RAW,SECRET_ID=gongcha/$ENV/source-api-keys}"

# 2) 함수 만들기 또는 고치기
if aws lambda get-function --function-name "$FUNCTION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FUNCTION" --zip-file "fileb://$WORK/package.zip" >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION"
  aws lambda update-function-configuration --function-name "$FUNCTION" --role "$ROLE_ARN" \
    --runtime python3.12 --handler handler.handler --timeout 120 --memory-size 256 --environment "$ENVIRONMENT" >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION"
  log "함수 코드와 설정을 고쳤습니다: $FUNCTION"
else
  aws lambda create-function --function-name "$FUNCTION" --role "$ROLE_ARN" --runtime python3.12 \
    --handler handler.handler --timeout 120 --memory-size 256 --environment "$ENVIRONMENT" \
    --zip-file "fileb://$WORK/package.zip" --description "Gongcha realtime collector" \
    --tags "$(map_tags realtime 홍현기 | tr -d '{}' | sed 's/":"/=/g; s/"//g')" >/dev/null
  aws lambda wait function-active-v2 --function-name "$FUNCTION"
  log "함수를 만들었습니다: $FUNCTION"
fi
# 비동기 호출 재시도 없음: 실패한 회차는 결측으로 남긴다(늦게 다시 받으면 다른 회차와 섞인다).
aws lambda put-function-event-invoke-config --function-name "$FUNCTION" \
  --maximum-retry-attempts 0 --maximum-event-age-in-seconds 240 >/dev/null
FUNCTION_ARN=$(aws lambda get-function --function-name "$FUNCTION" --query Configuration.FunctionArn --output text)

# 3) 일정 그룹과 일정
aws scheduler get-schedule-group --name "$GROUP" >/dev/null 2>&1 || {
  aws scheduler create-schedule-group --name "$GROUP" --tags "$(iam_tags realtime 홍현기)" >/dev/null
  log "일정 그룹을 만들었습니다: $GROUP"
}
ensure_schedule() {   # 원천, 일정 표현식
  local source=$1 expression=$2 name="${PREFIX}-$1-$3"
  local target
  target=$(printf '{"Arn":"%s","RoleArn":"%s","Input":"{\\"source\\":\\"%s\\",\\"scheduled_time\\":\\"<aws.scheduler.scheduled-time>\\"}","RetryPolicy":{"MaximumRetryAttempts":0,"MaximumEventAgeInSeconds":240}}' \
    "$FUNCTION_ARN" "$SCHEDULER_ROLE_ARN" "$source")
  local args=(--name "$name" --group-name "$GROUP" --schedule-expression "$expression"
              --schedule-expression-timezone Asia/Seoul --flexible-time-window Mode=OFF
              --target "$target" --state "$STATE" --description "Gongcha realtime $source")
  if aws scheduler get-schedule --name "$name" --group-name "$GROUP" >/dev/null 2>&1; then
    aws scheduler update-schedule "${args[@]}" >/dev/null
  else
    aws scheduler create-schedule "${args[@]}" >/dev/null
  fi
  log "일정 $STATE: $name ($expression)"
}
ensure_schedule station_live "cron(0/5 * * * ? *)" 5min
ensure_schedule kma_aws_minute "cron(0/5 * * * ? *)" 5min
for retired in "${PREFIX}-city_data-5min" "${PREFIX}-weather_grid-hourly"; do
  if aws scheduler get-schedule --name "$retired" --group-name "$GROUP" >/dev/null 2>&1; then
    aws scheduler delete-schedule --name "$retired" --group-name "$GROUP"
    log "일정 삭제(수집 제외): $retired"
  fi
done

# 4) 로그 보존 14일 (권한이 없으면 경고만)
GROUP_LOG="/aws/lambda/$FUNCTION"
aws logs create-log-group --log-group-name "$GROUP_LOG" 2>/dev/null || true
aws logs put-retention-policy --log-group-name "$GROUP_LOG" --retention-in-days 14 2>/dev/null \
  && log "로그 보존 14일: $GROUP_LOG" || log "경고: 로그 보존 기간을 설정하지 못했습니다: $GROUP_LOG"
