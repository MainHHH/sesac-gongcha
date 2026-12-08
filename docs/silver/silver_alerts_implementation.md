# Silver 실패 알림 구현

## 알림 4개

| 알림 | 이벤트 조건 | 재시도 기준 |
| --- | --- | --- |
| 전처리·검증 실패 | `preprocess_validate_silver_*` 태스크 최종 실패 | MWAA 재시도 종료 뒤 실패 이벤트 수신 |
| 게시 실패 | `publish_silver_*` 태스크 최종 실패 | 게시 단계 재시도 종료 뒤 실패 이벤트 수신 |
| Catalog 갱신 실패 | `catalog_silver_*` 태스크 최종 실패 | Catalog 단계 재시도 종료 뒤 실패 이벤트 수신 |
| 수동 Glue 실패 | `gongcha-dev-silver-manual` 작업의 `FAILED` 또는 `TIMEOUT` | Glue 재시도 없이 최종 상태 수신 |

성공 알림은 보내지 않는다. 기존 SNS 토픽 `gongcha-dev-silver-alerts`를 공유하고 기존 전체 Silver 실패 규칙은 유지한다.

## 통합 워크플로

Silver 원천은 수집 의존성을 충족한 뒤 동일한 순서로 처리한다.

1. 전처리·품질 검증 후 immutable 후보 데이터 저장 (`preprocess_validate_silver_<source>`)
2. 검증된 후보를 current manifest로 게시 (`publish_silver_<source>`)
3. Glue Catalog 테이블 또는 파티션을 갱신하고 확인 (`catalog_silver_<source>`)

첫 단계가 후보 데이터를 저장하므로 게시 단계에서 Spark 변환을 다시 실행하지 않는다. `rent`는 기존 Athena/Gold 경로 `cleaned/rent/dt=...`를 유지하며 게시 단계에서 후보 파일을 해당 경로로 복사한다. stock과 AWS weather는 current manifest별 Glue 파티션을 반영하고 bus·metro는 최신 버전 경로를 테이블 LOCATION으로 갱신한다. `work`는 기존 projection 동기화를 Catalog 단계에서 수행한다.

수정한 YAML은 `src/workflows/silver-review/`의 검토용 일일·월간·분기 워크플로다. 실제 AWS workflow와 알림 규칙은 권한을 받은 뒤 배포해야 한다.

## 최소 권한

알림 배포에는 `infra/policies/gongcha-dev-silver-alert-deploy-policy.json` 권한이 필요하다. Glue Silver 실행 역할에는 테이블별 `GetTable`, `UpdateTable`, `GetPartition`, `CreatePartition`, `UpdatePartition` 권한이 필요하다.
