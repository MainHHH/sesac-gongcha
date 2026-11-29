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
      -e "s/__BUCKET_RAW__/$BUCKET_RAW/g" -e "s/__BUCKET_OPS__/$BUCKET_OPS/g" "$1"
}

bucket_exists() { aws s3api head-bucket --bucket "$1" >/dev/null 2>&1; }
