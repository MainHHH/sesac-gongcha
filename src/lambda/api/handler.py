"""조회 API Lambda (gongcha-dev-api). API Gateway HTTP API가 Cognito 토큰을 검사한 뒤 부른다.

  GET /api/embed?sheet=closure&visuals=cls_trend,cls_hour  → {"urls": {...}}  (로그인한 운영자 본인의 Quick Reader로 발급)
  GET /api/closure?period=...&pct=10&zero=30&radius=300     → 대여소별 지표와 폐쇄 후보
  GET /api/map/live/latest.json, /api/map/base/...          → 지도 버킷 파일 (core.MAP_KEYS에 맞는 것만)

처리는 core.py가 하고(로컬 dev_server.py와 같은 코드), 여기서는 요청·응답 모양만 맞춘다.
사용자 이름은 브라우저가 보낸 값이 아니라 API Gateway가 검사한 토큰의 username만 쓴다.
"""
import base64
import gzip
import json
import logging
import os
import time

from botocore.exceptions import ClientError

import core

logging.getLogger().setLevel(logging.INFO)
log = logging.getLogger('web-api')

# 임베드 그래프를 넣을 수 있는 웹 주소 (CloudFront 주소, 쉼표로 여러 개)
DOMAINS = [d for d in os.environ.get('ALLOWED_DOMAINS', '').split(',') if d]


def _resp(code, obj, gz=False):
    body = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
    headers = {'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store'}
    # 폐쇄 후보 응답은 300KB쯤이라 브라우저가 받으면 gzip으로 줄여 보낸다(CloudFront는 캐시하지 않는 응답을 압축하지 않는다)
    if gz and len(body) > 8192:
        headers.update({'Content-Encoding': 'gzip', 'Vary': 'Accept-Encoding'})
        return {'statusCode': code, 'headers': headers, 'isBase64Encoded': True,
                'body': base64.b64encode(gzip.compress(body.encode(), 6)).decode()}
    return {'statusCode': code, 'headers': headers, 'body': body}


def _map_resp(key):
    """지도 버킷 파일. 버킷에 gzip으로 저장된 파일은 풀지 않고 그대로 보내 브라우저가 푼다.
    날짜 폴더가 붙은 기준값 파일은 내용이 바뀌지 않아 브라우저가 하루 동안 다시 받지 않게 한다."""
    body, ctype, enc = core.map_object(key)
    fixed = key.startswith('base/') and key != 'base/latest.json'
    headers = {'Content-Type': ctype, 'Cache-Control': 'private, max-age=86400' if fixed else 'no-store'}
    if enc:
        headers.update({'Content-Encoding': enc, 'Vary': 'Accept-Encoding'})
    return {'statusCode': 200, 'headers': headers, 'isBase64Encoded': True, 'body': base64.b64encode(body).decode()}


def handler(event, context):
    path = event.get('rawPath', '')
    q = event.get('queryStringParameters') or {}
    claims = (((event.get('requestContext') or {}).get('authorizer') or {}).get('jwt') or {}).get('claims') or {}
    user = claims.get('username', '')
    gz = 'gzip' in ((event.get('headers') or {}).get('accept-encoding') or '')
    t0 = time.time()
    try:
        if path == '/api/embed':
            visuals = [v for v in q.get('visuals', '').split(',') if v]
            out = {'urls': core.embed_urls(q.get('sheet', ''), visuals, core.quick_user_arn(user), DOMAINS)}
        elif path == '/api/closure':
            out = core.closure_list(q)
        elif path.startswith('/api/map/'):
            return _map_resp(path[len('/api/map/'):])
        else:
            return _resp(404, {'error': '없는 주소'})
        log.info('%s %s %s %.1fs', user, path, q.get('sheet', ''), time.time() - t0)
        return _resp(200, out, gz)
    except ClientError as e:
        code = e.response['Error']['Code']
        # Quick에 Reader로 등록되지 않았거나 대시보드 공유가 없는 운영자
        if path == '/api/embed' and code in ('ResourceNotFoundException', 'AccessDeniedException', 'UnsupportedUserEditionException'):
            log.warning('%s 임베드 거부 %s', user, code)
            return _resp(403, {'error': '그래프를 볼 수 있는 Quick 계정이 등록되지 않았습니다. 관리자에게 문의해 주세요'})
        status, msg = core.http_error(e)
        return _resp(status, {'error': msg})
    except Exception as e:  # noqa: BLE001 - 내용은 로그에만 남기고 화면에는 짧은 문구
        status, msg = core.http_error(e)
        return _resp(status, {'error': msg})
