#!/bin/bash
# 최초 적재 전용: 로컬 적재본(staging)을 원본 버킷에 올리고, 올라간 파일을 하나씩 로컬과 대조한다.
#   미리보기: bash infra/04_initial_load.sh --dryrun
#   올리기  : bash infra/04_initial_load.sh
#
# 적재본의 구조가 S3 경로 그대로다 (docs/프로젝트/인프라_이름규칙.md 3장).
#   <적재본>/batch/…         ->  s3://<원본 버킷>/raw/batch/…
#   <적재본>/batch_status/…  ->  s3://<원본 버킷>/raw/batch_status/…
#
# 적재본은 약 38GB라 저장소에 없다. 위치는 환경 변수로 바꿀 수 있다.
#   STAGING_DIR    적재본의 raw 폴더.        기본값: 저장소 옆의 데이터검증/raw/따릉이/s3_적재본/raw
#   STAGING_CHECK  적재본을 다시 구성하고 검사하는 스크립트(build_s3_staging.py).
#                  기본값: 저장소 옆의 데이터검증/scripts/build_s3_staging.py
#
# 주기 수집이 시작된 뒤에는 다시 실행하면 안 된다. AWS가 새로 쓴 파일을 예전 로컬 파일로 덮을 수 있다.
# 그래서 대조까지 끝나면 raw/_initial_load.json 표식을 남기고, 표식이 있으면 실행을 거부한다.
# 올리는 도중에 끊긴 경우에는(표식이 아직 없으므로) 같은 명령을 다시 실행하면 빠진 파일만 이어서 올린다.
set -euo pipefail
export LC_ALL=C

MODE="${1:-}"
if [ -n "$MODE" ] && [ "$MODE" != "--dryrun" ]; then
  echo "인자는 --dryrun만 쓸 수 있습니다." >&2
  exit 2
fi

HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=env.sh
source "$HERE/env.sh"

WORKSPACE="$(cd "$HERE/../.." && pwd)"                       # 저장소의 상위 폴더
STAGING_DIR="${STAGING_DIR:-$WORKSPACE/데이터검증/raw/따릉이/s3_적재본/raw}"
STAGING_CHECK="${STAGING_CHECK:-$WORKSPACE/데이터검증/scripts/build_s3_staging.py}"
BUCKET="$BUCKET_RAW"
MARKER="raw/_initial_load.json"
EXCLUDES=(--exclude "*.DS_Store" --exclude "*.part" --exclude "*_tmp_*")

if [ ! -d "$STAGING_DIR/batch" ] || [ ! -d "$STAGING_DIR/batch_status" ]; then
  echo "적재본을 찾지 못했습니다: $STAGING_DIR (batch, batch_status 폴더가 있어야 합니다)" >&2
  exit 2
fi

# 1) 로그인, 버킷, 최초 적재 여부 확인
echo "사용자: $(aws sts get-caller-identity --query Arn --output text)"
echo "버킷  : $BUCKET"
aws s3api head-bucket --bucket "$BUCKET"
# 표식이 없다는 것이 확인된 경우에만 진행한다. 권한 오류나 일시 장애로 확인하지 못하면 멈춘다.
if HEAD_ERR=$(aws s3api head-object --bucket "$BUCKET" --key "$MARKER" 2>&1 >/dev/null); then
  echo "이 버킷에는 최초 적재가 이미 끝났다는 표식($MARKER)이 있습니다. 다시 올리지 않습니다." >&2
  exit 3
elif ! printf '%s' "$HEAD_ERR" | grep -q -E "\(404\)|Not Found"; then
  echo "표식이 있는지 확인하지 못했습니다. 올리지 않고 멈춥니다: $HEAD_ERR" >&2
  exit 4
fi

# 2) 미리보기는 아무것도 바꾸지 않고 올릴 목록만 보여 준다
if [ "$MODE" = "--dryrun" ]; then
  PREVIEW="$(mktemp)"
  aws s3 sync "$STAGING_DIR/" "s3://$BUCKET/raw/" "${EXCLUDES[@]}" --dryrun > "$PREVIEW"
  tail -5 "$PREVIEW"
  echo "올릴 파일 $(grep -c '^(dryrun) upload' "$PREVIEW" || true)개. 전체 목록: $PREVIEW"
  exit 0
fi

# 3) 수집 폴더가 바뀌었을 수 있으니 적재본을 다시 구성하고 검사한다
#    (자료와 완료 기록의 짝, 크기, 출처와 체크섬). 검사에서 어긋나면 여기서 멈춘다.
if [ -f "$STAGING_CHECK" ]; then
  python3 "$STAGING_CHECK" | tail -1
elif [ "${SKIP_STAGING_CHECK:-0}" = "1" ]; then
  echo "적재본 검사를 건너뜁니다 (SKIP_STAGING_CHECK=1)."
else
  echo "적재본 검사 스크립트가 없습니다: $STAGING_CHECK" >&2
  echo "검사 없이 올리려면 SKIP_STAGING_CHECK=1을 붙여 실행하세요." >&2
  exit 2
fi

# 4) 올린다
aws s3 sync "$STAGING_DIR/" "s3://$BUCKET/raw/" "${EXCLUDES[@]}" --only-show-errors

# 5) 파일마다 경로와 크기를 대조한다 (합계만 맞고 내용이 다른 경우를 걸러 내기 위해)
WORK="$(mktemp -d)"
python3 - "$STAGING_DIR" > "$WORK/local.txt" <<'PY'
import os
import sys

root = sys.argv[1]
rows = []
for folder, _, names in os.walk(root):
    for name in names:
        if name == '.DS_Store' or name.endswith('.part') or '_tmp_' in name:
            continue
        path = os.path.join(folder, name)
        rows.append((os.path.relpath(path, root).replace(os.sep, '/'), os.path.getsize(path)))
for key, size in sorted(rows):
    print(size, key)
PY
aws s3 ls "s3://$BUCKET/raw/" --recursive \
  | awk '{print $3, $4}' | sed 's# raw/# #' | grep -v " _initial_load.json$" | sort -k2 > "$WORK/remote.txt"
sort -k2 -o "$WORK/local.txt" "$WORK/local.txt"
echo "로컬 $(wc -l < "$WORK/local.txt" | tr -d ' ')개, S3 $(wc -l < "$WORK/remote.txt" | tr -d ' ')개"
if ! diff "$WORK/local.txt" "$WORK/remote.txt" > "$WORK/diff.txt"; then
  echo "불일치 $(grep -c '^[<>]' "$WORK/diff.txt")건. 앞부분:" >&2
  head -10 "$WORK/diff.txt" >&2
  echo "같은 명령을 다시 실행해 빠진 파일을 올리세요. 목록: $WORK" >&2
  exit 1
fi

# 6) 표식을 남긴다. 이후로는 주기 수집만 이 경로에 쓴다.
FILES=$(wc -l < "$WORK/local.txt" | tr -d ' ')
BYTES=$(awk '{s+=$1} END {print s}' "$WORK/local.txt")
printf '{"files": %s, "bytes": %s, "finished_at": "%s"}\n' "$FILES" "$BYTES" "$(date +%Y-%m-%dT%H:%M:%S%z)" \
  | aws s3 cp - "s3://$BUCKET/$MARKER" --only-show-errors
echo "일치. 최초 적재 완료 표식을 남겼습니다."
