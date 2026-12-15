# 실험 2: 가까운 관측소 날씨 전체 입력

> 상태: 학습 전. 과거 정시 KMA 관측 수집에 필요한 SageMaker 실행 역할의 시크릿 읽기 권한을 기다린다.

## 비교 범위

- 실험 1과 같은 대여소×정시, 학습 2023-07-23~2025-07-22, 검증 2025-07-23~2026-07-22을 유지한다. 날씨 자료가 없는 행은 양쪽 모델에서 똑같이 제외하고, 동일 행·표본으로 기존 입력과 날씨 추가 입력을 다시 학습시켜 비교한다.
- 새 입력은 대여소별 최근접 KMA 관측소의 판단 시각 직전 관측에서 만든다: 기온 실측값, 기온 4구간(5℃ 미만·5~15℃·15~25℃·25℃ 이상), 그날 현재까지 누적 강수량, 비 여부(1mm 미만/이상), 강수 감지 여부. 주말/평일도 기존 요일에서 계산해 함께 넣는다.
- 과거 하루가 끝난 뒤 확정되는 `aws.rn_day`·`aws.ta_day`는 그날 낮 시간의 입력으로 사용하지 않는다. 이는 미래 정보 누출이다.
- 1차 비교 지표는 같은 예측 시간의 검증 MAE다. 품절 포착률과 회수 위험 대리지표도 함께 보고, 재배치 이동 추천은 별도의 운영 제약 단계에서 평가한다.
- 실험 1은 4개 예측 시간의 시험 결과를 모두 확인했으므로 해당 기간을 새 모델 선택용 독립 시험으로 다시 취급하지 않는다.

## 데이터 준비 확인

- Silver `aws` 일별 최종 자료: 2023-07-01~2026-09-30, 27개 관측소. 시간별 입력에는 부적합.
- `raw/live/kma_aws_minute`: 2026-12-05부터 쌓여 실험의 2년 학습 기간을 덮지 못한다.
- Athena 쿼리 `4d7cd50f-56db-4eb3-b612-8348dee83bdb`으로 전 기간 재고의 대여소 좌표와 27개 기상 관측소 좌표의 최근접 연결을 계산했다. 결과: 2,945개 대여소, 연결 관측소 27개, 거리 95백분위 3.74km·최대 6.84km, 누락 0개. S3: `s3://gongcha-dev-analytics-786221173318/ml/rebalancing/weather-station-map/experiment-002/`.
- 기존 `station_base` 연결값만 사용하면 확인한 세 월별 표본의 재고 행 약 93~94%만 연결돼 과거 대여소가 빠진다.
- 기상청 [AWS 매분자료 조회](https://apihub.kma.go.kr/apiList.do?seqApi=2&seqApiSub=239)는 과거 시각과 전체 지점 조회를 지원한다. `weather_backfill.py`는 판단 시각 5분 전의 관측을 하루 단위 Parquet으로 저장하도록 준비했다. 역사적 기간 조회 성공과 호출 한도는 짧은 파일럿에서 확인해야 한다.
- `compare_weather.py`는 동일한 날씨 연결 행에서 기존 입력과 날씨 추가 입력을 각각 다시 학습·검증한다. 온도 구간과 1mm 강수 기준의 경계 테스트를 통과했다. 시험 기간은 이 비교에서 점수화하지 않는다.

## 현재 막힌 권한과 다음 실행

- `jymoon-user`의 `lambda:CreateFunction`과 `secretsmanager:GetSecretValue`는 AccessDenied로 확인했다. 운영 중인 실시간 Lambda를 과거 시각으로 호출하면 최신 상태를 바꿀 수 있어 사용하지 않는다.
- `gongcha-dev-sagemaker-role`에는 현재 `AmazonSageMakerFullAccess`와 `AmazonS3FullAccess`만 연결돼 있다. KMA 키 시크릿 `gongcha/dev/source-api-keys`는 SageMaker 관리형 정책의 허용 대상이 아니다.
- 팀장이 `gongcha-dev-sagemaker-role`에 [최소 권한 정책](../../../infra/policies/gongcha-sagemaker-weather-secret-policy.json)의 `secretsmanager:GetSecretValue`를 해당 시크릿에만 추가하면, 1일 파일럿으로 API 응답·관측소·결측률을 검증한 뒤 전체 기간 백필을 진행한다.

