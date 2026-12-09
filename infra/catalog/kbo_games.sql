-- KBO 서울 구장(잠실·고척) 경기. 정규시즌·포스트시즌 일정 행 하나에 그 경기의 스코어보드 응답을 묶은 한 줄(시범경기 제외)
-- 원본 확인용 테이블: schedule·scoreboard는 응답 원본 JSON을 문자열로 둔다(json_extract_scalar로 꺼낸다). 취소 경기는 scoreboard가 null이다.
-- JsonSerDe가 안쪽 키를 소문자로 바꿔 돌려주므로 경로는 소문자로 쓴다. 예: json_extract_scalar(scoreboard, '$.crowd_cn').
-- day = 일정표 날짜 셀 글자(같은 날 첫 행에만 있어 직전 셀을 이어 붙임, 예 03.22(토)), category = 일정 요청 분류(0,9,6 정규시즌, 3,4,5,7 포스트시즌),
-- game_id = 일정 행 링크의 gameId(취소 경기는 null). 실버에서 쓰는 값: scoreboard의 G_DT, S_NM, END_TM, CROWD_CN과 schedule의 time 셀.
CREATE EXTERNAL TABLE `kbo_games` (
  `season` string,
  `category` string,
  `day` string,
  `game_id` string,
  `schedule` string,
  `scoreboard` string
)
COMMENT 'KBO 서울 구장 경기(일정 행 + 스코어보드), 시즌별'
PARTITIONED BY (`season_p` string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://__BUCKET_RAW__/raw/batch/kbo_games/'
TBLPROPERTIES ('projection.enabled'='true', 'projection.season_p.type'='integer', 'projection.season_p.range'='2021,2040', 'storage.location.template'='s3://__BUCKET_RAW__/raw/batch/kbo_games/season=${season_p}/')
