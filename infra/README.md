# 공차 인프라 구축 스크립트

AWS CLI 스크립트로 인프라를 만든다(Terraform 미사용). 이름과 경로는 [인프라 이름 규칙](../docs/인프라_이름규칙.md), 폴더 규칙은 [저장소 폴더 구조](../docs/저장소_폴더구조.md)를 따른다. 모든 스크립트는 여러 번 실행해도 안전하다.

## 실행 전
- 저장소 루트에서 실행한다: `bash infra/01_s3.sh`
- AWS CLI 자격증명이 팀 계정(서울 리전)을 가리켜야 한다. `env.sh`가 계정 ID를 조회해 이름을 만든다.
- **사람(IAM 사용자·그룹)의 권한은 스크립트로 바꾸지 않는다.** 권한이 부족하면 콘솔에서 요청·처리한다.

## 실행 순서와 결과

| 순서 | 스크립트 | 만드는 것 | 상태 (2026-11-29) |
| --- | --- | --- | --- |
| 01 | `01_s3.sh` | ops 버킷 `gongcha-dev-ops-{계정}`(퍼블릭 차단, 암호화, 버전 관리, 수명주기 `s3/ops-lifecycle.json`, 태그). 원본 버킷 버전 관리와 수명주기 `s3/raw-lifecycle.json` | 완료 |
| 02 | `02_iam_roles.sh` | 실행 역할 `gongcha-dev-glue-collect-role`과 인라인 정책 `gongcha-dev-glue-collect-policy`(`policies/gongcha-dev-glue-collect-role.json`) | 완료(사용자 승인 후 생성) |
| 03 | — | 시크릿 `gongcha/dev/source-api-keys`. **콘솔에서 직접 만든다**(키 `seoul_open_data`, `data_go_kr`) | 완료(콘솔) |
| 04 | `04_initial_load.sh` | 최초 적재: 로컬 적재본 → `raw/batch/`, `raw/batch_status/`, 표식 `raw/_initial_load.json` | 완료(15,802개, 37.70GB) |
| 07 | `07_glue_jobs.sh` | 스크립트 업로드(ops `glue-scripts/`), 상태 초기값 `state/last_published.json`(없을 때만, 2026-11-25), Glue 작업 `gongcha-dev-collect`, 로그 보존 14일 | 완료. 로그 보존은 권한 부족으로 미설정 |

예산 알림은 콘솔에서 만들었다.

## 주기 수집 실행 (MWAA 연결 전까지 수동)

재처리 구간은 기본으로 **"그 원천에서 마지막으로 수집에 성공한 날짜의 3일 전 ~ 어제"**다(`--window_base collected`). 매일 돌리면 4일이고, 며칠 빠지면 빠진 날까지 받는다. 기획안 4장의 "마지막 게시 성공일 기준"(`--window_base published`)은 정제·게시 단계가 생기면 쓴다(2026-11-29 결정, 그 전까지의 임시 규칙).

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

원천: 매일 `rent`, `stock_hourly`, `asos`, `culture_events`, `station` / 매월 `bus_monthly`, `metro_monthly`, `metro_station_master`, `bus_stop_locations` / 분기 `work`, `resident`.

로컬 시험(S3 대신 로컬 폴더):

```sh
uv run --no-project --python 3.9 --with boto3 python src/glue/collect/collect.py --source rent \
  --start 2026-11-22 --end 2026-11-25 --local_dir /tmp/collect_test
```
