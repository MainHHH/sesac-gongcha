#!/bin/bash
# 배치 실패·실시간 연속 실패 알림 (기획안 4장). 여러 번 실행해도 안전하다.
#   SNS 토픽 gongcha-dev-alerts (+ 이메일 구독: ALERT_EMAIL 환경 변수. 받은 메일의 확인 링크를 눌러야 시작된다)
#   EventBridge 규칙
#     gongcha-dev-batch-failure        MWAA Serverless 워크플로 실행 실패·시간 초과·중지 (이벤트 이름은 2026-11-29 실제 메일로 확인)
#     gongcha-dev-collect-job-failure  Glue 작업 gongcha-dev-collect 실패·시간 초과·오류 (수동 실행 포함)
#   CloudWatch 경보 gongcha-dev-live-<원천>-failed  실시간 수집 연속 실패 (맨 아래)
#   CloudWatch 경보 gongcha-dev-batch-daily-no-success  매일 배치 수집이 26시간 동안 한 번도 성공하지 않음
#   SNS 토픽 gongcha-dev-silver-alerts  실버 전용 알림(규칙·구독은 전처리 작업자가 만든다)
# 토픽 정책은 위 두 규칙과 gongcha-dev-live-*, gongcha-dev-batch-*, gongcha-dev-silver-* 경보만 이 토픽에 게시하도록 허용한다.
#   silver-*: 실버 계층 검증 경보. 전처리 작업자가 직접 만든다(policies/gongcha-silver-alarms-policy.json, 2026-12-08).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

TOPIC_ARN=$(aws sns create-topic --name "${PREFIX}-alerts" --tags "$(iam_tags ops 김범식)" --query TopicArn --output text)
log "SNS 토픽: ${PREFIX}-alerts"
RULE_PREFIX="arn:aws:events:${REGION}:${ACCOUNT_ID}:rule"
POLICY=$(printf '{"Version":"2012-10-17","Statement":[{"Sid":"OwnerManage","Effect":"Allow","Principal":{"AWS":"arn:aws:iam::%s:root"},"Action":["SNS:GetTopicAttributes","SNS:SetTopicAttributes","SNS:Subscribe","SNS:ListSubscriptionsByTopic","SNS:Publish"],"Resource":"%s"},{"Sid":"EventBridgeFailureRules","Effect":"Allow","Principal":{"Service":"events.amazonaws.com"},"Action":"sns:Publish","Resource":"%s","Condition":{"ArnEquals":{"aws:SourceArn":["%s/%s-batch-failure","%s/%s-collect-job-failure"]}}},{"Sid":"CloudWatchAlarms","Effect":"Allow","Principal":{"Service":"cloudwatch.amazonaws.com"},"Action":"sns:Publish","Resource":"%s","Condition":{"ArnLike":{"aws:SourceArn":["arn:aws:cloudwatch:%s:%s:alarm:%s-live-*","arn:aws:cloudwatch:%s:%s:alarm:%s-batch-*","arn:aws:cloudwatch:%s:%s:alarm:%s-silver-*"]}}}]}' \
  "$ACCOUNT_ID" "$TOPIC_ARN" "$TOPIC_ARN" "$RULE_PREFIX" "$PREFIX" "$RULE_PREFIX" "$PREFIX" \
  "$TOPIC_ARN" "$REGION" "$ACCOUNT_ID" "$PREFIX" "$REGION" "$ACCOUNT_ID" "$PREFIX" "$REGION" "$ACCOUNT_ID" "$PREFIX")
aws sns set-topic-attributes --topic-arn "$TOPIC_ARN" --attribute-name Policy --attribute-value "$POLICY"

