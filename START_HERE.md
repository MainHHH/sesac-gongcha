# Silver 작업 현황 (2026-12-08)

이 브랜치는 팀 저장소의 공통 Glue Silver 코드와 검토용 MWAA 정의를 모은 작업 브랜치다.
**브랜치에 코드가 있다는 것과 AWS에 배포·게시됐다는 것은 다르다.**

| 데이터 | 현재 확인된 상태 | 다음 작업 |
| --- | --- | --- |
| rent | 과거 전체 날짜 백필을 별도로 병렬 실행 중이라고 공유받음. 일일 수집 후 `publish --partition auto` 연결도 별도로 적용됐다고 공유받음 | 실행 결과와 일자별 게시 포인터를 대조. 이 브랜치의 검토용 YAML은 `validate` 초안이므로 실제 운영 상태로 간주하지 않음 |
| stock_hourly | 최신 명세 반영 중. 관측이 없는 정시·날짜는 Silver에 행을 만들지 않고, 마트에서 시간표를 생성해 결측 재고를 `NULL`로 표현 | 빈 원천 파일도 오류 없이 감지·건너뛰도록 공통 Glue 코드 수정. 기존 결측 관측은 실제 0대와 구별 |
| bus_monthly / metro_monthly | 2023-07~2026-11 전체 41개월 확인. Athena 합계가 current manifest와 각각 427,302행·15,936행으로 일치 | 앞서 보고된 39개월 수치는 2026-09까지만 조회한 범위 차이. 재처리 불필요 |
| aws | 월별 변환 코드 있음. 기준정보 시점과 수집 방식의 차이 확인 필요 | 입력·명세 정합성 확인 후 검증·게시 |
| kbo | 명세 기반 파서와 공통 Silver batch 경로에 구현됨. 원천은 아직 S3에 없어 실행 검증 전 | 원천 업로드 후 파일별 manifest를 준비해 실제 스키마·예상 756행과 대조 |

위의 AWS 상태는 작업자가 공유한 내용이며 이 브랜치에서 AWS에 직접 접속해 재검증한 결과가 아니다.
`src/workflows/silver-review/`는 검토용이며 운영 워크플로를 자동으로 변경하지 않는다.
상세 구현·주의점은 `docs/silver/README.md`를 참고한다.

## 시작 순서

1. 이 폴더를 터미널에서 열고 `bash inspect_inputs.sh` 실행.
2. 생성된 `silver_inventory.json` 내용을 공유. 원본 값이 아닌 경로·파일 수·컬럼 이름만 담김.
3. 입력을 확인한 뒤 공통 Glue 작업 등록 및 원천 5개 일괄 검증. 절차는 `docs/silver/README.md`.

이 단계는 AWS에 데이터를 쓰거나 MWAA를 변경하지 않는다.
rent 전처리도 공통 batch 작업 코드에 통합했다. AWS 검증과 소비 경로 전환 전까지 기존 rent 자동화를 유지한다. 공통 작업 대상은 stock_hourly, aws, bus_monthly, metro_monthly, kbo다.
KBO는 코드가 준비되어 있으나 원본 적재 전이라 실행은 보류한다. 제외한 station 등 6개는 독립 Silver 작업을 만들지 않는다.

새 워크플로우 YAML은 src/workflows/silver-review/의 검토본이며 바로 운영 경로에 올리지 않는다.
원천별 검증 통과 후 현재 운영 YAML과 합쳐 배포한다.
