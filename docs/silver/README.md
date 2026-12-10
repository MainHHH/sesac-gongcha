# Silver 확대 작업 (6개 명세서)

대상은 rent, stock_hourly, aws, bus_monthly, metro_monthly, kbo다.
station, bus_stop_locations, dong_boundaries, dong_code_links, metro_station_master,
station_live는 독립 Silver 작업으로 만들지 않는다. 필요한 기준정보는 원본에서 참조한다.

이 작업 브랜치는 origin/main(86275b6)을 기준으로 정리했다. 2026-12-09에 공통 Silver Glue 작업과 일일·월간 MWAA의 세 단계 정의를 배포했다. 기존 rent 단독 Glue 작업은 유지한다. 아래에는 설계 상태와 실제 AWS 실행 상태를 구분해 적었다.

## 실제 AWS 실행 기록 (2026-12-07)

세 데이터의 S3 `_current` 포인터를 전부 확인했다. 성공한 작업 로그만으로 추정하지 않고,
각 날짜·월 포인터와 raw 입력을 대조한 결과다.

| 데이터 | 확인된 Silver 범위 | 확인 결과 |
| --- | --- | --- |
| rent | 2023-07-01~2026-12-06 | 일별 current 포인터 1,255개, 날짜 공백 없음 |
| stock_hourly | 2023-07-23~2026-12-06 | 일별 current 포인터 1,227개. 2023-09-08~09-13 raw 파일은 모두 0행이라 포인터가 없으며, 0대 관측으로 만들지 않음 |
| aws | 2023-07~2026-09 | 월별 current 포인터 39개, 연속된 월. 2023-07 검증 및 전체 게시 작업 성공 |

`stock_hourly`의 Glue Catalog 테이블은 날짜별 current manifest가 가리키는 버전 경로로
1,227개 파티션을 등록했다. Athena 쿼리 결과 검증은 아직 남아 있다. `_versions/` 루트를
테이블 위치로 쓰면 이전 버전이 중복 조회될 수 있으므로 각 파티션은 current 경로에 맞춰 등록한다.

### 구현에서 중요한 처리

- `stock_hourly`: 관측 시각과 키·재고 수량을 검증하고, 시간대·행 수·제외 행을 경고로 남긴다.
  raw가 0행인 날은 Silver 데이터를 만들지 않아 원천 공백과 실제 0대 기록을 구분한다.
- `aws`: 명세에 맞는 서울 AWS 관측소와 일자료를 대상으로 한다. 기온·풍속·강수 값은
  0을 유지하고, 여섯 값이 모두 비어 있는 행은 제외한다. 좌표 기준시각, 중복, 좌표 연결,
  입력·제외·출력 행 수와 관측소별 누락을 확인한다.
- 날씨 수집 상태에는 요청·미게시 관측소 ID를 기록해 관측 누락 판단에 사용한다. 과거 상태 파일에
  해당 정보가 없으면 명세상의 관측소 목록으로 점검하고 경고를 남긴다.

다음 확인은 Athena에서 `stock_hourly` 기간·일별 행 수·중복 키·시간대 누락을 조회하는 것이다.

## 확인한 명세와 구현 상태

| 대상 | 처리 및 실행 단위 | 상태 / 실제 데이터 확인사항 |
| --- | --- | --- |
| rent | 일별, 지역 필터 없음, 중복·시간·거리 정제, 충돌 격리 | 기존 게시본 145,953,809행. 2026-12-10에 확정한 거리 규칙은 코드에 반영됨; 전기간 후보 재처리와 게시 검증은 아직 미실행 |
| stock_hourly | 일별, 정시·키·수량 검증, 0좌표 NULL, 초과 재고 표시 | 1,227개 current 포인터와 1,227개 카탈로그 파티션 확인. 2023-09-08~13은 raw 0행 |
| bus_monthly | 2023-07부터 전 기간, 가상정류소 제거·노선 합산·전체월 교집합·최신 좌표·2025 서울 경계 | 신규 Spark 구현. 새 달이 들어오면 전체 기간 다시 계산 |
| metro_monthly | 2022-12부터 읽고 2023-07부터 저장, 역명 통일·합산·노원 보정·최신 좌표 | 신규 Spark 구현. 노션의 397개 입력→389개 결과 대응표를 JSON으로 추출. 노원 보정 전년/다음해 자료 필요 |
| aws | kma_aws_daily + kma_station_info, 일자 복원·요약 제외·유효값 검증·월별 좌표 조인 | 2023-07~2026-09 월별 39개 current 포인터 적재 확인. 좌표 기준시각은 명세대로 검증 |
| kbo | 파일별 날짜 이어받기, 잠실/고척·0_9_6·실제 개최 경기, ID/날짜/시각 검증 | 파서 및 배치 어댑터 구현. 아직 원본 미적재라 실파일 스키마 확인과 manifest 필요; 실행 보류 |

