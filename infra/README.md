# 공차 인프라 구축 스크립트

AWS CLI 스크립트로 인프라를 만든다(Terraform 미사용). 이름과 경로는 [인프라 이름 규칙](../docs/프로젝트/인프라_이름규칙.md), 폴더 규칙은 [저장소 폴더 구조](../docs/프로젝트/저장소_폴더구조.md)를 따른다. 모든 스크립트는 여러 번 실행해도 안전하다. 구성된 리소스 전체와 비용 산정은 로컬 참고 문서 `docs/AI_참고/인프라_구성현황.md`(저장소에 올리지 않음)에 정리한다.

## 실행 전
- 저장소 루트에서 실행한다: `bash infra/01_s3.sh`
- AWS CLI 자격증명이 팀 계정(서울 리전)을 가리켜야 한다. `env.sh`가 계정 ID를 조회해 이름을 만든다.
- **사람(IAM 사용자·그룹)의 권한은 스크립트로 바꾸지 않는다.** 권한이 부족하면 콘솔에서 요청·처리한다.

## 실행 순서와 결과

| 순서 | 스크립트 | 만드는 것 | 상태 (2026-11-29) |
| --- | --- | --- | --- |
| 01 | `01_s3.sh` | ops 버킷 `gongcha-dev-ops-{계정}`(퍼블릭 차단, 소유권 강제, 암호화, 버전 관리, 수명주기 `s3/ops-lifecycle.json`, 태그). 원본 버킷도 같은 보안 설정·태그, 버전 관리와 수명주기 `s3/raw-lifecycle.json`. 두 버킷 모두 HTTPS가 아닌 요청 거부(`s3/<용도>-policy.json`) | 완료(보안 설정·정책 11-30) |
| 02 | `02_iam_roles.sh [역할...]` | 실행 역할과 인라인 정책(`policies/<역할>.json`, 신뢰 정책 `policies/trust/`): `glue-collect`, `glue-silver`, `glue-etl`, `lambda-collector`, `lambda-map`, `lambda-api`, `scheduler`, `mwaa` | 8개 완료. `lambda-api`는 2026-12-14 추가. `glue-silver`는 2026-12-06, `glue-etl`은 2026-12-11, `lambda-map`은 2026-12-11 추가(같은 날 `glue-etl`에 지도 버킷 `base/` 쓰기 더함) |
| 03 | — | 시크릿 `gongcha/dev/source-api-keys`. **콘솔에서 직접 만든다**(키 `seoul_open_data`, `kma_apihub`. `data_go_kr`는 공공데이터포털 원천을 빼며 지웠다) | 완료(콘솔) |
| 04 | `04_initial_load.sh` | 최초 적재: 로컬 적재본 → `raw/batch/`, `raw/batch_status/`, 표식 `raw/_initial_load.json` | 완료(15,802개, 37.70GB) |
| 05 | `05_glue_catalog.sh [테이블 ...]` | Glue DB `gongcha_dev_raw`, 원본 테이블 19개(`catalog/<테이블>.sql`: 배치 15, 실시간 3, `batch_status`). 컬럼은 모두 string, JSON 줄(OpenX SerDe), 파티션 projection(새 파티션 등록 불필요). 행정동 경계는 GeoJSON이라 제외. 정의를 바꾸면 지우고 다시 만든다(외부 테이블이라 자료는 그대로) | 완료(2026-11-29) |
| 06 | `06_athena.sh` | Athena 작업 그룹 `gongcha-dev`(엔진 3, 결과 ops `athena-results/`, 쿼리당 스캔 한도 `SCAN_LIMIT_GB`=10, 설정 강제) | 완료(2026-11-29) |
| 07 | `07_glue_jobs.sh` | 스크립트 업로드(ops `glue-scripts/`), 상태 초기값 `state/last_published.json`(없을 때만, 2026-11-25. 12-14부터 골드 작업이 게시 때마다 덮어씀), Glue 작업 `gongcha-dev-collect`(동시 실행 6), 로그 보존 14일 | 완료. Glue 로그 그룹 보존 14일은 2026-11-29 설정 |
| 08 | `08_mwaa_workflows.sh YAML ...` (인자 필수, 2026-12-14) | MWAA Serverless 워크플로 2개(분기 워크플로는 2026-12-10 직장인구 수집 중단으로 삭제)(`src/workflows/*.yaml` → ops `workflows/`, TriggerMode `scheduled`). 알림 시험용 `gongcha-dev-batch-alert-test.yaml`은 정의만 있고 2026-12-14 현재 배포돼 있지 않다, 로그 그룹 `/aws/mwaa-serverless/gongcha-dev`(14일). YAML의 `seconds`는 정수여야 한다(dag-converter가 `300.0`처럼 내보내면 등록이 거부된다). **daily·monthly는 이 스크립트로 배포하지 않는다**(배포 정의가 `silver-auto/`면 스크립트가 멈춘다. 덮어쓰려면 `OVERWRITE_DEPLOYED=1`): 배포본은 수집 태스크에 silver 작업자의 실버 태스크를 더한 ops `workflows/silver-auto/` 정의라, 이 스크립트로 배포하면 실버 태스크가 빠진다. 수집 태스크를 바꾸면 배포된 정의에 같은 변경을 더해 올린다 | 완료(2026-11-29). 태스크는 `--cadence daily|monthly|quarterly`를 넘긴다(성공 지표용). 매일 워크플로 수동 실행 성공(4분, Glue 5개 성공). 첫 예약 실행: 매일 11-30 03:00, 매월 12-07 04:00 KST(분기 워크플로는 2026-12-10 삭제) |
| 09 | `ALERT_EMAIL=… 09_alerts.sh` | SNS 토픽 `gongcha-dev-alerts`(토픽 정책: 실패 규칙 2개와 `gongcha-dev-live-*`·`gongcha-dev-batch-*` 경보만 게시), 이메일 구독, EventBridge 규칙 `gongcha-dev-batch-failure`(워크플로 실패·시간 초과·중지), `gongcha-dev-collect-job-failure`(Glue 수집 작업 실패), CloudWatch 경보 `gongcha-dev-live-<원천>-failed`(실시간 연속 실패, 기록 없음도 실패: 대여소 `LIVE_FAIL_ROUNDS`=3회, 기상청 `KMA_FAIL_ROUNDS`=12회(60분, 지도가 '오늘 비'를 찾는 범위). 기상청 경보는 2026-12-15에 만듦), `gongcha-dev-batch-daily-no-success`(매일 수집 성공 지표 `Gongcha/Batch CollectSucceeded{Cadence=daily}`가 26시간 없음: 예약 꺼짐·미실행·중지. 지표가 생긴 뒤에만 만든다), `gongcha-dev-batch-mart-no-success`(2026-12-15: 대상 없는 규칙 `gongcha-dev-mart-succeeded`가 골드 `gongcha-dev-etl-mart` 성공 사건을 세고(`AWS/Events TriggeredRules`), 26시간 동안 0이면 경보. 워크플로에서 `build_mart`가 빠지거나 골드를 연달아 건너뛰어도 잡는다). 메일 본문은 `alerts/<규칙>.txt` 한글 문안(한 줄에 따옴표 문자열 하나, 문안에 큰따옴표 금지), 제목은 SNS 고정값 | 완료. 수신 확인(2026-11-29): Glue 실패, 워크플로 실패(`MWAA Serverless Workflow Run Failed`), 워크플로 중지(`… Run Stopped`), CloudWatch 경보 |
| 10 | `10_realtime.sh` | Lambda `gongcha-dev-live-collector`(Python 3.12, 제한 시간 120초, 비동기 재시도 0), Scheduler 그룹 `gongcha-dev`와 일정 2개(따릉이 재고 5분, 기상청 AWS 매분자료 `kma_aws_minute` 5분, Asia/Seoul). 매분자료는 시크릿의 `kma_apihub` 키를 쓴다. 도시데이터·기상 일정은 2026-12-02 수집 제외로 지웠다(재실행하면 남은 일정을 지운다). 회차마다 사용자 지표 `Gongcha/Live` `Failed{Source}`=0/1을 로그(EMF)로 남긴다 | 완료(2026-11-29 20:36부터 수집). 09를 먼저 실행했어도 경보는 지표가 생긴 뒤에 맞게 동작한다 |
| 11 | `11_mart_job.sh` | 골드 마트 정기 실행: 실행기 `src/glue/etl/build_mart.py`와 SQL(`sql/cleaned`, `sql/mart`)을 ops `glue-scripts/mart/`에 올리고, Glue Python Shell 작업 `gongcha-dev-etl-mart`(0.0625 DPU, 60분, 역할 `gongcha-dev-glue-etl-role`)를 만든다. 배포된 `gongcha-dev-batch-daily` 정의에 `build_mart` 태스크(실버 `catalog_silver_stock_hourly` 성공 뒤)를 더해 `workflows/silver-auto/releases/{날짜}-mart/daily.yaml`로 올리고 `update-workflow` 한다(이미 있으면 재시도 횟수만 맞춤: 2026-12-14부터 `retries: 0`). `SKIP_WORKFLOW=1`이면 코드와 작업만 맞춘다. 앞 단계: `02_iam_roles.sh glue-etl mwaa` | 완료(2026-12-11). 수동 시험 실행 506초 성공, daily에 붙임(첫 예약 실행 12-12 03:00) |
| 12 | `12_map.sh` | 실시간 지도 게시: 지도 버킷 `gongcha-dev-map-{계정}`(퍼블릭 차단, 소유권 강제, SSE-S3, HTTPS 전용, 수명 규칙 `s3/map-lifecycle.json`: `live/rounds/` 7일), Lambda `gongcha-dev-map-publisher`(`src/lambda/map_publisher`, Python 3.12, 1024MB, 60초, 동시 실행 1, 비동기 재시도 2회·최대 10분, 로그 14일), 경보 `gongcha-dev-live-map-stale`(15분 동안 성공한 실행(`Invocations − Errors`) 없음 → `gongcha-dev-alerts`. 오류와 불리지 않음을 함께 잡는다. 2026-12-15에 예전 오류 경보 `gongcha-dev-live-map-publisher-errors`를 바꿈), 원본 버킷 S3 알림(`raw/live/station_live/*.jsonl.gz` → Lambda, 알림 Id `gongcha-map-publisher`만 바꿈). `SKIP_TRIGGER=1`이면 알림을 건드리지 않고, `TRIGGER=off`면 알림만 뺀다. 기준값(`base/`)은 골드 작업이 `--map-bucket`으로 내보낸다(`11_mart_job.sh`). 앞 단계: `02_iam_roles.sh lambda-map glue-etl`, `09_alerts.sh` | 완료(2026-12-11) |
| 13 | `13_web.sh` | 운영자 웹: 웹 버킷 `gongcha-dev-web-{계정}`(퍼블릭 차단, 소유권 강제, SSE-S3, HTTPS 전용, CloudFront만 읽기 `s3/web-policy.json`), 조회 API Lambda `gongcha-dev-api`(`src/lambda/api`의 `handler.py`·`core.py` + `quick/sql/closure_base.sql`, 1024MB, 28초, 동시 실행 5, 로그 14일), HTTP API `gongcha-dev-api`(`GET /api/map/{proxy+}`, `GET /api/embed`, `GET /api/closure`, 모두 Cognito JWT 검사, 초당 10·순간 20. 지도 파일은 Lambda가 `core.MAP_KEYS`에 맞는 `live/latest.json`, `base/`만 지도 버킷에서 읽어 줌), CloudFront(설명 `gongcha-dev-web`: 화면 파일·`/api/*` 두 경로. 2026-12-20에 `/map/*` 경로·지도 버킷 원본·함수 `gongcha-dev-map-path`를 지움), Cognito 사용자 풀 `gongcha-dev-operators`(Lite, 관리자만 생성)·로그인 도메인·웹 앱 클라이언트(코드+PKCE), 화면 파일과 `config.json` 업로드, 지도 버킷 정책(`s3/map-policy.json`, HTTPS 전용만), 옛 CloudFront 함수가 남아 있으면 삭제. `ONLY_WEB=1`이면 화면 파일만 올린다. VWorld 키는 `VWORLD_KEY`로만 넘긴다(저장소에 두지 않음). 앞 단계: `02_iam_roles.sh lambda-api`, `12_map.sh` | 완료(2026-12-14), 지도 파일 /api 뒤로(2026-12-20) |
| 14 | `14_operators.sh add <이름>:<이메일> ... \| remove <이름> ...` | 운영자 `gongcha-op-<이름>`: IAM 사용자(권한 없음, Quick 신원용), Quick Reader(월 $3/명) + 운영 대시보드 보기 공유, Cognito 로그인 계정(임시 비밀번호 출력). 사람 계정을 만드는 유일한 스크립트다(권한은 붙이지 않는다). 실행하려면 그룹 `gongcha-web-deploy` 권한이 필요하다 | 스크립트만(운영자 미등록) |


