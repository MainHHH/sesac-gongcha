#!/bin/bash
# 실행 역할 (이름 규칙 5장). 여러 번 실행해도 안전하다: 역할이 있으면 신뢰 정책과 권한 정책만 다시 맞춘다.
# 사람(IAM 사용자·그룹)의 권한은 다루지 않는다. 서비스가 실행할 때 쓰는 역할만 만든다.
#   gongcha-dev-glue-collect-role : 주기 수집 Glue 작업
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

ensure_role "${PREFIX}-glue-collect-role" "$HERE/policies/trust/glue.json" batch 조우현
