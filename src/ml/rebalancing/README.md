# 재배치 ML 첫 구현

기존 Gold 평균 프로필과 2시간 재배치 판정은 학습 입력으로 사용하지 않는다. Silver의 `rent`와 `stock_hourly`에서 15시 대여소별 학습 행을 직접 추출하고, 1·2·3·4시간의 순유출(`대여−반납`)을 예측한다. 재배치 규칙 변경은 평가 결과와 차량 운영 조건을 확인한 뒤 진행한다.

## 진행 순서와 확인할 결과

| 단계 | 실행 내용 | 직접 확인할 것 | 현재 상태 |
| --- | --- | --- | --- |
| 1 | Silver `rent`·`stock_hourly`에서 추출 | Athena 쿼리 성공, S3 Parquet 파일, 대여소·날짜 범위 | AWS 실행 대기 |
| 2 | 날짜 경계로 분할 | `split_manifest.json`의 기간·날짜 수·행 수, `train < validation < test` | 코드 구현·합성 데이터 확인 |
| 3 | 예측 시간별 모델 학습 | 로그의 `HORIZON_START`와 모델별 `MODEL_DONE`, 각 모델 검증 MAE | 코드 구현·합성 데이터 확인 |
| 4 | 시간별 최종 평가 | `evaluation.json`의 1·2·3·4시간 검증 결과와 각 시간의 선택 모델 테스트 결과 | 코드 구현·합성 데이터 확인 |
| 5 | 재배치 규칙 결정 | 차량 도착 시간, 품절 포착, 잘못된 회수 위험을 함께 검토 | 평가 후 진행 |

**데이터 분할 기준** (AWS Silver 재고 파티션 확인 후 정함):

| 용도 | 날짜 | 사용 방식 |
| --- | --- | --- |
| 학습 | 2023-07-23~2025-07-22 | 2년의 계절 주기로 모델 파라미터 학습 |
| 검증 | 2025-07-23~2026-07-22 | 1년의 계절 주기로 1·2·3·4시간 각각 모델 비교·선택 |
| 최종 시험 | 2026-07-23~2026-11-30 | 선택한 모델의 미사용 미래 기간 성능 확인 |

Silver 정시 재고는 2023-07-23부터 파티션이 있으며 2023-09-08~09-13의 6일은 파티션이 없다. 누락일은 학습 행 수에 드러나도록 한다. 2024-01-01~2026-11-30에는 날짜 파티션이 연속으로 있다. 모든 행은 15시를 기준으로 과거 11~15시 정보만 입력에 쓴다. 월과 연중 위치의 주기형 피처를 넣어 계절성을 학습한다. 가장 긴 목표값도 당일 19시까지이므로 날짜 분할 경계를 넘지 않는다. 같은 날짜의 대여소 행은 모두 같은 분할에 둔다. 최종 시험 데이터로 모델을 고르지 않는다.

## 실행

1. Athena UNLOAD SQL 확인:

   ```sh
   python3 src/ml/rebalancing/export.py --from-date 2023-07-23 --to-date 2026-11-30 \
     --output-uri s3://YOUR-BUCKET/ml/rebalancing/experiment-001/ --dry-run
   ```

2. 같은 명령에서 `--dry-run`을 제거해 Silver 데이터셋을 S3 Parquet으로 추출한다. 월별로 쿼리를 나눠 `month=YYYY-MM/`에 쓰고, 로그에 쿼리 ID·스캔 용량을 남긴다. 출력 경로는 비어 있어야 한다. 날짜 범위는 Silver 재고와 대여 이력이 모두 있는 기간으로 정한다.

3. SageMaker 작업 설정 확인 후 실행:

   ```sh
   python3 src/ml/rebalancing/launch.py --role-arn arn:aws:iam::ACCOUNT:role/YOUR-SAGEMAKER-ROLE \
     --input-uri s3://YOUR-BUCKET/ml/rebalancing/experiment-001/ \
     --output-uri s3://YOUR-BUCKET/ml/rebalancing/models/ \
     --train-end 2025-07-22 --validation-end 2026-07-22 --dry-run
   ```

   `--dry-run`을 제거하면 Scikit-learn 1.4-2 컨테이너에서 학습한다. `source_dir`의 `requirements.txt`로 XGBoost·LightGBM·CatBoost를 설치한다. 학습 역할에는 입력 S3 읽기, 출력 S3 쓰기, CloudWatch 로그 권한이 필요하다.

4. 모델 아티팩트의 `split_manifest.json`에서 실제 분할 기간·행 수를 먼저 확인한다. `evaluation.json`에서 시간별 검증 결과와 마지막 기간 테스트 결과를 비교한다. 시간 범위는 이 코드가 자동 확정하지 않는다. 차량 도착 시간과 잘못된 회수 위험을 함께 보고 결정한다.

## 결과와 한계

- 후보 모델: 전체 평균, Ridge, Random Forest, HistGradientBoosting, XGBoost, LightGBM, CatBoost.
- 같은 날짜 분할과 입력 피처로 각 시간을 비교한다. 테스트 기간은 시간별 검증 최저 MAE 모델에만 사용한다.
- 학습 행이 기본 상한 200,000개를 넘으면 고정 시드로 학습 기간 전체에서 표본을 뽑는다. 원본·사용 행 수를 로그와 결과에 남긴다. 검증·시험 기간은 표본을 뽑지 않는다.
- `observed_zero_recall_proxy`는 실제 0대 관측을 얼마나 포착하는지, `unsafe_recovery_proxy`는 회수 판정 이후 5대 미만 관측 비율을 본다. 과거 재배치 기록과 관측되지 않은 수요가 없으므로 실제 개입 효과로 해석하지 않는다.
- 입력은 15시 재고와 11~15시 대여·반납 흐름만 쓴다. 미래 관측 재고는 평가에만 사용한다.
- 데이터 추출에는 Athena 비용, 학습에는 SageMaker 작업 비용이 발생한다. 먼저 짧은 기간으로 스키마와 작업 성공을 확인한다.
