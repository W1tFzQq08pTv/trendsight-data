// 图片素材：地球卫星层的航天器照片与机构 logo、大宗商品 / 外汇的实物照片
// 从维基共享资源取缩略图，作者与许可证写入 credits.json
// 通过 GitHub Actions 手动运行（space-assets.yml），产物供人工审核
// 用法：node pipeline/space-assets.mjs out-dir [只取某组: crafts|orgs|goods]
import { mkdir, writeFile } from 'node:fs/promises';

const UA = { 'User-Agent': 'PublicDataAssets/1.0 (static asset lookup)' };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// 维基对频繁请求返回 429：每次请求间隔 1.2 秒，失败后退避重试
const get = async (u) => {
  for (let i = 0; i < 6; i++) {
    await sleep(1200);
    try { const r = await fetch(u, { headers: UA }); if (r.ok) return r; console.log('http', r.status); } catch {}
    await sleep(5000 * (i + 1));
  }
  throw new Error('fetch ' + u);
};
const json = async (u) => (await get(u)).json();

// 值为英文维基条目（取条目主图），或以 File: 开头直接指定共享资源文件；数组为多个候选（存为 key、key-2…，审核时挑选）
export const CRAFTS = {
  iss: 'International Space Station',
  landsat8: 'Landsat 8', css: 'Tiangong space station', hst: 'Hubble Space Telescope',
  terra: 'Terra (satellite)', aqua: 'Aqua (satellite)', landsat9: 'Landsat 9',
  noaa20: 'NOAA-20', noaa21: 'NOAA-21', fy3: ['Fengyun', 'Fengyun-3D'], sentinel3: 'Sentinel-3',
  starlink: ['File:Starlink v1.5 satellite California Science Center.jpg', 'File:Starlink Mission (47926144123).jpg'], oneweb: ['OneWeb satellite constellation', 'OneWeb'], qianfan: ['Qianfan', 'Spacesail Constellation'],
  shenzhou: 'Shenzhou (spacecraft)', tianzhou: 'Tianzhou (spacecraft)', soyuz: 'Soyuz MS', progress: 'Progress MS',
  dragon: 'SpaceX Dragon 2', cygnus: 'Cygnus (spacecraft)',
};
// 机构：维基数据的 logo 属性（P154）
export const ORGS = {
  nasa: 'NASA', cmsa: 'China Manned Space Agency', spacex: 'SpaceX', esa: 'European Space Agency',
  noaa: 'National Oceanic and Atmospheric Administration', usgs: 'United States Geological Survey',
  cma: 'China Meteorological Administration', eutelsat: 'Eutelsat OneWeb', ssst: 'Shanghai Spacecom Satellite Technology',
  roscosmos: 'Roscosmos', ng: 'Northrop Grumman', jaxa: 'JAXA',
};
// 商品 / 外汇：实物照片
export const GOODS = {
  gold: ['Gold bar', 'Bullion', 'Gold'], silver: ['Silver', 'Silver coin', 'Silver bullion'], platinum: 'File:Platinum-nugget.jpg', palladium: 'Palladium',
  copper: ['File:Copper wire comparison.JPG', 'File:Cu-Scheibe.JPG'], aluminium: 'File:Lingot aluminium.jpg',
  crude: ['Petroleum', 'Barrel (unit)', 'Oil barrel'], brent: ['Brent Crude', 'Oil drum'], natgas: ['Gas burner', 'Natural gas', 'Gas stove'], gasoline: ['Gasoline', 'Filling station'],
  soy: ['Soybean', 'File:Soybean.USDA.jpg'], corn: ['File:GEM corn.jpg', 'File:Cornselection.jpg', 'Corn on the cob'], wheat: ['File:Wheat Ear milk full.jpg', 'File:USDA wheat.jpg', 'File:Naked and hulled wheat.jpg'],
  coffee: 'Coffee bean', sugar: ['Sugar', 'Sugar cube', 'Sucrose'], cotton: ['Cotton', 'Gossypium'], cocoa: ['Cocoa bean', 'Theobroma cacao'],
  cny: 'Renminbi', eur: 'Euro banknotes', jpy: ['File:10000 Yenes (Anverso).jpg', 'Japanese yen'],
  gbp: ['Banknotes of the pound sterling', 'Bank of England note issues'], aud: ['Banknotes of the Australian dollar', 'Australian one-hundred-dollar note'],
  hkd: ['Search:Hong Kong 100 dollar note', 'Search:HK$ banknote', 'Search:Hong Kong coins'], usd: ['United States one-hundred-dollar bill', 'United States dollar'],
  // 国内商品期货品种
  fueloil: 'Fuel oil', bitumen: 'Asphalt', lpg: ['Liquefied petroleum gas', 'Gas cylinder'], pta: 'Terephthalic acid',
  paraxylene: 'P-Xylene', polyester: ['Polyester', 'Polyester fiber'], petbottle: ['Polyethylene terephthalate', 'Plastic bottle'],
  glycol: 'Ethylene glycol', styrene: 'Styrene', benzene: 'Benzene', methanol: 'Methanol', polyethylene: 'Polyethylene',
  polypropylene: 'Polypropylene', propylene: 'Propene', pvc: 'Polyvinyl chloride', causticsoda: 'Sodium hydroxide',
  sodaash: 'Sodium carbonate', glass: ['Float glass', 'Glass'], urea: 'Urea', rubber: ['Natural rubber', 'Rubber tapping'],
  synrubber: ['Synthetic rubber', 'Polybutadiene'], pulp: 'Pulp (paper)', paper: ['Paper', 'Offset printing'],
  cardboard: ['Corrugated fiberboard', 'Cardboard'], container: ['Container ship', 'Intermodal container'],
  alumina: 'Aluminium oxide', zinc: 'Zinc', lead: 'Lead', nickel: 'Nickel', tin: 'Tin', silicon: 'Silicon',
  polysilicon: 'Polycrystalline silicon', lithium: ['Lithium carbonate', 'Lithium'], rebar: 'Rebar',
  hotcoil: ['Hot rolling', 'Coil (steel)'], stainless: 'Stainless steel', ironore: 'Iron ore', coke: 'Coke (fuel)',
  coal: ['Metallurgical coal', 'Coal'], ferrosilicon: 'Ferrosilicon', manganese: ['Ferromanganese', 'Manganese'],
  soymeal: 'Soybean meal', soyoil: 'Soybean oil', palmoil: 'Palm oil', starch: 'Corn starch', egg: 'Egg as food',
  pig: 'Domestic pig', log: ['Logging', 'Log'], rice: 'Rice', fiberboard: 'Medium-density fibreboard', yarn: 'Yarn',
  rapeoil: 'Rapeseed oil', rapemeal: ['Search:rapeseed meal', 'Rapeseed'], rapeseed: 'Rapeseed', sunflower: 'Sunflower oil',
  apple: 'Apple', jujube: 'Jujube', peanut: 'Peanut',
};
// 维基数据里没有 logo 的机构，改为在共享资源里搜索（结果按文件名长度编号，审核时挑选）
const ORG_SEARCH = { cmsa: 'CMSA logo svg', cma: 'CMA logo China Meteorological', ssst: 'SSST Spacesail' };
// 只取部分条目：ONLY_KEYS=gold,silver,c-iss（用于补抓失败项）
const ONLY = new Set((process.env.ONLY_KEYS || '').split(',').filter(Boolean));
const want = (k) => !ONLY.size || ONLY.has(k);

