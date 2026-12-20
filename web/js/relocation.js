// 재배치 화면: 실시간 지도·순위·회수할 곳 후보는 지도 갱신 Lambda가 5분마다 쓰는 live/latest.json으로 웹이 그리고,
// 선택한 대여소의 과거 그래프(24시간 이용·0대 비율, 지난 일주일)는 Quick에서 가져온다.
import { $, fmt, esc, getJson, chips, loadStations, shortName, createMap, boundsOf, pointsGeo, addStationLayer, hoverTip } from './common.js';
import { createQuick } from './quick.js';

const DEFAULT = { n: 15, d: 1000, zmode: 'hours', zmin: 0, zper: 30, metro: 0, showPair: true };
const C = { supply: '#C62828', recover: '#2E7D32', other: '#9AA59E', ink: '#1D2420' };
const POLL_MS = 60000;

let state = { ...DEFAULT, sel: null };
// Quick 그래프 주소 발급(0.5~2초)은 지도 자료와 상관없으므로 맨 먼저 요청해 둔다. 그래프는 첫 매개변수가 정해지면 넣는다
const quick = createQuick({ sheet: 'relocation', waitParams: true });
document.querySelectorAll('[data-q]').forEach((el) => quick.mount(el, el.dataset.q, Number(el.dataset.h)));
// 기준값(대여소 목록)과 실시간 회차는 서로 기다릴 필요가 없어 함께 받는다
const [{ latest: base, stations: ST }, first] = await Promise.all([loadStations(), getJson('/api/map/live/latest.json')]);
let live = first;

// ---------------------------------------------------------------- 계산
const J = () => live.judgment;
const judg = (id) => J().stations[id] || {};
const liveOf = (id) => live.live[id];                   // [지금 재고, 300m 0대, 300m 관측, 500m 0대, 500m 관측]
// 회수 기준 N 목록(10·15·20)은 Lambda가 판정에 적은 순서를 따른다. 목록에 없는 N이면 회수할 곳·짝을 그리지 않는다
const ni = () => J().ns?.indexOf(Number(state.n)) ?? -1;
// 짝 키 {최소 거리}_{N}: 그 거리 이상 떨어진 회수할 곳 중 가까운 3곳 [[ID, 거리 m, 예상 재고], …]
const pairKey = () => `${state.d}_${state.n}`;
const distLabel = () => `${state.d / 1000}km`;
const isRecover = (id) => !!judg(id).recover?.[ni()];
const hourOf = () => new Date(J().hour_at).getHours();

function zeroRatio(s, mode = state.zmode, per = state.zper) {
  const [z, o] = mode === 'hours' ? [s[`zero_hours_${per}d`], s[`obs_hours_${per}d`]] : [s[`empty_days_${per}d`], s[`obs_days_${per}d`]];
  return o ? (100 * z) / o : null;
}
function supplyList() {
  // 보충할 곳 순서는 Lambda가 정한 순서(예상 재고가 낮은 순). 왼쪽 조건은 보충할 곳만 좁힌다
  return J().supply_order.filter((id) => {
    const s = ST[id];
    if (!s) return false;
    if (state.zmin > 0) { const r = zeroRatio(s); if (r == null || r < state.zmin) return false; }
    if (state.metro > 0 && (s.nearest_metro_m == null || s.nearest_metro_m > state.metro)) return false;
    return true;
  });
}
const roleOf = (id, supplySet) => (supplySet.has(id) ? 'supply' : isRecover(id) ? 'recover' : 'other');