# --- 실버 전용 알림 토픽 (2026-12-08, 전처리 작업자 요청) ---
# 토픽 gongcha-dev-silver-alerts. 규칙 gongcha-dev-silver-*와 대상 연결은 전처리 작업자가 10_silver_alerts.sh로 만든다
# (권한: policies/gongcha-silver-alarms-policy.json). 구독도 작업자가 이메일로 추가한다.
# 토픽 정책은 gongcha-dev-silver-* 규칙과 gongcha-dev-silver-* 경보만 게시를 허용한다.
# 10_silver_alerts.sh가 넣는 SilverStageFailureRules 문(규칙 4개)은 이 스크립트를 다시 돌리면 지워지지만, 위 SilverRules가 같은 규칙을 이미 허용한다.
SILVER_TOPIC_ARN=$(aws sns create-topic --name "${PREFIX}-silver-alerts" --tags "$(iam_tags ops 문지영)" --query TopicArn --output text)
SILVER_POLICY=$(printf '{"Version":"2012-10-17","Statement":[{"Sid":"OwnerManage","Effect":"Allow","Principal":{"AWS":"arn:aws:iam::%s:root"},"Action":["SNS:GetTopicAttributes","SNS:SetTopicAttributes","SNS:Subscribe","SNS:ListSubscriptionsByTopic","SNS:Publish"],"Resource":"%s"},{"Sid":"SilverRules","Effect":"Allow","Principal":{"Service":"events.amazonaws.com"},"Action":"sns:Publish","Resource":"%s","Condition":{"ArnLike":{"aws:SourceArn":"%s/%s-silver-*"}}},{"Sid":"SilverAlarms","Effect":"Allow","Principal":{"Service":"cloudwatch.amazonaws.com"},"Action":"sns:Publish","Resource":"%s","Condition":{"ArnLike":{"aws:SourceArn":"arn:aws:cloudwatch:%s:%s:alarm:%s-silver-*"}}}]}' \
  "$ACCOUNT_ID" "$SILVER_TOPIC_ARN" "$SILVER_TOPIC_ARN" "$RULE_PREFIX" "$PREFIX" "$SILVER_TOPIC_ARN" "$REGION" "$ACCOUNT_ID" "$PREFIX")
aws sns set-topic-attributes --topic-arn "$SILVER_TOPIC_ARN" --attribute-name Policy --attribute-value "$SILVER_POLICY"
log "SNS 토픽: ${PREFIX}-silver-alerts (게시 허용: 규칙·경보 ${PREFIX}-silver-*)"
# --- 실버 전용 알림 토픽 끝 ---

if [ -n "${ALERT_EMAIL:-}" ]; then
  existing=$(aws sns list-subscriptions-by-topic --topic-arn "$TOPIC_ARN" \
    --query "Subscriptions[?Endpoint=='$ALERT_EMAIL'] | length(@)" --output text)
  if [ "$existing" = "0" ]; then
    aws sns subscribe --topic-arn "$TOPIC_ARN" --protocol email --notification-endpoint "$ALERT_EMAIL" >/dev/null
    log "이메일 구독 요청을 보냈습니다. 메일의 확인 링크를 눌러야 알림이 옵니다."
  fi
fi

# 메일 본문은 alerts/<규칙>.txt 문안에 이벤트 값을 끼워 만든다(EventBridge 입력 변환기).
# 메일 제목은 SNS가 "AWS Notification Message"로 고정하므로 바꿀 수 없다. 본문 첫 줄을 제목처럼 쓴다.
targets_json() {   # 문안 파일, 입력 경로 JSON
  python3 - "$TOPIC_ARN" "$1" "$2" <<'PY'
import json, sys
arn, template, paths = sys.argv[1:]
# 입력 변환기 틀은 JSON이어야 한다. 한 문자열 안의 \n은 메일에 글자 그대로 보이고, 실제 줄바꿈은 거부된다.
# 그래서 문안 한 줄을 따옴표 문자열 하나로 만들고 줄 사이에 실제 줄바꿈을 둔다. 빈 줄은 건너뛴다.
lines = open(template, encoding="utf-8").read().splitlines()
tpl = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines if line.strip())
print(json.dumps([{"Id": "sns", "Arn": arn, "InputTransformer": {
    "InputPathsMap": json.loads(paths), "InputTemplate": tpl}}], ensure_ascii=False))
PY
}
ensure_rule() {   # 규칙 이름(접두사 뒤), 이벤트 패턴, 설명, 입력 경로 JSON
  aws events put-rule --name "${PREFIX}-$1" --event-pattern "$2" --description "$3" --state ENABLED \
    --tags "$(iam_tags ops 김범식)" >/dev/null
  aws events put-targets --rule "${PREFIX}-$1" --targets "$(targets_json "$HERE/alerts/$1.txt" "$4")" >/dev/null
  log "규칙: ${PREFIX}-$1 -> ${PREFIX}-alerts"
}
ensure_rule batch-failure \
  '{"source":["aws.airflow-serverless"],"detail-type":["MWAA Serverless Workflow Run Failed","MWAA Serverless Workflow Run Timeout","MWAA Serverless Workflow Run Stopped"]}' \
  "Gongcha MWAA Serverless workflow run failed, timed out or stopped" \
  '{"type":"$.detail-type","res":"$.resources","time":"$.time","detail":"$.detail"}'
ensure_rule collect-job-failure \
  "$(printf '{"source":["aws.glue"],"detail-type":["Glue Job State Change"],"detail":{"jobName":["%s-collect"],"state":["FAILED","TIMEOUT","ERROR"]}}' "$PREFIX")" \
  "Gongcha collect Glue job failed" \
  '{"job":"$.detail.jobName","state":"$.detail.state","run":"$.detail.jobRunId","msg":"$.detail.message","time":"$.time"}'

