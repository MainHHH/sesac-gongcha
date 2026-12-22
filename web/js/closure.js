// 폐쇄 검토 화면: 필터·지도·후보 순위는 웹이 그리고, 선택한 후보의 그래프와 대안 표는 Quick에서 가져온다.
// 후보 목록은 /api/closure 가 closure_base.sql로 Athena에서 조회한다. Quick 그래프는 SPICE 자료라 후보를 계산하지 않으므로,
// 웹이 정한 선택한 대여소·대안·기간을 매개변수로 넘긴다 (12-21 직접 조회 → SPICE).
import { $, fmt, esc, getJson, chips, loadStations, shortName, createMap, boundsOf, pointsGeo, addStationLayer, hoverTip, circleGeo } from './common.js';
import { createQuick } from './quick.js';

const DEFAULT = { period: '최근 12개월', from: null, to: null, pct: 10, zero: 30, radius: 300, k: 2 };
const C = { cand: '#C62828', alt: '#2E7D32', other: '#7E8A82', ring: '#1D2420' };
let state = { ...DEFAULT, sel: null, pick: null };   // pick: 사용자가 지도·순위에서 직접 고른 대여소, sel: 지금 보이는 대여소

// 그래프 주소는 자료를 받는 동안 미리 받아 두고, 그래프는 첫 조회 응답 뒤(선택한 대여소가 정해진 뒤)에 넣는다 (quick.js 머리 설명)
const quick = createQuick({ sheet: 'closure', limit: 5, waitParams: true });
document.querySelectorAll('[data-q]').forEach((el) => quick.mount(el, el.dataset.q, Number(el.dataset.h)));

const [{ stations: ST, latest }, neighbors] = await Promise.all([
  loadStations(),
  getJson('/api/map/base/latest.json').then((l) => getJson(`/api/map/${l.files.neighbors}`)).then((n) => n.neighbors),
]);
let res = null;                     // 지금 조건의 조회 결과
let R = {};                         // 대여소 ID → 지표
let cands = [];                     // 폐쇄 후보 (순위 순)

// ---------------------------------------------------------------- 조회
let reqNo = 0;
// '전체'(전체 기간)는 화면에만 있는 칩이다. API·Quick에는 자료 첫 달~마지막 달(아래 allRange)을 '직접 고름'으로 넘긴다
const apiPeriod = () => (state.period === '전체' ? '직접 고름' : state.period);
async function load() {
  const no = ++reqNo;
  const q = new URLSearchParams({ period: apiPeriod(), pct: state.pct, zero: state.zero, radius: state.radius });
  if (apiPeriod() === '직접 고름') { q.set('from', state.from); q.set('to', state.to); }
  document.querySelectorAll('#map-card, #rank-card').forEach((e) => e.classList.add('loading'));
  $('#status').textContent = '조회 중…';
  try {
    const out = await getJson(`/api/closure?${q}`);
    if (no !== reqNo) return;               // 더 새 조회가 있으면 버린다
    res = out;
    if (!state.defFrom && out.params.period === DEFAULT.period) { state.defFrom = out.meta.period_from; state.defTo = out.meta.period_to; }
    R = {};
    for (const row of out.rows) { const o = {}; out.columns.forEach((c, i) => { o[c] = row[i]; }); R[o.station_id] = o; }
    cands = Object.values(R).filter((o) => o.cand === 1).sort((a, b) => a.cand_rank - b.cand_rank);
    // 실제로 조회한 기간 (최근 3·12개월이면 서버가 계산한 시작·끝)
    if (out.meta.period_from) { state.from = out.meta.period_from; state.to = out.meta.period_to; }
    // 직접 고른 대여소가 지금 조건의 후보면 그대로, 아니면 1위
    state.sel = state.pick && R[state.pick]?.cand === 1 ? state.pick : cands[0]?.station_id ?? null;
    $('#status').textContent = '';
  } catch (e) {
    if (no === reqNo) $('#status').textContent = `조회 실패: ${e.message}`;
    return;
  } finally {
    if (no === reqNo) document.querySelectorAll('#map-card, #rank-card').forEach((e) => e.classList.remove('loading'));
  }
  paint();
  if (fitRadius != null && fitRadius !== state.radius) zoomSel();   // 후보 둘레를 보던 중 반경을 바꾸면 새 반경에 맞춘다
}

