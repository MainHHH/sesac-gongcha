#!/bin/bash
# 마트(골드) 정기 실행. 여러 번 실행해도 안전하다.
#   1) 실행기와 SQL을 ops 버킷 glue-scripts/mart/에 올린다 (src/glue/etl/build_mart.py, sql/cleaned·mart/*.sql)
#   2) Glue Python Shell 작업 gongcha-dev-etl-mart를 만들거나 설정을 맞춘다 (0.0625 DPU, 60분).
#      마트를 교체한 뒤 지도 버킷 base/에 지도 기준값을 내보낸다(--map-bucket, 버킷은 12_map.sh가 만든다)
#      그다음 게시일 기록 ops state/last_published.json을 쓴다(--state-uri, 수집 작업이 재처리 구간의 기준으로 읽음, 2026-12-14)
#   3) 배포된 매일 워크플로 gongcha-dev-batch-daily 끝에 build_mart 태스크를 붙인다.
#      실버 마지막 태스크(catalog_silver_stock_hourly)가 성공해야 돌므로 실버가 실패한 날은 골드를 건너뛰고 어제 마트를 그대로 둔다.
#      배포된 정의는 silver 작업자가 ops workflows/silver-auto/에 올린 것이라, 그 정의를 받아 태스크만 더해
#      workflows/silver-auto/releases/{날짜}-mart/daily.yaml로 올리고 update-workflow 한다. 이미 붙어 있으면 그 태스크의 재시도 횟수만 0으로 맞춘다.
#      silver 작업자가 daily를 다시 배포해 태스크가 빠지면 이 스크립트를 다시 실행하면 된다.
#      재시도는 하지 않는다(retries 0, 2026-12-14). 검증 탈락처럼 같은 결과가 나올 실패에 7분짜리 빌드를 한 번 더 돌지 않게.
#      일시 장애면 다음 날 실행이나 수동 실행(aws glue start-job-run)으로 다시 만든다.
# 앞 단계: 02_iam_roles.sh glue-etl mwaa (작업 실행 역할, 워크플로가 이 작업을 실행할 권한)
# SKIP_WORKFLOW=1 이면 1)·2)만 한다.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

JOB="${PREFIX}-etl-mart"
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${PREFIX}-glue-etl-role"
BASE="s3://$BUCKET_OPS/glue-scripts/mart"
WORKFLOW="${PREFIX}-batch-daily"
AFTER_TASK="catalog_silver_stock_hourly"

# 1) 실행기와 SQL 올리기
aws s3 cp "$REPO/src/glue/etl/build_mart.py" "$BASE/build_mart.py" --only-show-errors
aws s3 sync "$REPO/sql/" "$BASE/sql/" --exclude "*" --include "cleaned/*.sql" --include "mart/*.sql" --delete --only-show-errors
log "실행기와 SQL 업로드: $BASE/"

# 2) 작업 만들기 또는 고치기
DEFAULT_ARGS=$(printf '{"--sql-s3":"%s/sql/","--keep":"3","--map-bucket":"%s","--state-uri":"s3://%s/state/last_published.json"}' "$BASE" "$BUCKET_MAP" "$BUCKET_OPS")
COMMAND=$(printf '{"Name":"pythonshell","ScriptLocation":"%s/build_mart.py","PythonVersion":"3.9"}' "$BASE")
DESC="Gongcha mart (gold) build: silver supplements, candidate, validate, publish"
if aws glue get-job --job-name "$JOB" >/dev/null 2>&1; then
  aws glue update-job --job-name "$JOB" --job-update "$(printf '{"Role":"%s","Command":%s,"DefaultArguments":%s,"MaxCapacity":0.0625,"Timeout":60,"MaxRetries":0,"ExecutionProperty":{"MaxConcurrentRuns":1},"Description":"%s"}' \
    "$ROLE_ARN" "$COMMAND" "$DEFAULT_ARGS" "$DESC")" >/dev/null
  log "작업 설정을 다시 맞췄습니다: $JOB"
