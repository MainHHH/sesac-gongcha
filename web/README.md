# 운영자 화면 (web)

프레임워크 없이 HTML·CSS·JavaScript로 만든다. 보기 조건·지도·순위표·숫자 칸처럼 사용자가 고르거나 바로 보는 부분은 웹이 그리고, 그 결과로 바뀌는 그래프와 표는 Quick 대시보드 `gongcha-ops-dashboard`에서 그래프 하나씩 가져온다(그래프 단위 임베드). 화면은 재배치·폐쇄 검토·이용패턴 세 개다.

## 파일

| 파일 | 내용 |
| --- | --- |
| `relocation.html`, `js/relocation.js` | 재배치 화면: 보기 조건, 대여소 지도, 보충·회수 순위, 선택한 대여소 상세 |
| `closure.html`, `js/closure.js` | 폐쇄 검토 화면: 보기 조건, 후보·대안 지도, 후보 순위, 선택한 후보 상세 |
| `usage.html`, `js/usage.js` | 이용패턴 화면: 보기 조건, 숫자 칸 5개, 행정동 지도, 행정동 순위 |
| `css/base.css` | 공통 스타일 (대시보드 목업의 색·카드·칩·순위표·상세) |
| `css/usage.css` | 이용패턴 화면 스타일 |
| `js/common.js` | 공통 함수: 숫자 표시, 칩, JSON 읽기, 대여소 기준값 읽기 (불러올 때 로그인부터 확인) |
| `js/auth.js` | AWS 배포의 Cognito 로그인과 API 토큰 (로컬에서는 아무것도 안 함) |
| `js/quick.js` | Quick 그래프 넣기와 매개변수 넘기기 (임베딩 SDK 2.12.1) |
| `data/dongs.geojson` | 행정동 경계 426개 (데모 폴더 경계에 `dong_code`를 붙임) |
| `tools/export_usage.py` | 골드 마트의 행정동 목록으로 위 경계 파일을 만든다 (Athena 읽기만, 행정동이 바뀔 때만) |
| (지도 버킷) `base/{run_id}/usage.json.gz` | 행정동 × 달 이용량·운영일수·사용시간·이동거리 합, 대여소별 운영한 달, 자료 끝 달. 골드 작업(`build_mart.py`의 `export_usage`)이 게시할 때마다 쓰고, 화면은 `/api/map/base/latest.json`의 `files.usage`로 찾는다 |
| `dev_server.py` | 로컬 개발 서버: 정적 파일 + 아래 API. 처리는 `src/lambda/api/core.py`를 그대로 부른다 |
| `../src/lambda/api/core.py` | 임베드 주소 발급, 폐쇄 후보 조회, 지도 버킷 읽기. AWS에 올릴 때 조회 Lambda가 같은 함수를 쓴다 |

## 로컬 실행

```bash
cd dev
uv run --with 'boto3[crt]' python web/tools/export_usage.py   # 행정동 경계가 바뀌었을 때만
uv run --with 'boto3[crt]' python web/dev_server.py           # http://localhost:8765/ → 재배치 화면
```

aws 자격증명(SSO 로그인)이 있어야 한다. `boto3[crt]`는 로그인 자격증명을 읽는 데 필요하다. 임베드 주소는 `jmlee-user`(환경 변수 `QUICK_USER`로 바꿈)로 발급하고, 허용 도메인은 `http://localhost:8765`로 요청마다 넘긴다. AWS에는 읽기(Athena 조회, 지도 버킷 읽기, 임베드 주소 발급)만 한다.

## 로컬 API

| 주소 | 내용 |
| --- | --- |
| `/api/embed?sheet=&visuals=` | 그래프별 임베드 주소. `core.VISUALS`에 등록한 그래프만 받는다 |
| `/api/closure?period=&from=&to=&pct=&zero=&radius=` | 폐쇄 후보 목록. Quick 폐쇄 시트와 같은 SQL(`infra/quick/sql/closure_base.sql`)에 조건을 넣어 Athena로 조회한다. 같은 조건은 10분 동안 다시 쓰고, 처음 조회는 약 3초 걸린다 |
| `/config.json` | 화면 설정. 지금은 `vworldKey`(환경 변수 `VWORLD_KEY`) 하나 |
| `/api/map/<key>` | 지도 버킷 읽기: `live/latest.json`(5분마다 바뀜, 30초 캐시), `base/latest.json`, `base/<run>/stations.json.gz`·`neighbors.json.gz`·`usage.json.gz`. `core.MAP_KEYS`에 맞는 것만. 배포한 웹도 같은 경로를 조회 Lambda가 내준다(2026-12-20부터) |

