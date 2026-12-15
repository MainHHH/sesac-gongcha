// 로그인 (AWS 배포에서만). /config.json에 auth가 있으면 Cognito 로그인 화면으로 보내고,
// 받은 액세스 토큰을 /api/* 요청에 붙인다. 로컬(dev_server.py)은 auth가 없어 아무것도 하지 않는다.
//
// 방식: 인증 코드 + PKCE (브라우저 앱이라 클라이언트 비밀이 없다). 토큰은 이 탭의 sessionStorage에만 둔다.
// 액세스 토큰이 끝나 가면 갱신 토큰으로 새로 받고, 그것도 안 되면 다시 로그인 화면으로 보낸다.

const KEY = 'gongcha.auth';
const PKCE = 'gongcha.pkce';
let cfgPromise = null;

export const config = () => (cfgPromise ??= fetch('/config.json', { cache: 'no-store' })
  .then((r) => (r.ok ? r.json() : {})).catch(() => ({})));

const b64url = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const randomText = (n = 48) => b64url(crypto.getRandomValues(new Uint8Array(n)));
const redirectUri = () => location.origin + location.pathname;
const read = (k) => { try { return JSON.parse(sessionStorage.getItem(k)); } catch { return null; } };
const write = (k, v) => { try { v == null ? sessionStorage.removeItem(k) : sessionStorage.setItem(k, JSON.stringify(v)); } catch { /* 저장 못 하면 매번 로그인 */ } };

async function tokenRequest(auth, form) {
  const r = await fetch(`https://${auth.domain}/oauth2/token`, {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ client_id: auth.clientId, ...form }),
  });
  if (!r.ok) throw new Error(`로그인 토큰을 받지 못했습니다 (${r.status})`);
  const t = await r.json();
  const prev = read(KEY) || {};
  const saved = { access: t.access_token, refresh: t.refresh_token || prev.refresh, exp: Date.now() + t.expires_in * 1000 };
  try { saved.user = JSON.parse(atob(t.access_token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).username; } catch { /* 이름은 표시용 */ }
  write(KEY, saved);
  return saved;
}

async function goLogin(auth) {
  const verifier = randomText(48), state = randomText(16);
  write(PKCE, { verifier, state, back: location.search });
  const challenge = b64url(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier)));
  const q = new URLSearchParams({ response_type: 'code', client_id: auth.clientId, redirect_uri: redirectUri(),
    scope: 'openid', state, code_challenge: challenge, code_challenge_method: 'S256' });
  location.assign(`https://${auth.domain}/oauth2/authorize?${q}`);
  return new Promise(() => {});      // 로그인 화면으로 넘어가는 동안 화면 코드를 멈춰 둔다
}

// 화면을 그리기 전에 부른다. 로그인이 필요하면 로그인 화면으로 보내고 돌아오지 않는다.
export async function requireLogin() {
  const { auth } = await config();
  if (!auth) return null;
  const q = new URLSearchParams(location.search);
  if (q.has('code')) {
    const p = read(PKCE); write(PKCE, null);
    if (p && q.get('state') === p.state) {
      await tokenRequest(auth, { grant_type: 'authorization_code', code: q.get('code'), redirect_uri: redirectUri(), code_verifier: p.verifier });
      history.replaceState(null, '', location.pathname + (p.back || ''));
    } else {
      history.replaceState(null, '', location.pathname);
    }
  }
  const t = read(KEY);
  if (t?.access && t.exp - Date.now() > 60000) return t;
  if (t?.refresh) {
    try { return await tokenRequest(auth, { grant_type: 'refresh_token', refresh_token: t.refresh }); } catch { /* 아래에서 다시 로그인 */ }
  }
  write(KEY, null);
  return goLogin(auth);
}

// /api/* 요청에 붙일 머리글. 로컬에서는 빈 객체.
export async function authHeaders() {
  const t = await requireLogin();
  return t ? { Authorization: `Bearer ${t.access}` } : {};
}

// 토큰이 거부되면(401) 지우고 다시 로그인한다.
export async function onUnauthorized() {
  write(KEY, null);
  const { auth } = await config();
  if (auth) return goLogin(auth);
}

export async function logout() {
  const { auth } = await config();
  write(KEY, null);
  if (auth) location.assign(`https://${auth.domain}/logout?${new URLSearchParams({ client_id: auth.clientId, logout_uri: `${location.origin}/` })}`);
}

// 머리줄 오른쪽에 로그인한 운영자 이름과 로그아웃 버튼을 단다 (로그인한 경우만).
export function paintUser(t) {
  const top = document.querySelector('header.top');
  if (!t || !top) return;
  const box = document.createElement('div');
  box.className = 'who';
  box.innerHTML = '<span class="sub"></span> <button type="button" class="chip sm">로그아웃</button>';
  box.querySelector('span').textContent = t.user || '';
  box.querySelector('button').onclick = logout;
  top.append(box);
}