KBO의 row/Class/Text 어댑터는 명세에 적힌 구조를 구현한 것으로 실제 원천 표본 검증을
대신하지 않는다. 실제 파일 구조가 다르면 표본을 기준으로 어댑터를 고친 후 실행한다.

stock_hourly는 명세서의 stationId와 rackTotCnt가 없는 역사 파일에 최신 재고/거치대 수를
소급해서 채우지 않는다. 대여소 번호의 시대별 대응 관계와 누락 값 처리 정책이 있어야
과거 기간을 확정 처리할 수 있다. 최신 하루의 검증과 과거 전체 기간 검증은 구분한다.

## 먼저 원본을 한 번에 확인

압축을 푼 패키지 루트에서 실행한다. 설치 경로는 맥북이며 AWS 로그인은 이미 한 상태다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-silver-local.txt
python src/glue/silver/inventory.py --output silver_inventory.json
```

이 명령은 원본별 경로·파일 수·처음/마지막 날짜·샘플 필드 이름만 읽는다. 데이터를 쓰지 않는다.
예전 단일 날짜 수동 실행을 반복하는 대신 이 보고서로 모든 원천의 입력을 먼저 맞춘다.

## 신규 공통 Glue 작업 등록과 일괄 검증

```bash
python src/glue/silver/deploy.py
python src/glue/silver/deploy.py --apply
python src/glue/silver/validate_all.py --execute
```

첫 명령은 계획만 출력한다. --apply는 ops의 glue-scripts/silver/에 Python 파일·모듈 ZIP·지하철
대응표를 올리고 gongcha-dev-silver-batch 작업을 등록한다. 기존 rent 작업은 바꾸지 않는다.
작업 생성/갱신 권한과 ops 스크립트 업로드 권한이 필요하다. 거부되면 오류에 나온 권한만 조정한다.

validate_all은 KBO와 기존 rent를 제외한 4개 신규 원천을 최대 2개씩 병렬 검증하고, 각 결과를
한 번에 출력한다. 검증 모드에서는 Silver에 쓰지 않는다. 날씨는 시점 충돌로, 과거형 stock은
필드 누락으로 중단될 수 있으며 이는 의도한 품질 검증이다.

## 검증 후 게시

신규 공통 작업은 --mode publish로 실행해야 쓴다. --mode validate가 기본이다.
게시 전에 모든 규칙 검증을 마치고, 임시 버전 경로에 쓴 결과를 다시 읽어 행 수를 대조한다.
입력이 처리 중 바뀌면 중단한다. 마지막에 JSON manifest 포인터를 조건부 갱신한다.
동시 실행이 포인터를 먼저 갱신했으면 기존 결과를 덮어쓰지 않고 중단한다.

- 신규 데이터: cleaned/<원천>/_versions/<실행ID>/data/ 아래 파티션. 데이터셋이 cleaned/ 바로 아래에 보인다.
- 현재 버전 선택: cleaned/<원천>/_current.json (과거 cleaned/_manifests/<원천>.json은 이전 게시물 호환용으로만 읽음)
- stock_hourly 현재 버전: cleaned/stock_hourly/_current/dt=YYYY-MM-DD.json (일별 포인터)

최상위 cleaned/에는 데이터셋 폴더만 둔다. rent의 새 충돌 행 경로는
cleaned/rent/_rejects/<실행ID>/dt=YYYY-MM-DD/ 이다. 기존 Glue rent 전용 작업은
스크립트를 새 버전으로 바꾸고 MWAA 호출을 통합하기 전까지 옛
cleaned/rent_rejects/ 에 계속 쓸 수 있으므로 이 경로를 바로 삭제하지 않는다.
신규 batch 작업은 옛 manifest를 읽을 수 있지만 새 게시부터 각 데이터셋의
_current 경로에 쓴다. 기존 Gold 소비자가 옛 _manifests를 읽는다면
소비자를 전환한 뒤에만 옛 메타데이터를 제거한다.

rent도 동일한 batch.py에서 `--source rent --partition auto|YYYY-MM-DD
--station_snapshot auto|YYYY-MM-DD`로 처리한다. 원래 rent.py의 정제·충돌
격리 로직은 rent_transform.py로 옮겼다. `--mode validate`는 읽기 전용이다.
새 rent 출력은 기존 Gold/Athena 경로인 cleaned/rent/dt=<일자>/ 및
cleaned/rent/_current/dt=<일자>.json으로 게시된다. 충돌 행은
cleaned/rent/_rejects/<실행ID>/dt=<일자>/에 기록한다. 같은 일자에
cleaned/rent/dt=<일자>/가 있으면 중복 게시 위험 때문에 거부한다.
rent 경로는 기존 Gold/Athena 읽기 계약을 유지한다.
rent도 다른 Silver 원천과 같은 공통 배치 및 세 단계 워크플로로 처리한다. 전처리·검증 단계가
후보 데이터를 저장하고, 게시 단계가 current manifest를 갱신하며, Catalog 단계가 Glue
테이블 또는 파티션을 갱신·확인한다. rent는 기존 Athena/Gold 경로인
cleaned/rent/dt=<일자>/를 유지한다. 준비 단계 결과는 immutable 후보 경로에 두고
게시 단계에서 기존 경로로 복사한다. rent 전용 MWAA 전환·cutover 시험 스크립트는
통합 워크플로로 대체한다.
- 기존 rent: cleaned/rent/dt=YYYY-MM-DD/ 그대로
- aws 출력은 명세대로 gzip JSONL, 나머지 신규 출력은 Parquet

Gold 작업은 신규 원천의 manifest에서 data_uri를 읽어 사용해야 한다. _versions/ 전체를
Athena LOCATION으로 지정하면 과거 버전까지 중복 집계되므로 지정하지 않는다.
이 방식은 신규 원천을 위한 게시 설계이며 기존 rent 테이블이나 경로를 자동으로 이전하지 않는다.
_SUCCESS 파일 존재를 완료 판정에 사용하지 않는다. 실제 job 성공, 읽기 검증, manifest가 기준이다.

## MWAA 통합

모든 활성 Silver 원천은 수집 태스크 뒤 동일한 세 단계로 연결한다.

1. `prepare`: Spark 전처리·품질 검증 후 immutable 후보 경로에 저장
2. `publish`: 후보 입력이 바뀌지 않았는지 확인하고 current manifest를 갱신
3. `catalog`: Glue Catalog 테이블·파티션을 갱신하거나 기존 경로 계약을 확인

각 단계 태스크는 같은 `dag_run.run_id`를 전달해 한 실행의 후보·게시·Catalog 갱신을 연결한다. rent는 기존 Athena/Gold 경로 `cleaned/rent/dt=YYYY-MM-DD/`를 유지하고 publish 단계에서 준비 파일을 복사한다. stock_hourly와 aws는 manifest별 파티션을 갱신하며 bus_monthly와 metro_monthly는 테이블 LOCATION 및 projection 경로를 새 버전으로 바꾼다. 데이터가 없는 stock 일자와 변경 없는 weather 월은 정상 건너뜀으로 처리한다.

`src/workflows/gongcha-dev-batch-daily.yaml`과 `gongcha-dev-batch-monthly.yaml`의 세 단계 정의를 2026-12-09 AWS에 배포했고 두 워크플로가 `READY`·예약 상태임을 확인했다. `src/workflows/silver-review/`는 검토 이력이다. 분기 워크플로는 Raw 수집만 유지한다. KBO는 원본 manifest와 스키마가 확인되기 전까지 자동 워크플로에 포함하지 않는다. Silver 실패 알림 4개 EventBridge 규칙도 배포했으며, 설계 근거와 검증 범위는 [Silver 실패 알림 구현과 분리 근거](silver_alerts_implementation.md)에 기록했다. 네 종류의 실패 알림은 실제 AWS 실패 이벤트로 메일 수신까지 확인했다. 다만 자동 세 종류는 별도 테스트 워크플로의 실패 태스크로 검증했으며, 일간·월간 예약 실행의 데이터 처리 성공과 current·Catalog 결과는 계속 확인해야 한다.

Glue 실행 역할은 cleaned 후보·게시 경로에 대한 S3 권한과 Catalog의 `GetTable`, `UpdateTable`, `GetPartition`, `CreatePartition`, `UpdatePartition` 권한이 필요하다. MWAA 실행 역할은 `infra/policies/gongcha-dev-mwaa-silver-batch-policy.json`의 Glue job 실행 권한이 필요하다.

## Rent 거리 품질 규칙 및 현재 비율 (2026-12-10)

- 지역 필터를 적용하지 않는다. 거리 품질 이상은 행을 삭제하지 않고 use_dst만 NULL로 바꾼다.
- use_dst >= 50,000m는 운영 품질 기준으로 NULL 처리한다. 물리적 불가능성의 단정은 아니다.
- 대여소 직선거리는 출발·도착 RENT_NO와 ST 코드가 각각 모두 일치하고 기준 좌표가 유일할 때만 계산한다. 직선거리 S > 200m, 기록거리 +100m < S, 기록거리 < 0.8 × S를 모두 만족하면 NULL 처리한다.
- 평균 속도는 실제 경과 초로 계산한다. 유효 경과시간(0초 초과, 24시간 이하)에서 use_dst × 3.6 / elapsed_seconds > 30km/h면 NULL 처리한다. 정수 use_min은 속도 기준에 사용하지 않는다. 양수 거리에서 시각 누락·역전·24시간 초과는 별도 시간 품질 이상으로 NULL 처리한다.
- 조건별 건수는 서로 겹칠 수 있다. NULL 증가량은 모든 규칙의 합집합에서 기존 거리값이 NULL이 아니었던 행만 집계한다.
- 현재 게시본 Athena 기준(2026-12-10): 전체 145,953,809행 중 거리 NULL 2,437,591(1.670%), 거리 0m 4,237,205(2.903%), 음수 및 NaN/무한대 0건, 거리는 있으나 use_min 숫자 변환 불가 151건(0.00010%). 현재 게시본의 >=50km, >=100km, >30km/h는 모두 0건이며 이는 과거 처리 이후 상태다.
- 신규 규칙 적용 후 NULL 증가 및 최종 NULL 비율은 Glue 후보 전체 실행 로그의 source/candidate 단계에서 확정한다. 현재 게시본 수치와 원본 이상값 수치를 혼동하지 않는다.

**배포 상태:** Python 문법 검증은 완료. 새 후보의 전체 Glue 실행·S3 재처리·Catalog 전환은 미실행이며, 결과가 검증되기 전까지 완료로 표시하지 않는다. 기존 공통 배치의 partition=all은 이미 게시된 일자를 건너뛰므로 거리 재처리 작업의 대체 수단으로 쓰지 않는다.

## 검증 범위

Spark 3.5.7 로컬 대표 사례 9개를 실행했다. 시간대 1시 컬럼 예외, 기간 전체 월 교집합,
노원 보정, 창동 노선 합산, 0값 보존, 거치대 초과 표시, KBO 취소·날짜 복원,
날씨 좌표 시점 충돌 중단을 검사한다. 실제 S3 입력 전체와 AWS Glue 작업 성공은 별도 검증이다.

추가로 게시 검증 4개(검증 모드 무쓰기, 저장 후 행 수 불일치, 동시 갱신 충돌,
정상 manifest 갱신)를 통과했다. 총 13개 테스트이며 AWS 배포 성공을 의미하지 않는다.

코드/명세 미정 사항은 임의의 값으로 채우거나 제거 규칙을 만들어 통과시키지 않는다.
