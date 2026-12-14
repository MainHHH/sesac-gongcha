# 재배치 ML 첫 구현

기존 Gold 평균 프로필과 2시간 재배치 판정은 학습 입력으로 사용하지 않는다. Silver의 `rent`와 `stock_hourly`에서 15시 대여소별 학습 행을 직접 추출하고, 1·2·3·4시간의 순유출(`대여−반납`)을 예측한다. 재배치 규칙 변경은 평가 결과와 차량 운영 조건을 확인한 뒤 진행한다.

## 실행

1. Athena UNLOAD SQL 확인:

   ```sh
   python3 src/ml/rebalancing/export.py --from-date 2026-01-01 --to-date 2026-06-30 \
     --output-uri s3://YOUR-BUCKET/ml/rebalancing/train-2026h1/ --dry-run
   ```

2. 같은 명령에서 `--dry-run`을 제거해 Silver 데이터셋을 S3 Parquet으로 추출한다. 출력 경로는 비어 있어야 한다. 날짜 범위는 Silver 재고와 대여 이력이 모두 있는 기간으로 정한다.

3. SageMaker 작업 설정 확인 후 실행:

   ```sh
   python3 src/ml/rebalancing/launch.py --role-arn arn:aws:iam::ACCOUNT:role/YOUR-SAGEMAKER-ROLE \
     --input-uri s3://YOUR-BUCKET/ml/rebalancing/train-2026h1/ \
     --output-uri s3://YOUR-BUCKET/ml/rebalancing/models/ --dry-run
   ```

   `--dry-run`을 제거하면 Scikit-learn 1.4-2 컨테이너에서 학습한다. `source_dir`의 `requirements.txt`로 XGBoost·LightGBM·CatBoost를 설치한다. 학습 역할에는 입력 S3 읽기, 출력 S3 쓰기, CloudWatch 로그 권한이 필요하다.

4. 모델 아티팩트의 `evaluation.json`에서 시간별 검증 결과와 마지막 기간 테스트 결과를 비교한다. 시간 범위는 이 코드가 자동 확정하지 않는다. 차량 도착 시간과 잘못된 회수 위험을 함께 보고 결정한다.

## 결과와 한계

- 후보 모델: 전체 평균, Ridge, Random Forest, HistGradientBoosting, XGBoost, LightGBM, CatBoost.
- 같은 날짜 분할과 입력 피처로 각 시간을 비교한다. 테스트 기간은 시간별 검증 최저 MAE 모델에만 사용한다.
- `observed_zero_recall_proxy`는 실제 0대 관측을 얼마나 포착하는지, `unsafe_recovery_proxy`는 회수 판정 이후 5대 미만 관측 비율을 본다. 과거 재배치 기록과 관측되지 않은 수요가 없으므로 실제 개입 효과로 해석하지 않는다.
- 입력은 15시 재고와 11~15시 대여·반납 흐름만 쓴다. 미래 관측 재고는 평가에만 사용한다.
- 데이터 추출에는 Athena 비용, 학습에는 SageMaker 작업 비용이 발생한다. 먼저 짧은 기간으로 스키마와 작업 성공을 확인한다.