// ---------------------------------------------------------------- 지도
const ids = Object.keys(ST).filter((id) => ST[id].lat && ST[id].lon);
const seoul = boundsOf(ids.map((id) => [ST[id].lon, ST[id].lat]));
const map = await createMap('map', seoul);
// 재배치 짝 선은 점 아래에 그린다
map.addSource('pairs', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
map.addLayer({ id: 'pairs', type: 'line', source: 'pairs', paint: { 'line-color': C.ink, 'line-width': 2, 'line-opacity': 0.8 } });
addStationLayer(map, 'st', pointsGeo(ST, [], () => ({})));
hoverTip(map, 'st', (f) => {
  const id = f.properties.id, lv = liveOf(id), j = judg(id);
  return `<b>${esc(shortName(ST[id].station_name))}</b><br>지금 ${lv ? lv[0] : '–'}대`
    + (j.state === 'judged' ? ` · 2시간 뒤 예상 ${fmt(j.exp, 1)}대` : ' · 판정 없음');
}, (f) => select(f.properties.id));

// 짝(1~3km)은 서울 전체에서 잘 보이지 않으므로, 대여소를 직접 고르면 그 대여소와 짝이 다 들어오게 확대한다
function zoomSel() {
  const s = ST[state.sel];
  if (!s) return;
  const pts = [state.sel, ...(judg(state.sel).pairs?.[pairKey()] || []).map((p) => p[0])].filter((id) => ST[id]);
  map.fitBounds(boundsOf(pts.map((id) => [ST[id].lon, ST[id].lat])), { padding: 60, maxZoom: 15, duration: 700 });
}
$('#zoom-sel').onclick = zoomSel;
$('#zoom-all').onclick = () => map.fitBounds(seoul, { padding: 8, duration: 700 });

function paintMap(supplySet) {
  const order = { other: 0, recover: 1, supply: 2 };
  const pairs = state.showPair && state.sel ? (judg(state.sel).pairs?.[pairKey()] || []) : [];
  const pairIds = new Set(pairs.map((p) => p[0]));
  map.getSource('st').setData(pointsGeo(ST, ids, (id) => {
    const role = roleOf(id, supplySet), lv = liveOf(id);
    const zero = lv && lv[0] === 0;                     // 지금(5분) 0대는 늘 테두리
    const sel = id === state.sel, pair = pairIds.has(id);
    return { fill: C[role], r: sel ? 7 : pair ? 5 : role === 'supply' ? 3.6 : role === 'recover' ? 2.6 : 2.2,
      sc: sel || zero || pair ? C.ink : '#fff', sw: sel ? 2.5 : zero ? 1.2 : pair ? 1.8 : 0.4,
      k: sel ? 9 : pair ? 8 : order[role] };            // 큰 값이 위에 그려진다: 보충할 곳·선택이 위에 오게
  }));
  const b = ST[state.sel];
  map.getSource('pairs').setData({ type: 'FeatureCollection', features: pairs.filter(([pid]) => ST[pid] && b).map(([pid]) => ({
    type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [[ST[pid].lon, ST[pid].lat], [b.lon, b.lat]] } })) });
}

// ---------------------------------------------------------------- 순위
function paintRank(list) {
  const key = pairKey(), dl = distLabel();
  $('#rank').innerHTML = list.map((id, k) => {
    // 판정·순서는 정각 재고, 줄에 보이는 재고와 '0대' 표시는 지도 테두리와 같은 지금(5분) 재고
    const j = judg(id), s = ST[id], p = j.pairs?.[key], now = liveOf(id)?.[0];
    const top = p?.[0];
    const rec = top
      ? `${esc(shortName(ST[top[0]]?.station_name || top[0]))}<small>지금 ${liveOf(top[0])?.[0] ?? '–'}대 · 2시간 뒤 예상 ${fmt(top[2], 1)}대</small>`
      : `–<small>${dl} 이상 떨어진 곳 없음</small>`;
    return `<tr class="${id === state.sel ? 'sel' : ''}" data-id="${esc(id)}"><td>${k + 1}</td>`
      + `<td>${esc(shortName(s.station_name))}${now === 0 ? '<span class="badge zero">0대</span>' : ''}`
      + `<small>지금 ${now ?? '–'}대 · 부족 예상 ${fmt(-j.exp, 1)}대</small></td>`
      + `<td>${rec}</td><td class="num">${top ? `${fmt(top[1])}m` : '–'}</td></tr>`;
  }).join('') || '<tr><td colspan="4" class="note">조건에 맞는 보충할 곳이 없습니다</td></tr>';
}
$('#rank').onclick = (e) => { const tr = e.target.closest('tr[data-id]'); if (tr) select(tr.dataset.id); };

// ---------------------------------------------------------------- 선택한 대여소

