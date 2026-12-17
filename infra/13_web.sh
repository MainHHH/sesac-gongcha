#!/bin/bash
# 운영자 웹 배포 (기획안 4장 '운영자 화면'). 여러 번 실행해도 안전하다. 화면 파일만 다시 올리려면 ONLY_WEB=1.
#   1) 웹 버킷 gongcha-dev-web-{계정}: 퍼블릭 차단, 소유권 강제, SSE-S3, HTTPS 전용, 태그. CloudFront(OAC)만 읽는다
#   2) 조회 API Lambda gongcha-dev-api (src/lambda/api: handler.py + core.py + 폐쇄 검토 SQL): Python 3.12, 1024MB, 28초,
#      동시 실행 5(Athena·Quick 발급 요청이 몰리지 않게), 로그 보존 14일
#   3) HTTP API gongcha-dev-api: GET /api/embed, GET /api/closure 두 경로만, Cognito 토큰(JWT) 검사, 초당 10·순간 20 제한
#   4) CloudFront (설명 gongcha-dev-web): 화면 파일은 웹 버킷, /map/*는 지도 버킷(live/latest.json, base/만), /api/*는 HTTP API
#   5) Cognito 사용자 풀 gongcha-dev-operators (Lite, 관리자만 사용자 생성), 로그인 화면 도메인, 웹 앱 클라이언트(코드+PKCE)
#   6) 화면 파일과 config.json(로그인 설정, VWorld 키) 올리기, CloudFront 캐시 비우기
#   7) 지도 버킷 정책에 CloudFront 읽기 허용 (12_map.sh도 같은 파일 infra/s3/map-policy.json을 쓴다)
# 앞 단계: 02_iam_roles.sh lambda-api, 12_map.sh(지도 버킷), 골드 마트(폐쇄 검토 표)
# 운영자 계정(IAM 사용자·Quick Reader·로그인 계정)은 14_operators.sh가 만든다.
# VWorld 키는 저장소에 두지 않는다. 배포 도메인으로 발급받은 키를 VWORLD_KEY로 넘기면 config.json에 넣고, 안 넘기면 올라가 있는 키를 그대로 둔다(처음부터 없으면 OpenStreetMap).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
source "$HERE/env.sh"
source "$HERE/lib.sh"

FUNCTION="${PREFIX}-api"
API_NAME="${PREFIX}-api"
POOL_NAME="${PREFIX}-operators"
CLIENT_NAME="${PREFIX}-web"
DOMAIN_PREFIX="${PREFIX}-${ACCOUNT_ID: -6}"
CF_COMMENT="${PREFIX}-web"
CF_FUNCTION="${PREFIX}-map-path"
OAC_NAME="${PREFIX}-s3-oac"
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${PREFIX}-lambda-api-role"
COMPONENT="serving"
OWNER="jmlee-user"
WORK="$(mktemp -d)"

# CloudFront 관리형 정책 ID (AWS가 정한 값)
CACHING_OPTIMIZED=658327ea-f89d-4fab-a63d-7e88639e58f6
CACHING_DISABLED=4135ea2d-6df8-44a3-9df3-4b5a84be39ad
ALL_VIEWER_EXCEPT_HOST=b689b0a8-53d0-40ab-baf2-68738e2966ac
SECURITY_HEADERS=67f7725c-6f97-4210-82d7-5512b31e9d03

kv_tags() { map_tags "$COMPONENT" "$OWNER" | tr -d '{}' | sed 's/":"/=/g; s/"//g'; }   # project=gongcha,env=dev,...

