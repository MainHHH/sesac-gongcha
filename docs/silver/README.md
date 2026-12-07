# Silver 확대 작업 (7개 명세서)

대상은 rent, stock_hourly, work, aws, bus_monthly, metro_monthly, kbo다.
station, bus_stop_locations, dong_boundaries, dong_code_links, metro_station_master,
station_live는 독립 Silver 작업으로 만들지 않는다. 필요한 기준정보는 원본에서 참조한다.

이 작업 브랜치는 origin/main(86275b6)을 기준으로 정리했다. 기존 rent Glue 작업과
운영 중인 MWAA를 자동으로 바꾸지 않는다. 아래에는 설계 상태와 실제 AWS 실행 상태를 구분해 적었다.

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
| rent | 일별, 중복·시간·거리 정제, 충돌 격리 | current 포인터 1,255개 적재 확인. 기존 운영 작업의 전환 여부는 별도 확인 |
| stock_hourly | 일별, 정시·키·수량 검증, 0좌표 NULL, 초과 재고 표시 | 1,227개 current 포인터와 1,227개 카탈로그 파티션 확인. 2023-09-08~13은 raw 0행 |
| work | 최신 snapshot 한 건, 서울 8자리 코드, 정수 변환, 신사동 이름 보정 | 신규 Spark 구현. 게시된 2026-11-29가 최신 Raw인지 확인 필요 |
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

validate_all은 KBO와 기존 rent를 제외한 5개 신규 원천을 최대 2개씩 병렬 검증하고, 각 결과를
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
기존 MWAA의 rent 전용 작업을 바꾸기 전에 공통 작업을 validate로 비교하고
기존 출력을 계속 사용한다. 검증 전환 초안은 src/workflows/silver-review/에 있다.
실제 워크플로 검증은 `src/workflows/silver-review/switch_rent_mwaa.py`로
현재 AWS에 등록된 YAML 버전을 읽어 rent 공통 작업의 읽기 전용 태스크를
추가한다. 기본 실행은 diff 확인만 하고, `--apply`는 별도 S3 키에 수정 YAML을
올린 뒤 새 워크플로 버전을 만든다. 기존 rent Silver 발행은 그대로 유지한다.
완전 전환할 때는 MWAA 역할의 공통 Glue 작업 호출 권한을 확인하고,
`cutover_rent_mwaa.py`로 기존 게시 태스크와 추가 검증 태스크를 단일
`silver_rent` 게시 태스크로 교체한다. 최초 예약 게시 성공을 확인한 뒤
기존 rent 전용 Glue 작업을 삭제한다.
- 기존 rent: cleaned/rent/dt=YYYY-MM-DD/ 그대로
- aws 출력은 명세대로 gzip JSONL, 나머지 신규 출력은 Parquet

Gold 작업은 신규 원천의 manifest에서 data_uri를 읽어 사용해야 한다. _versions/ 전체를
Athena LOCATION으로 지정하면 과거 버전까지 중복 집계되므로 지정하지 않는다.
이 방식은 신규 원천을 위한 게시 설계이며 기존 rent 테이블이나 경로를 자동으로 이전하지 않는다.
_SUCCESS 파일 존재를 완료 판정에 사용하지 않는다. 실제 job 성공, 읽기 검증, manifest가 기준이다.

## MWAA 통합

직장인구 `work`는 최신 스냅샷 한 개만 사용한다. `--source work --mode publish
--partition auto`가 `cleaned/work/_current.json`을 게시하면 같은 작업에서
`gongcha_dev_analytics_cleaned.work`의 Glue Catalog LOCATION, Parquet 컬럼,
`projection.snapshot.values`, `storage.location.template`를 해당 버전과
스냅샷으로 갱신한다. 갱신이 실패하면 Glue 작업도 실패한다. 이전 스냅샷으로
되돌아가거나 Silver 외부 경로를 가리키는 테이블은 갱신하지 않는다.
`silver-review/gongcha-dev-batch-quarterly.yaml`의 collect_work → silver_work
게시 연결은 검토용이다. rent 백필 종료 후 Glue 실행 역할에 Catalog 권한을
반영하고 공통 작업 및 분기 워크플로를 배포해야 다음 수집부터 자동 반영된다.

```sql
SELECT * FROM gongcha_dev_analytics_cleaned.work LIMIT 10;
```

src/workflows/silver-review/의 3개 YAML은 검토용이다. 최신 main 수집 목록에 Silver를 붙였고,
제외된 culture_events를 다시 추가하지 않았다. 작업 파라미터는 source/mode/partition뿐이며
미지원 data_interval_end 템플릿을 사용하지 않는다. 신규 단계는 validate가 기본이다.

이 YAML을 즉시 운영 경로에 덮어쓰지 않는다. 신규 Glue 검증 결과를 먼저 확인하고,
현재 AWS에 배포된 최신 YAML과 차이를 확인한 후 합친다. 검증 통과한 원천만 publish로 바꾼다.
날씨와 KBO의 미해결 조건을 무시하고 전체 성공으로 보고하지 않는다.

MWAA 실행 역할에는 새 공통 Glue 작업에 대한 권한이 필요하다. 기존 정책을 교체하지 않고
infra/policies/gongcha-dev-mwaa-silver-batch-policy.json을 별도 인라인 정책으로 추가한다.
Glue 실행 역할은 기존 gongcha-dev-glue-silver-role을 사용하며 읽기/쓰기 범위는 그대로다.
추가 의존성 shapely/pyproj 설치를 위한 네트워크 또는 S3 wheel 제공이 필요하다.

## 검증 범위

Spark 3.5.7 로컬 대표 사례 10개를 실행했다. 시간대 1시 컬럼 예외, 기간 전체 월 교집합,
노원 보정, 창동 노선 합산, 0값 보존, 거치대 초과 표시, 정수 변환, KBO 취소·날짜 복원,
날씨 좌표 시점 충돌 중단을 검사한다. 실제 S3 입력 전체와 AWS Glue 작업 성공은 별도 검증이다.

추가로 게시 검증 4개(검증 모드 무쓰기, 저장 후 행 수 불일치, 동시 갱신 충돌,
정상 manifest 갱신)를 통과했다. 총 14개 테스트이며 AWS 배포 성공을 의미하지 않는다.

코드/명세 미정 사항은 임의의 값으로 채우거나 제거 규칙을 만들어 통과시키지 않는다.
