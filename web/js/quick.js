// Quick 그래프를 하나씩 넣고, 웹이 고른 값을 매개변수로 모든 그래프에 넘긴다.
// 임베드 주소는 /api/embed 가 발급한다 (로컬: dev_server.py, AWS: 조회 Lambda).
//
// AWS에서는 로그인 토큰을 붙여 요청한다 (auth.js).
//
// 같은 사용자가 그래프 세션을 한꺼번에 많이 열면 Quick이 429(요청 제한)로 막아 그래프가 멈춘다.
// 그래서 동시에 limit개(기본 LIMIT)까지만 불러오고, LOAD_TIMEOUT 안에 안 뜨면 새 주소로 다시 넣는다.
// 12-17 로컬 시험: 5개로 하면 그래프가 5개뿐인 폐쇄 검토는 6번 모두 429 없이 약 3초 빨라졌다(다 뜨기까지 약 12초 → 9초).
// 처음에 8개를 넣는 이용패턴은 5개로 해도 빨라지지 않았고, 429는 4개·5개 모두에서 가끔 났다(Quick이 스스로 다시 받아 그래프는 떴다).
// 그래서 폐쇄 검토만 5로 두고 나머지는 4다.
//
// waitParams: 화면 자료를 받기 전에 mount해 주소 발급(0.5~2초)을 먼저 걸어 두고, 그래프는 첫 setParams 때 넣는다.
// 매개변수 없이 먼저 넣으면 기본값으로 한 번 그린 뒤 다시 그리게 된다.
import { authHeaders, onUnauthorized } from './auth.js';

const LIMIT = 4;
const LOAD_TIMEOUT = 25000;
const MAX_RETRY = 2;