Quick 대시보드는 셸 스크립트가 아니라 `quick/build_dashboard.py`로 만든다(dev 폴더에서 `python infra/quick/build_dashboard.py all`). 데이터 세트 SQL은 `quick/sql/`, 이용패턴 지역 목록은 `quick/dong_labels.txt`(행정동이 바뀌면 다시 뽑는다). 만드는 것: 데이터 세트 `gongcha-dash-*` 11개(모두 SPICE. 폐쇄 검토 2개 `closure`·`clssel`은 12-21에 직접 조회에서 바꿈), SPICE 새로고침 일정(매일 05:00 KST), 분석·대시보드 `gongcha-ops-dashboard`. 정의 JSON은 `quick/out/`에 남는다(커밋하지 않음). 2026-12-11 완료.

예산 알림은 콘솔에서 만들었다.

### MWAA Serverless에 필요한 사용자 권한
AWS 관리형 사용자 정책이 없어서(`AmazonMWAAServerlessServiceRolePolicy`는 서비스 연결 역할용 EC2 네트워크 권한뿐) 고객 관리형 정책 `gongcha-mwaa-serverless-policy`를 만들어 `jmlee-user`, `jymoon-user`에 연결했다(2026-11-29). 2026-12-10 사용자 결정으로 MWAA Serverless 작업 전부를 허용하도록 넓혔다. 내용은 `policies/gongcha-mwaa-serverless-policy.json`.
- `airflow-serverless:*` (모든 리전, 워크플로 삭제 포함)
- `iam:PassRole`: 모든 역할, `airflow-serverless.amazonaws.com`에 넘길 때만
- `iam:CreateServiceLinkedRole`: `airflow-serverless.amazonaws.com`(첫 워크플로 생성 때 서비스 연결 역할 `AWSServiceRoleForAmazonMWAAServerless` 생성)
- `logs:` 로그 그룹 생성·보존 기간, 조회(`Describe*`, `Get*`, `FilterLogEvents`), Logs Insights 쿼리, 실시간 보기(Live Tail)
- 기존 MWAA(환경형)는 읽기만(`airflow:ListEnvironments`, `GetEnvironment`, `ListTagsForResource`, 2026-12-14 추가). 환경 생성 권한은 넣지 않았다(켜 두는 동안 시간당 요금). 이 계정에 환경형 환경은 없다.
- 워크플로 로그 그룹: `/aws/mwaa-serverless/<워크플로 이름-ID>/` (워크플로별), `/aws/mwaa-serverless/gongcha-dev`