async function page(title) {
  const j = await json(`https://en.wikipedia.org/w/api.php?action=query&format=json&redirects=1&prop=pageimages|pageprops|images&imlimit=60&piprop=name&titles=${encodeURIComponent(title)}`);
  const p = Object.values(j.query.pages)[0];
  return { file: p.pageimage, qid: p.pageprops?.wikibase_item, images: (p.images || []).map((x) => x.title.replace(/^File:/, '')) };
}
// Search: 前缀：在共享资源里按关键词搜文件，取前几个结果
async function search(q, n = 3) {
  const j = await json(`https://commons.wikimedia.org/w/api.php?action=query&format=json&list=search&srnamespace=6&srlimit=${n}&srsearch=${encodeURIComponent(q)}`);
  return (j.query?.search || []).map((x) => x.title.replace(/^File:/, ''));
}
async function info(file, width) {
  const j = await json(`https://commons.wikimedia.org/w/api.php?action=query&format=json&prop=imageinfo&iiprop=url|extmetadata|mime&iiurlwidth=${width}&titles=${encodeURIComponent('File:' + file)}`);
  const ii = Object.values(j.query.pages)[0].imageinfo?.[0];
  if (!ii) return null;
  const m = ii.extmetadata || {}, strip = (s) => String(s || '').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim().slice(0, 80);
  return { file, mime: ii.mime, url: ii.url, thumb: ii.thumburl, page: ii.descriptionurl, license: strip(m.LicenseShortName?.value), artist: strip(m.Artist?.value) };
}

