#!/bin/bash
# S3 버킷 준비 (이름 규칙 3장). 여러 번 실행해도 안전하다.
#   ops 버킷: 없으면 만들고 설정을 맞춘다 (Glue 스크립트, 실행 상태, Athena 결과, 워크플로 정의).
#   원본 버킷: 퍼블릭 차단, 소유권 강제, 암호화, 태그, 버전 관리. 덮어쓴 이전 버전은 7일 뒤 지운다(주기 수집이 같은 경로를 덮어쓰기 때문).
#   두 버킷 모두 HTTPS가 아닌 요청을 거부하는 버킷 정책(s3/<용도>-policy.json)을 둔다.
#   ops의 athena-results/·glue-temp/는 7일 뒤 삭제 표식이 생기고, 그 이전 버전은 하루 뒤 지운다. 남은 삭제 표식도 정리한다.
# 원본 버킷 자체는 최초 적재 때 만들어져 있다고 본다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

# 1) ops 버킷
if bucket_exists "$BUCKET_OPS"; then
  log "ops 버킷이 이미 있습니다: $BUCKET_OPS"
else
  log "ops 버킷을 만듭니다: $BUCKET_OPS"
  aws s3api create-bucket --bucket "$BUCKET_OPS" \
    --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
fi
aws s3api put-public-access-block --bucket "$BUCKET_OPS" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-ownership-controls --bucket "$BUCKET_OPS" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-encryption --bucket "$BUCKET_OPS" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-bucket-versioning --bucket "$BUCKET_OPS" --versioning-configuration Status=Enabled
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET_OPS" \
  --lifecycle-configuration "file://$HERE/s3/ops-lifecycle.json" >/dev/null
aws s3api put-bucket-tagging --bucket "$BUCKET_OPS" --tagging "$(s3_tagset ops 김범식)"
aws s3api put-bucket-policy --bucket "$BUCKET_OPS" --policy "$(render "$HERE/s3/ops-policy.json")"
log "ops 버킷 설정 완료: 퍼블릭 차단, 암호화, 버전 관리, 수명주기, 태그, HTTPS 전용"

# 2) 원본 버킷: 보안 설정, 버전 관리와 이전 버전 정리
bucket_exists "$BUCKET_RAW" || { log "원본 버킷이 없습니다: $BUCKET_RAW" >&2; exit 2; }
aws s3api put-public-access-block --bucket "$BUCKET_RAW" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-ownership-controls --bucket "$BUCKET_RAW" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-encryption --bucket "$BUCKET_RAW" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-bucket-tagging --bucket "$BUCKET_RAW" --tagging "$(s3_tagset batch 조우현)"
aws s3api put-bucket-policy --bucket "$BUCKET_RAW" --policy "$(render "$HERE/s3/raw-policy.json")"
aws s3api put-bucket-versioning --bucket "$BUCKET_RAW" --versioning-configuration Status=Enabled
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET_RAW" \
  --lifecycle-configuration "file://$HERE/s3/raw-lifecycle.json" >/dev/null
log "원본 버킷: 퍼블릭 차단, 소유권 강제, 암호화, 태그, HTTPS 전용, 버전 관리, 덮어쓴 이전 버전 7일 뒤 삭제"

aws s3api get-bucket-versioning --bucket "$BUCKET_OPS" --query Status --output text | sed 's/^/ops versioning: /'
aws s3api get-bucket-versioning --bucket "$BUCKET_RAW" --query Status --output text | sed 's/^/raw versioning: /'