upload_web() {   # 화면 파일과 config.json을 올리고 캐시를 비운다
  local cf_domain=$1 auth_domain=$2 client_id=$3 dist_id=$4
  local f type
  cd "$REPO/web"     # 아래 css/*.css 같은 이름을 웹 폴더 기준으로 펼친다
  for f in relocation.html closure.html usage.html css/*.css js/*.js data/dongs.geojson; do
    case "$f" in
      *.html) type="text/html; charset=utf-8" ;;
      *.css) type="text/css; charset=utf-8" ;;
      *.js) type="text/javascript; charset=utf-8" ;;
      *.geojson) type="application/json" ;;   # CloudFront 자동 압축 목록에 geo+json이 없어 json으로(436KB → 약 85KB, 12-14 실측 84,563바이트)
      *) type="application/json; charset=utf-8" ;;
    esac
    # no-cache: 브라우저가 매번 바뀌었는지 묻는다(모듈 파일 이름에 판 번호가 없어서). 안 바뀌었으면 304로 끝난다.
    aws s3 cp "$f" "s3://$BUCKET_WEB/$f" --content-type "$type" --cache-control no-cache --only-show-errors
  done
  cd "$REPO"
  # VWORLD_KEY를 주지 않으면 올라가 있는 config.json의 키를 그대로 둔다
  aws s3 cp "s3://$BUCKET_WEB/config.json" "$WORK/old_config.json" --only-show-errors 2>/dev/null || echo '{}' > "$WORK/old_config.json"
  python3 - "$WORK/config.json" "$auth_domain" "$client_id" "$WORK/old_config.json" <<'EOF'
import json, os, sys
out, domain, client, old = sys.argv[1:5]
key = os.environ.get("VWORLD_KEY") or json.load(open(old)).get("vworldKey", "")
json.dump({"vworldKey": key, "auth": {"domain": domain, "clientId": client}}, open(out, "w"), ensure_ascii=False)
EOF
  aws s3 cp "$WORK/config.json" "s3://$BUCKET_WEB/config.json" --content-type "application/json; charset=utf-8" \
    --cache-control no-cache --only-show-errors
  aws cloudfront create-invalidation --distribution-id "$dist_id" --paths '/*' >/dev/null
  log "화면 파일과 config.json을 올리고 캐시를 비웠습니다 (VWorld 키 $(grep -q '"vworldKey": ""' "$WORK/config.json" && echo '없음 → OpenStreetMap' || echo 있음))"
}

nn() { sed 's/^None$//'; }   # 목록이 비면 aws CLI가 'None'을 찍는다
find_dist() { aws cloudfront list-distributions --query "DistributionList.Items[?Comment=='$CF_COMMENT'].[Id,DomainName]" --output text | nn; }
find_pool() { aws cognito-idp list-user-pools --max-results 60 --query "UserPools[?Name=='$POOL_NAME'].Id" --output text | nn; }
find_client() { aws cognito-idp list-user-pool-clients --user-pool-id "$1" --query "UserPoolClients[?ClientName=='$CLIENT_NAME'].ClientId" --output text | nn; }

if [ "${ONLY_WEB:-}" = "1" ]; then
  read -r DIST_ID CF_DOMAIN <<<"$(find_dist)"
  POOL_ID=$(find_pool); CLIENT_ID=$(find_client "$POOL_ID")
  upload_web "$CF_DOMAIN" "${DOMAIN_PREFIX}.auth.${REGION}.amazoncognito.com" "$CLIENT_ID" "$DIST_ID"
  exit 0
fi

# 1) 웹 버킷
if bucket_exists "$BUCKET_WEB"; then
  log "웹 버킷이 이미 있습니다: $BUCKET_WEB"
else
  aws s3api create-bucket --bucket "$BUCKET_WEB" --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
  log "웹 버킷을 만들었습니다: $BUCKET_WEB"
fi
aws s3api put-public-access-block --bucket "$BUCKET_WEB" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-ownership-controls --bucket "$BUCKET_WEB" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-encryption --bucket "$BUCKET_WEB" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-bucket-tagging --bucket "$BUCKET_WEB" --tagging "$(s3_tagset "$COMPONENT" "$OWNER")"
aws s3api put-bucket-policy --bucket "$BUCKET_WEB" --policy "$(render "$HERE/s3/web-policy.json")"
log "웹 버킷 설정 완료: 퍼블릭 차단, 암호화, 태그, HTTPS 전용, CloudFront만 읽기"

# 2) Lambda
mkdir -p "$WORK/pkg/sql"
cp "$REPO/src/lambda/api/handler.py" "$REPO/src/lambda/api/core.py" "$WORK/pkg/"
cp "$HERE/quick/sql/closure_base.sql" "$WORK/pkg/sql/"
(cd "$WORK/pkg" && zip -q -X -r ../package.zip handler.py core.py sql)
read -r DIST_ID CF_DOMAIN <<<"$(find_dist)" || true
lambda_env() {   # JSON (빈 값도 넣을 수 있게)
  printf '{"Variables":{"GONGCHA_REGION":"%s","GONGCHA_ACCOUNT_ID":"%s","QUICK_DASHBOARD_ID":"gongcha-ops-dashboard","QUICK_NAMESPACE":"default","ATHENA_WORKGROUP":"%s","MART_DB":"%s","MAP_BUCKET":"%s","QUICK_SQL_DIR":"/var/task/sql","ALLOWED_DOMAINS":"%s"}}' \
    "$REGION" "$ACCOUNT_ID" "$PREFIX" "${PREFIX//-/_}_mart" "$BUCKET_MAP" "${1:+https://$1}"
}
# 메모리 1024MB: 쓰는 메모리는 130MB쯤이지만 Lambda는 메모리에 비례해 CPU를 준다. 256MB에서는 폐쇄 후보 결과를 받아
# 바꾸는 데만 2.5초쯤 걸려(12-17 배포 기록, 중간값) CPU를 4배로 늘렸다.
CONFIG=(--role "$ROLE_ARN" --runtime python3.12 --handler handler.handler --timeout 28 --memory-size 1024
        --environment "$(lambda_env "${CF_DOMAIN:-}")")
if aws lambda get-function --function-name "$FUNCTION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FUNCTION" --zip-file "fileb://$WORK/package.zip" >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION"
  aws lambda update-function-configuration --function-name "$FUNCTION" "${CONFIG[@]}" >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION"
  log "함수 코드와 설정을 고쳤습니다: $FUNCTION"
else
  aws lambda create-function --function-name "$FUNCTION" "${CONFIG[@]}" --zip-file "fileb://$WORK/package.zip" \
    --description "Gongcha operator web API (Quick embed URLs, closure candidates)" --tags "$(kv_tags)" >/dev/null
  aws lambda wait function-active-v2 --function-name "$FUNCTION"
  log "함수를 만들었습니다: $FUNCTION"
fi
aws lambda put-function-concurrency --function-name "$FUNCTION" --reserved-concurrent-executions 5 >/dev/null
GROUP_LOG="/aws/lambda/$FUNCTION"
aws logs create-log-group --log-group-name "$GROUP_LOG" 2>/dev/null || true
aws logs put-retention-policy --log-group-name "$GROUP_LOG" --retention-in-days 14
FUNCTION_ARN=$(aws lambda get-function --function-name "$FUNCTION" --query Configuration.FunctionArn --output text)
log "동시 실행 5, 로그 보존 14일"

# 3) HTTP API (경로·인증은 Cognito를 만든 뒤 붙인다)
API_ID=$(aws apigatewayv2 get-apis --query "Items[?Name=='$API_NAME'].ApiId" --output text | nn)
if [ -z "$API_ID" ]; then
  API_ID=$(aws apigatewayv2 create-api --name "$API_NAME" --protocol-type HTTP --tags "$(kv_tags)" \
    --description "Gongcha operator web API" --query ApiId --output text)
  log "HTTP API를 만들었습니다: $API_NAME ($API_ID)"
fi
API_DOMAIN="${API_ID}.execute-api.${REGION}.amazonaws.com"

# 4) CloudFront: 지도 경로 함수, S3 원본 접근 제어(OAC), 배포
FN_ETAG=$(aws cloudfront describe-function --name "$CF_FUNCTION" --query ETag --output text 2>/dev/null || true)
if [ -z "$FN_ETAG" ]; then
  FN_ETAG=$(aws cloudfront create-function --name "$CF_FUNCTION" --function-code "fileb://$HERE/cloudfront/map-path.js" \
    --function-config 'Comment=gongcha map path filter,Runtime=cloudfront-js-2.0' --query ETag --output text)
else
  FN_ETAG=$(aws cloudfront update-function --name "$CF_FUNCTION" --if-match "$FN_ETAG" \
    --function-code "fileb://$HERE/cloudfront/map-path.js" \
    --function-config 'Comment=gongcha map path filter,Runtime=cloudfront-js-2.0' --query ETag --output text)
fi
aws cloudfront publish-function --name "$CF_FUNCTION" --if-match "$FN_ETAG" >/dev/null
FN_ARN=$(aws cloudfront describe-function --name "$CF_FUNCTION" --stage LIVE --query FunctionSummary.FunctionMetadata.FunctionARN --output text)
log "CloudFront 함수 게시: $CF_FUNCTION"

OAC_ID=$(aws cloudfront list-origin-access-controls --query "OriginAccessControlList.Items[?Name=='$OAC_NAME'].Id" --output text | nn)
if [ -z "$OAC_ID" ]; then
  OAC_ID=$(aws cloudfront create-origin-access-control --origin-access-control-config \
    "Name=$OAC_NAME,Description=gongcha web and map buckets,SigningProtocol=sigv4,SigningBehavior=always,OriginAccessControlOriginType=s3" \
    --query OriginAccessControl.Id --output text)
  log "OAC를 만들었습니다: $OAC_NAME"
fi

# 원하는 설정을 기존 설정(없으면 빈 설정)에 덮어 쓴다
aws cloudfront get-distribution-config --id "${DIST_ID:-none}" --output json > "$WORK/cur.json" 2>/dev/null || echo '{}' > "$WORK/cur.json"
python3 - "$WORK/cur.json" "$WORK/new.json" <<EOF
import json, sys, time
cur = json.load(open(sys.argv[1]))
c = cur.get("DistributionConfig") or {"CallerReference": "gongcha-dev-web-%d" % time.time()}
s3 = lambda oid, bucket: {"Id": oid, "DomainName": f"{bucket}.s3.$REGION.amazonaws.com", "OriginPath": "",
    "CustomHeaders": {"Quantity": 0}, "S3OriginConfig": {"OriginAccessIdentity": ""},
    "OriginAccessControlId": "$OAC_ID", "ConnectionAttempts": 3, "ConnectionTimeout": 10,
    "OriginShield": {"Enabled": False}}
api = {"Id": "api", "DomainName": "$API_DOMAIN", "OriginPath": "", "CustomHeaders": {"Quantity": 0},
    "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "https-only",
        "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]}, "OriginReadTimeout": 30, "OriginKeepaliveTimeout": 5},
    "ConnectionAttempts": 3, "ConnectionTimeout": 10, "OriginShield": {"Enabled": False}, "OriginAccessControlId": ""}
def behavior(origin, cache, methods=("GET", "HEAD"), compress=True, orp=None, fn=None, path=None):
    b = {"TargetOriginId": origin, "ViewerProtocolPolicy": "redirect-to-https",
         "AllowedMethods": {"Quantity": len(methods), "Items": list(methods),
                            "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
         "Compress": compress, "CachePolicyId": cache, "ResponseHeadersPolicyId": "$SECURITY_HEADERS",
         "TrustedSigners": {"Enabled": False, "Quantity": 0}, "TrustedKeyGroups": {"Enabled": False, "Quantity": 0},
         "LambdaFunctionAssociations": {"Quantity": 0}, "FieldLevelEncryptionId": "", "SmoothStreaming": False,
         "FunctionAssociations": {"Quantity": 1, "Items": [{"FunctionARN": fn, "EventType": "viewer-request"}]} if fn
                                 else {"Quantity": 0}}
    if orp: b["OriginRequestPolicyId"] = orp
    if path: b = {"PathPattern": path, **b}
    return b
c.update({
    "Comment": "$CF_COMMENT", "Enabled": True, "DefaultRootObject": "relocation.html",
    "PriceClass": "PriceClass_200", "HttpVersion": "http2and3", "IsIPV6Enabled": True,
    "Aliases": c.get("Aliases", {"Quantity": 0}),
    "Origins": {"Quantity": 3, "Items": [s3("web", "$BUCKET_WEB"), s3("map", "$BUCKET_MAP"), api]},
    "DefaultCacheBehavior": behavior("web", "$CACHING_OPTIMIZED"),
    "CacheBehaviors": {"Quantity": 2, "Items": [
        behavior("api", "$CACHING_DISABLED", ("GET", "HEAD", "OPTIONS"), compress=False,
                 orp="$ALL_VIEWER_EXCEPT_HOST", path="/api/*"),
        behavior("map", "$CACHING_DISABLED", compress=False, fn="$FN_ARN", path="/map/*")]},
})
c.setdefault("ViewerCertificate", {"CloudFrontDefaultCertificate": True})
json.dump(c, open(sys.argv[2], "w"))
EOF
if [ -z "${DIST_ID:-}" ]; then
  python3 - "$WORK/new.json" "$WORK/create.json" <<EOF
import json, sys
tags = json.loads('$(map_tags "$COMPONENT" "$OWNER")')
json.dump({"DistributionConfig": json.load(open(sys.argv[1])),
           "Tags": {"Items": [{"Key": k, "Value": v} for k, v in tags.items()]}}, open(sys.argv[2], "w"))
EOF
  read -r DIST_ID CF_DOMAIN <<<"$(aws cloudfront create-distribution-with-tags \
    --distribution-config-with-tags "file://$WORK/create.json" --query 'Distribution.[Id,DomainName]' --output text)"
  log "CloudFront 배포를 만들었습니다: $DIST_ID ($CF_DOMAIN). 전 세계 반영에 몇 분 걸립니다"
else
  ETAG=$(python3 -c "import json;print(json.load(open('$WORK/cur.json'))['ETag'])")
  aws cloudfront update-distribution --id "$DIST_ID" --if-match "$ETAG" \
    --distribution-config "file://$WORK/new.json" >/dev/null
  log "CloudFront 배포 설정을 맞췄습니다: $DIST_ID ($CF_DOMAIN)"
fi
SITE="https://$CF_DOMAIN"

# 5) Cognito
POOL_ID=$(find_pool)
if [ -z "$POOL_ID" ]; then
  POOL_ID=$(aws cognito-idp create-user-pool --pool-name "$POOL_NAME" --user-pool-tier LITE \
    --deletion-protection INACTIVE --username-configuration CaseSensitive=false \
    --admin-create-user-config AllowAdminCreateUserOnly=true \
    --policies 'PasswordPolicy={MinimumLength=12,RequireUppercase=false,RequireLowercase=true,RequireNumbers=true,RequireSymbols=false,TemporaryPasswordValidityDays=7}' \
    --account-recovery-setting 'RecoveryMechanisms=[{Priority=1,Name=admin_only}]' \
    --user-pool-tags "$(kv_tags)" --query UserPool.Id --output text)
  log "Cognito 사용자 풀을 만들었습니다: $POOL_NAME ($POOL_ID)"
fi
if [ "$(aws cognito-idp describe-user-pool --user-pool-id "$POOL_ID" --query UserPool.Domain --output text)" = "None" ]; then
  aws cognito-idp create-user-pool-domain --user-pool-id "$POOL_ID" --domain "$DOMAIN_PREFIX" --managed-login-version 1 >/dev/null
  log "로그인 화면 도메인을 만들었습니다: $DOMAIN_PREFIX"
fi
AUTH_DOMAIN="${DOMAIN_PREFIX}.auth.${REGION}.amazoncognito.com"
CLIENT_ARGS=(--client-name "$CLIENT_NAME" --explicit-auth-flows ALLOW_REFRESH_TOKEN_AUTH ALLOW_USER_SRP_AUTH
  --supported-identity-providers COGNITO --allowed-o-auth-flows code --allowed-o-auth-scopes openid
  --allowed-o-auth-flows-user-pool-client
  --callback-urls "$SITE/" "$SITE/relocation.html" "$SITE/closure.html" "$SITE/usage.html" --logout-urls "$SITE/"
  --prevent-user-existence-errors ENABLED --enable-token-revocation
  --access-token-validity 60 --id-token-validity 60 --refresh-token-validity 720
  --token-validity-units AccessToken=minutes,IdToken=minutes,RefreshToken=minutes)
CLIENT_ID=$(find_client "$POOL_ID")
if [ -z "$CLIENT_ID" ]; then
  CLIENT_ID=$(aws cognito-idp create-user-pool-client --user-pool-id "$POOL_ID" --no-generate-secret "${CLIENT_ARGS[@]}" \
    --query UserPoolClient.ClientId --output text)
  log "웹 앱 클라이언트를 만들었습니다: $CLIENT_NAME"
else
  aws cognito-idp update-user-pool-client --user-pool-id "$POOL_ID" --client-id "$CLIENT_ID" "${CLIENT_ARGS[@]}" >/dev/null
  log "웹 앱 클라이언트 설정을 맞췄습니다: $CLIENT_NAME"
fi

# 3') HTTP API 인증·연결·경로·단계
ISSUER="https://cognito-idp.${REGION}.amazonaws.com/${POOL_ID}"
AUTH_ID=$(aws apigatewayv2 get-authorizers --api-id "$API_ID" --query "Items[?Name=='cognito'].AuthorizerId" --output text | nn)
if [ -z "$AUTH_ID" ]; then
  AUTH_ID=$(aws apigatewayv2 create-authorizer --api-id "$API_ID" --name cognito --authorizer-type JWT \
    --identity-source '$request.header.Authorization' \
    --jwt-configuration "Audience=$CLIENT_ID,Issuer=$ISSUER" --query AuthorizerId --output text)
else
  aws apigatewayv2 update-authorizer --api-id "$API_ID" --authorizer-id "$AUTH_ID" \
    --jwt-configuration "Audience=$CLIENT_ID,Issuer=$ISSUER" >/dev/null
fi
INTEG_ID=$(aws apigatewayv2 get-integrations --api-id "$API_ID" --query 'Items[0].IntegrationId' --output text)
if [ "$INTEG_ID" = "None" ] || [ -z "$INTEG_ID" ]; then
  INTEG_ID=$(aws apigatewayv2 create-integration --api-id "$API_ID" --integration-type AWS_PROXY \
    --integration-uri "$FUNCTION_ARN" --payload-format-version 2.0 --timeout-in-millis 29000 \
    --query IntegrationId --output text)
fi
for route in "GET /api/embed" "GET /api/closure"; do
  RID=$(aws apigatewayv2 get-routes --api-id "$API_ID" --query "Items[?RouteKey=='$route'].RouteId" --output text | nn)
  if [ -z "$RID" ]; then
    aws apigatewayv2 create-route --api-id "$API_ID" --route-key "$route" --authorization-type JWT \
      --authorizer-id "$AUTH_ID" --target "integrations/$INTEG_ID" >/dev/null
  else
    aws apigatewayv2 update-route --api-id "$API_ID" --route-id "$RID" --authorization-type JWT \
      --authorizer-id "$AUTH_ID" --target "integrations/$INTEG_ID" >/dev/null
  fi
done
if aws apigatewayv2 get-stage --api-id "$API_ID" --stage-name '$default' >/dev/null 2>&1; then
  aws apigatewayv2 update-stage --api-id "$API_ID" --stage-name '$default' --auto-deploy \
    --default-route-settings ThrottlingBurstLimit=20,ThrottlingRateLimit=10 >/dev/null
else
  aws apigatewayv2 create-stage --api-id "$API_ID" --stage-name '$default' --auto-deploy \
    --default-route-settings ThrottlingBurstLimit=20,ThrottlingRateLimit=10 --tags "$(kv_tags)" >/dev/null
fi
aws lambda add-permission --function-name "$FUNCTION" --statement-id apigw-http-api \
  --action lambda:InvokeFunction --principal apigateway.amazonaws.com \
  --source-arn "arn:aws:execute-api:${REGION}:${ACCOUNT_ID}:${API_ID}/*/*/api/*" >/dev/null 2>&1 || true
log "HTTP API 경로 2개(Cognito 토큰 검사), 초당 10·순간 20 제한"

# Lambda가 임베드 그래프를 허용할 웹 주소 (CloudFront 주소를 처음 안 경우)
CUR_DOMAINS=$(aws lambda get-function-configuration --function-name "$FUNCTION" --query Environment.Variables.ALLOWED_DOMAINS --output text)
if [ "$CUR_DOMAINS" != "$SITE" ]; then
  aws lambda update-function-configuration --function-name "$FUNCTION" --environment "$(lambda_env "$CF_DOMAIN")" >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION"
  log "Lambda ALLOWED_DOMAINS=$SITE"
fi

# 6) 화면 파일
upload_web "$CF_DOMAIN" "$AUTH_DOMAIN" "$CLIENT_ID" "$DIST_ID"

# 7) 지도 버킷 정책
aws s3api put-bucket-policy --bucket "$BUCKET_MAP" --policy "$(render "$HERE/s3/map-policy.json")"
log "지도 버킷: CloudFront가 live/latest.json과 base/만 읽도록 허용"

log "완료: $SITE  (로그인 $AUTH_DOMAIN, 사용자 풀 $POOL_ID, API $API_ID, 배포 $DIST_ID)"