const dir = process.argv[2] || 'space', only = process.argv[3];
await mkdir(dir, { recursive: true });
const credits = {}, listing = {};
async function save(key, meta, svgOk) {
  const useSvg = svgOk && meta.mime === 'image/svg+xml';
  const src = useSvg ? meta.url : meta.thumb || meta.url;
  const ext = useSvg ? 'svg' : (src.match(/\.(jpe?g|png|webp|gif)$/i)?.[1] || 'jpg').toLowerCase().replace('jpeg', 'jpg');
  const name = `${key}.${ext}`;
  await writeFile(`${dir}/${name}`, Buffer.from(await (await get(src)).arrayBuffer()));
  credits[name] = { file: meta.file, page: meta.page, license: meta.license, artist: meta.artist };
  console.log(name, '|', meta.file, '|', meta.license, '|', meta.artist);
}
async function photo(prefix, k, list, width) {
  if (!want(k) && !want(prefix + k)) return;
  const items = [];
  for (const t of [].concat(list)) {
    if (t.startsWith('Search:')) { try { items.push(...(await search(t.slice(7))).map((f) => 'File:' + f)); } catch (e) { console.log('search fail', t); } }
    else items.push(t);
  }
  for (const [i, t] of items.entries()) {
    const key = prefix + k + (i ? '-' + (i + 1) : '');
    try {
      const p = t.startsWith('File:') ? { file: t.slice(5), images: [] } : await page(t);
      if (p.images.length) listing[key] = p.images; // 条目内其他图片，便于审核时换图
      const m = p.file && await info(p.file, width);
      if (m) await save(key, m, false); else console.log('no image', key);
    } catch (e) { console.log('fail', key, e.message); }
  }
}
if (!only || only === 'crafts') for (const [k, t] of Object.entries(CRAFTS)) await photo('c-', k, t, 400);
if (!only || only === 'goods') for (const [k, t] of Object.entries(GOODS)) await photo('g-', k, t, 160);
if (!only || only === 'orgs') {
  for (const [k, t] of Object.entries(ORGS)) {
    if (!want(k) && !want('o-' + k)) continue;
    try {
      if (ORG_SEARCH[k]) { for (const f of await search(ORG_SEARCH[k], 3)) { const m = await info(f, 160); if (m) await save('o-' + k + '-' + f.length, m, true); } continue; }
      const p = await page(t);
      const w = p.qid && await json(`https://www.wikidata.org/wiki/Special:EntityData/${p.qid}.json`);
      const file = w?.entities?.[p.qid]?.claims?.P154?.[0]?.mainsnak?.datavalue?.value;
      const m = file && await info(file, 160);
      if (m) await save('o-' + k, m, true); else console.log('no logo', k);
    } catch (e) { console.log('fail', k, e.message); }
  }
}
await writeFile(`${dir}/credits.json`, JSON.stringify(credits, null, 1));
await writeFile(`${dir}/listing.json`, JSON.stringify(listing, null, 1));