### 전처리 Glue 작업에 필요한 사용자 권한
전처리 작업자가 `gongcha-dev-glue-silver-role`을 Glue 작업에 지정할 수 있도록 고객 관리형 정책 `gongcha-passrole-glue-silver-policy`를 만들어 `jymoon-user`에 연결했다(2026-12-06). 내용은 `policies/gongcha-passrole-glue-silver-policy.json`에 있다.
- `iam:PassRole`: `gongcha-dev-glue-silver-role`을 `glue.amazonaws.com`에 넘길 때만. 다른 역할이나 다른 서비스에는 넘길 수 없다.
- 역할의 인라인 정책(`policies/gongcha-dev-glue-silver-role.json`)의 카탈로그 권한은 게시된 실버 5표의 표·파티션 갱신(`UpdatePublishedSilverCatalog`)뿐이다. silver 작업자가 배포본에 더한 문장을 2026-12-14 정책 파일에 옮겨 적어, `02_iam_roles.sh glue-silver`를 다시 돌려도 지워지지 않는다. 그 밖의 권한은 아래 관리형 정책으로 받는다.

### Quick·비용 조회 권한
Quick 과금을 확인하려고 `jmlee-user`에 인라인 정책 `gongcha-readonly-quick-cost-policy`를 넣었다(2026-12-08). 관리형 정책이 사용자당 한도(10개)에 닿아 인라인으로 넣었다. 내용은 `policies/gongcha-readonly-quick-cost-policy.json`에 있다.
- `quicksight:List*`, `Describe*`, `Search*` (조회만)
- `ce:GetCostAndUsage`, `GetCostForecast`, `GetDimensionValues` (비용 조회만)