## 화면별 웹과 Quick의 역할

### 재배치

| 화면 부분 | 그리는 곳 | 자료 |
| --- | --- | --- |
| 회수 기준(10·15·20대, 기본 15대), 짝 최소 거리(1km·2km 이상: 그 거리 이상 떨어진 회수할 곳 중 가까운 3곳, 기본 1km), 0대 비율 거르기(시간·날, 30·90일), 지하철 거리 | 웹 | – |
| 숫자 칸 4개(보충할 곳, 회수할 곳, 지금 0대, 부족 예상 합계), 대여소 지도(선택하거나 짝 최소 거리를 바꾸면 그 대여소와 짝이 다 들어오게 확대), 재배치 짝 선, 보충·회수 순위 | 웹 | `live/latest.json`, 기준값 `stations` |
| 회수할 곳 후보 표, 주변도 함께 비는지, 비슷한 날 날씨·요일, 가장 가까운 역 | 웹 | `live/latest.json`의 `pairs`·`live`·`sim`·`weather` |
| 시간대별 재고·이용, 0대 시간, 지난 일주일 | Quick (그래프 3개) | Quick SPICE |

Quick 매개변수: `relStation`, `relDayType`, `relRain`('비 옴'·'비 안 옴'), `relBands`, `relMetroDist`, `relHour`. 지하철역 이름 표(`rel_metro_names`)는 그래프만 넣으면 이름 칸이 잘려 웹 설명 줄로 바꿨다. 실시간 재고는 60초마다 확인해 회차가 바뀌면 다시 그린다.

### 폐쇄 검토

| 화면 부분 | 그리는 곳 | 자료 |
| --- | --- | --- |
| 기간(최근 3개월·12개월·전체·직접 고름. ‘전체’는 화면에만 있는 칩으로, 자료 첫 달~마지막 달을 ‘직접 고름’으로 조회), 이용 하위 %, 0대 시간 비율 상한, 대안 반경 | 웹 | – |
| 후보·대안 지도(반경 원, 선택하면 확대), 후보 순위, 선택한 후보 숫자(하루 이용, 대여·반납, 가장 가까운 대안·걸어서 분). 대안은 반경 안에서 이용이 적은 곳(하위 %·0대 비율 조건)이 아닌 대여소만이라 폐쇄 후보와 겹치지 않는다(`closure_base.sql`, API 응답의 `low`) | 웹 | `/api/closure`, 기준값 `stations`·`neighbors` |
| 월별 이용 추이, 시간대별 이용, 주변 대여소, 0대 시간, 대안 대여소 | Quick (그래프 5개) | Quick SPICE(`closure`·`clssel`, 12-21까지는 직접 조회) |

Quick 매개변수: `clsStation`(선택한 후보), `clsAlts`(지도에 칠한 대안 목록, 여러 값), `clsFrom`·`clsTo`(실제 조회 기간 'YYYY-MM'), `clsRadius`, `clsK`, `clsZeroMed`(0대 시간 비율 전체 중앙값). 선택한 후보는 조건을 바꿔도 지도·순위에서 직접 고른 대여소가 아직 후보면 그대로 두고, 빠지면 1위로 바꾼다. Quick 그래프는 SPICE 자료라 후보를 계산하지 않는다. 그래서 웹이 `/api/closure` 응답으로 정한 값을 응답이 온 뒤에 넘긴다(`waitParams`: 그래프 주소는 자료를 받는 동안 미리 받고, 그래프는 첫 응답 뒤에 넣는다). 12-21 로컬 측정: 그래프 5개가 다 뜨기까지 후보 목록 캐시가 없을 때 7.1~9.9초 → 5.1초, 있을 때 5.2~9.2초 → 2.5~3.2초. 대안이 없으면 '-'(없는 ID)를 넘겨 빈 표를 보인다.

### 이용패턴

| 화면 부분 | 그리는 곳 | 자료 |
| --- | --- | --- |
| 기간·지역 고르기, 사용시간/이동거리·기온/강수량 칩 | 웹 | – |
| 숫자 칸 5개, 행정동 지도, 행정동 순위 | 웹 | 지도 버킷 `base/{run_id}/usage.json.gz` (Quick 숫자 칸과 같은 정의, 골드 게시마다 새로 씀) |
| 월별, 분포·평균·중앙값, 대중교통, 거리별, 대여소 수, 기온·강수, 비 온 날 | Quick (그래프 8개, 칩으로 바꾸면 최대 11개) | Quick SPICE |

