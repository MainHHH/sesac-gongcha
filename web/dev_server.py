"""로컬 개발 서버: web/ 정적 파일과 조회 API.

AWS에서는 CloudFront(정적 파일)와 API Gateway + 조회 Lambda(지도 파일·임베드 주소·폐쇄 후보)가 맡는 일이다(기획안 4장).
처리 함수는 src/lambda/api/core.py 에 있고, 이 서버는 그 함수를 HTTP로 감싸기만 한다.

  GET /api/embed?sheet=pattern&visuals=pat_month,pat_transit   → {"urls": {...}}
  GET /api/closure?period=최근 12개월&pct=10&zero=30&radius=300  → 대여소별 지표와 폐쇄 후보
  GET /api/map/live/latest.json, /api/map/base/...             → 지도 버킷 파일 (AWS에서도 조회 Lambda)

실행 (dev 폴더에서): uv run --with 'boto3[crt]' python web/dev_server.py  →  http://localhost:8765/
"""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, '..', 'src', 'lambda', 'api'))
import core  # noqa: E402

PORT = int(os.environ.get('PORT', '8765'))
# 로컬에는 로그인이 없어 Quick 사용자를 환경 변수로 정한다 (Lambda에서는 Cognito 토큰의 사용자 이름)
USER_ARN = core.quick_user_arn(os.environ.get('QUICK_USER', 'jmlee-user'))
DOMAINS = [f'http://localhost:{PORT}']
LIVE_TTL = 30          # 실시간 지도는 5분마다 바뀌므로 30초만 서버에 둔다
_live, _live_lock = {'at': 0, 'obj': None}, threading.Lock()
# 정적 파일은 화면 파일만 내준다 (dev_server.py·tools·README 같은 파일은 열리지 않게)
STATIC = ('.html', '.js', '.css', '.json', '.geojson', '.png', '.svg', '.ico')


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == '/':
                self.send_response(302)
                self.send_header('Location', '/relocation.html')
                return self.end_headers()
            if u.path == '/config.json':
                # 화면 설정. VWorld 키는 등록한 도메인에서만 동작하는 브라우저용 키라 화면에 내려도 된다.
                # AWS에서는 같은 모양의 config.json을 웹 버킷에 둔다.
                return self.json(200, {'vworldKey': os.environ.get('VWORLD_KEY', '')})
            if u.path == '/api/embed':
                t0 = time.time()
                visuals = [v for v in q.get('visuals', '').split(',') if v]
                urls = core.embed_urls(q.get('sheet', ''), visuals, USER_ARN, DOMAINS)
                print(f'발급 {len(visuals)}개 {time.time() - t0:.1f}초', flush=True)
                return self.json(200, {'urls': urls})
            if u.path == '/api/closure':
                t0 = time.time()
                out = core.closure_list(q)
                print(f'폐쇄 후보 조회 {time.time() - t0:.1f}초', flush=True)
                return self.json(200, out)
            if u.path.startswith('/api/map/'):
                key = u.path[len('/api/map/'):]
                if key == 'live/latest.json':
                    with _live_lock:            # 동시에 여러 요청이 와도 버킷은 한 번만 읽는다
                        if time.time() - _live['at'] > LIVE_TTL:
                            _live.update(at=time.time(), obj=core.map_object(key))
                        obj = _live['obj']
                else:
                    obj = core.map_object(key)
                return self.raw(200, *obj)
        except Exception as e:  # noqa: BLE001 - 로컬 서버라 원인을 화면에 보여 준다(debug)
            code, msg = core.http_error(e, debug=True)
            return self.json(code, {'error': msg})
        if not u.path.endswith(STATIC) or '/tools/' in u.path:
            return self.json(404, {'error': '없는 파일'})
        return super().do_GET()

    def json(self, code, obj):
        self.raw(code, json.dumps(obj, ensure_ascii=False).encode(), 'application/json; charset=utf-8', None)

    def raw(self, code, body, ctype, enc):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        if enc:
            self.send_header('Content-Encoding', enc)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == '__main__':
    print(f'http://localhost:{PORT}/', flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
