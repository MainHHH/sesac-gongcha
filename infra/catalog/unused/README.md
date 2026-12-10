# 사용하지 않는 원천의 테이블 정의

2026-12-02~03에 사용 목록에서 뺀 원천의 자료는 원본 버킷의 `unused/` 아래로 옮겼다(2026-12-07). 경로 구조는 `raw/`와 같다.
예: `raw/batch/asos/…` → `unused/batch/asos/…`, `raw/live/city_data/…` → `unused/live/city_data/…`

| 원천 | 옮긴 경로 |
| --- | --- |
| 생활인구 `living_population` | `unused/batch/living_population/`, `unused/batch_status/living_population/` |
| 서울 ASOS `asos` | `unused/batch/asos/`, `unused/batch_status/asos/` |
| 문화행사 `culture_events` | `unused/batch/culture_events/`, `unused/batch_status/culture_events/` |
| 상주인구 `resident` | `unused/batch/resident/`, `unused/batch_status/resident/` |
| 실시간 도시데이터 `city_data` | `unused/live/city_data/`, `unused/live_status/city_data/` |
| 기상청 초단기실황 `weather_grid` | `unused/live/weather_grid/`, `unused/live_status/weather_grid/` |
| 직장인구 `work` (2026-12-10 제외·이동) | `unused/batch/work/`, `unused/batch_status/work/` |

Athena 테이블은 지웠다. 다시 조회하려면 이 폴더의 DDL(LOCATION이 `unused/`)로 만든다. `05_glue_catalog.sh`는 이 폴더를 읽지 않는다.