# 실시간 수집 연속 실패 알림 (CloudWatch 경보). Lambda가 회차마다 Gongcha/Live Failed{Source}=0|1을 남긴다.
#   station_live, kma_aws_minute: LIVE_FAIL_ROUNDS(기본 3)회 연속 실패하면 경보.
#   city_data, weather_grid는 2026-12-02 수집에서 빠져 경보도 지운다(자료는 S3에 남긴다).
#   회차 기록이 아예 없으면(예약 중지, 시간 초과로 기록 전에 종료) 실패로 친다. 예약을 일부러 끄면 경보가 온다.
#   회복하면 OK 메일이 한 번 더 온다.
LIVE_FAIL_ROUNDS=${LIVE_FAIL_ROUNDS:-3}
ensure_live_alarm() {   # 원천, 주기(초), 연속 실패 회차, 설명
  aws cloudwatch put-metric-alarm --alarm-name "${PREFIX}-live-$1-failed" \
    --alarm-description "$4" \
    --namespace Gongcha/Live --metric-name Failed --dimensions "Name=Source,Value=$1" \
    --statistic Maximum --period "$2" --evaluation-periods "$3" --datapoints-to-alarm "$3" \
    --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold --treat-missing-data breaching \
    --alarm-actions "$TOPIC_ARN" --ok-actions "$TOPIC_ARN" \
    --tags "$(iam_tags ops 김범식)"
  log "경보: ${PREFIX}-live-$1-failed (${3}회 연속 실패)"
}
for s in station_live kma_aws_minute; do
  ensure_live_alarm "$s" 300 "$LIVE_FAIL_ROUNDS" \
    "[공차] 실시간 수집 $s ${LIVE_FAIL_ROUNDS}회 연속 실패(5분 간격). 원인: s3://${BUCKET_RAW}/raw/live_status/$s/failed/ 또는 로그 그룹 /aws/lambda/${PREFIX}-live-collector"
done
# 수집에서 뺀 원천의 경보: 예약이 없어지면 "기록 없음"으로 계속 울리므로 지운다(없으면 아무 일도 없음).
aws cloudwatch delete-alarms --alarm-names "${PREFIX}-live-city_data-failed" "${PREFIX}-live-weather_grid-failed"
log "경보 정리: ${PREFIX}-live-city_data-failed, ${PREFIX}-live-weather_grid-failed (수집 제외)"

# 매일 배치 "성공 없음" 경보. collect.py가 성공할 때마다 Gongcha/Batch CollectSucceeded{Cadence=daily}에 1을 더한다.
#   26시간(1시간 x 26) 동안 합이 한 번도 1 이상이 아니면 경보: 예약이 꺼졌거나, 워크플로가 시작되지 않았거나, 중지된 경우.
#   개별 원천 실패는 위의 실패 규칙이 따로 알린다. 매월·분기는 경보 평가 기간(최대 7일)보다 길어 이 방식을 쓰지 않는다.
#   지표가 처음 생기기 전에 만들면 "자료 없음"을 실패로 보고 바로 경보가 오므로, 첫 성공 실행 뒤에 만든다.
if [ "$(aws cloudwatch list-metrics --namespace Gongcha/Batch --metric-name CollectSucceeded \
      --dimensions Name=Cadence,Value=daily --query 'length(Metrics)' --output text)" != "0" ]; then
  aws cloudwatch put-metric-alarm --alarm-name "${PREFIX}-batch-daily-no-success" \
    --alarm-description "[공차] 매일 배치 수집이 26시간 동안 한 번도 성공하지 않았습니다. 워크플로 ${PREFIX}-batch-daily의 예약 상태와 실행 기록을 확인하세요(aws mwaa-serverless list-workflow-runs)." \
    --namespace Gongcha/Batch --metric-name CollectSucceeded --dimensions Name=Cadence,Value=daily \
    --statistic Sum --period 3600 --evaluation-periods 26 --datapoints-to-alarm 26 \
    --threshold 1 --comparison-operator LessThanThreshold --treat-missing-data breaching \
    --alarm-actions "$TOPIC_ARN" --ok-actions "$TOPIC_ARN" --tags "$(iam_tags ops 김범식)"
  log "경보: ${PREFIX}-batch-daily-no-success (26시간 성공 없음)"
else
  log "건너뜀: 매일 배치 성공 지표가 아직 없습니다. 매일 워크플로가 한 번 성공한 뒤 다시 실행하세요."
fi
