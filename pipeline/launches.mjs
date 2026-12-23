// 近期火箭发射：匿名接口每小时限 15 次，由 GitHub Actions 定时采集
// 仅保存所需的原始字段，译名调整不必重新采集
// 用法：node pipeline/launches.mjs out  →  写 out/launches.json；失败时保留上次结果
import { readFile, writeFile } from 'node:fs/promises';

const file = `${process.argv[2] || 'out'}/launches.json`;
let res = null;
for (let i = 0; i < 4 && !res; i++) {
  try {
    const r = await fetch('https://ll.thespacedevs.com/2.3.0/launches/upcoming/?limit=20', { headers: { 'User-Agent': 'LaunchFeedCollector/1.0' }, signal: AbortSignal.timeout(30000) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    res = (await r.json()).results;
  } catch (e) { console.warn(`launches attempt ${i + 1}: ${e.message}`); await new Promise((r) => setTimeout(r, 20000 * (i + 1))); }
}
if (!res) { console.warn('launches: keep previous'); process.exit(0); }
const trim = (r) => ({
  id: r.id, name: r.name, net: r.net, net_precision: r.net_precision && { abbrev: r.net_precision.abbrev }, status: r.status && { abbrev: r.status.abbrev },
  rocket: { configuration: { full_name: r.rocket?.configuration?.full_name } }, launch_service_provider: { name: r.launch_service_provider?.name },
  pad: { name: r.pad?.name, latitude: r.pad?.latitude, longitude: r.pad?.longitude, location: { name: r.pad?.location?.name } },
  mission: { orbit: { abbrev: r.mission?.orbit?.abbrev } },
});
const old = await readFile(file, 'utf8').catch(() => '');
await writeFile(file, JSON.stringify({ generatedAt: new Date().toISOString(), results: res.map(trim) }));
console.log(`launches: ${res.length}${old ? '' : ' (new file)'}`);
