"""A 股指数自基日以来的日线（在 GitHub Actions 上手动运行，见 history-index.yml）

用法：
  history_index.py bars  <目录>   列出沪深北交易所行情中的全部指数并抓取日线
  history_index.py check <目录>   汇总、核对并写 index.json；主要指数缺失或覆盖率不足时以非零状态退出

产出（history-index 分支）：文件结构与 history 相同，文件名带市场前缀，如 stock/sh000001.json.gz
数据源：腾讯。指数没有除权，adj 恒为空
"""
import datetime, json, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

from history import LIMIT, UA, day, dump, load, log, num, tencent

CODES = [f'sh{i:06d}' for i in range(1, 1000)] + [f'sz{i}' for i in range(399001, 400000)] + [f'bj{i}' for i in range(899001, 900000)]
MAIN = {'sh000001': 19901219, 'sz399001': 19910403, 'sz399006': 20100601, 'sh000300': 20050104, 'sh000905': 20050104, 'sh000852': 20050104,
        'sh000688': 20200102, 'sh000016': 20040102, 'bj899050': 20220429}  # 主要指数最晚应有的首日
MIN_COVER = 0.98


def quotes(codes):
    """腾讯报价，只返回存在的代码 → 名称"""
    req = urllib.request.Request('https://qt.gtimg.cn/q=' + ','.join(codes), headers={'User-Agent': UA})
    for k in range(4):
        try:
            text = urllib.request.urlopen(req, timeout=20).read().decode('gbk', 'replace')
            return {m[1]: m[2].split('~')[1] for m in re.finditer(r'v_((?:sh|sz|bj)\d{6})="([^"~]*~[^"]+)"', text)}
        except OSError:
            if k == 3:
                raise
            time.sleep(1.5 * (k + 1))


def table(raw):
    """腾讯行 [日期, 开, 收, 高, 低, 量, 标记, 换手, 成交额（万）] → [日期, 开, 高, 低, 收, 量, 额（元）, 换手]
    个别行的最高最低价没有包住开收盘价，按四价取极值；没有换手率与成交额时为 0，记为空"""
    rows = []
    for r in raw:
        o, c, h, l = (num(v) for v in r[1:5])
        if all(v and v > 0 for v in (o, c, h, l)):
            rows.append([day(r[0]), o, max(o, c, h), min(o, c, l), c, num(r[5]) or 0, round((num(r[8]) or 0) * 1e4) or None, num(r[7]) or None])
    return rows


def job(a):
    code, name, end, out = a
    try:
        rows = table(tencent(code, end))
        if not rows:
            return code, '无数据'
        col = lambda i: [int(v) if isinstance(v, float) and v.is_integer() else v for v in (r[i] for r in rows)]
        dump(os.path.join(out, 'stock', code + '.json.gz'), {'code': code[2:], 'market': code[:2], 'kind': 'index', 'name': name, 'listed': rows[0][0],
             **{k: col(i) for i, k in enumerate(['d', 'o', 'h', 'l', 'c', 'v', 'amt', 'tr'])}, 'adj': []})
        return code, None
    except Exception as e:
        return code, repr(e)


def bars(out):
    cut = day(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=10))  # 北京时间 18 点后才计入当天
    with ThreadPoolExecutor(4) as ex:
        names = {c: n for r in ex.map(quotes, [CODES[i:i + 60] for i in range(0, len(CODES), 60)]) for c, n in r.items()}
    todo = [c for c in names if c in MAIN] + [c for c in names if c not in MAIN]
    todo = todo[:LIMIT or None]
    log('指数', len(names), '处理', len(todo))
    with ThreadPoolExecutor(8) as ex:
        bad = [[c, why] for c, why in ex.map(job, [(c, names[c], cut, out) for c in todo]) if why]
    dump(os.path.join(out, 'plan.json.gz'), {'end': cut, 'names': {c: names[c] for c in todo}, 'bad': bad})
    log('完成', len(todo) - len(bad), '失败', bad)


def check(out):
    p = load(os.path.join(out, 'plan.json.gz'))
    stocks, broken, jumps = {}, [], []
    for c, name in p['names'].items():
        path = os.path.join(out, 'stock', c + '.json.gz')
        if not os.path.exists(path):
            continue
        x = load(path)
        stocks[c] = [name, x['listed'], x['d'][0], x['d'][-1], len(x['d']), 0]
        n = sum(not (l <= min(o, k) + 1e-6 and h >= max(o, k) - 1e-6) for o, h, l, k in zip(x['o'], x['h'], x['l'], x['c']))
        if n:
            broken.append([c, n])
        far = [d for d, a, b in zip(x['d'][1:], x['c'], x['c'][1:]) if d > 19970101 and not 0.85 < b / a < 1.15]
        if far:
            jumps.append([c, far])
    late = [[c, d, stocks.get(c, [0, 0, None])[2]] for c, d in MAIN.items() if c not in stocks or stocks[c][2] > d]
    absent = [c for c in p['names'] if c not in stocks]
    end = max(v[3] for v in stocks.values())
    total = sum(v[4] for v in stocks.values())
    with open(os.path.join(out, 'index.json'), 'w', encoding='utf-8') as fh:
        json.dump({'end': end, 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'bars': total,
                   'fields': ['name', 'listed', 'from', 'to', 'bars', 'dividends'], 'stocks': stocks,
                   'check': {'absent': absent, 'late': late, 'broken': broken, 'jumps': jumps}}, fh, ensure_ascii=False, separators=(',', ':'))
    os.remove(os.path.join(out, 'plan.json.gz'))
    lines = [f'指数 {len(stocks)} / {len(p["names"])}，K 线 {total:,} 根，截至 {end}', f'未取到 {len(absent)}：{p["bad"][:20]}', f'主要指数首日过晚 {len(late)}：{late}',
             f'高低价异常 {len(broken)}：{broken[:10]}', f'单日涨跌超过 15% {len(jumps)}：{jumps[:10]}',
             f'已停更 {sum(v[3] < end for v in stocks.values())}']
    print('\n'.join(lines))
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as fh:
            fh.write('\n\n'.join(lines) + '\n')
    if late or len(stocks) < len(p['names']) * MIN_COVER:
        sys.exit('主要指数缺失或覆盖率不足，不发布')


if __name__ == '__main__':
    cmd, *args = sys.argv[1:] or ['']
    if cmd not in ('bars', 'check'):
        sys.exit(__doc__)
    {'bars': bars, 'check': check}[cmd](*args)