Quick 매개변수: `patPeriod`('최근 12개월'·'전체'·'직접 고름'), `patFrom`, `patTo`, `patScope`, `patGu`, `patDong`('자치구 행정동'), `patDist`, `patWeather`.

`patDist`·`patWeather`는 화면에서 그래프를 바꿔 끼우는 데 쓰지만 Quick에도 넘겨야 한다. Quick 시트에 이 값으로 그래프를 숨기는 규칙이 있고, 그래프만 따로 넣어도 그 규칙을 따르기 때문이다. 넘기지 않으면 이동거리·강수량 그래프가 끝없이 불러오는 중으로 남는다.

## 지도

- **배경 지도:** 세 화면 지도는 MapLibre GL 5.24.1(WebGL, 끊김 없는 확대·축소)로 그리고 `js/common.js`의 `createMap`이 배경을 깐다. 6.x는 ES 모듈만 있어 5.x를 쓴다(이용패턴은 행정동 색을 조금 투명하게 해 배경이 비침). `VWORLD_KEY`가 있으면 국토교통부 VWorld 일반 지도(WMTS `Base`. 다른 레이어는 white·midnight·Hybrid·Satellite)를 쓴다. 키는 vworld.kr에서 회원가입 후 인증키를 신청하며, 활용 API에 WMTS/TMS를 고르고 서비스 URL에 쓰는 주소(로컬은 `http://localhost:8765`)를 등록한다. 실행: `VWORLD_KEY=키 uv run --with 'boto3[crt]' python web/dev_server.py`. 키가 없으면 OpenStreetMap 공용 지도를 옅게 깐다(많이 쓰는 서비스에 쓰지 말라는 이용 정책이 있어 로컬 확인용. CARTO 지도는 API 키가 있어야 해서 쓰지 않음).
- **마우스 휠:** 세 화면 지도 모두 휠·트랙패드로 확대·축소한다(회전은 껐다).

## 알아 둘 제약 (2026-12-14 로컬 확인)

- **임베드 주소 발급 제한:** 13개 주소를 동시에 요청하면 `ThrottlingException`이 난다. `core.py`는 3개씩 나눠 받고 실패하면 다시 시도한다(13개에 약 5초).
- **Quick 세션 제한:** 한 사용자가 그래프 세션을 한꺼번에 많이 열면 Quick이 429로 막는다. 그래서 `quick.js`는 동시에 4개까지만 불러오고(그래프가 5개뿐인 폐쇄 검토는 5개. 12-17 시험에서 429 없이 약 3초 빨라짐), 25초 안에 안 뜨면 새 주소로 다시 넣는다.
- **불러오는 중인 그래프:** 아직 뜨지 않은 그래프에 매개변수를 보내면 "SET_PARAMETERS timed out"이 난다. `quick.js`는 뜬 그래프에만 보내고, 나중에 뜬 그래프에는 그때의 조건을 다시 보낸다.
- **화면 밖 그래프:** 브라우저는 화면 밖에 있는 `iframe`을 늦게 그린다. 스크롤하면 그려진다.
- **로컬 자격증명:** aws 명령을 동시에 여러 개 띄우면 SSO 토큰 갱신(`CreateOAuth2Token`)이 429로 막힌다. 그래서 서버는 boto3 세션 하나를 같이 쓴다.
- **지난 일주일 12-11 빈 줄:** 재배치의 지난 일주일 그래프에서 12-11 줄이 비어 있다. 실버 `stock_hourly`에 그날이 없어서다(실버 담당 확인 필요).

## AWS에 올릴 때

### 정한 것 (2026-12-14)
- **임베드 발급 사용자: 운영자마다 자기 Quick Reader(B안).** 처음엔 전용 읽기 사용자 하나를 모두가 쓰는 A안으로 정했다가, 같은 날 약관 확인 후 바꿨다. AWS 서비스 약관 50.17.1: "For readers under user pricing, each reader is limited to manual use by one individual only." (사용자당 요금 Reader 하나는 한 사람만).
  - 운영자마다 새 IAM 사용자를 만들고(이름 예: `gongcha-op-<이름>`), 같은 이름으로 Quick Reader(IAM 신원)를 등록해 대시보드 보기 권한을 준다. 요금은 Reader 한 명당 월 $3(공식 가격 페이지, 운영자 5명이면 월 $15). 세션 요금(월 $250부터)은 지금 규모엔 비싸다.
  - 웹 로그인은 Cognito로 한다(12-14 확정). Cognito 사용자 이름을 IAM·Quick 사용자 이름(`gongcha-op-<이름>`)과 같게 만든다.
  - 웹은 로그인한 운영자 이름으로 그 사람의 Quick 사용자 ARN을 만들어(`core.quick_user_arn`) 발급한다. 그래서 웹 로그인 이름과 IAM·Quick 사용자 이름을 같게 맞춘다. 브라우저가 보낸 이름은 쓰지 않고 로그인 토큰의 이름만 쓴다.
  - Lambda 역할의 발급 권한은 운영자 이름 규칙(`user/default/gongcha-op-*`)과 팀원 Quick 작성자 5명의 사용자 이름으로 묶는다(2026-12-14 배포 정책 기준). 그 밖의 Quick 사용자로는 발급할 수 없다.
  - Reader 등록은 루트 계정이 아니라 Quick 관리 권한(`quicksight:RegisterUser`, `quicksight:UpdateDashboardPermissions`)이 있는 IAM 사용자가 스크립트로 한다(운영자 명단 → IAM 사용자 → Quick Reader → 대시보드 공유).

