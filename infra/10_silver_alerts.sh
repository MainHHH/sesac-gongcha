#!/bin/bash
# Silver 실패 알림 4개를 같은 SNS 토픽으로 보낸다.
# 자동 3개는 MWAA가 재시도를 모두 사용한 뒤 내보내는 Task Failed 이벤트만 받는다.
# 단계 태스크 ID 접두사:
#   preprocess_validate_silver_<source>, publish_silver_<source>, catalog_silver_<source>
# 수동 작업은 gongcha-dev-silver-manual (Glue MaxRetries=0)의 FAILED/TIMEOUT을 받는다.
# 통합 워크플로의 세 단계는 최종 실패 시 각각 별도 규칙으로 분류한다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

TOPIC_ARN="arn:aws:sns:${REGION}:${ACCOUNT_ID}:${PREFIX}-silver-alerts"
RULE_PREFIX="${PREFIX}-silver-"
RULE_ARN_PREFIX="arn:aws:events:${REGION}:${ACCOUNT_ID}:rule"

# 기존 SNS 정책을 보존하면서 이 스크립트가 관리하는 EventBridge 규칙만 추가한다.
policy="$(aws sns get-topic-attributes --topic-arn "$TOPIC_ARN" --query Attributes.Policy --output text)"
policy="$(python3 - "$policy" "$TOPIC_ARN" "$RULE_ARN_PREFIX" "${RULE_PREFIX}preprocess-validation-failure" \
  "${RULE_PREFIX}publish-failure" "${RULE_PREFIX}catalog-failure" \
  "${RULE_PREFIX}manual-failure" <<'PY'
import json, sys
policy, topic, rule_prefix, *names = sys.argv[1:]
doc = json.loads(policy)
statements = doc.get("Statement", [])
if isinstance(statements, dict):
    statements = [statements]
arns = [f"{rule_prefix}/{name}" for name in names]
statement = next((s for s in statements if s.get("Sid") == "SilverStageFailureRules"), None)
if statement is None:
    statement = {"Sid": "SilverStageFailureRules", "Effect": "Allow",
                 "Principal": {"Service": "events.amazonaws.com"},
                 "Action": "sns:Publish", "Resource": topic}
    statements.append(statement)
statement["Condition"] = {"ArnEquals": {"aws:SourceArn": arns}}
doc["Statement"] = statements
print(json.dumps(doc, separators=(",", ":")))
PY
)"
aws sns set-topic-attributes --topic-arn "$TOPIC_ARN" \
  --attribute-name Policy --attribute-value "$policy"
log "SNS 정책에 Silver 알림 규칙 4개를 허용했습니다."

# EventBridge InputTransformer는 실제 줄바꿈을 보존하도록 각 문안 줄을 JSON 문자열로 만든다.
target_json() {
  python3 - "$TOPIC_ARN" "$1" "$2" <<'PY'
import json, sys
arn, template, paths = sys.argv[1:]
lines = open(template, encoding="utf-8").read().splitlines()
input_template = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines if line.strip())
print(json.dumps([{"Id":"silver-sns","Arn":arn,"InputTransformer":{
    "InputPathsMap":json.loads(paths),"InputTemplate":input_template}}], ensure_ascii=False))
PY
}
ensure_rule() {
  local suffix="$1" pattern="$2" description="$3" template="$4" paths="$5"
  local rule_name="${RULE_PREFIX}${suffix}" result failed
  aws events put-rule --name "$rule_name" --event-pattern "$pattern" \
    --description "$description" --state ENABLED >/dev/null
  result="$(aws events put-targets --rule "$rule_name" \
    --targets "$(target_json "$HERE/alerts/$template" "$paths")")"
  failed="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("FailedEntryCount", 0))' "$result")"
  if [ "$failed" != "0" ]; then
    log "오류: $rule_name 대상 등록 실패: $result"
    return 1
  fi
  log "규칙 등록: $rule_name"
}

ensure_rule preprocess-validation-failure \
  '{"source":["aws.airflow-serverless"],"detail-type":["MWAA Serverless Task Failed"],"detail":{"taskId":[{"prefix":"preprocess_validate_silver_"}]}}' \
  "Silver preprocessing and validation task failed after MWAA retries" \
  "silver-preprocess-validation-failure.txt" \
  '{"task":"$.detail.taskId","run":"$.detail.workflowRunId","workflow":"$.detail.workflowArn","instance":"$.detail.taskInstanceId","time":"$.time"}'

ensure_rule publish-failure \
  '{"source":["aws.airflow-serverless"],"detail-type":["MWAA Serverless Task Failed"],"detail":{"taskId":[{"prefix":"publish_silver_"}]}}' \
  "Silver publication task failed after MWAA retries" \
  "silver-publish-failure.txt" \
  '{"task":"$.detail.taskId","run":"$.detail.workflowRunId","workflow":"$.detail.workflowArn","instance":"$.detail.taskInstanceId","time":"$.time"}'

ensure_rule catalog-failure \
  '{"source":["aws.airflow-serverless"],"detail-type":["MWAA Serverless Task Failed"],"detail":{"taskId":[{"prefix":"catalog_silver_"}]}}' \
  "Silver Catalog synchronization task failed after MWAA retries" \
  "silver-catalog-failure.txt" \
  '{"task":"$.detail.taskId","run":"$.detail.workflowRunId","workflow":"$.detail.workflowArn","instance":"$.detail.taskInstanceId","time":"$.time"}'

ensure_rule manual-failure \
  "$(printf '{"source":["aws.glue"],"detail-type":["Glue Job State Change"],"detail":{"jobName":["%s-silver-manual"],"state":["FAILED","TIMEOUT"]}}' "$PREFIX")" \
  "Manual Silver Glue job failed or timed out" \
  "silver-manual-failure.txt" \
  '{"job":"$.detail.jobName","state":"$.detail.state","run":"$.detail.jobRunId","msg":"$.detail.message","time":"$.time"}'
