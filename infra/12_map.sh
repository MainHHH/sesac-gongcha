#!/bin/bash
# 실시간 지도 게시 (기획안 4장 '최신 지도와 우선순위 게시'). 여러 번 실행해도 안전하다.
#   1) 지도 버킷 gongcha-dev-map-{계정}: 퍼블릭 차단, 소유권 강제, SSE-S3, HTTPS 전용, 태그, 수명 규칙(live/rounds/ 7일)
#      base/는 수명 규칙으로 지우지 않는다. 골드 작업의 기준값 내보내기가 최근 3회분만 남긴다(build_mart.py --keep).
#   2) Lambda gongcha-dev-map-publisher (src/lambda/map_publisher): Python 3.12, 1024MB, 60초, 동시 실행 1,
#      비동기 재시도 2회·이벤트 최대 10분, 로그 보존 14일. STALE_ROUNDS(기본 1)개 직전 회차와 재고가 똑같으면 게시하지 않는다
#   3) 경보 gongcha-dev-live-map-publisher-errors: 15분(5분 x 3) 연속 오류면 gongcha-dev-alerts로 알림
#   4) 원본 버킷 raw/live/station_live/ 새 파일 → Lambda 실행 S3 알림 (원본 버킷의 알림 설정 중 이 항목만 바꾼다)
# 앞 단계: 02_iam_roles.sh lambda-map glue-etl (Lambda 역할, 골드 작업이 base/에 쓰는 권한), 09_alerts.sh (SNS 토픽)
# SKIP_TRIGGER=1 이면 4)를 하지 않는다(직접 실행으로만 시험할 때). 알림만 끄려면 TRIGGER=off.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

FUNCTION="${PREFIX}-map-publisher"
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${PREFIX}-lambda-map-role"
TOPIC_ARN="arn:aws:sns:${REGION}:${ACCOUNT_ID}:${PREFIX}-alerts"
OWNER="jmlee-user"

# 1) 지도 버킷
if bucket_exists "$BUCKET_MAP"; then
  log "지도 버킷이 이미 있습니다: $BUCKET_MAP"
else
  aws s3api create-bucket --bucket "$BUCKET_MAP" --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
  log "지도 버킷을 만들었습니다: $BUCKET_MAP"
fi
aws s3api put-public-access-block --bucket "$BUCKET_MAP" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-ownership-controls --bucket "$BUCKET_MAP" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-encryption --bucket "$BUCKET_MAP" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET_MAP" \
  --lifecycle-configuration "file://$HERE/s3/map-lifecycle.json" >/dev/null
aws s3api put-bucket-tagging --bucket "$BUCKET_MAP" --tagging "$(s3_tagset realtime "$OWNER")"
aws s3api put-bucket-policy --bucket "$BUCKET_MAP" --policy "$(render "$HERE/s3/map-policy.json")"
log "지도 버킷 설정 완료: 퍼블릭 차단, 암호화, 수명 규칙(live/rounds/ 7일), 태그, HTTPS 전용"

# 2) Lambda
WORK="$(mktemp -d)"
cp "$REPO/src/lambda/map_publisher/handler.py" "$WORK/"
(cd "$WORK" && zip -q -X package.zip handler.py)
ENVIRONMENT="Variables={RAW_BUCKET=$BUCKET_RAW,MAP_BUCKET=$BUCKET_MAP,STALE_ROUNDS=${STALE_ROUNDS:-1}}"
CONFIG=(--role "$ROLE_ARN" --runtime python3.12 --handler handler.handler --timeout 60 --memory-size 1024
        --environment "$ENVIRONMENT")
if aws lambda get-function --function-name "$FUNCTION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FUNCTION" --zip-file "fileb://$WORK/package.zip" >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION"
  aws lambda update-function-configuration --function-name "$FUNCTION" "${CONFIG[@]}" >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION"
  log "함수 코드와 설정을 고쳤습니다: $FUNCTION"
else
  aws lambda create-function --function-name "$FUNCTION" "${CONFIG[@]}" --zip-file "fileb://$WORK/package.zip" \
    --description "Gongcha relocation map publisher (realtime stock + gold baseline)" \
    --tags "$(map_tags realtime "$OWNER" | tr -d '{}' | sed 's/":"/=/g; s/"//g')" >/dev/null
  aws lambda wait function-active-v2 --function-name "$FUNCTION"
  log "함수를 만들었습니다: $FUNCTION"