else
  aws glue create-job --name "$JOB" --role "$ROLE_ARN" --command "$COMMAND" \
    --default-arguments "$DEFAULT_ARGS" --max-capacity 0.0625 --timeout 60 --max-retries 0 \
    --execution-property MaxConcurrentRuns=1 --description "$DESC" \
    --tags "$(map_tags batch jmlee-user)" >/dev/null
  log "작업을 만들었습니다: $JOB"
fi

[ "${SKIP_WORKFLOW:-}" = "1" ] && exit 0

# 3) 매일 워크플로에 붙이기
arn=$(aws mwaa-serverless list-workflows --query "Workflows[?Name=='$WORKFLOW'].WorkflowArn | [0]" --output text)
[ -n "$arn" ] && [ "$arn" != "None" ] || { log "워크플로가 없습니다: $WORKFLOW"; exit 1; }
tmp="$(mktemp -d)"
aws mwaa-serverless get-workflow --workflow-arn "$arn" --output json > "$tmp/wf.json"
python3 - "$tmp/wf.json" "$tmp/daily.yaml" "$JOB" "$AFTER_TASK" <<'EOF'
import json, re, sys
wf, out, job, after = sys.argv[1:5]
text = json.load(open(wf))["WorkflowDefinition"]
if "\n    build_mart:\n" in text:
    # 이미 붙어 있으면 재시도 횟수만 맞춘다(2026-12-14 retries 1 → 0)
    i = text.index("\n    build_mart:\n")
    j = re.compile(r"\n {2,4}\S").search(text, i + 1).start()
    block = text[i:j].replace("\n      retries: 1\n", "\n      retries: 0\n")
    if block == text[i:j]:
        print("already")
        sys.exit(0)
    open(out, "w").write(text[:i] + block + text[j:])
    print("retries 0")
    sys.exit(0)
if f"\n    {after}:\n" not in text or text.count("\n  catchup:") != 1:
    sys.exit(f"정의 형식이 예상과 다릅니다: {after} 태스크나 catchup 줄을 찾지 못함")
task = f"""    build_mart:
      operator: airflow.providers.amazon.aws.operators.glue.GlueJobOperator
      aws_conn_id: aws_default
      deferrable: false
      execution_timeout:
        __type__: datetime.timedelta
        seconds: 3600
      job_name: {job}
      region_name: ap-northeast-2
      script_args: {{}}
      task_id: build_mart
      trigger_rule: all_success
      wait_for_completion: true
      update_config: false
      replace_script_file: false
      retries: 0
      retry_delay:
        __type__: datetime.timedelta
        seconds: 300
      waiter_delay: 60
      waiter_max_attempts: 75
      dependencies:
      - {after}
"""
text = text.replace("\n  catchup:", "\n" + task.rstrip("\n") + "\n  catchup:", 1)
open(out, "w").write(text)
print("added")
EOF
if [ ! -f "$tmp/daily.yaml" ]; then
  log "이미 build_mart 태스크가 붙어 있습니다: $WORKFLOW"
  exit 0
fi
key="workflows/silver-auto/releases/$(TZ=Asia/Seoul date +%Y%m%d)-mart/daily.yaml"
aws s3 cp "$tmp/daily.yaml" "s3://$BUCKET_OPS/$key" --only-show-errors
role=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['RoleArn'])" "$tmp/wf.json")
loggroup=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['LoggingConfiguration']['LogGroupName'])" "$tmp/wf.json")
aws mwaa-serverless update-workflow --workflow-arn "$arn" \
  --definition-s3-location "Bucket=$BUCKET_OPS,ObjectKey=$key" \
  --role-arn "$role" --logging-configuration "LogGroupName=$loggroup" >/dev/null
log "워크플로 새 버전: $WORKFLOW (정의 s3://$BUCKET_OPS/$key)"
aws mwaa-serverless get-workflow --workflow-arn "$arn" \
  --query '{name:Name,status:WorkflowStatus,trigger:TriggerMode,version:WorkflowVersion,schedule:ScheduleConfiguration}' --output json
