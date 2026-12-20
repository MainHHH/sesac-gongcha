// 화면 공통 도구
import { config, requireLogin, authHeaders, onUnauthorized, paintUser } from './auth.js';

// AWS 배포에서는 화면을 그리기 전에 로그인부터 확인한다 (로컬은 바로 지나간다). 모든 화면이 이 파일을 불러온다.
paintUser(await requireLogin());
export const $ = (s) => document.querySelector(s);
export const $$ = (s) => [...document.querySelectorAll(s)];
export const fmt = (n, d = 0) => (n == null || Number.isNaN(n) ? '–'
  : n.toLocaleString('ko-KR', { minimumFractionDigits: d, maximumFractionDigits: d }));
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export async function getJson(url) {
  const r = await fetch(url, url.startsWith('/api/') ? { headers: await authHeaders() } : undefined);
  if (r.status === 401) await onUnauthorized();
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || `${r.status} ${url}`);
  return body;
}

// 칩 묶음: 누르면 onPick(값), paint(값)으로 켜진 칩을 맞춘다
export function chips(sel, attr, onPick) {
  const els = $$(`${sel} .chip`);
  els.forEach((c) => c.addEventListener('click', () => onPick(c.dataset[attr])));
  return (v) => els.forEach((c) => c.classList.toggle('on', c.dataset[attr] === String(v)));
}

// 지도 버킷 기준값의 대여소 표 → {대여소 ID: {열: 값}}
export async function loadStations() {
  const latest = await getJson('/api/map/base/latest.json');
  const st = await getJson(`/api/map/${latest.files.stations}`);
  const out = {};
  for (const row of st.rows) {
    const o = {};
    st.columns.forEach((c, i) => { o[c] = row[i]; });
    out[o.station_id] = o;
  }
  return { latest, stations: out };
}

// 대여소 이름 앞 번호("108. ")는 목록에서 길어 보여 떼고 쓴다
export const shortName = (name) => String(name ?? '').replace(/^\d+\.\s*/, '');

// ---------------------------------------------------------------- 지도 (MapLibre GL 5)
// 배경은 /config.json에 VWorld 키가 있으면 국토교통부 VWorld 일반 지도(Base), 없으면 OpenStreetMap을 옅게 깐다.
// 출처 표시가 두 지도 모두 이용 조건이다. WebGL로 그려 확대·축소가 끊김 없이 이어진다.
export async function createMap(container, bounds) {
  const cfg = await config();
  const vw = !!cfg.vworldKey;
  const map = new maplibregl.Map({
    container, bounds, fitBoundsOptions: { padding: 8 }, minZoom: 9, maxZoom: 19,
    dragRotate: false, pitchWithRotate: false, touchPitch: false, attributionControl: false,
    style: {
      version: 8,
      sources: {
        base: {
          type: 'raster', tileSize: 256, maxzoom: 19,
          tiles: [vw ? `https://api.vworld.kr/req/wmts/1.0.0/${cfg.vworldKey}/Base/{z}/{y}/{x}.png` : 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
          attribution: vw ? '© <a href="https://www.vworld.kr">국토교통부 VWorld</a>' : '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        },
      },
      layers: [{ id: 'base', type: 'raster', source: 'base', paint: vw ? {} : { 'raster-saturation': -0.85, 'raster-opacity': 0.6 } }],
    },
  });
  map.touchZoomRotate.disableRotation();
  map.keyboard.disableRotation();
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-left');
  map.addControl(new maplibregl.AttributionControl({ compact: false }), 'bottom-right');
  // 스타일만 준비되면 점·선을 얹을 수 있다. 배경 타일이 다 올 때까지('load') 기다리지 않아 점이 먼저 보인다
  if (!map.isStyleLoaded()) await new Promise((r) => map.once('style.load', r));
  return map;
}

// 대여소 위치들의 경계 → [[서경, 남위], [동경, 북위]]
export function boundsOf(points) {
  const b = new maplibregl.LngLatBounds();
  for (const [lon, lat] of points) b.extend([lon, lat]);
  return b;
}

// 점 대여소 GeoJSON. props(id) → 그 점의 그리기 속성
export const pointsGeo = (ST, ids, props) => ({
  type: 'FeatureCollection',
  features: ids.map((id) => ({ type: 'Feature', properties: { id, ...props(id) },
    geometry: { type: 'Point', coordinates: [ST[id].lon, ST[id].lat] } })),
});

// 대여소 점 레이어: 속성 r(반지름)·fill·sc(테두리 색)·sw(테두리 굵기)·k(위에 그릴 순서)
// 확대하면 점이 조금씩 커진다 (줌 11 → 1배, 16 → 1.8배)
export function addStationLayer(map, id, data) {
  map.addSource(id, { type: 'geojson', data });
  map.addLayer({
    id, type: 'circle', source: id,
    layout: { 'circle-sort-key': ['get', 'k'] },
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, ['get', 'r'], 16, ['*', ['get', 'r'], 1.8]],
      'circle-color': ['get', 'fill'], 'circle-opacity': 0.92,
      'circle-stroke-color': ['get', 'sc'], 'circle-stroke-width': ['get', 'sw'],
    },
  });
}

// 마우스를 올리면 설명, 누르면 onClick(feature). 레이어 하나에 붙인다
export function hoverTip(map, layer, html, onClick) {
  const pop = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: 'tip', maxWidth: '280px' });
  map.on('mousemove', layer, (e) => {
    map.getCanvas().style.cursor = 'pointer';
    const f = e.features[0];
    pop.setLngLat(e.lngLat).setHTML(html(f)).addTo(map);
  });
  map.on('mouseleave', layer, () => { map.getCanvas().style.cursor = ''; pop.remove(); });
  if (onClick) map.on('click', layer, (e) => onClick(e.features[0]));
}

// 중심에서 반지름 m인 원 (반경 표시용 다각형)
export function circleGeo(lon, lat, m, n = 72) {
  const dy = m / 111320, dx = m / (111320 * Math.cos((lat * Math.PI) / 180));
  const ring = Array.from({ length: n + 1 }, (_, i) => {
    const t = (2 * Math.PI * i) / n;
    return [lon + dx * Math.cos(t), lat + dy * Math.sin(t)];
  });
  return { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: ring } };
}