2026-12-11 Quick 대시보드 화면 확인용으로 `jmlee-user`에 인라인 정책 `gongcha-quick-embed-policy`를 더했다(사용자 지시). 내용은 `policies/gongcha-quick-embed-policy.json`에 있다.
- `quicksight:GenerateEmbedUrlForRegisteredUser`: Quick 사용자 `jmlee-user` 자신에 대해서만(다른 Quick 사용자 이름으로 주소를 만들 수 없음). 주소는 그 사용자가 볼 수 있는 대시보드만 연다.

### Quick 서비스 역할의 분석 버킷 읽기
Quick이 S3·Athena 자료를 읽을 때 쓰는 역할 `service-role/aws-quicksight-service-role-v0`에 고객 관리형 정책 `gongcha-quick-analytics-read-policy`를 연결했다(2026-12-08, bskim 요청). 내용은 `policies/gongcha-quick-analytics-read-policy.json`에 있다.
- `s3:ListBucket`, `GetBucketLocation`: 분석 버킷 `gongcha-dev-analytics-<계정>` 전체.
- `s3:GetObject`, `GetObjectVersion`: `cleaned/*` 전체(2026-12-09 bskim 요청으로 처음의 두 경로에서 넓힘, SPICE 갱신용)와 `mart/*` 전체(2026-12-11, 골드를 Quick에서 읽으려고 더함. 정책 버전 v3). 다른 경로가 필요하면 이 파일에 더하고 `aws iam create-policy-version --set-as-default`로 반영한다(버전은 5개까지, 지금 v1·v2·v3).
- Glue 카탈로그 읽기(`gongcha_dev_mart` 포함)는 같은 역할의 AWS 관리형 정책 `AWSQuicksightAthenaAccess`가 이미 모든 데이터베이스에 준다.
- 같은 역할의 `AWSQuickSightS3Policy`는 Quick 콘솔(보안 및 권한 → S3 버킷)이 버킷을 고를 때마다 다시 쓰므로 직접 고치지 않는다. 그 정책은 이미 버전이 5개라 더 만들 수도 없다.

