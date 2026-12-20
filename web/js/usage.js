// 이용패턴 화면: 보기 조건·지도·행정동 순위는 웹이 그리고, 나머지 그래프는 Quick에서 가져온다.
import { createQuick } from './quick.js';
import { esc, getJson, createMap, boundsOf, hoverTip } from './common.js';

const DEFAULT = { period: '전체', from: null, to: null, scope: '서울 전체', gu: '강남구', dong: null };
const RAMP = ['#EEF6EC', '#C5E5BD', '#8FCC82', '#55B649', '#2F7A2B'];
const NONE = '#D5DBD2';
const $ = (s) => document.querySelector(s);
const fmt = (n, d = 0) => (n == null ? '–' : n.toLocaleString('ko-KR', { minimumFractionDigits: d, maximumFractionDigits: d }));

const [data, geo] = await Promise.all([
  // 숫자 칸·지도·순위 자료는 골드 작업이 게시할 때마다 지도 버킷 base/에 새로 쓴다 (Quick 그래프와 같은 마트)
  getJson('/api/map/base/latest.json').then((l) => getJson(`/api/map/${l.files.usage}`)),
  fetch('data/dongs.geojson').then((r) => r.json()),
]);
const M = data.months;
const dongs = data.dongs.map(([code, gu, name], i) => ({ i, code, gu, name, label: `${gu} ${name}` }));
const byCode = Object.fromEntries(dongs.map((d) => [d.code, d]));
const gus = [...new Set(dongs.map((d) => d.gu))].sort((a, b) => a.localeCompare(b, 'ko'));
const stationsByDong = [...dongs, null].map(() => []);   // 마지막 칸: 행정동 정보가 없는 대여소
for (const [di, bits] of data.stations) stationsByDong[di].push(bits);

DEFAULT.from = M[0];
DEFAULT.to = M[M.length - 1];
DEFAULT.dong = dongs.find((d) => d.label === '강남구 역삼1동')?.code ?? dongs[0].code;
let state = { ...DEFAULT };

// ---------------------------------------------------------------- 기간·행정동 계산 (Quick 데이터 세트와 같은 기준)
function range(s) {
  const last = M.length - 1;
  if (s.period === '전체') return [0, last];
  if (s.period === '최근 12개월') return [Math.max(0, last - 11), last];
  return [M.indexOf(s.from), M.indexOf(s.to)];
}
const daysIn = (ym) => { const [y, m] = ym.split('-').map(Number); return new Date(y, m, 0).getDate(); };

function dongStats(s) {
  const [a, b] = range(s);
  let days = 0;
  for (let k = a; k <= b; k++) days += daysIn(M[k]);
  const rows = dongs.map((d) => {
    let use = 0, od = 0;
    for (let k = a; k <= b; k++) { use += data.use[d.i][k]; od += data.od[d.i][k]; }
    const st = stationsByDong[d.i].filter((bits) => bits.slice(a, b + 1).includes('1')).length;
    return { d, st, perDay: st ? use / days : null, perStation: od ? use / od : null };
  });
  rows.sort((x, y) => (y.perDay ?? -1) - (x.perDay ?? -1) || x.d.label.localeCompare(y.d.label, 'ko'));
  rows.forEach((r, k) => { r.rank = r.st ? k + 1 : null; });
  return rows;
}

// 숫자 칸 5개 (Quick 숫자 칸과 같은 정의)
//  기간 이용량 = 이용 합 · 월평균 = 이용 합 ÷ 대여소가 운영한 달 수 · 운영 대여소 = 기간 안에 하루라도 운영한 대여소 수
//  평균 사용시간·이동거리 = 값 합 ÷ 건수 (빌린 대여소의 행정동 기준)
function kpis(s) {
  const [a, b] = range(s);
  const rows = s.scope === '서울 전체' ? [...Array(dongs.length + 1).keys()] : [byCode[s.dong].i];
  const sum = (key) => rows.reduce((t, i) => { for (let k = a; k <= b; k++) t += data[key][i][k]; return t; }, 0);
  const total = sum('use');
  let months = 0;
  for (let k = a; k <= b; k++) if (rows.some((i) => data.od[i][k] > 0)) months++;
  // 운영 대여소가 없는 행정동은 Quick처럼 달마다 0건으로 센다
  if (s.scope === '행정동' && !stationsByDong[rows[0]].length) months = b - a + 1;
  const st = rows.reduce((t, i) => t + stationsByDong[i].filter((bits) => bits.slice(a, b + 1).includes('1')).length, 0);
  const minN = sum('min_n'), dstN = sum('dst_n');
  return { total, month: months ? total / months : null, st,
    min: minN ? sum('min_sum') / minN : null, km: dstN ? sum('dst_sum') / dstN / 1000 : null };
}
function paintKpis() {
  const k = kpis(state);
  const put = (id, v, d, unit) => { $(id).innerHTML = v == null ? '–' : `${fmt(v, d)}<small>${unit}</small>`; };
  put('#k-total', k.total, 0, '건'); put('#k-month', k.month, 0, '건'); put('#k-st', k.st, 0, '곳');
  put('#k-min', k.min, 1, '분'); put('#k-km', k.km, 2, 'km');
}