// ---------------------------------------------------------------- 지도
const ids = Object.keys(ST).filter((id) => ST[id].lat && ST[id].lon);
const seoul = boundsOf(ids.map((id) => [ST[id].lon, ST[id].lat]));
const map = await createMap('map', seoul);
// 대안 반경 원은 점 아래 점선으로
map.addSource('ring', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
map.addLayer({ id: 'ring', type: 'line', source: 'ring', paint: { 'line-color': '#3E4943', 'line-width': 2, 'line-dasharray': [3, 2.5] } });
addStationLayer(map, 'st', pointsGeo(ST, [], () => ({})));
// 선택한 후보 고리: 점은 폐쇄 후보 색 그대로, 흰 테두리 바깥에 검은 고리를 덧그린다
// 반지름 = 점 반지름(8, 16배율에서 1.8배) + 흰 테두리 3
map.addSource('sel', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
map.addLayer({ id: 'sel', type: 'circle', source: 'sel', paint: {
  'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 11, 16, 8 * 1.8 + 3],
  'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': C.ring, 'circle-stroke-width': 2.5 } });
// 대안 = 반경 안에서 이용이 적은 곳(low: 하위 %·0대 비율 조건)이 아닌 곳. 폐쇄 후보와 겹치지 않는다 (closure_base.sql 머리말과 같은 규칙)
const altsOf = (id) => (neighbors[id] || []).filter(([n, d]) => d <= state.radius && R[n]?.low !== 1);
let alts = new Set();
hoverTip(map, 'st', (f) => {
  const id = f.properties.id, o = R[id];
  return `<b>${esc(shortName(ST[id].station_name))}</b><br>`
    + (o?.use_day != null ? `하루 ${fmt(o.use_day, 1)}건 · 0대 ${fmt(o.zero_pct, 1)}%` : '고른 기간에 운영 안 함')
    + (o?.cand === 1 ? ` · 후보 ${o.cand_rank}위` : '') + (alts.has(id) ? ' · 대안' : '')
    + (o?.low === 1 && o?.cand !== 1 ? ' · 이용이 적어 대안에서 뺌' : '');
}, (f) => { const id = f.properties.id; if (R[id]?.cand === 1) { update({ pick: id, sel: id }); zoomSel(); } });

// 대안 반경(300·500m)은 서울 전체에서 보이지 않으므로, 후보를 직접 고르면 그 둘레로 확대한다.
// fitRadius: 지금 화면을 맞춘 반경(서울 전체로 보면 null). 이 값이 있을 때 반경을 바꾸면 조회 뒤 다시 맞춘다
let fitRadius = null;
function zoomSel() {
  const s = ST[state.sel];
  if (!s) return;
  fitRadius = state.radius;
  const m = state.radius * 1.3, dy = m / 111320, dx = m / (111320 * Math.cos((s.lat * Math.PI) / 180));
  map.fitBounds([[s.lon - dx, s.lat - dy], [s.lon + dx, s.lat + dy]], { duration: 700 });
}
$('#zoom-sel').onclick = zoomSel;
$('#zoom-all').onclick = () => { fitRadius = null; map.fitBounds(seoul, { padding: 8, duration: 700 }); };

function paintMap() {
  alts = new Set(altsOf(state.sel).map(([n]) => n));
  const role = (id) => (id === state.sel ? 'sel' : R[id]?.cand === 1 ? 'cand' : alts.has(id) ? 'alt' : 'other');
  const order = { other: 0, cand: 1, alt: 2, sel: 3 };
  map.getSource('st').setData(pointsGeo(ST, ids, (id) => {
    const r = role(id);
    // 선택한 후보는 따로 칠하지 않고 폐쇄 후보 색 그대로 둔다(더 큰 점·굵은 흰 테두리·맨 위 순서, 바깥 고리는 'sel' 레이어)
    return { fill: C[r === 'sel' ? 'cand' : r], r: r === 'sel' ? 8 : r === 'alt' ? 6 : r === 'cand' ? 5 : 2.5,
      sc: '#fff', sw: r === 'other' ? 0 : r === 'sel' ? 3 : 1.5, k: order[r] };
  }));
  const s = ST[state.sel];
  map.getSource('ring').setData(s ? circleGeo(s.lon, s.lat, state.radius) : { type: 'FeatureCollection', features: [] });
  map.getSource('sel').setData({ type: 'FeatureCollection', features: s ? [{ type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] }, properties: {} }] : [] });
}