### 실버 Glue 역할의 관리형 정책
실버 작업이 카탈로그 반영 단계에서 `glue:GetTable` 권한이 없어 실패한 뒤, 요청마다 권한을 더하는 대신 `gongcha-dev-glue-silver-role`에 AWS 관리형 정책 `AWSGlueServiceRole`, `AmazonS3FullAccess`, `AmazonAthenaFullAccess`를 연결했다(2026-12-09, 사용자 결정: 보안보다 작업 편의 우선). 이 역할은 이제 Glue 카탈로그·S3·Athena를 모두 쓸 수 있다. `02_iam_roles.sh`는 인라인 정책만 덮어쓰므로 이 연결은 스크립트를 다시 돌려도 남는다.

### Quick 작업 권한 (whcho-user)
`whcho-user`에 고객 관리형 정책 `gongcha-quick-full-policy`를 연결했다(2026-12-11, 사용자 결정: 넉넉하게). 내용은 `policies/gongcha-quick-full-policy.json`.
- `quicksight:*` 전체와 비용 조회(`ce:GetCostAndUsage`, `GetCostForecast`, `GetDimensionValues`).
- 막은 것: Quick 계정 구독 해지·삭제(`DeleteAccountSubscription`, `Unsubscribe`), 계정 설정 변경(`UpdateAccountSettings`).
- **비용 주의:** 사용자 역할 변경(`UpdateUser`, `RegisterUser`)도 허용되므로 Pro 역할로 올리면 사용자 요금과 계정 요금(월 $250)이 붙는다.

### SageMaker 학습 권한 (jymoon-user)
2026-12-14 사용자 결정(넉넉하게)으로 만들었다.
- 실행 역할 `gongcha-dev-sagemaker-role`(신뢰: `policies/trust/sagemaker.json`)에 AWS 관리형 `AmazonSageMakerFullAccess`, `AmazonS3FullAccess`를 연결했다. 학습 데이터 읽기, 결과 쓰기, ECR 학습 이미지, CloudWatch 로그·지표가 모두 된다. `02_iam_roles.sh`로 관리하지 않는다(인라인 정책 없음).
- `jymoon-user`에 `AmazonSageMakerFullAccess`를 연결했다. 학습 작업 생성·조회, 실행 역할 전달(`iam:PassRole` → `sagemaker.amazonaws.com`)이 포함된다. S3 업로드는 `gongcha-query-permissions` 그룹의 `AmazonS3FullAccess`로 된다. 이 사용자의 관리형 정책은 이제 한도인 10개라, 더 줄 권한은 인라인 정책으로 넣는다.
- **비용 주의:** 학습 작업은 인스턴스 시간만큼, 엔드포인트·노트북·Studio 앱은 켜 두는 동안 계속 과금된다. 쓰고 나면 지운다.
- 2026-12-15: 과거 기상 자료 파일럿용으로 이 역할에 인라인 정책 `gongcha-sagemaker-weather-secret-policy`(`policies/gongcha-sagemaker-weather-secret-policy.json`)를 넣었다. `secretsmanager:GetSecretValue`를 시크릿 `gongcha/dev/source-api-keys`에만 허용한다. 시크릿은 AWS 기본 키로 암호화돼 있어 KMS 권한은 따로 필요 없다.