export function createQuick({ sheet, endpoint = '/api/embed', limit = LIMIT, waitParams = false }) {
  let hold = waitParams;           // true면 첫 setParams까지 주소만 받아 두고 그래프는 넣지 않는다
  let ctxPromise = null;
  let params = {};                 // 지금 매개변수 {이름: 값}
  const mounted = new Map();       // 그래프 ID → {exp, loaded, sent: 불러올 때 넘긴 매개변수}
  const known = new Set();         // 넣었거나 넣는 중인 그래프
  let pending = [];                // 주소를 받을 그래프 (같은 순간에 넣는 것은 한 번에 받는다)
  let timer = null;
  const ready = [];                // 주소를 받아 불러올 차례를 기다리는 그래프
  let loading = 0;

  // 만들기에 실패하면 다음에 다시 만든다 (실패한 Promise를 계속 들고 있지 않게)
  const context = () => (ctxPromise ??= QuickSightEmbedding.createEmbeddingContext().catch((e) => { ctxPromise = null; throw e; }));
  const toList = (p) => Object.entries(p).map(([Name, v]) => ({ Name, Values: Array.isArray(v) ? v : [v] }));

  async function fetchUrls() {
    const batch = pending; pending = []; timer = null;
    try {
      const r = await fetch(`${endpoint}?sheet=${sheet}&visuals=${batch.map((b) => b.id).join(',')}`, { headers: await authHeaders() });
      if (r.status === 401) await onUnauthorized();
      const body = await r.json().catch(() => ({}));   // 게이트웨이 오류 HTML이면 빈 본문
      if (!r.ok) throw new Error(body.error || r.status);
      batch.forEach((b) => { b.url = body.urls[b.id]; ready.push(b); });
    } catch (e) {
      batch.forEach((b) => b.fail(`그래프 주소를 받지 못했습니다 (${e.message})`));
    }
    pump();
  }

  function pump() {
    while (!hold && loading < limit && ready.length) load(ready.shift());
  }

  async function load(b) {
    loading++;
    let finished = false, succeeded = false;
    const finish = (ok, msg) => {
      if (finished) return;
      finished = true; succeeded = ok; clearTimeout(watch); loading--;
      if (!ok) mounted.delete(b.id);      // 다시 넣는 동안 죽은 그래프에 매개변수를 보내지 않게
      if (ok) {
        // 불러오는 동안 조건이 바뀌었으면 지금 값을 한 번 더 넘긴다
        const m = mounted.get(b.id);
        if (m) {
          m.loaded = true;
          if (m.sent !== JSON.stringify(params)) send(m, toList(params));
        }
        b.done();
      }
      else if (b.retry < MAX_RETRY) request({ ...b, retry: b.retry + 1 });
      else b.fail(msg);
      pump();
    };
    const watch = setTimeout(() => finish(false, '그래프가 응답하지 않습니다. 새로고침해 주세요'), LOAD_TIMEOUT);
    b.el.querySelector('iframe')?.remove();
    const sent = JSON.stringify(params);
    let exp;
    try {
      const ctx = await context();
      exp = await ctx.embedVisual(
        { url: b.url, container: b.el, height: `${b.height}px`, width: '100%' },
        {
          parameters: toList(params), locale: 'ko-KR', fitToIframeWidth: true, scaleToContainer: true,
          onMessage: (ev) => {
            if (ev.eventName === 'CONTENT_LOADED') finish(true);
            if (ev.eventName === 'ERROR_OCCURRED') {
              const code = ev.message?.errorCode;
              // 다 뜬 뒤 주소나 세션이 끝났으면 새 주소로 한 번만 다시 넣는다 (계속 실패하면 끝없이 돌지 않게)
              if (finished && succeeded && (code === 'Forbidden' || code === 'Unauthorized')) {
                if (mounted.get(b.id)?.exp === exp && (b.renew ?? 0) < 1) {
                  mounted.delete(b.id);
                  request({ ...b, retry: 0, renew: (b.renew ?? 0) + 1 });
                }
              } else finish(false, `그래프를 그리지 못했습니다 (${code || '알 수 없음'})`);
            }
          },
        },
      );
    } catch (e) {
      finish(false, `그래프를 넣지 못했습니다 (${e.message || e})`);
      return;
    }
    // 시간 초과나 오류로 이미 다시 넣기로 했으면 늦게 뜬 이 그래프는 쓰지 않는다
    if (finished && !succeeded) return;
    const m = { exp, loaded: false, sent };
    mounted.set(b.id, m);
    if (finished && !m.loaded) {          // 다 뜬 알림이 이보다 먼저 왔으면
      m.loaded = true;
      if (m.sent !== JSON.stringify(params)) send(m, toList(params));
    }
  }

  function request(b) {
    b.wait.className = 'wait'; b.wait.textContent = '불러오는 중…'; b.wait.hidden = false;
    pending.push(b);
    timer ??= setTimeout(fetchUrls, 0);
  }

  function mount(el, id, height) {
    if (known.has(id)) return;
    known.add(id);
    el.classList.add('q');
    el.style.height = `${height}px`;
    const wait = document.createElement('div');
    el.append(wait);
    request({
      el, id, height, wait, retry: 0,
      done: () => { wait.hidden = true; },
      fail: (msg) => { wait.className = 'wait err'; wait.textContent = msg; wait.hidden = false; },
    });
  }

  // 바뀐 값만 모든 그래프에 보낸다. 아직 불러오는 그래프는 불러올 때 지금 값을 받는다
  function setParams(next) {
    const changed = {};
    for (const [k, v] of Object.entries(next)) if (JSON.stringify(params[k]) !== JSON.stringify(v)) changed[k] = v;
    params = { ...params, ...next };
    if (hold) { hold = false; pump(); return; }   // 첫 매개변수: 받아 둔 주소로 그래프를 넣는다(이 값으로 불러온다)
    if (!Object.keys(changed).length) return;
    const list = toList(changed);
    // 아직 불러오는 그래프에 보내면 SET_PARAMETERS 시간 초과가 나므로, 다 뜬 그래프에만 보낸다
    for (const m of mounted.values()) if (m.loaded) send(m, list);
  }

  function send(m, list) {
    m.sent = JSON.stringify(params);
    m.exp.setParameters(list).catch((e) => console.warn('매개변수 전달 실패', e));
  }

  return { mount, setParams, isMounted: (id) => known.has(id) };
}
