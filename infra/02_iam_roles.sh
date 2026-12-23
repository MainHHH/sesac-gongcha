#!/bin/bash
# 실행 역할 (이름 규칙 5장). 여러 번 실행해도 안전하다: 역할이 있으면 신뢰 정책과 권한 정책만 다시 맞춘다.
# 사람(IAM 사용자·그룹)의 권한은 다루지 않는다. 서비스가 실행할 때 쓰는 역할만 만든다.
#   gongcha-dev-glue-collect-role     : 주기 수집 Glue 작업
#   gongcha-dev-glue-silver-role      : 전처리(실버) Glue Spark 작업. 원본은 읽기만, 쓰기와 삭제는 분석용 버킷의 cleaned/ 안에서만
#   gongcha-dev-glue-etl-role         : 마트(골드) Glue Python Shell 작업 gongcha-dev-etl-mart. Athena로 계산하고, 쓰기와 삭제는
#                                       분석용 버킷의 mart/, candidate/, cleaned/station_base·station_hour/와 지도 버킷 base/ 안에서만
#   gongcha-dev-lambda-collector-role : 실시간 수집 Lambda
#   gongcha-dev-lambda-map-role       : 지도 갱신 Lambda gongcha-dev-map-publisher. 원본 raw/live/의 재고·매분 기상은 읽기만,
#                                       쓰기는 지도 버킷 live/ 안에서만 (기준값 base/는 읽기만)
#   gongcha-dev-lambda-api-role       : 조회 API Lambda gongcha-dev-api. Quick 임베드 주소는 운영자 Reader(gongcha-op-*)와 팀원 Author 5명으로만,
#                                       Athena는 폐쇄 검토에 쓰는 마트 표 세 개만 읽고 결과는 운영 버킷 athena-results/에
#   gongcha-dev-scheduler-role        : EventBridge Scheduler가 실시간 수집 Lambda를 호출할 때
#   gongcha-dev-mwaa-role             : MWAA Serverless 워크플로가 Glue 작업을 실행할 때
# 인자로 역할 이름(접두사 제외)을 주면 그 역할만 맞춘다: bash infra/02_iam_roles.sh lambda-collector scheduler
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

ensure_role() {   # 역할 이름, 신뢰 정책 파일, component, owner
  local role=$1 trust=$2 component=$3 owner=$4
  if aws iam get-role --role-name "$role" >/dev/null 2>&1; then
    log "역할이 이미 있습니다: $role (신뢰 정책을 다시 맞춥니다)"
    aws iam update-assume-role-policy --role-name "$role" --policy-document "$(render "$trust")"
  else
    log "역할을 만듭니다: $role"
    aws iam create-role --role-name "$role" --assume-role-policy-document "$(render "$trust")" \
      --description "Gongcha ${ENV} execution role" --tags "$(iam_tags "$component" "$owner")" >/dev/null
  fi
  # 권한 정책은 역할 이름과 같은 파일에서 읽어 인라인 정책으로 둔다. 다시 실행하면 덮어쓴다.
  aws iam put-role-policy --role-name "$role" --policy-name "${role%-role}-policy" \
    --policy-document "$(render "$HERE/policies/$role.json")"
  log "권한 정책 적용: ${role%-role}-policy"
}

wanted() { [ -z "$SELECTED" ] || [[ " $SELECTED " == *" $1 "* ]]; }
SELECTED="$*"
wanted glue-collect     && ensure_role "${PREFIX}-glue-collect-role"     "$HERE/policies/trust/glue.json"               batch    조우현
wanted glue-silver      && ensure_role "${PREFIX}-glue-silver-role"      "$HERE/policies/trust/glue.json"               batch    문지영
wanted glue-etl         && ensure_role "${PREFIX}-glue-etl-role"         "$HERE/policies/trust/glue.json"               batch    jmlee-user
wanted lambda-collector && ensure_role "${PREFIX}-lambda-collector-role" "$HERE/policies/trust/lambda.json"             realtime 홍현기
wanted lambda-map       && ensure_role "${PREFIX}-lambda-map-role"       "$HERE/policies/trust/lambda.json"             realtime jmlee-user
wanted lambda-api       && ensure_role "${PREFIX}-lambda-api-role"       "$HERE/policies/trust/lambda.json"             serving  jmlee-user
wanted scheduler        && ensure_role "${PREFIX}-scheduler-role"        "$HERE/policies/trust/scheduler.json"          realtime 홍현기
wanted mwaa             && ensure_role "${PREFIX}-mwaa-role"             "$HERE/policies/trust/airflow-serverless.json" batch    조우현
true
