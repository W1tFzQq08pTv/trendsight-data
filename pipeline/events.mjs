// 全球突发事件：战争冲突、袭击、自然灾害、重大事故。只取公开数据，不在采集时翻译。
// 来源：维基百科每日时事（CC BY-SA 4.0）、UCDP 候选事件（CC BY 4.0）、GDACS、USGS（公有领域）、NASA EONET（公有领域）
// 用法：node pipeline/events.mjs 上次的.json 输出.json  任一来源失败时沿用上次的该部分
import { readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';

const DAY = 86400e3, UA = { 'user-agent': 'event-layer/1.0' };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function get(url, type = 'json') {
  for (let i = 0; ; i++) {
    try { const r = await fetch(url, { headers: UA, signal: AbortSignal.timeout(40000) }); if (!r.ok) throw Error('HTTP ' + r.status); return await r[type](); } catch (e) { if (i === 2) throw e; await wait(3000 * (i + 1)); }
  }
}
const iso = (t) => new Date(t).toISOString(), round = (x) => +(+x).toFixed(3), hash = (s) => createHash('sha1').update(s).digest('hex').slice(0, 12);

// ---------- 维基百科每日时事 ----------
const plain = (s) => s.replace(/\{\{[^{}]*\}\}/g, '').replace(/\[\[(?:[^|\]]*\|)?([^\]]*)\]\]/g, '$1').replace(/'{2,}/g, '').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
// 「某国籍」「某国制造」这类带连字符的链接不是事发地
const links = (s) => [...s.matchAll(/\[\[([^|\]#]+)[^\]]*\]\](?!-)/g)].map((m) => m[1].trim()).filter((t) => !/^(File|Image|Category):/i.test(t));
const DISASTER = [['quake', /earthquake|aftershock/], ['volcano', /volcan|erupt/], ['flood', /flood|landslide|mudslide|dam (?:collapse|burst)/], ['storm', /typhoon|hurricane|cyclone|tornado|storm|blizzard/], ['fire', /wildfire|bushfire|forest fire/]];
const HEALTH = /outbreak|epidemic|pandemic|cholera|ebola|measles|mpox|marburg|bird flu|avian influenza|plague|dengue|polio/i;
export function parseDay(text, date) {
  const out = [], path = []; let section = '';
  for (const line of text.split('\n')) {
    const h = /^(?:'''(.+?)'''|;\s*(.+))\s*$/.exec(line);
    if (h) { section = (h[1] || h[2]).toLowerCase(); path.length = 0; continue; }
    const m = /^(\*+)\s*(.+)$/.exec(line);
    if (!m || !section) continue;
    const depth = m[1].length, body = m[2], sources = [...body.matchAll(/\[https?:\/\/(\S+)\s+\(?(.*?)\)?\](?!\])/g)].map((s) => plain(s[2]).replace(/^\(|\)$/g, '')).filter(Boolean);
    if (!sources.length) { path.length = depth - 1; path[depth - 1] = body; continue; }
    const raw = body.replace(/\[https?:\/\/[^\]]*\]/g, ''), t = plain(raw), up = path.slice(0, depth - 1).filter(Boolean);
    let kind = '';
    if (/armed conflict|attack/.test(section)) kind = 'war';
    else if (/disaster|accident/.test(section)) kind = DISASTER.find(([, re]) => re.test(t.toLowerCase()))?.[0] || 'accident';
    else if (/health/.test(section) && HEALTH.test(t)) kind = 'health';
    if (!kind || t.length < 25) continue;
    out.push({ id: 'w' + hash(date + t), k: kind, date, t, topic: plain(/\[\[[^\]]+\]\]/.exec(up.at(-1) || '')?.[0] || up.at(-1) || ''), src: [...new Set(sources)].slice(0, 3), near: links(raw), far: up.reverse().flatMap(links) });
  }
  return out;
}
// 地点取正文中最具体的地名，其次是所属事件条目的坐标。国家级坐标最后才用；机构、建筑排在行政区之后，避免定位到发布消息的机构
const COUNTRY = new Set(), names = new Intl.DisplayNames('en', { type: 'region' });
for (let a = 65; a < 91; a++) for (let b = 65; b < 91; b++) { const cc = String.fromCharCode(a, b), n = names.of(cc); if (n !== cc) COUNTRY.add(n); }
for (const n of ['Turkey', 'Myanmar', 'Ivory Coast', 'Democratic Republic of the Congo', 'Republic of the Congo', 'Palestine', 'State of Palestine']) COUNTRY.add(n);
const CITY_STATE = new Set(['Singapore', 'Monaco', 'Hong Kong', 'Macau', 'Gibraltar', 'Vatican City']);
const ORG = /\b(Force|Forces|Ministry|Minister|Agency|Council|Company|Army|Navy|Guard|University|Organi[sz]ation|Embassy|Police|Court|Party|Parliament|Pentagon|Hospital|Commission|Corporation|Government|Nations|Group|Union|Institute|Service)\b/;
const LEVEL = { city: 0, adm3rd: 1, isle: 1, adm2nd: 2, adm1st: 3, country: 9 };
export function locate(item, coords) {
  const rank = (list, far) => list.map((t, i) => ({ t, c: coords.get(t), i })).filter((x) => x.c && !ORG.test(x.t)).map((x) => COUNTRY.has(x.t) && !CITY_STATE.has(x.t) ? { ...x, c: { ...x.c, type: 'country' } } : x).map((x) => ({ ...x, s: (LEVEL[x.c.type] ?? 5) + (far ? 6 : 0) + x.i / 100 }));
  return [...rank(item.near), ...rank(item.far, true)].sort((a, b) => a.s - b.s)[0] || null;
}
const WIKI = 'https://en.wikipedia.org/w/api.php?format=json&formatversion=2&action=query&redirects=1&';
async function wiki(now) {
  const month = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'], days = [];
  for (let i = 0; i < 8; i++) { const d = new Date(now - i * DAY); days.push([`Portal:Current events/${d.getUTCFullYear()} ${month[d.getUTCMonth()]} ${d.getUTCDate()}`, iso(d).slice(0, 10)]); }
  const pages = (await get(WIKI + 'prop=revisions&rvprop=content&rvslots=main&titles=' + encodeURIComponent(days.map((d) => d[0]).join('|')))).query.pages;
  const items = days.flatMap(([title, date]) => { const p = pages.find((x) => x.title === title); return p?.revisions ? parseDay(p.revisions[0].slots.main.content, date) : []; });
  const names = [...new Set(items.flatMap((x) => [...x.near, ...x.far]))], coords = new Map();
  for (let i = 0; i < names.length; i += 50) {
    const q = (await get(WIKI + 'prop=coordinates&coprop=type&colimit=max&titles=' + encodeURIComponent(names.slice(i, i + 50).join('|')))).query, alias = new Map([...(q.normalized || []), ...(q.redirects || [])].map((r) => [r.from, r.to])), at = new Map();
    for (const p of q.pages) if (p.coordinates) at.set(p.title, { lat: p.coordinates[0].lat, lon: p.coordinates[0].lon, type: p.coordinates[0].type });
    for (const n of names.slice(i, i + 50)) { let t = n; for (let k = 0; k < 3 && alias.has(t); k++) t = alias.get(t); if (at.has(t)) coords.set(n, at.get(t)); }
    await wait(400);
  }
  return items.map((x) => { const p = locate(x, coords), { near, far, ...rest } = x; return p && { ...rest, lat: round(p.c.lat), lon: round(p.c.lon), place: p.t, ...(p.c.type === 'country' && { wide: 1 }) }; }).filter(Boolean);
}

// ---------- 灾害 ----------
async function usgs(now) {
  return (await get('https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_week.geojson')).features.filter((f) => f.properties.type === 'earthquake' && (f.properties.mag >= 5.5 || ['yellow', 'orange', 'red'].includes(f.properties.alert)))
    .map(({ id, properties: p, geometry: { coordinates: [lon, lat, depth] } }) => ({ id: 'q' + id, k: 'quake', date: iso(p.time), lat: round(lat), lon: round(lon), mag: p.mag, depth: Math.round(depth), place: p.place, alert: p.alert || '', tsunami: p.tsunami, felt: p.felt || 0, src: ['USGS'] }));
}
const GD = { FL: 'flood', WF: 'fire', VO: 'volcano', DR: 'drought' }; // 台风由天气快照提供
async function gdacs(now) {
  const day = (t) => iso(t).slice(0, 10), list = (await get(`https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?eventlist=FL,VO,WF,DR&alertlevel=Green;Orange;Red&fromdate=${day(now - 14 * DAY)}&todate=${day(now + DAY)}`)).features || [];
  const rows = list.map(({ properties: p, geometry: g }) => ({ id: 'g' + p.eventtype + p.eventid, k: GD[p.eventtype], date: p.todate + 'Z', from: p.fromdate.slice(0, 10), lat: round(g.coordinates[1]), lon: round(g.coordinates[0]), name: p.eventname || '', ccs: (p.affectedcountries || []).map((c) => c.iso2).filter((c) => /^[A-Z]{2}$/.test(c || '')), country: p.country || '',
    alert: p.alertlevel.toLowerCase(), size: p.severitydata?.severity || 0, unit: p.severitydata?.severityunit || '', src: ['GDACS'] })).filter((x) => x.k && Number.isFinite(x.lat));
  const strong = (x) => x.alert !== 'green', recent = (x) => now - Date.parse(x.date) < 8 * DAY;
  // 绿色预警数量多、影响小：干旱只留橙红，野火只留过火面积最大的一批
  const fires = rows.filter((x) => x.k === 'fire' && recent(x)).sort((a, b) => strong(b) - strong(a) || b.size - a.size).slice(0, 25);
  return [...rows.filter((x) => x.k === 'drought' ? strong(x) : x.k !== 'fire' && recent(x)), ...fires];
}
async function eonet(now) {
  return (await get('https://eonet.gsfc.nasa.gov/api/v3/events?status=open&category=volcanoes&limit=60')).events.map((e) => ({ e, g: e.geometry.at(-1) })).filter(({ g }) => g?.type === 'Point' && now - Date.parse(g.date) < 45 * DAY)
    .map(({ e, g }) => ({ id: 'n' + e.id, k: 'volcano', date: g.date, lat: round(g.coordinates[1]), lon: round(g.coordinates[0]), name: e.title.replace(/ Volcano\b/, ''), src: ['NASA EONET'] }));
}

// ---------- UCDP：按冲突与约 1° 网格汇总最近的伤亡 ----------
export function csv(text) {
  const rows = []; let row = [], cell = '', quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) { if (c === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else quoted = false; } else cell += c; }
    else if (c === '"') quoted = true; else if (c === ',') { row.push(cell); cell = ''; } else if (c === '\n') { row.push(cell.replace(/\r$/, '')); rows.push(row); row = []; cell = ''; } else cell += c;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  const head = rows.shift().map((h) => h.replace(/^\uFEFF/, ''));
  return rows.filter((r) => r.length === head.length).map((r) => Object.fromEntries(head.map((h, i) => [h, r[i]])));
}
// 文件按月发布，month 为该月第一天；少数跨月记录归到首尾两周
export function zones(rows, month) {
  const time = (s) => Date.parse(s.replace(' ', 'T') + 'Z'), from = Date.parse(month), end = Math.max(...rows.map((r) => time(r.date_end))), WEEKS = 5, wars = new Map(), cells = new Map();
  for (const r of rows) {
    const t = time(r.date_end), best = +r.best || 0;
    if (!(t >= from)) continue;
    // XXX 开头为尚未归类的冲突，按国家与暴力类型归并
    const name = /^XXX/.test(r.conflict_name) ? '' : r.conflict_name, key = name || r.country + '|' + r.type_of_violence;
    const w = wars.get(key) || { name, type: +r.type_of_violence, countries: {}, dead: 0, civil: 0, events: 0, bulk: 0, weeks: Array(WEEKS).fill(0), sides: {} };
    w.dead += best; w.civil += +r.deaths_civilians || 0; w.events++; w.countries[r.country] = (w.countries[r.country] || 0) + 1; if (t - time(r.date_start) < 8 * DAY) w.weeks[Math.min(WEEKS - 1, Math.floor((t - from) / (7 * DAY)))] += best; else w.bulk += best; // 整段时期的汇总数不分摊到周
    if (!/^XXX/.test(r.dyad_name)) w.sides[r.dyad_name] = (w.sides[r.dyad_name] || 0) + 1;
    wars.set(key, w);
    if (+r.where_prec > 5) continue; // 只知道所在国家的不落点
    const id = key + '|' + Math.round(r.latitude) + '|' + Math.round(r.longitude), c = cells.get(id) || { war: key, dead: 0, events: 0, lat: 0, lon: 0, last: 0, area: {} };
    c.dead += best; c.events++; c.lat += +r.latitude; c.lon += +r.longitude; c.last = Math.max(c.last, t); c.area[r.adm_1 || r.where_coordinates] = (c.area[r.adm_1 || r.where_coordinates] || 0) + 1;
    cells.set(id, c);
  }
  const top = (o) => Object.entries(o).sort((a, b) => b[1] - a[1])[0]?.[0] || '', list = [...cells.values()].filter((c) => c.dead > 0).sort((a, b) => b.dead - a.dead).slice(0, 320), keys = [...new Set(list.map((c) => c.war))];
  return { until: iso(end).slice(0, 10), from: iso(from).slice(0, 10),
    wars: keys.map((k) => { const { countries, sides, ...w } = wars.get(k); return { ...w, country: top(countries), side: top(sides) }; }),
    cells: list.map((c) => ({ w: keys.indexOf(c.war), dead: c.dead, n: c.events, lat: round(c.lat / c.events), lon: round(c.lon / c.events), last: iso(c.last).slice(0, 10), area: top(c.area) })) };
}
async function ucdp() {
  const page = await get('https://ucdp.uu.se/downloads/', 'text'), file = /candidateged\/GEDEvent_v\d+_0_\d+\.csv/.exec(page)?.[0]; // 页面上最新的月度文件排在最前
  if (!file) throw Error('没有找到月度文件');
  const [, yy, mm] = /v(\d+)_0_(\d+)/.exec(file);
  return { version: `${yy}.0.${mm}`, ...zones(csv(await get('https://ucdp.uu.se/downloads/' + file, 'text')), `20${yy}-${mm.padStart(2, '0')}-01`) };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [prev, out] = process.argv.slice(2), now = Date.now(), old = await readFile(prev, 'utf8').then(JSON.parse).catch(() => ({}));
  const parts = { ...old.parts }, failed = [];
  for (const [key, fn] of Object.entries({ wiki, usgs, gdacs, eonet })) try { parts[key] = await fn(now); } catch (e) { failed.push(key); console.warn(key, e.message); }
  // UCDP 每月更新，一天查一次
  let war = old.war;
  if (!war || now - Date.parse(old.warAt || 0) > 20 * 3600e3) try { war = await ucdp(); old.warAt = iso(now); } catch (e) { failed.push('ucdp'); console.warn('ucdp', e.message); }
  if (!parts.wiki && !parts.gdacs && !parts.usgs) throw Error('所有来源都失败');
  await writeFile(out, JSON.stringify({ generatedAt: iso(now), warAt: old.warAt, failed, parts, war }));
  console.log(Object.entries(parts).map(([k, v]) => k + ' ' + v.length).join('，'), '战区', war?.cells.length, '冲突', war?.wars.length, 'UCDP', war?.version, war?.from, war?.until, failed.length ? '失败 ' + failed : '');
}