### EventBridge 전체 권한 (jymoon-user)
2026-12-15 사용자 결정(전체 권한)으로 인라인 정책 `gongcha-eventbridge-full-policy`(`policies/gongcha-eventbridge-full-policy.json`)를 넣었다. 관리형 정책이 한도(10개)라 `AmazonEventBridgeFullAccess` 대신 같은 범위를 인라인으로 썼다.
- `events:*`, `schemas:*`, `scheduler:*`, `pipes:*` 전부, EventBridge·Scheduler·Pipes로 넘기는 `iam:PassRole`.
- 이 정책 때문에 아래 "실버 검증 경보 권한"의 EventBridge 제한(규칙 이름 `gongcha-dev-silver-*`, 대상은 실버 토픽만)은 더 이상 실제로 걸리지 않는다. 다른 팀의 규칙도 고치거나 지울 수 있다.

### SNS 전체 권한 (jymoon-user)
2026-12-21 사용자 결정(전체 권한)으로 인라인 정책 `gongcha-sns-full-policy`(`policies/gongcha-sns-full-policy.json`, `sns:*` 전부)를 넣었다. 요청은 실버 토픽의 `sns:ListTagsForResource`(콘솔 화면 캡처용)였다. 관리형 정책 한도(10개) 때문에 `AmazonSNSFullAccess` 대신 인라인으로 썼다.
- 이 정책 때문에 "실버 검증 경보 권한"의 SNS 제한(구독은 이메일만, 토픽 정책은 실버 토픽만)도 더 이상 걸리지 않는다. 모든 토픽의 정책·구독을 바꾸거나 지우고, 직접 게시(`sns:Publish`)할 수 있다.

### 실버 역할의 정책을 직접 고치는 권한
전처리 자동화 작업자가 두 역할의 인라인 정책을 직접 고칠 수 있도록 고객 관리형 정책 `gongcha-edit-silver-roles-policy`를 만들어 `jymoon-user`에 연결했다(2026-12-08, 사용자 결정). 내용은 `policies/gongcha-edit-silver-roles-policy.json`에 있다.
- `iam:GetRolePolicy`, `iam:PutRolePolicy`: `gongcha-dev-glue-silver-role`, `gongcha-dev-mwaa-role`만. 삭제(`DeleteRolePolicy`)와 관리형 정책 연결(`AttachRolePolicy`)은 없다.
- **주의:** 이 사용자는 두 역할을 PassRole로 직접 쓸 수 있으므로, 역할에 넓은 정책을 써 넣고 그 역할로 작업을 돌리면 사실상 모든 권한을 얻을 수 있다. 위험을 알고 부여했다.
- **저장소와 어긋날 수 있다:** `02_iam_roles.sh glue-silver` 또는 `mwaa`를 돌리면 `policies/<역할>.json` 내용으로 인라인 정책을 덮어쓴다. 직접 고친 내용은 같은 파일에도 반영해야 사라지지 않는다. 스크립트를 돌리기 전에 실제 정책과 파일을 대조할 것.