function paintDetail(supplySet) {
  const id = state.sel, s = ST[id], j = judg(id), lv = liveOf(id), hh = hourOf();
  if (!s) return;
  // 지도 색과 맞춘다: 왼쪽 조건으로 보충할 곳 목록에서 빠졌으면 '조건 밖'
  const role = j.state !== 'judged' ? ['판정 없음', C.other] : supplySet.has(id) ? ['보충할 곳', C.supply]
    : j.supply ? ['보충할 곳 · 왼쪽 조건 밖', C.other] : isRecover(id) ? ['회수할 곳', C.recover] : ['그 외', C.other];
  $('#d-name').innerHTML = `선택한 대여소: ${esc(s.station_name)}<span class="badge" style="color:${role[1]}">${role[0]}</span>`;
  $('#d-sub').textContent = `${s.gu_name ?? ''} ${s.dong_name ?? ''} · 거치대 ${s.rack_count}개 · ${id}`;
  const zr = zeroRatio(s, 'hours'), er = zeroRatio(s, 'days');
  const chip = (lab, val, color = '') => `<span class="mini sm"><span class="sub">${lab}</span><b style="${color}">${val}</b></span>`;
  $('#sel-chips').innerHTML = chip('지금 재고', lv ? `${lv[0]}대` : '–')
    + chip(`부족 예상 (${hh}시 기준)`, j.state !== 'judged' ? '–' : j.exp < 0 ? `${fmt(-j.exp, 1)}대` : `없음 (예상 ${fmt(j.exp, 1)}대)`, j.exp < 0 ? `color:${C.supply}` : '')
    + chip('가장 가까운 역', s.nearest_metro_name ? `${esc(s.nearest_metro_name)} ${fmt(s.nearest_metro_m)}m` : '–')
    + chip(`0대 시간 비율 (최근 ${state.zper}일)`, zr == null ? '–' : `${fmt(zr, 1)}%`)
    + chip(`빈 날 (최근 ${state.zper}일)`, er == null ? '–' : `${fmt(er, 0)}% (${s[`empty_days_${state.zper}d`]}/${s[`obs_days_${state.zper}d`]}일)`);

  // 회수할 곳 후보: Lambda가 고른 3곳 (고른 거리 이상 떨어진 회수할 곳 중 가까운 순). 가까운 곳은 걸어서 빌리면 되므로 뺀다
  const dl = distLabel();
  const p = j.pairs?.[pairKey()];
  $('#pairs-title').textContent = `회수할 곳 후보 (${dl} 이상 떨어진 곳 중 가까운 3곳 · ${hh}시 기준 · ${state.n}대 이상)`;
  $('#pairs').innerHTML = isRecover(id) ? '<tr><td colspan="4" class="note">이 대여소가 회수할 곳입니다</td></tr>'
    : !p ? `<tr><td colspan="4" class="note">${dl} 이상 떨어진 회수할 곳이 없습니다</td></tr>`
    : p.map(([pid, dist, exp], k) => {
      const ps = ST[pid] || {}, pj = judg(pid);
      return `<tr class="${k === 0 ? 'sel' : ''}"><td>${esc(shortName(ps.station_name || pid))}<small>${esc(ps.dong_name ?? '')}</small></td>`
        + `<td class="num">${fmt(exp, 1)}대</td><td class="num">${liveOf(pid)?.[0] ?? '–'}/${ps.rack_count ?? '–'}대</td><td class="num">${fmt(dist)}m</td></tr>`;
    }).join('');

  // 주변도 함께 비는지 (5분마다)
  const near = (lab, z, n) => `<span>${lab}</span><div class="bar"><i style="width:${n ? (100 * z) / n : 0}%"></i></div>`
    + `<span>${n ? `${n}곳 중 ${z}곳 0대` : '주변 대여소 없음'}</span>`;
  $('#near').innerHTML = lv ? near('300m 안', lv[1], lv[2]) + near('500m 안', lv[3], lv[4]) : '<span class="note">지금 재고 없음</span>';

  // 비슷한 날 조건과 Quick 그래프 매개변수
  const w = J().weather[String(s.aws_stn_id)];
  const dayType = J().day_types[0];
  const [days, merged] = j.sim || [];
  $('#similar').innerHTML = '<span class="lab" style="margin:0">비슷한 날 = 오늘 조건</span><div class="chips-row">'
    + (w ? `<span class="pill">기온 ${w.band ?? '–'} · ${fmt(w.ta24, 1)}℃</span><span class="pill">비 ${w.rain ? '옴' : '안 옴'} · ${fmt(w.rn_day, 1)}mm</span>` : '<span class="pill">날씨 없음</span>')
    + `<span class="pill">${dayType}</span></div><p class="sub" style="flex:1 1 220px">`
    + (j.state === 'no_similar' ? `비슷한 날이 ${days ?? 0}일뿐이라(5일 미만) 아래 24시간 그래프가 비어 있습니다`
      : days ? `과거 ${days}일${merged ? ` (${merged} 합침)` : ''} · 순위는 ${hh}시와 ${(hh + 1) % 24}시 두 시간으로 계산` : '')
    + '</p>';
  const md = state.metro || 500;
  $('#metro-note').textContent = `지하철 선: 대여소에서 ${md >= 1000 ? '1km' : `${md}m`} 안 지하철역 승차+하차 (최근 12개월 평균)`
    + ` · 가장 가까운 역 ${s.nearest_metro_name ?? '–'} ${fmt(s.nearest_metro_m)}m${s.nearest_metro_m == null || s.nearest_metro_m > md ? ' → 이 거리 안에 역이 없어 지하철 선이 없습니다' : ''}`;
  quick.setParams({
    relStation: id, relDayType: dayType, relRain: w?.rain ? '비 옴' : '비 안 옴',
    relBands: [w?.band, merged].filter(Boolean), relMetroDist: String(md), relHour: String(hh),
  });
}