### 배포한 것 (2026-12-14, `infra/13_web.sh`)
주소 `https://d15dww9dukbqr9.cloudfront.net`. 다시 올리기: 화면 파일만 `ONLY_WEB=1 bash infra/13_web.sh`, 전부 `bash infra/13_web.sh`(dev 폴더에서).

- **로그인(`js/auth.js`):** `config.json`에 `auth`가 있으면 Cognito 로그인 화면으로 보내고(인증 코드 + PKCE), 받은 액세스 토큰을 `/api/*` 요청에 붙인다. 토큰은 탭의 sessionStorage에만 두고, 끝나 가면 갱신 토큰으로 새로 받는다. 401이면 다시 로그인. 머리줄 오른쪽에 로그인 이름과 로그아웃. 로컬(`dev_server.py`)은 `config.json`에 `auth`가 없어 로그인 없이 그대로 돈다.
- **경로:** 화면 파일은 웹 버킷, `/api/*`는 HTTP API → 조회 Lambda `gongcha-dev-api`(`src/lambda/api/handler.py`가 `core.py`를 부름). 지도 파일도 `/api/map/…`으로 받아 로그인한 운영자만 볼 수 있다(2026-12-20, 그 전 CloudFront `/map/*`는 로그인 없이 열렸음). CloudFront는 `/api/*`를 캐시하지 않는다.
- **API:** HTTP API가 Cognito 토큰을 검사하고, Lambda는 토큰의 `username`으로만 Quick 사용자를 정한다. Quick 사용자가 없으면 403 "그래프를 볼 수 있는 Quick 계정이 등록되지 않았습니다". 초당 10·순간 20 제한, Lambda 동시 실행 5, 오류 문구는 `http_error(debug=False)`, 응답은 `Cache-Control: no-store`, 폐쇄 후보 응답은 gzip.
- **Lambda 역할 `gongcha-dev-lambda-api-role`:** Quick 발급은 `gongcha-op-*` 사용자와 팀원 작성자 5명만, Athena 작업 그룹 하나, 골드 표 3개(station_month·station_info·station_neighbor)의 카탈로그·S3 읽기, Athena 결과 경로, 지도 버킷 `live/latest.json`·`base/*` 읽기(2026-12-20). 사람용 `quicksight:*`는 없다.
- **허용 도메인:** Lambda 환경 변수 `ALLOWED_DOMAINS`(CloudFront 주소). 요청에서 받지 않는다.
- **팀원 로그인(12-14):** 팀원 Author 5명은 Quick 이름과 같은 이름으로 Cognito 계정을 만들어 자기 Author로 그래프를 본다(추가 요금 없음). Lambda 역할에 다섯 명을 이름으로 더했다.
- **운영자 등록:** `bash infra/14_operators.sh add <이름>:<이메일>` → IAM 사용자·Quick Reader·대시보드 공유·로그인 계정(임시 비밀번호 출력). 아직 아무도 등록하지 않아 배포 화면의 그래프는 403 문구가 뜬다.

### 남은 것
- 운영자 등록(이름·이메일 필요, Quick Reader 월 $3/명).
- VWorld 배포용 키는 12-14 받아 넣었다(개발키, 만료 2027-06-14, 연장 가능). 다시 올릴 때는 `VWORLD_KEY=… ONLY_WEB=1 bash infra/13_web.sh`(키를 안 주면 올라가 있는 키를 그대로 둔다).
- 외부 스크립트(MapLibre, Quick 임베딩 SDK, 글꼴)를 웹 버킷에 직접 두고 CSP 걸기. 지금 응답 헤더는 관리형 SecurityHeadersPolicy(HSTS·nosniff·X-Frame-Options 등)만.
- 계정 ID를 자리표시로(저장소 공개 전).
