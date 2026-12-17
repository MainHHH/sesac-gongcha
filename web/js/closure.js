// 폐쇄 검토 화면: 필터·지도·후보 순위는 웹이 그리고, 선택한 후보의 그래프와 대안 표는 Quick에서 가져온다.
// 후보 목록은 /api/closure 가 Quick 데이터 세트와 같은 SQL(closure_base.sql)로 Athena에서 조회한다.
import { $, fmt, esc, getJson, chips, loadStations, shortName, createMap, boundsOf, pointsGeo, addStationLayer, hoverTip, circleGeo } from './common.js';
import { createQuick } from './quick.js';

const DEFAULT = { period: '최근 12개월', from: null, to: null, pct: 10, zero: 30, radius: 300, k: 2 };
const C = { cand: '#C62828', sel: '#1D2420', alt: '#2E7D32', other: '#7E8A82' };
let state = { ...DEFAULT, sel: null };

const [{ stations: ST, latest }, neighbors] = await Promise.all([
  loadStations(),
  getJson('/map/base/latest.json').then((l) => getJson(`/map/${l.files.neighbors}`)).then((n) => n.neighbors),
]);
let res = null;                     // 지금 조건의 조회 결과
let R = {};                         // 대여소 ID → 지표
let cands = [];                     // 폐쇄 후보 (순위 순)

// ---------------------------------------------------------------- 조회
let reqNo = 0;
async function load() {
  const no = ++reqNo;
  const q = new URLSearchParams({ period: state.period, pct: state.pct, zero: state.zero, radius: state.radius });
  if (state.period === '직접 고름') { q.set('from', state.from); q.set('to', state.to); }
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
    // 고른 대여소가 지금 조건의 후보면 그대로, 아니면 1위 (Quick SQL의 pick과 같은 규칙)
    if (!state.sel || R[state.sel]?.cand !== 1) state.sel = cands[0]?.station_id ?? null;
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
const altsOf = (id) => (neighbors[id] || []).filter(([, d]) => d <= state.radius);
let alts = new Set();
hoverTip(map, 'st', (f) => {
  const id = f.properties.id, o = R[id];
  return `<b>${esc(shortName(ST[id].station_name))}</b><br>`
    + (o?.use_day != null ? `하루 ${fmt(o.use_day, 1)}건 · 0대 ${fmt(o.zero_pct, 1)}%` : '고른 기간에 운영 안 함')
    + (o?.cand === 1 ? ` · 후보 ${o.cand_rank}위` : '') + (alts.has(id) ? ' · 대안' : '');
}, (f) => { const id = f.properties.id; if (R[id]?.cand === 1) { update({ sel: id }); zoomSel(); } });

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
  const role = (id) => (id === state.sel ? 'sel' : alts.has(id) ? 'alt' : R[id]?.cand === 1 ? 'cand' : 'other');
  const order = { other: 0, cand: 1, alt: 2, sel: 3 };
  map.getSource('st').setData(pointsGeo(ST, ids, (id) => {
    const r = role(id);
    return { fill: C[r], r: r === 'sel' ? 8 : r === 'alt' ? 6 : r === 'cand' ? 5 : 2.5,
      sc: '#fff', sw: r === 'other' ? 0 : 1.5, k: order[r] };
  }));
  const s = ST[state.sel];
  map.getSource('ring').setData(s ? circleGeo(s.lon, s.lat, state.radius) : { type: 'FeatureCollection', features: [] });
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
$('#rank').onclick = (e) => { const tr = e.target.closest('tr[data-id]'); if (tr) { update({ sel: tr.dataset.id }); zoomSel(); } };

// ---------------------------------------------------------------- 선택한 후보
const quick = createQuick({ sheet: 'closure' });
document.querySelectorAll('[data-q]').forEach((el) => quick.mount(el, el.dataset.q, Number(el.dataset.h)));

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
const paintP = chips('#p-chips', 'p', (v) => update({ period: v }, true));
const paintPct = chips('#pct-chips', 'pct', (v) => update({ pct: Number(v) }, true));
const paintR = chips('#r-chips', 'r', (v) => update({ radius: Number(v) }, true));
const paintK = chips('#k-chips', 'k', (v) => {      // 아래 표 기준만 바뀌므로 지도·순위는 다시 그리지 않는다
  state.k = Number(v); paintK(state.k);
  if (res) quick.setParams(quickParams());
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
  if (!res) return;
  quick.setParams(quickParams());
}
function quickParams() {
  return {
    clsPeriod: state.period, clsFrom: res.meta.period_from, clsTo: res.meta.period_to, clsPct: String(state.pct),
    clsZeroMax: String(state.zero), clsRadius: String(state.radius), clsStation: state.sel ?? '1위', clsK: String(state.k),
  };
}

function update(patch, reload = false) {
  clearTimeout(zeroTimer);
  state = { ...state, ...patch };
  if (reload) { paintControls(); load(); } else paint();
}

await load();