fi
# 회차 순서대로 하나씩 처리한다. 밀린 알림은 최대 10분까지 기다렸다가 처리하고, 더 늦은 회차는 Lambda가 버린다.
aws lambda put-function-concurrency --function-name "$FUNCTION" --reserved-concurrent-executions 1 >/dev/null
aws lambda put-function-event-invoke-config --function-name "$FUNCTION" \
  --maximum-retry-attempts 2 --maximum-event-age-in-seconds 600 >/dev/null
GROUP_LOG="/aws/lambda/$FUNCTION"
aws logs create-log-group --log-group-name "$GROUP_LOG" 2>/dev/null || true
aws logs put-retention-policy --log-group-name "$GROUP_LOG" --retention-in-days 14
log "동시 실행 1, 비동기 재시도 2회·최대 10분, 로그 보존 14일"

# 3) 오류 경보 (토픽 정책이 gongcha-dev-live-* 경보의 게시를 허용한다)
aws cloudwatch put-metric-alarm --alarm-name "${PREFIX}-live-map-publisher-errors" \
  --alarm-description "[공차] 지도 갱신 Lambda ${FUNCTION}가 15분 동안 계속 실패했습니다. 화면은 직전 게시본(s3://${BUCKET_MAP}/live/latest.json)을 보입니다. 로그 그룹 ${GROUP_LOG}를 확인하세요." \
  --namespace AWS/Lambda --metric-name Errors --dimensions "Name=FunctionName,Value=$FUNCTION" \
  --statistic Sum --period 300 --evaluation-periods 3 --datapoints-to-alarm 3 \
  --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold --treat-missing-data notBreaching \
  --alarm-actions "$TOPIC_ARN" --ok-actions "$TOPIC_ARN" --tags "$(iam_tags realtime "$OWNER")"
log "경보: ${PREFIX}-live-map-publisher-errors (15분 연속 오류)"

[ "${SKIP_TRIGGER:-}" = "1" ] && { log "S3 알림은 건너뜁니다(SKIP_TRIGGER=1)"; exit 0; }

# 4) 원본 버킷 S3 알림. 다른 알림 설정은 그대로 두고 이 Lambda 항목(Id gongcha-map-publisher)만 넣거나 뺀다.
FUNCTION_ARN=$(aws lambda get-function --function-name "$FUNCTION" --query Configuration.FunctionArn --output text)
aws lambda add-permission --function-name "$FUNCTION" --statement-id s3-raw-station-live \
  --action lambda:InvokeFunction --principal s3.amazonaws.com \
  --source-arn "arn:aws:s3:::$BUCKET_RAW" --source-account "$ACCOUNT_ID" >/dev/null 2>&1 || true
tmp="$(mktemp -d)"
aws s3api get-bucket-notification-configuration --bucket "$BUCKET_RAW" --output json > "$tmp/cur.json"
python3 - "$tmp/cur.json" "$tmp/new.json" "$FUNCTION_ARN" "${TRIGGER:-on}" <<'EOF'
import json, sys
cur, out, arn, mode = sys.argv[1:5]
text = open(cur).read().strip()
conf = json.loads(text) if text else {}
conf.pop("ResponseMetadata", None)
lam = [c for c in conf.get("LambdaFunctionConfigurations", []) if c.get("Id") != "gongcha-map-publisher"]
if mode != "off":
    lam.append({"Id": "gongcha-map-publisher", "LambdaFunctionArn": arn, "Events": ["s3:ObjectCreated:*"],
                "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "raw/live/station_live/"},
                                                   {"Name": "suffix", "Value": ".jsonl.gz"}]}}})
conf["LambdaFunctionConfigurations"] = lam
json.dump(conf, open(out, "w"))
EOF
aws s3api put-bucket-notification-configuration --bucket "$BUCKET_RAW" \
  --notification-configuration "file://$tmp/new.json"
log "원본 버킷 S3 알림 ${TRIGGER:-on}: raw/live/station_live/*.jsonl.gz → $FUNCTION"
