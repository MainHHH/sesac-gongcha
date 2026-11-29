#!/bin/bash
# 공통 변수. 모든 구축 스크립트가 맨 처음 불러온다: source "$(dirname "$0")/env.sh"
# 리소스 이름은 이 파일에서만 만든다. 규칙은 docs/프로젝트/인프라_이름규칙.md를 따른다.

export PROJECT="gongcha"
export ENV="${ENV:-dev}"
export REGION="ap-northeast-2"
export AWS_DEFAULT_REGION="$REGION"

# 계정 ID는 적어 두지 않고 로그인한 자격증명에서 조회한다.
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)" || {
  echo "AWS 로그인을 확인하지 못했습니다. aws configure 또는 로그인 상태를 확인하세요." >&2
  return 1 2>/dev/null || exit 1
}
export ACCOUNT_ID

export PREFIX="${PROJECT}-${ENV}"

# S3 버킷 (이름 규칙 3장)
export BUCKET_RAW="${PREFIX}-raw-${ACCOUNT_ID}"
export BUCKET_ANALYTICS="${PREFIX}-analytics-${ACCOUNT_ID}"
export BUCKET_MAP="${PREFIX}-map-${ACCOUNT_ID}"
export BUCKET_WEB="${PREFIX}-web-${ACCOUNT_ID}"
export BUCKET_OPS="${PREFIX}-ops-${ACCOUNT_ID}"

# 공통 태그 (이름 규칙 8장). component와 owner는 리소스마다 다르므로 스크립트에서 붙인다.
export TAG_PROJECT="$PROJECT"
export TAG_ENV="$ENV"
export TAG_MANAGED_BY="cli-script"