// ---------------------------------------------------------------- 순위
function paintRank() {
  $('#rank').innerHTML = cands.map((o) => {
    const s = ST[o.station_id] || {};
    return `<tr class="${o.station_id === state.sel ? 'sel' : ''}" data-id="${esc(o.station_id)}"><td>${o.cand_rank}</td>`
      + `<td>${esc(shortName(s.station_name))}<small>${esc(s.gu_name ?? '')} ${esc(s.dong_name ?? '')}</small></td>`
      + `<td class="num">${fmt(o.use_day, 1)}건<small>하위 ${fmt(o.low_pct, 1)}%</small></td>`
      + `<td class="num">${fmt(o.zero_pct, 1)}%</td>`
      + `<td class="num">${fmt(o.alt_min_m)}m<small>대안 ${o.alt_count}곳</small></td></tr>`;
  }).join('') || '<tr><td colspan="5" class="note">조건에 맞는 폐쇄 후보가 없습니다</td></tr>';
  scrollRankTo($('#rank tr.sel'));
}
// 고른 줄이 표 밖이면 표만 스크롤한다 (scrollIntoView는 페이지 전체를 움직인다)
function scrollRankTo(tr) {
  const box = tr?.closest('.rank-scroll');
  if (!box) return;
  const t = tr.getBoundingClientRect(), b = box.getBoundingClientRect();
  if (t.top < b.top || t.bottom > b.bottom) box.scrollTop += t.top - b.top - (box.clientHeight - t.height) / 2;
}
$('#rank').onclick = (e) => { const tr = e.target.closest('tr[data-id]'); if (tr) { update({ pick: tr.dataset.id, sel: tr.dataset.id }); zoomSel(); } };

// ---------------------------------------------------------------- 선택한 후보
function paintDetail() {
  const id = state.sel, o = R[id], s = ST[id];
  if (!o || !s) {
    $('#d-name').textContent = '선택한 대여소: 없음'; $('#d-sub').textContent = ''; $('#sel-chips').innerHTML = '';
    return;
  }
  $('#d-name').innerHTML = `선택한 대여소: ${esc(s.station_name)}<span class="badge" style="color:${C.cand}">폐쇄 후보 ${o.cand_rank}위</span>`;
  $('#d-sub').textContent = `${s.gu_name ?? ''} ${s.dong_name ?? ''} · 거치대 ${s.rack_count}개 · 문 연 날 ${o.open_label ?? '–'} · ${id}`;
  const near = ST[o.alt_near_id];
  const chip = (lab, val) => `<span class="mini sm"><span class="sub">${lab}</span><b>${val}</b></span>`;
  $('#sel-chips').innerHTML = chip('하루 평균 이용', `${fmt(o.use_day, 1)}건 (하위 ${fmt(o.low_pct, 1)}%)`)
    + chip('대여 · 반납 (하루 평균)', `${fmt(o.rent_day, 1)}건 · ${fmt(o.return_day, 1)}건`)
    + chip('가장 가까운 대안', near ? `${esc(shortName(near.station_name))} ${fmt(o.alt_min_m)}m · 걸어서 ${fmt(Math.max(1, Math.round((o.alt_min_m * 1.3) / 67)))}분 (직선거리로 추정)` : '–');
}

