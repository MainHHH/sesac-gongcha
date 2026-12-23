#!/bin/bash
# 배치 조율 (기획안 4장): MWAA Serverless 워크플로 2개. 여러 번 실행해도 안전하다.
#   gongcha-dev-batch-daily      매일 03:00 KST  rent, stock_hourly, station (kbo_games는 2026-12-09~12-10 수집 후 제외)
#   gongcha-dev-batch-monthly    매월 7일 01:00 KST  bus_monthly, metro_monthly, metro_station_master, bus_stop_locations,
#                                kma_station_info (기상청 지점정보, 실행 전날 기준 목록), kma_aws_daily (기상청 월보, 약 3개월 늦게 발간되어 최근 4개월을 본다)
#   (gongcha-dev-batch-quarterly는 2026-12-10 직장인구 수집 중단으로 정의와 워크플로를 지웠다.)
# 배포할 YAML 파일을 인자로 준다. 예: ./08_mwaa_workflows.sh ../src/workflows/gongcha-dev-batch-alert-test.yaml
#   인자 없이 실행하면 멈춘다(2026-12-14). 예전에는 전부 배포했는데, 그러면 아래처럼 배포된 실버·골드 태스크가 지워진다.
#   배포된 정의가 silver-auto/에서 온 워크플로는 덮어쓰지 않고 멈춘다. 정말 저장소 정의로 덮으려면 OVERWRITE_DEPLOYED=1.
# 주의(2026-12-09): 배포된 daily·monthly는 이 저장소의 수집 태스크에 silver 작업자가 실버 태스크를 더한 정의다
#   (ops workflows/silver-auto/*.yaml). 이 스크립트로 daily·monthly를 배포하면 실버 태스크가 빠진다. 수집 태스크를 바꿀 때는
#   배포된 정의(aws mwaa-serverless get-workflow)에 같은 변경을 더해 silver-auto에 새 파일로 올리고 update-workflow 한다.
#   2026-12-11부터 배포된 daily 끝에 골드 태스크 build_mart가 있다(11_mart_job.sh가 붙임). daily를 다시 배포해 빠지면
#   11_mart_job.sh를 다시 실행한다.
# 정의는 src/workflows/*.yaml (Python DAG를 AWS dag-converter로 변환·검증한 YAML). 일정은 YAML의 schedule(UTC cron)이다.
# timedelta의 seconds는 정수로 둔다. dag-converter는 300.0처럼 소수로 내보내는데, 그러면 "For input string: 3600.0"으로 등록이 거부된다.
# 이미 있는 워크플로를 고치면 MWAA Serverless가 새 버전을 만들고 이전 버전의 일정을 끈다.
# 앞 단계: 02_iam_roles.sh mwaa, 07_glue_jobs.sh
# TRIGGER_MODE 환경 변수를 주면 그 값으로 실행 방식을 정한다(값의 형식은 첫 생성 결과로 확인).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${PREFIX}-mwaa-role"
LOG_GROUP="/aws/mwaa-serverless/${PREFIX}"
aws logs create-log-group --log-group-name "$LOG_GROUP" 2>/dev/null || true
aws logs put-retention-policy --log-group-name "$LOG_GROUP" --retention-in-days 14 2>/dev/null \
  || log "경고: 로그 보존 기간을 설정하지 못했습니다: $LOG_GROUP"

[ $# -gt 0 ] || { log "배포할 YAML 파일을 인자로 주세요 (src/workflows/*.yaml). 머리말 주의 참고"; exit 1; }
for file in "$@"; do
  [ -f "$file" ] || { log "파일이 없습니다: $file"; exit 1; }
  name="$(basename "$file" .yaml)"
  arn=$(aws mwaa-serverless list-workflows --query "Workflows[?Name=='$name'].WorkflowArn | [0]" --output text 2>/dev/null || echo None)
  if [ -n "$arn" ] && [ "$arn" != "None" ] && [ "${OVERWRITE_DEPLOYED:-}" != "1" ]; then
    deployed=$(aws mwaa-serverless get-workflow --workflow-arn "$arn" --query DefinitionS3Location.ObjectKey --output text)
    case "$deployed" in
      workflows/silver-auto/*) log "멈춤: $name 배포 정의($deployed)에 실버·골드 태스크가 있어 덮어쓰지 않습니다"; exit 1 ;;
    esac
  fi
  key="workflows/$name.yaml"
  aws s3 cp "$file" "s3://$BUCKET_OPS/$key" --only-show-errors
  version=$(aws s3api head-object --bucket "$BUCKET_OPS" --key "$key" --query VersionId --output text)
  location="Bucket=$BUCKET_OPS,ObjectKey=$key,VersionId=$version"
  extra=()
  [ -n "${TRIGGER_MODE:-}" ] && extra+=(--trigger-mode "$TRIGGER_MODE")
  if [ -n "$arn" ] && [ "$arn" != "None" ]; then
    aws mwaa-serverless update-workflow --workflow-arn "$arn" --definition-s3-location "$location" \
      --role-arn "$ROLE_ARN" --logging-configuration "LogGroupName=$LOG_GROUP" ${extra[@]+"${extra[@]}"} >/dev/null
    log "워크플로 새 버전: $name"
  else
    arn=$(aws mwaa-serverless create-workflow --name "$name" --definition-s3-location "$location" \
      --role-arn "$ROLE_ARN" --logging-configuration "LogGroupName=$LOG_GROUP" \
      --description "Gongcha periodic collection" --tags "$(map_tags batch 조우현)" ${extra[@]+"${extra[@]}"} \
      --query WorkflowArn --output text)
    log "워크플로를 만들었습니다: $name"
  fi
  aws mwaa-serverless get-workflow --workflow-arn "$arn" \
    --query '{name:Name,status:WorkflowStatus,trigger:TriggerMode,version:WorkflowVersion}' --output json
done