// ---------------------------------------------------------------- 필터
const paintN = chips('#n-chips', 'n', (v) => update({ n: Number(v) }));
// 최소 거리를 바꾸면 짝이 다른 거리로 옮겨 가므로 고른 대여소와 새 짝이 다 들어오게 다시 맞춘다
const paintD = chips('#d-chips', 'd', (v) => { update({ d: Number(v) }); zoomSel(); });
const paintZ = chips('#z-chips', 'z', (v) => update({ zmode: v }));
const paintM = chips('#m-chips', 'm', (v) => update({ metro: Number(v) }));
$('#f-zero').oninput = (e) => update({ zmin: Number(e.target.value) });
$('#f-zero-p').onchange = (e) => update({ zper: Number(e.target.value) });
$('#t-pair').onclick = () => update({ showPair: !state.showPair });
$('#reset').onclick = () => update({ ...DEFAULT });

function select(id) { update({ sel: id }); zoomSel(); }

function update(patch) {
  state = { ...state, ...patch };
  const list = supplyList();
  const supplySet = new Set(list);
  if (!state.sel || !ST[state.sel]) state.sel = list[0] || J().supply_order.find((id) => ST[id]) || ids[0];
  paintN(state.n); paintD(state.d); paintZ(state.zmode); paintM(state.metro);
  $('#f-zero').value = state.zmin; $('#f-zero-p').value = state.zper;
  $('#f-zero-v').textContent = state.zmin ? `${state.zmin}% 이상` : '끔 (0%)';
  $('#t-pair').classList.toggle('on', state.showPair);
  $('#rule-recover').textContent = `회수할 곳: ${hourOf()}시 재고와 2시간 뒤 예상 재고가 모두 ${state.n}대 이상`;

  const recover = Object.keys(J().stations).filter(isRecover).length;
  const short = list.reduce((t, id) => t - Math.min(0, judg(id).exp), 0);
  const zeroNow = Object.values(live.live).filter((v) => v[0] === 0).length;
  $('#k-supply').textContent = `${fmt(list.length)}곳`;
  $('#k-recover').textContent = `${fmt(recover)}곳`;
  $('#k-zero').textContent = `${fmt(zeroNow)}곳`;
  $('#k-short').textContent = `${fmt(short)}대`;
  const t = new Date(live.round_at);
  $('#to-live').textContent = `실시간 재고 ${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')} 갱신`;
  $('#map-sub').textContent = `점 색 ${hourOf()}시 기준 · 0대 테두리는 5분마다`;
  $('#rank-sub').textContent = `${hourOf()}시 기준 · 2시간 뒤 많이 모자라는 순 · ${list.length}곳`;
  paintMap(supplySet);
  paintRank(list);
  paintDetail(supplySet);
}

const src = (t, s) => base.latest?.sources?.find((x) => x.table === t && x.source === s)?.to
  ?? base.sources?.find((x) => x.table === t && x.source === s)?.to;
$('#to-base').textContent = `비슷한 날 자료 ${src('station_weather_slot', '기상') ?? '–'}까지 · 지난 일주일 ${src('station_week_hour', '재고') ?? '–'}까지`;
update({});

// 5분마다 새 회차가 올라온다. 1분마다 확인해 바뀌었으면 다시 그린다 (고른 대여소는 그대로)
setInterval(async () => {
  try {
    const next = await getJson('/api/map/live/latest.json');
    if (next.round !== live.round) { live = next; update({}); }
  } catch (e) { console.warn('실시간 지도 갱신 실패', e); }
}, POLL_MS);
