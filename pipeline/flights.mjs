// 全球航班快照：从 OpenSky 取数，国内用 adsb.fi 补充，直接推送到指定接口，不写入仓库。
// 接收端返回 more 时每 150 秒推送一次，直到接收端要求停止或达到时限。
import { gzipSync } from 'node:zlib';

const { OPENSKY_ID, OPENSKY_SECRET, FLIGHTS_URL, FLIGHTS_KEY } = process.env;
for (const [k, v] of Object.entries({ OPENSKY_ID, OPENSKY_SECRET, FLIGHTS_URL, FLIGHTS_KEY })) if (!v) throw Error('缺少 ' + k);
const EVERY = 150e3, LIMIT = 50 * 60e3, begin = Date.now();
const wait = ms => new Promise(r => setTimeout(r, ms));
let token = null;

async function auth() {
  if (!token || Date.now() > token.until) {
    const r = await fetch('https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token', {
      method: 'POST', signal: AbortSignal.timeout(20000),
      body: new URLSearchParams({ grant_type: 'client_credentials', client_id: OPENSKY_ID, client_secret: OPENSKY_SECRET }),
    });
    if (!r.ok) throw Error('认证失败 ' + r.status);
    const d = await r.json();
    token = { value: d.access_token, until: Date.now() + (d.expires_in - 60) * 1000 };
  }
  return { authorization: 'Bearer ' + token.value };
}
// OpenSky 在中国内陆、河内、塔什干一带接收站很少，用 adsb.fi 按点补充（每点半径 250 海里，限每秒 1 次）。失败的点跳过
const POINTS = [[24, 102], [24, 110], [24, 117], [30, 92], [30, 104], [30, 111], [30, 118], [36, 80], [36, 104], [35, 110], [36, 117], [41, 112], [41, 119], [44, 84], [45, 126], [21, 106], [41, 69]];
async function extra() {
  const out = [];
  for (const [lat, lon] of POINTS) {
    const start = Date.now();
    try {
      const r = await fetch(`https://opendata.adsb.fi/api/v3/lat/${lat}/lon/${lon}/dist/250`, { headers: { 'user-agent': 'flight-layer/1.0' }, signal: AbortSignal.timeout(8000) });
      if (r.ok) { const d = await r.json(); out.push({ now: d.now, ac: d.ac || [] }); }
    } catch {}
    await wait(Math.max(0, 1200 - (Date.now() - start)));
  }
  return out;
}
async function once() {
  const more = await extra();
  const r = await fetch('https://opensky-network.org/api/states/all', { headers: await auth(), signal: AbortSignal.timeout(30000) });
  const left = r.headers.get('x-rate-limit-remaining');
  if (r.status === 401) token = null;
  if (r.status === 429) { console.log('今日额度已用完'); return false; }
  if (!r.ok) throw Error('OpenSky HTTP ' + r.status);
  // 错误信息不带地址，避免出现在公开日志里
  const p = await fetch(FLIGHTS_URL, { method: 'POST', redirect: 'manual', signal: AbortSignal.timeout(30000),
    headers: { 'x-flights-key': FLIGHTS_KEY, 'content-type': 'application/octet-stream' }, body: gzipSync(JSON.stringify({ states: (await r.json()).states, extra: more })) })
    .catch(e => { throw Error('推送失败 ' + e.name); });
  if (!p.ok) throw Error('推送 HTTP ' + p.status);
  const d = await p.json();
  console.log('航班', d.rows, '补充点', more.length + '/' + POINTS.length, '剩余额度', left, d.more ? '继续' : '无人查看，结束');
  return d.more;
}

let failed = 0;
while (true) {
  let more = true;
  try { more = await once(); failed = 0; } catch (e) { console.log(e.message); if (++failed >= 3) process.exit(1); }
  if (!more || Date.now() - begin + EVERY > LIMIT) break;
  await wait(failed ? 20e3 : EVERY);
}
