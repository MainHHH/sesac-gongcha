# Silver 실패 알림 구현

## 알림 4개

| 알림 | 이벤트 조건 | 중복·재시도 기준 |
| --- | --- | --- |
| 전처리 실패 | MWAA 태스크 ID가 `preprocess_silver_*`인 최종 실패 | Airflow 재시도 종료 후 발생하는 `MWAA Serverless Task Failed`만 수신 |
| 품질 검증 실패 | 태스크 ID가 `validate_silver_*`인 최종 실패 | 위와 동일 |
| 게시·카탈로그 갱신 실패 | 태스크 ID가 `publish_catalog_silver_*`인 최종 실패 | 위와 동일. 게시 뒤 카탈로그 갱신이 실패했을 수 있으므로 재실행 전에 S3 manifest와 테이블 위치 확인 |
| 수동 Glue 실패 | `gongcha-dev-silver-manual` 작업의 `FAILED` 또는 `TIMEOUT` | Glue 작업의 `MaxRetries=0`; 각 실행의 최종 상태 이벤트만 수신 |

네 규칙은 기존 `gongcha-dev-silver-alerts` SNS 토픽을 공유합니다. 성공 알림은 보내지 않습니다. 기존 `gongcha-dev-silver-task-failure` 규칙은 현재 배포 워크플로용 기존 경로로 보존합니다.

## 배포 순서와 현재 범위

1. `infra/10_silver_alerts.sh`를 실행해 SNS 정책과 네 EventBridge 규칙을 적용합니다.
2. 자동 규칙이 실제 알림을 분류하도록 MWAA 워크플로 태스크 ID를 위 접두사에 맞춥니다.
3. 재시도 중인 이벤트와 최종 실패 이벤트를 각각 확인하고, 네 최종 실패 유형이 각기 한 알림으로 라우팅되는지 점검합니다.

현재 AWS에 배포된 일일 워크플로는 `silver_rent` 등 단일 Silver 태스크를 사용하고 있어, 자동 규칙 세 개는 워크플로 태스크 분리가 배포된 후 작동합니다. 이 세 단계 규칙을 먼저 만들더라도 현재 태스크가 새 규칙에 매치되지는 않습니다. 기존 전체 Silver 실패 규칙은 계속 활성화되어 있어 기존 태스크 보호는 유지됩니다.

## 실행 사용자에게 필요한 최소 IAM 권한

배포 스크립트는 SNS 토픽 정책과 네 규칙만 갱신합니다. 실행 주체에 다음 권한이 필요합니다.

- `events:PutRule`, `events:PutTargets` — `arn:aws:events:ap-northeast-2:786221173318:rule/gongcha-dev-silver-*`
- `sns:CreateTopic`, `sns:GetTopicAttributes`, `sns:SetTopicAttributes`, `sns:ListSubscriptionsByTopic`, `sns:Subscribe` — `arn:aws:sns:ap-northeast-2:786221173318:gongcha-dev-silver-alerts`

이 저장소 변경만으로 AWS IAM 권한이 부여되지는 않습니다. 권한 부여 후 스크립트를 실행하고, 수신 시험은 예약 없는 테스트 워크플로에서 합니다.