### 실버 검증 경보 권한
실버 계층 검증용 CloudWatch 경보를 전처리 작업자가 직접 만들도록 고객 관리형 정책 `gongcha-silver-alarms-policy`를 만들어 `jymoon-user`에 연결했다(2026-12-08). 내용은 `policies/gongcha-silver-alarms-policy.json`에 있다.
- **경보 이름은 `gongcha-dev-silver-`로 시작해야 한다.** 알림 토픽 `gongcha-dev-alerts`의 정책은 `gongcha-dev-live-*`, `gongcha-dev-batch-*`, `gongcha-dev-silver-*` 경보만 게시를 허용한다(`09_alerts.sh`). 다른 이름의 경보는 상태가 바뀌어도 메일이 오지 않는다.
- 조회: 경보·경보 기록·지표 목록(`DescribeAlarms`, `DescribeAlarmHistory`, `DescribeAlarmsForMetric`, `ListMetrics`, `ListTagsForResource`), 토픽 목록(`sns:ListTopics`), 알림 토픽의 속성과 구독(`sns:GetTopicAttributes`, `sns:ListSubscriptionsByTopic`).
- 변경: `gongcha-dev-silver-*` 경보의 생성·수정(`PutMetricAlarm`, 동작은 `gongcha-dev-alerts` 게시만), 태그, 삭제.
- EventBridge 규칙 조회(`events:ListRules`, `DescribeRule`, `ListTargetsByRule`, `TestEventPattern`).
- **실버 전용 알림(2026-12-08 추가, 12-09 확장):** 토픽 `gongcha-dev-silver-alerts`를 `09_alerts.sh`로 만들었다. 토픽 정책은 `gongcha-dev-silver-*` 규칙과 `gongcha-dev-silver-*` 경보의 게시만 허용한다. 작업자는 `gongcha-dev-silver-*` 규칙을 생성·수정·삭제·활성화할 수 있고(`PutRule` 등), 대상은 `gongcha-dev-silver-alerts` 토픽만 지정할 수 있다(`events:TargetArn` 조건). 실버 토픽의 정책 수정(`sns:SetTopicAttributes`)도 허용한다(팀원 `10_silver_alerts.sh`가 토픽 정책에 규칙 4개를 넣는다). 토픽 구독은 작업자가 이메일로 직접 추가·해지한다(`sns:Subscribe`, `Unsubscribe`, 이메일 프로토콜만). 실버 경보의 동작으로는 두 토픽 모두 쓸 수 있다. 팀원 브랜치의 `gongcha-dev-silver-alert-deploy-policy.json`은 따로 만들지 않고 이 정책에 합쳤다(사용자 관리형 정책 한도 10개 중 9개 사용).
- **참고:** 이 사용자는 `gongcha-query-permissions` 그룹의 `AmazonAthenaFullAccess`로 이미 모든 경보의 `PutMetricAlarm`·`DeleteAlarms`와 `sns:ListTopics`·`GetTopicAttributes`를 갖고 있다. 위의 이름 제한은 그 그룹 권한을 줄일 때 비로소 효력이 있다.

워크플로 수동 실행: `aws mwaa-serverless start-workflow-run --workflow-arn <ARN>` (ARN은 `aws mwaa-serverless list-workflows`). 상태는 `get-workflow-run --workflow-arn <ARN> --run-id <RunId> --query RunDetail.RunState`.

## 원본 조회 (Athena)
- 작업 그룹 `gongcha-dev`, 데이터베이스 `gongcha_dev_raw`를 고른다. 콘솔 쿼리 편집기 또는 `lib.sh`의 `athena_sql`.
- **파티션 조건을 넣는다.** 원본은 gzip JSON이라 조건 없이 대여 전체를 읽으면 22GB로 스캔 한도(10GB)에 걸린다. 예: `SELECT count(*) FROM rent WHERE dt BETWEEN '2025-05-01' AND '2025-05-31'`
- 파티션 열: 대여·재고 `dt`(yyyy-MM-dd), ASOS·버스·지하철 월별·생활인구 `ym`(yyyy-MM), 스냅샷 원천 `snapshot`(yyyy-MM-dd), 실시간 `dt` + `hour`(00~23), `batch_status`는 `src`(원천 키).
- 수집을 멈춘 원천(`asos`, `resident`, `living_population`, `culture_events`, `city_data`, `weather_grid`)의 자료는 원본 버킷의 `unused/` 아래로 옮겼고 Athena 테이블은 지웠다(2026-12-07). 다시 조회하려면 `catalog/unused/`의 DDL을 쓴다.
- city_data의 중첩 항목은 JSON 문자열이고 안의 키는 소문자다: `json_extract_scalar(live_ppltn_stts, '$[0].area_congest_lvl')`.
- 행 수 대조: `bash sql/validation/run_raw_counts.sh [테이블 ...]` — 파티션별 행 수를 `batch_status`와 비교한다.

## 실시간 수집

- 확인: `aws s3 ls s3://gongcha-dev-raw-<계정>/raw/live/station_live/ --recursive | tail`
- 결측 회차: `raw/live_status/<원천>/failed/`
- 일정 멈추기: `SCHEDULE_STATE=DISABLED bash infra/10_realtime.sh` (다시 켜기는 `ENABLED`)
- 한 회차 직접 실행: `aws lambda invoke --function-name gongcha-dev-live-collector --cli-binary-format raw-in-base64-out --payload '{"source":"station_live"}' out.json`

## 실시간 지도

