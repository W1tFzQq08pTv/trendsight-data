// 近地轨道天体根数：空间站、哈勃、对地观测卫星，以及星链 / OneWeb / 千帆星座的抽样
// 用法：node pipeline/sats.mjs out  →  写 out/sats.json
// 星链全量约 9000 颗（数 MB），在 GitHub Actions 抽样后写入 data 分支
// 只保存平根数，供下游外推位置
import { readFile, writeFile } from 'node:fs/promises';

const GP = 'https://celestrak.org/NORAD/elements/gp.php';
// 星座抽样数：按 NORAD 编号均匀取样，覆盖各轨道壳层
export const GROUPS = { starlink: 160, oneweb: 36, qianfan: 24, gnss: 48, geo: 36 };
if (process.env.SKIP_STARLINK) delete GROUPS.starlink; // 本地调试：星链全量下载容易被限流
// 单独列出的知名卫星（NORAD 编号）
export const NAMED = [20580, 25994, 27424, 49260, 43013, 43010, 39084, 41335, 54234, 41882, 48808, 41836]; // 后三颗为风云四号 A / B、向日葵 9 号（静止轨道气象卫星）

async function get(q) {
  for (let i = 0; i < 5; i++) {
    try {
      const r = await fetch(`${GP}?${q}&FORMAT=json`, { headers: { 'User-Agent': 'Mozilla/5.0 (data pipeline)' }, signal: AbortSignal.timeout(60000) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const j = await r.json();
      if (!Array.isArray(j)) throw new Error('not array');
      return j;
    } catch (e) {
      console.warn(`sats ${q} attempt ${i + 1}: ${e.message}`);
      await new Promise((r) => setTimeout(r, 3000 * (i + 1)));
    }
  }
  return null;
}

export function compact(x, g) {
  return {
    n: x.OBJECT_NAME, id: x.NORAD_CAT_ID, cos: x.OBJECT_ID, g,
    ep: Date.parse(x.EPOCH + 'Z'),
    mm: x.MEAN_MOTION, e: x.ECCENTRICITY, i: x.INCLINATION,
    raan: x.RA_OF_ASC_NODE, argp: x.ARG_OF_PERICENTER, ma: x.MEAN_ANOMALY,
  };
}

// 各组的轨道筛选：低轨星座剔除仍在爬升 / 即将再入的个体（每天超过 15.6 圈 ≈ 低于 400km）；
// 导航卫星取中轨（每天约 1.7–2.3 圈）；静止轨道取每天约 1 圈、近圆的
const ORBIT_OK = {
  gnss: (x) => x.MEAN_MOTION > 1.6 && x.MEAN_MOTION < 2.4 && x.ECCENTRICITY < 0.05,
  geo: (x) => x.MEAN_MOTION > 0.98 && x.MEAN_MOTION < 1.02 && x.ECCENTRICITY < 0.01 && x.INCLINATION < 3,
};
const LEO_OK = (x) => x.MEAN_MOTION > 11 && x.MEAN_MOTION < 15.6 && x.ECCENTRICITY < 0.01;
// 均匀抽样
export function sample(list, k, g) {
  const ok = list.filter(ORBIT_OK[g] || LEO_OK)
    .sort((a, b) => a.NORAD_CAT_ID - b.NORAD_CAT_ID);
  if (ok.length <= k) return ok;
  const step = ok.length / k;
  return Array.from({ length: k }, (_, j) => ok[Math.floor(j * step)]);
}

// 空间站组里对接中的飞船、舱段与主体共轨，只保留主体和独立飞行的个体
export function stations(list) {
  const main = list.filter((x) => [25544, 48274].includes(x.NORAD_CAT_ID));
  return list.filter((x) => main.includes(x) || !main.some((m) =>
    Math.abs(m.MEAN_MOTION - x.MEAN_MOTION) < 0.02 && Math.abs(m.INCLINATION - x.INCLINATION) < 0.1
    && Math.abs(((m.RA_OF_ASC_NODE - x.RA_OF_ASC_NODE + 540) % 360) - 180) < 1));
}

const outDir = process.argv[2] || 'out';
const file = `${outDir}/sats.json`;
const old = JSON.parse(await readFile(file, 'utf8').catch(() => '{}'));
const oldBy = {};
for (const s of old.sats || []) (oldBy[s.g] ||= []).push(s);

const out = [], counts = {};
let ok = 0;
const st = await get('GROUP=stations');
if (st) { out.push(...stations(st).map((x) => compact(x, 'station'))); ok++; } else out.push(...(oldBy.station || []));
// CATNR 不支持逐个以逗号列出，逐颗查询；某颗失败时沿用上次的根数
for (const id of NAMED) {
  const r = await get(`CATNR=${id}`);
  const x = r?.[0] ? compact(r[0], 'named') : (oldBy.named || []).find((s) => s.id === id);
  if (x) out.push(x);
  if (r?.[0]) ok++;
}
for (const [g, k] of Object.entries(GROUPS)) {
  const l = await get(`GROUP=${g}`);
  if (l) { out.push(...sample(l, k, g).map((x) => compact(x, g))); counts[g] = l.filter(ORBIT_OK[g] || (() => true)).length; ok++; console.log(`sats ${g}: ${l.length} → ${Math.min(k, l.length)}`); }
  else { out.push(...(oldBy[g] || [])); if (old.counts?.[g]) counts[g] = old.counts[g]; }
}
if (!ok && !old.sats) { console.error('sats: nothing fetched'); process.exit(1); }
await writeFile(file, JSON.stringify({ generatedAt: ok ? new Date().toISOString() : old.generatedAt, counts, sats: out }));
console.log(`sats: ${out.length} objects, ${ok} queries ok`);
