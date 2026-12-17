// CloudFront Function (viewer-request): /map/* 요청을 지도 버킷 경로로 바꾼다.
// 화면이 쓰는 live/latest.json과 base/ 아래 파일만 내주고, 나머지(live/rounds/ 등)는 404로 막는다.
function handler(event) {
  var request = event.request;
  var key = request.uri.substring(4);           // '/map' 떼기 → '/live/latest.json'
  if (key === '/live/latest.json' || (/^\/base\/[A-Za-z0-9_.\/-]+$/.test(key) && key.indexOf('..') < 0)) {
    request.uri = key;
    request.querystring = {};
    return request;
  }
  return { statusCode: 404, statusDescription: 'Not Found' };
}