// ---------------------------------------------------------------- 필터
// 전체 = 자료 첫 달~마지막 달. 조회 응답(first_m·last_m)이 있으면 그것, 첫 조회 전이면 지도 기준값에 적힌 station_month 대여 기간
function allRange() {
  if (res?.meta.first_m) return [res.meta.first_m, res.meta.last_m];
  const s = latest.sources?.find((x) => x.table === 'station_month' && x.source === '대여');
  return s ? [s.from.slice(0, 7), s.to.slice(0, 7)] : null;
}
const paintP = chips('#p-chips', 'p', (v) => {
  if (v !== '전체') return update({ period: v }, true);
  const r = allRange();
  if (r) update({ period: v, from: r[0], to: r[1] }, true);
});
const paintPct = chips('#pct-chips', 'pct', (v) => update({ pct: Number(v) }, true));
const paintR = chips('#r-chips', 'r', (v) => update({ radius: Number(v) }, true));
const paintK = chips('#k-chips', 'k', (v) => {      // 아래 표 기준만 바뀌므로 지도·순위는 다시 그리지 않는다
  state.k = Number(v); paintK(state.k);
  sendQuick();
});
$('#c-from').onchange = (e) => update({ period: '직접 고름', from: e.target.value, to: e.target.value > state.to ? e.target.value : state.to }, true);
$('#c-to').onchange = (e) => update({ period: '직접 고름', to: e.target.value, from: e.target.value < state.from ? e.target.value : state.from }, true);
let zeroTimer = null;
$('#c-zero').oninput = (e) => {
  $('#zero-v').textContent = `${e.target.value}% 이하`;
  clearTimeout(zeroTimer);
  zeroTimer = setTimeout(() => update({ zero: Number(e.target.value) }, true), 400);   // 끌 때마다 조회하지 않게
};
$('#reset').onclick = () => update({ ...DEFAULT, from: state.defFrom, to: state.defTo }, true);

function monthsBetween(a, b) {
  const out = [];
  let [y, m] = a.split('-').map(Number);
  const [y2, m2] = b.split('-').map(Number);
  while (y < y2 || (y === y2 && m <= m2)) { out.push(`${y}-${String(m).padStart(2, '0')}`); m++; if (m > 12) { m = 1; y++; } }
  return out;
}

function paintControls() {
  paintP(state.period); paintPct(state.pct); paintR(state.radius); paintK(state.k);
  $('#c-zero').value = state.zero; $('#zero-v').textContent = `${state.zero}% 이하`;
  if (res) {
    const m = res.meta;
    if (!$('#c-from').options.length && m.first_m && m.last_m) {
      const opts = monthsBetween(m.first_m, m.last_m).map((x) => `<option>${x}</option>`).join('');
      $('#c-from').innerHTML = opts; $('#c-to').innerHTML = opts;
      $('#to-rent').textContent = `분석 자료 ${m.last_m}까지 (다 찬 달)`;
    }
    // 고른 값을 보여 줄 뿐 바꾸지 않는다 (직접 고른 달이 조회 전에 옛 응답 값으로 덮이지 않게)
    $('#c-from').value = state.from ?? m.period_from; $('#c-to').value = state.to ?? m.period_to;
    $('#pct-v').textContent = `하루 평균 이용 ${fmt(m.pct_use_max, 1)}건 이하`;
    $('#k-cand').textContent = `${fmt(m.cand_count)}곳`;
    $('#now').innerHTML = `<b>${m.period_from} ~ ${m.period_to}</b><br>하위 ${state.pct}% · 0대 시간 ${state.zero}% 이하 · 대안 ${state.radius}m 안<br>`
      + `0대 시간 비율 전체 중앙값 ${fmt(m.zero_pct_median, 1)}%`;
  }
}

function paint() {
  paintControls(); paintMap(); paintRank(); paintDetail();
  sendQuick();
}
// Quick 그래프에 넘기는 값: 조회 응답으로 정한 선택한 대여소, 지도에 칠한 대안(paintMap의 alts), 실제 조회 기간,
// 0대 시간 비율 전체 중앙값. 조건을 바꾸면 응답이 온 뒤(paint)에 넘긴다. 첫 응답 전에는 넘기지 않는다
// (첫 setParams가 그래프를 넣는 신호라서). 대여소·대안이 없으면 Quick 기본값과 같은 '-'(없는 ID)로 빈 그래프를 보인다
function sendQuick() {
  if (!res) return;
  quick.setParams({
    clsStation: state.sel ?? '-', clsAlts: alts.size ? [...alts] : ['-'],
    clsFrom: state.from, clsTo: state.to, clsRadius: String(state.radius), clsK: String(state.k),
    clsZeroMed: String(res.meta.zero_pct_median ?? 0),
  });
}

function update(patch, reload = false) {
  clearTimeout(zeroTimer);
  state = { ...state, ...patch };
  if (reload) { paintControls(); load(); } else paint();   // 그래프에는 paint가 넘긴다 (바뀐 값이 있을 때만)
}

await load();
