# Silver 실패 알림 구현과 분리 근거

## 왜 4개인가

자동 Silver 처리는 `prepare → publish → catalog`의 세 태스크로 이어진다. 실패 후 확인할 상태와 다시 실행할 범위가 서로 달라 자동 실패 알림을 세 종류로 분리했다. 수동 Glue 실행은 MWAA 태스크 실패 이벤트가 발생하지 않으므로 네 번째 규칙으로 감시한다. 네 규칙은 하나의 SNS 주제 `gongcha-dev-silver-alerts`를 공유한다.

| 알림 | 감지 조건 | 분리한 이유와 첫 확인 대상 |
| --- | --- | --- |
| 전처리·검증 | `preprocess_validate_silver_*`의 `MWAA Serverless Task Failed` | 원천 입력·변환·품질 검증 또는 후보 저장 단계의 실패다. 게시 전이므로 입력 파티션, 검증 로그와 후보 데이터를 확인한다. 전처리와 검증은 한 태스크이므로 알림도 하나다. |
| Silver 게시 | `publish_silver_*`의 같은 최종 실패 이벤트 | 후보 데이터의 게시와 current manifest 갱신 단계다. 후보가 이미 만들어졌을 수 있으므로 게시 경로와 manifest를 확인한 뒤 해당 단계를 복구한다. |
| Catalog 갱신 | `catalog_silver_*`의 같은 최종 실패 이벤트 | S3 게시 뒤 Glue 테이블·파티션 반영 단계다. 데이터와 manifest가 유효할 수 있으므로 이를 확인하고 Catalog 단계부터 복구한다. |
| 수동 실행 | `gongcha-dev-silver-manual` Glue 작업의 `FAILED` 또는 `TIMEOUT` | MWAA 밖에서 직접 실행한 작업은 위 세 규칙으로 감지할 수 없다. 작업 이름으로 자동 배치와 구별한다. |

자동 규칙은 MWAA의 `Task Failed` 이벤트를 사용해 태스크 재시도가 끝난 뒤의 실패를 감지한다. 성공 이벤트와 재시도 중 이벤트는 조건에 넣지 않았다. 수동 전용 Glue 작업의 설정은 `MaxRetries=0`을 전제로 한다. 이 설정을 바꾸면 최종 실패 판단도 다시 검토해야 한다.

## 워크플로와 규칙 연결

Silver 원천은 수집 의존성을 충족한 뒤 같은 순서로 처리한다.

1. `preprocess_validate_silver_<source>`: Spark 전처리·품질 검증 후 immutable 후보 데이터 저장
2. `publish_silver_<source>`: 검증된 후보를 게시하고 current manifest 갱신
3. `catalog_silver_<source>`: Glue Catalog 테이블 또는 파티션 갱신·확인

첫 단계가 후보 데이터를 저장하므로 게시 단계에서 Spark 변환을 다시 실행하지 않는다. `rent`는 기존 Athena/Gold 경로 `cleaned/rent/dt=...`를 유지하며 게시 단계에서 후보 파일을 해당 경로로 복사한다. 단계별 태스크 ID 접두사가 EventBridge 규칙의 `detail.taskId` 조건과 일치해야 알림이 온다. 워크플로 정의는 `src/workflows/silver-review/`, 규칙 배포 코드는 `infra/10_silver_alerts.sh`, 메시지는 `infra/alerts/`에 있다.

## 배포 및 검증 상태 (2026-12-09 KST)

`silver-layer-expansion` 브랜치의 배포 스크립트로 네 EventBridge 규칙을 `ap-northeast-2`에 구성했다. 네 규칙 모두 `ENABLED`이고 SNS 대상은 `gongcha-dev-silver-alerts`다. 구독이 확인된 이메일은 1개다. 규칙별 예시 이벤트 매칭과 무관한 작업의 제외를 `TestEventPattern`으로 확인했다.

실제 AWS 실패 이벤트와 메일 수신도 다음과 같이 확인했다.

| 규칙 | AWS 실패 시험 | 메일 수신 |
| --- | --- | --- |
| 전처리·검증 | 수동 전용 MWAA 테스트 워크플로의 `preprocess_validate_silver_alert_test` 태스크가 최종 `FAILED` | 확인 |
| 게시 | 같은 워크플로의 `publish_silver_alert_test` 태스크가 최종 `FAILED` | 확인 |
| Catalog 갱신 | 같은 워크플로의 `catalog_silver_alert_test` 태스크가 최종 `FAILED` | 확인 |
| 수동 실행 | `gongcha-dev-silver-manual` Glue 작업을 잘못된 `--mode`로 실행해 `FAILED` | 두 번째 시험에서 확인 |

세 MWAA 시험 태스크는 예약 없는 테스트 워크플로에서 Bash 명령으로 의도적으로 실패시켰다(실행 ID `TwWuyhSFjSPI8kk`). 실제 Silver 전처리·게시·Catalog 데이터 작업을 실패시킨 시험은 아니다. 시험 뒤 워크플로 정의는 원래 버전으로 복구했다. 수동 Glue 시험은 유효하지 않은 모드가 인자 파싱에서 거부되도록 했으며 데이터 게시 전에 종료됐다. 첫 수동 시험에서는 메일이 확인되지 않아 입력 변환기에서 선택적인 `detail.message` 필드를 제거했다. 두 번째 시험(`jr_c43059ec70dd95fb8e1652ed13da36ca370b7f95728e5257027ff513b1e361e4`)의 메일 수신을 확인했다. 첫 메일 누락의 정확한 원인은 전달 지표 조회 권한이 없어 확정하지 못했다.

2026-12-09에 공통 Silver Glue 작업과 일일·월간 워크플로의 세 단계 정의를 AWS에 배포했다. 두 워크플로는 `READY`·예약 상태이며 기존 `silver_*` 단일 태스크는 새 정의에서 제거됐다. 분기 워크플로는 Raw 수집만 유지한다. 다음 검증은 실제 예약 실행에서 세 단계가 정상 완료되고 current manifest 및 Glue Catalog가 예상 결과를 가리키는지 확인하는 것이다. 기존 `gongcha-dev-silver-task-failure` 규칙과 공통 배치 실패 규칙은 유지돼 있으므로 워크플로 실패 시 공통 알림이 추가로 갈 수 있다.

## 권한

규칙 배포 권한 범위는 `infra/policies/gongcha-dev-silver-alert-deploy-policy.json`에 있다. Glue Silver 실행 역할에는 대상 테이블의 `GetTable`, `UpdateTable`, `GetPartition`, `CreatePartition`, `UpdatePartition` 권한이 필요하다.