- 지금 게시본: `aws s3 cp s3://gongcha-dev-map-<계정>/live/latest.json - | gunzip | head -c 600` (gzip으로 저장, 화면은 그대로 풀어 읽음)
- 기준값: `aws s3 cp s3://gongcha-dev-map-<계정>/base/latest.json -` (골드 작업이 매일 바꿈)
- 한 회차 직접 실행: `aws lambda invoke --function-name gongcha-dev-map-publisher --cli-binary-format raw-in-base64-out --payload '{"round":"YYYYMMDDTHHMM"}' out.json` (지금 게시본보다 오래된 회차는 버린다)
- 기준값만 다시 내보내기(내보내기만 실패한 날): `aws glue start-job-run --job-name gongcha-dev-etl-mart --arguments '{"--export-only":"true"}'`
- 알림 끄기·켜기: `TRIGGER=off bash infra/12_map.sh` / `bash infra/12_map.sh`

## 주기 수집 실행 (MWAA 연결 전까지 수동, 연결 후에는 워크플로가 실행)

재처리 구간은 **일 단위 원천(`rent`, `stock_hourly`)은 "마지막으로 게시에 성공한 날짜의 3일 전 ~ 어제"**다(`--window_base published`, 2026-12-14부터 기본, 기획안 4장). 게시일은 ops `state/last_published.json`이고, 골드 작업이 마트 교체와 지도 기준값 내보내기를 모두 마친 뒤 이번 마트의 대여·재고 마지막 날 중 이른 날로 덮어쓴다. 그래서 실버·골드가 실패한 날은 다음 게시가 성공할 때까지 매일 다시 받는다. 월 단위 관측 원천(`kma_station_info`)은 전처럼 "그 원천에서 마지막으로 수집에 성공한 날짜의 3일 전 ~ 어제"(`collected`)다. 두 방식 모두 최근 14일(월 단위 원천은 이번 달과 앞선 2개월) 안에 완료 기록이 없는 날이 있으면 그날부터 받는다. 그래서 중간의 하루만 계속 실패해도 구간에서 빠지지 않고, 14일 동안 매일 실패 메일이 온다. `published`도 구간 시작은 최대 14일 전까지다(실패한 날이 게시를 막아 게시일이 멈춰도 구간이 끝없이 넓어지지 않게, 2026-12-14). 예전 규칙으로 돌리려면 `--window_base collected`를 준다.

```sh
# 재처리 구간 자동 계산
aws glue start-job-run --job-name gongcha-dev-collect --arguments '{"--source":"rent"}'
# 구간만 확인하고 수집은 하지 않음
aws glue start-job-run --job-name gongcha-dev-collect --arguments '{"--source":"rent","--plan_only":"true"}'
# 구간 직접 지정
aws glue start-job-run --job-name gongcha-dev-collect --arguments '{"--source":"rent","--start":"2026-11-22","--end":"2026-11-28"}'
# 결과 확인
aws glue get-job-runs --job-name gongcha-dev-collect --max-results 5
```

원천: 매일 `rent`, `stock_hourly`, `station` / 매월 `bus_monthly`, `metro_monthly`, `metro_station_master`, `bus_stop_locations`, `kma_station_info`(기상청 지점정보), `kma_aws_daily`(기상청 월보, 최근 4개월) (`asos`, `resident`는 2026-12-02, `culture_events`는 2026-12-03, `work`, `kbo_games`는 2026-12-10 수집 제외)

로컬 시험(S3 대신 로컬 폴더):

```sh
uv run --no-project --python 3.9 --with boto3 python src/glue/collect/collect.py --source rent \
  --start 2026-11-22 --end 2026-11-25 --local_dir /tmp/collect_test
```

## 기상청 AWS 일별 과거분 적재 (2026-12-04)
방재기상월보는 2010-01부터 약 3개월 늦게 발간된다. 과거분은 로컬에서 수집 코드를 그대로 실행해 S3 경로 구조로 저장한 뒤 올린다.

```sh
# 수집 (키는 환경 변수로만 넘긴다)
KMA_APIHUB_KEY=… python3 src/glue/collect/collect.py --source kma_station_info --local_dir ../데이터검증/raw/기상청_AWS/s3_적재본 --start 2010-01-01 --end <어제>
KMA_APIHUB_KEY=… python3 src/glue/collect/collect.py --source kma_aws_daily    --local_dir ../데이터검증/raw/기상청_AWS/s3_적재본 --start 2010-01-01 --end 2026-09-30
# 업로드 (raw/batch, raw/batch_status 아래만)
aws s3 cp ../데이터검증/raw/기상청_AWS/s3_적재본/raw/ s3://gongcha-dev-raw-<계정>/raw/ --recursive
```