// ---------------------------------------------------------------- Quick 그래프
const quick = createQuick({ sheet: 'pattern' });
const quickParams = (s) => ({
  patPeriod: s.period === '전체' || s.period === '최근 12개월' ? s.period : '직접 고름',
  patFrom: s.from, patTo: s.to, patScope: s.scope, patGu: byCode[s.dong].gu, patDong: byCode[s.dong].label,
});
quick.setParams(quickParams(state));
for (const el of document.querySelectorAll('[data-q]')) {
  if (!el.hasAttribute('data-lazy')) quick.mount(el, el.dataset.q, Number(el.dataset.h));
}

// 사용시간/이동거리, 기온/강수량: 고른 그래프만 보이고, 처음 고를 때 가져온다.
// Quick 시트는 patDist·patWeather 값에 따라 그래프를 숨기는 규칙이 있고, 그래프만 따로 넣어도 그 규칙을 따른다.
// 그래서 고른 값을 매개변수로도 넘겨야 숨겨진 쪽 그래프가 그려진다.
const TOGGLE_PARAM = { dist: 'patDist', weather: 'patWeather' };
function toggle(attr, value) {
  quick.setParams({ [TOGGLE_PARAM[attr]]: value });
  document.querySelectorAll(`#${attr}-chips .chip`).forEach((c) => c.classList.toggle('on', c.dataset[attr] === value));
  document.querySelectorAll(`[data-q][data-${attr}]`).forEach((el) => {
    el.hidden = el.dataset[attr] !== value;
    if (!el.hidden && !quick.isMounted(el.dataset.q)) quick.mount(el, el.dataset.q, Number(el.dataset.h));
  });
}
document.querySelectorAll('#dist-chips .chip').forEach((c) => c.onclick = () => toggle('dist', c.dataset.dist));
document.querySelectorAll('#weather-chips .chip').forEach((c) => c.onclick = () => toggle('weather', c.dataset.weather));
toggle('dist', '사용시간');
toggle('weather', '따릉이 – 기온');

// ---------------------------------------------------------------- 지도
const map = await createMap('map', boundsOf(geo.features.flatMap((f) => (f.geometry.type === 'Polygon' ? [f.geometry.coordinates]
  : f.geometry.coordinates).flatMap((poly) => poly[0]))));
// 행정동 색은 feature-state로 칠한다 (배경 지도가 비치게 조금 투명하게)
map.addSource('dongs', { type: 'geojson', data: geo, promoteId: 'code' });
map.addLayer({ id: 'dong-fill', type: 'fill', source: 'dongs',
  paint: { 'fill-color': ['coalesce', ['feature-state', 'c'], NONE], 'fill-opacity': 0.62 } });
