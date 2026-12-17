#!/bin/bash
# 운영자 계정 등록·삭제 (2026-12-14 결정 B안: 운영자마다 IAM 사용자 + Quick Reader + 웹 로그인 계정, 이름은 셋 다 같다).
#   등록: bash infra/14_operators.sh add <영문이름>:<이메일> [...]     예) add gdhong:gd@example.com
#   삭제: bash infra/14_operators.sh remove <영문이름> [...]
# 등록하면 이름이 gongcha-op-<영문이름>인
#   1) IAM 사용자 (권한·콘솔 비밀번호·액세스 키 없음. Quick Reader의 신원으로만 쓴다)
#   2) Quick Reader (IAM 신원, 월 $3/명) + 운영 대시보드 보기 공유
#   3) Cognito 로그인 계정 (gongcha-dev-operators). 임시 비밀번호를 한 번 출력한다 → 운영자에게 따로 전달,
#      첫 로그인 때 새 비밀번호로 바꾼다
# 를 만든다. 이미 있는 항목은 건너뛴다. Quick 약관상 Reader 하나는 한 사람만 쓴다(AWS 서비스 약관 50.17.1).
# 이메일은 Quick이 사용자 등록에 요구하는 값이다(알림용).
# 앞 단계: 13_web.sh (Cognito 사용자 풀). 실행하는 사람은 gongcha-web-deploy 그룹 권한이 필요하다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

POOL_NAME="${PREFIX}-operators"
DASHBOARD="gongcha-ops-dashboard"
NS="default"
VIEW_ACTIONS="quicksight:DescribeDashboard,quicksight:ListDashboardVersions,quicksight:QueryDashboard"

MODE="${1:-}"; shift || true
[ "$MODE" = "add" ] || [ "$MODE" = "remove" ] || { echo "사용법: $0 add 이름:이메일 ... | remove 이름 ..." >&2; exit 2; }
[ $# -gt 0 ] || { echo "운영자를 한 명 이상 적어 주세요" >&2; exit 2; }
POOL_ID=$(aws cognito-idp list-user-pools --max-results 60 --query "UserPools[?Name=='$POOL_NAME'].Id" --output text | sed 's/^None$//')
[ -n "$POOL_ID" ] || { echo "Cognito 사용자 풀 $POOL_NAME 이 없습니다 (13_web.sh 먼저)" >&2; exit 1; }

temp_password() { python3 -c "import secrets,string;a=string.ascii_lowercase+string.digits;print('Tmp'+''.join(secrets.choice(a) for _ in range(14))+'7a')"; }

for arg in "$@"; do
  short="${arg%%:*}"
  [[ "$short" =~ ^[a-z][a-z0-9]{1,30}$ ]] || { echo "이름은 영문 소문자·숫자만: $short" >&2; exit 2; }
  name="gongcha-op-$short"
  qarn="arn:aws:quicksight:${REGION}:${ACCOUNT_ID}:user/${NS}/${name}"

  if [ "$MODE" = "add" ]; then
    email="${arg#*:}"
    [[ "$arg" == *:* && "$email" == *@* ]] || { echo "이메일을 함께 적어 주세요: $short:이메일" >&2; exit 2; }
    # 1) IAM 사용자
    if aws iam get-user --user-name "$name" >/dev/null 2>&1; then
      log "IAM 사용자가 이미 있습니다: $name"
    else
      aws iam create-user --user-name "$name" --tags "$(iam_tags serving jmlee-user)" >/dev/null
      log "IAM 사용자를 만들었습니다: $name (권한 없음)"
    fi
    # 2) Quick Reader + 대시보드 공유
    if aws quicksight describe-user --aws-account-id "$ACCOUNT_ID" --namespace "$NS" --user-name "$name" >/dev/null 2>&1; then
      log "Quick 사용자가 이미 있습니다: $name"
    else
      aws quicksight register-user --aws-account-id "$ACCOUNT_ID" --namespace "$NS" --identity-type IAM \
        --iam-arn "arn:aws:iam::${ACCOUNT_ID}:user/${name}" --user-role READER --email "$email" >/dev/null
      log "Quick Reader로 등록했습니다: $name (월 \$3)"
    fi
    aws quicksight update-dashboard-permissions --aws-account-id "$ACCOUNT_ID" --dashboard-id "$DASHBOARD" \
      --grant-permissions "Principal=$qarn,Actions=$VIEW_ACTIONS" >/dev/null
    log "대시보드 보기 공유: $name"
    # 3) 웹 로그인 계정
    if aws cognito-idp admin-get-user --user-pool-id "$POOL_ID" --username "$name" >/dev/null 2>&1; then
      log "웹 로그인 계정이 이미 있습니다: $name"
    else
      pw=$(temp_password)
      aws cognito-idp admin-create-user --user-pool-id "$POOL_ID" --username "$name" \
        --temporary-password "$pw" --message-action SUPPRESS >/dev/null
      log "웹 로그인 계정을 만들었습니다: $name  임시 비밀번호(7일 안에 첫 로그인): $pw"
    fi
  else
    aws cognito-idp admin-delete-user --user-pool-id "$POOL_ID" --username "$name" 2>/dev/null \
      && log "웹 로그인 계정 삭제: $name" || log "웹 로그인 계정 없음: $name"
    aws quicksight delete-user --aws-account-id "$ACCOUNT_ID" --namespace "$NS" --user-name "$name" >/dev/null 2>&1 \
      && log "Quick 사용자 삭제: $name (대시보드 공유도 함께 사라진다)" || log "Quick 사용자 없음: $name"
    aws iam delete-user --user-name "$name" 2>/dev/null && log "IAM 사용자 삭제: $name" || log "IAM 사용자 없음: $name"
  fi
done
