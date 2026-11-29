#!/bin/bash
# Athena 작업 그룹 gongcha-dev. 여러 번 실행해도 안전하다.
#   결과: s3://<ops>/athena-results/ (7일 뒤 삭제, 01_s3.sh 수명주기)
#   쿼리 1회 스캔 한도: SCAN_LIMIT_GB(기본 10GB). 넘으면 쿼리가 취소된다. 원본은 gzip JSON이라 파티션 조건 없이 대여 전체를 읽으면 넘는다.
#   작업 그룹 설정을 강제하므로, 쿼리하는 쪽에서 결과 위치를 바꿔도 이 설정이 쓰인다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

WG="$PREFIX"
LIMIT_BYTES=$(( ${SCAN_LIMIT_GB:-10} * 1024 * 1024 * 1024 ))
RESULTS="s3://${BUCKET_OPS}/athena-results/"
if aws athena get-work-group --work-group "$WG" >/dev/null 2>&1; then
  aws athena update-work-group --work-group "$WG" --state ENABLED --configuration-updates \
    "EnforceWorkGroupConfiguration=true,PublishCloudWatchMetricsEnabled=false,BytesScannedCutoffPerQuery=$LIMIT_BYTES,ResultConfigurationUpdates={OutputLocation=$RESULTS}"
  log "작업 그룹 설정 갱신: $WG"
else
  aws athena create-work-group --name "$WG" --description "Gongcha queries" \
    --configuration "EnforceWorkGroupConfiguration=true,PublishCloudWatchMetricsEnabled=false,BytesScannedCutoffPerQuery=$LIMIT_BYTES,ResultConfiguration={OutputLocation=$RESULTS},EngineVersion={SelectedEngineVersion=AUTO}" \
    --tags "$(iam_tags athena 문지영)"
  log "작업 그룹 생성: $WG"
fi
aws athena get-work-group --work-group "$WG" \
  --query 'WorkGroup.[Name,State,Configuration.ResultConfiguration.OutputLocation,Configuration.BytesScannedCutoffPerQuery,Configuration.EngineVersion.EffectiveEngineVersion]' --output text