map.addLayer({ id: 'dong-line', type: 'line', source: 'dongs',
  paint: { 'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#1D2420', '#fff'],
    'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 2, 0.6] } });
map.addLayer({ id: 'dong-sel', type: 'line', source: 'dongs', filter: ['==', ['get', 'code'], ''],
  paint: { 'line-color': '#1D2420', 'line-width': 3 } });
let hovered = null;
map.on('mousemove', 'dong-fill', (e) => {
  const code = e.features[0].properties.code;
  if (hovered === code) return;
  if (hovered) map.setFeatureState({ source: 'dongs', id: hovered }, { hover: false });
  hovered = code;
  map.setFeatureState({ source: 'dongs', id: code }, { hover: true });
});
map.on('mouseleave', 'dong-fill', () => {
  if (hovered) map.setFeatureState({ source: 'dongs', id: hovered }, { hover: false });
  hovered = null;
});
hoverTip(map, 'dong-fill', (f) => {
  const code = f.properties.code, r = statByCode[code];
  return `<b>${esc(byCode[code].label)}</b><br>${r?.st ? `하루 평균 ${fmt(r.perDay)}건 · 대여소 ${r.st}곳 · ${r.rank}위` : '운영 대여소 없음'}`;
}, (f) => update({ scope: '행정동', dong: f.properties.code }));
$('#ramp').style.background = `linear-gradient(90deg, ${RAMP.join(',')})`;

let stats = [], statByCode = {}, breaks = [];
function classOf(v) { let k = 0; while (k < breaks.length && v > breaks[k]) k++; return k; }
function paintSel() {
  map.setFilter('dong-sel', ['==', ['get', 'code'], state.scope === '행정동' ? state.dong : '']);
}
function paintMap() {
  // 5단계: 대여소가 있는 행정동의 하루 평균을 다섯 등분한 경계
  const v = stats.filter((r) => r.perDay != null).map((r) => r.perDay).sort((a, b) => a - b);
  breaks = [1, 2, 3, 4].map((q) => v[Math.floor((v.length * q) / 5)]);
  for (const f of geo.features) {
    const r = statByCode[f.properties.code];
    map.setFeatureState({ source: 'dongs', id: f.properties.code }, { c: r?.perDay != null ? RAMP[classOf(r.perDay)] : NONE });
  }
  paintSel();
}

// ---------------------------------------------------------------- 순위표
function rowHtml(r, cls = '') {
  return `<tr class="${cls}" data-code="${esc(r.d.code)}"><td class="num">${r.rank ?? '–'}</td>`
    + `<td><span class="gu">${esc(r.d.gu)}</span> ${esc(r.d.name)}</td><td class="num">${r.st ? `${fmt(r.perDay)}건` : '–'}</td>`
    + `<td class="num">${r.st}곳</td><td class="num">${fmt(r.perStation, 1)}</td></tr>`;
}
function paintRank() {
  const sel = state.scope === '행정동' ? statByCode[state.dong] : null;
  // 고른 행정동이 처음 보이는 10줄 밖이면 맨 위에 한 줄 더 보여 준다
  const pin = sel && stats.indexOf(sel) >= 10;
  $('#rank').innerHTML = (pin ? rowHtml(sel, 'sel pin') : '')
    + stats.map((r) => rowHtml(r, sel && r === sel ? 'sel' : '')).join('');
}
$('#rank').onclick = (e) => {
  const tr = e.target.closest('tr[data-code]');
  if (tr) update({ scope: '행정동', dong: tr.dataset.code });
};

// ---------------------------------------------------------------- 보기 조건
const opt = (v, t = v) => `<option value="${esc(v)}">${esc(t)}</option>`;
$('#u-from').innerHTML = M.map((m) => opt(m)).join('');
$('#u-to').innerHTML = M.map((m) => opt(m)).join('');
$('#u-gu').innerHTML = gus.map((g) => opt(g)).join('');
$('#chip-all').textContent = `전체 (${M[0]}~)`;
$('#to-rent').textContent = `분석 자료 ${data.data_to.rent}까지`;
$('#to-etc').textContent = `기상 ${data.data_to.weather} · 버스·지하철 ${data.data_to.transit}까지`;

document.querySelectorAll('#period-chips .chip').forEach((c) => c.onclick = () => {
  const [a, b] = range({ period: c.dataset.period });
  update({ period: c.dataset.period, from: M[a], to: M[b] });
});
$('#u-from').onchange = (e) => {
  const from = e.target.value;
  update({ period: '직접 고름', from, to: from > state.to ? from : state.to });
};
$('#u-to').onchange = (e) => {
  const to = e.target.value;
  update({ period: '직접 고름', to, from: to < state.from ? to : state.from });
};
document.querySelectorAll('#scope-chips .chip').forEach((c) => c.onclick = () => update({ scope: c.dataset.scope }));
$('#u-gu').onchange = (e) => {
  const first = dongs.find((d) => d.gu === e.target.value);
  update({ scope: '행정동', gu: e.target.value, dong: first.code });
};
$('#u-dong').onchange = (e) => update({ scope: '행정동', dong: e.target.value });
$('#reset').onclick = () => update({ ...DEFAULT });

function paintControls() {
  const s = state, d = byCode[s.dong];
  document.querySelectorAll('#period-chips .chip').forEach((c) => c.classList.toggle('on', c.dataset.period === s.period));
  document.querySelectorAll('#scope-chips .chip').forEach((c) => c.classList.toggle('on', c.dataset.scope === s.scope));
  $('#u-from').value = s.from; $('#u-to').value = s.to;
  $('#u-gu').value = d.gu;
  $('#u-dong').innerHTML = dongs.filter((x) => x.gu === d.gu).map((x) => opt(x.code, x.name)).join('');
  $('#u-dong').value = s.dong;
  const [a, b] = range(s);
  const r = statByCode[s.dong];
  $('#now').innerHTML = `<b>${M[a]} ~ ${M[b]}</b> (${b - a + 1}개월)<br>`
    + (s.scope === '서울 전체' ? '<b>서울 전체</b>'
      : `<b>${esc(d.label)}</b><br>${r?.st ? `하루 평균 ${fmt(r.perDay)}건 · ${r.rank}위 / ${stats.filter((x) => x.st).length}곳` : '이 기간 운영 대여소 없음'}`);
}

let lastPeriod = '';
function update(patch) {
  state = { ...state, ...patch };
  if (patch.dong) state.gu = byCode[patch.dong].gu;
  const key = `${state.period}|${state.from}|${state.to}`;
  if (key !== lastPeriod) {           // 기간이 바뀔 때만 행정동 값을 다시 계산
    lastPeriod = key;
    stats = dongStats(state);
    statByCode = Object.fromEntries(stats.map((r) => [r.d.code, r]));
    paintMap();
  } else {
    paintSel();
  }
  paintRank();
  paintControls();
  paintKpis();
  quick.setParams(quickParams(state));
}
update({});
