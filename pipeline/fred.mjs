// 美国 / 欧元区宏观补充数据：从 FRED（圣路易斯联储）公开 CSV 和欧盟统计局拉取主数据源缺少的指标历史
// 用法：node pipeline/fred.mjs out  →  写 out/fred.json
// 单个序列失败时保留上一次的数据（out 目录是上次 data 分支的工作树）
import { readFile, writeFile } from 'node:fs/promises';

// 只存原始水平值，同比 / 环比由下游换算
export const FRED_SERIES = {
  PCEPILFE: '核心 PCE 物价指数（月）',
  PCEPI: 'PCE 物价指数（月）',
  ICSA: '初请失业金人数（周，季调）',
  CCSA: '续请失业金人数（周，季调）',
  CP0000EZ19M086NEST: '欧元区 HICP 指数（月）',
};

async function fetchSeries(id) {
  const url = `https://fred.stlouisfed.org/graph/fredgraph.csv?id=${id}&cosd=2005-01-01`;
  for (let i = 0; i < 7; i++) { // FRED 对频繁请求偶尔返回 403，退避重试
    try {
      const r = await fetch(url, { headers: { 'User-Agent': 'Mozilla/5.0 (data pipeline)' }, signal: AbortSignal.timeout(30000) });
      if (r.status === 404) { console.warn(`fred ${id}: 404`); return null; }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const rows = (await r.text()).trim().split(/\r?\n/).slice(1)
        .map((l) => l.split(','))
        .filter(([d, v]) => /^\d{4}-\d{2}-\d{2}$/.test(d) && v !== '.' && Number.isFinite(+v))
        .map(([d, v]) => [d, +v]);
      if (rows.length < 24) throw new Error(`rows ${rows.length}`);
      return rows;
    } catch (e) {
      console.warn(`fred ${id} attempt ${i + 1}: ${e.message}`);
      await new Promise((r) => setTimeout(r, 4000 * (i + 1)));
    }
  }
  return null;
}

// 欧元区 HICP 同比（%）：欧盟统计局公布值，成员国范围随时间变化，与官方标题值一致。旧数据集 prc_hicp_manr 已停更
export const HICP_SERIES = { EA_HICP: 'TOTAL', EA_HICP_CORE: 'TOT_X_NRG_FOOD' };
export function parseEurostat(j) {
  if (j.size.reduce((a, n) => a * n, 1) !== j.size.at(-1) || j.id.at(-1) !== 'time') throw new Error('维度不唯一');
  return Object.entries(j.dimension.time.category.index).sort((a, b) => a[1] - b[1])
    .filter(([, i]) => Number.isFinite(j.value[i])).map(([m, i]) => [`${m}-01`, j.value[i]]);
}
async function fetchHicp(code) {
  const url = `https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/prc_hicp_minr?freq=M&geo=EA&unit=RCH_A&coicop18=${code}&sinceTimePeriod=2005-01`;
  for (let i = 0; i < 3; i++) {
    try {
      const r = await fetch(url, { signal: AbortSignal.timeout(30000) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const rows = parseEurostat(await r.json());
      if (rows.length < 24) throw new Error(`rows ${rows.length}`);
      return rows;
    } catch (e) {
      console.warn(`eurostat ${code} attempt ${i + 1}: ${e.message}`);
      await new Promise((r) => setTimeout(r, 3000 * (i + 1)));
    }
  }
  return null;
}

const outDir = process.argv[2] || 'out';
const file = `${outDir}/fred.json`;
const old = JSON.parse(await readFile(file, 'utf8').catch(() => '{}'));
const series = { ...(old.series || {}) };
let ok = 0;
for (const id of Object.keys(FRED_SERIES)) {
  const rows = await fetchSeries(id);
  await new Promise((r) => setTimeout(r, 2500));
  if (rows) { series[id] = rows; ok++; console.log(`fred ${id}: ${rows.length} rows, last ${rows.at(-1).join(' ')}`); }
}
for (const [id, code] of Object.entries(HICP_SERIES)) {
  const rows = await fetchHicp(code);
  if (rows) { series[id] = rows; ok++; console.log(`eurostat ${id}: ${rows.length} rows, last ${rows.at(-1).join(' ')}`); }
}
if (!ok && !old.series) { console.error('fred: no series fetched'); process.exit(1); }
await writeFile(file, JSON.stringify({ generatedAt: ok ? new Date().toISOString() : old.generatedAt, series }));
console.log(`fred: ${ok}/${Object.keys(FRED_SERIES).length + Object.keys(HICP_SERIES).length} series updated`);
