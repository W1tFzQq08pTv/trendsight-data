"""港股上市以来的日线与派息、拆合股、供股（在 GitHub Actions 上手动运行，见 history-hk.yml）

用法与 history.py 相同：plan <目录> / bars <plan> <目录> <i> <n> / check <plan> <目录>
产出（history-hk 分支）：stock/<五位代码>.json.gz、index.json，字段说明见 README

数据源：日线、拆合股与供股来自腾讯；股票清单与派息来自东方财富数据中心，缺失的派息用腾讯标记补充；
分派其他公司股份没有公告价格，用 Yahoo 的调整价反推因子。1999 年 4 月之前没有公司行为记录，该段价格未复权。
"""
import bisect, datetime, json, math, os, re, statistics, sys, time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from history import LIMIT, WORKERS, center, day, dump, getj, iso, load, log, num, tencent

FIRST = 19800102   # 数据源最早的日期
MIN_COVER = 0.97          # 部分已退市或新近除牌的股票没有行情
ACTIONS_FROM = 19990401  # 此前没有公司行为记录
WORDS = {'HKD': '港币|港元', 'CNY': '人民币', 'USD': '美元', 'CAD': '加拿大元|加拿大币|加元', 'AUD': '澳大利亚元|澳元', 'SGD': '新加坡元|新加坡币|新元', 'JPY': '日元|日圆', 'GBP': '英镑', 'EUR': '欧元'}


def currency(code):
    return 'CNY' if code >= '80000' else 'HKD'  # 人民币柜台


def clean(text):
    """日期字段偶尔混入说明文字，取其中第一个完整日期"""
    m = re.search(r'(\d{4})[/-]?(\d{2})[/-]?(\d{2})', text or '')
    return int(''.join(m.groups())) if m else None


def near(a, b, n=5):
    d = lambda x: datetime.date.fromisoformat(iso(x))
    return abs((d(a) - d(b)).days) <= n


# ---------------- 派息与公司行为文字解析 ----------------
def money(text):
    """文字中各币种的每股现金合计，如「每股派人民币0.05元(相当于港币0.06元)」→ {'CNY': .05, 'HKD': .06}"""
    text = re.sub(r'汇率[^)）]*', '', text or '').replace(',', '').replace('C$', '加元')
    text, out = re.sub(r'\$(?=\d)', '港币', text), {}
    for cur, word in WORDS.items():
        total = sum(float(m[2] or m[3]) / float(m[1] or 1) for m in
                    re.finditer(rf'(?:每(\d*)(?:股|份\S{{0,8}}?)派)?(?:发)?(?:{word})\s*(\d*\.?\d+)|(\d*\.?\d+)\s*(?:{word})', text))
        if total:
            out[cur] = round(total, 6)
    return out


def rate_table(texts):
    """由同时给出外币与港币金额的公告反推各年汇率：{币种: {年份: 1 外币合多少港币}}"""
    seen = {}
    for year, text in texts:
        m = money(text)
        for cur in m:
            if cur != 'HKD' and m.get('HKD'):
                seen.setdefault(cur, {}).setdefault(str(year), []).append(m['HKD'] / m[cur])
    return {cur: {y: round(statistics.median(v), 6) for y, v in years.items() if len(v) >= 2} for cur, years in seen.items()}


def amount(text, cur, year, rates):
    """换算成交易币种的每股现金；返回 (金额, 是否按同年汇率估算)"""
    def hkd(c):
        table = rates.get(c) or {}
        return table[min(table, key=lambda y: abs(int(y) - year))] if table else None
    m = money(text)
    if cur in m:
        return m[cur], False
    base = 1 if cur == 'HKD' else hkd(cur)
    for c, v in m.items():
        k = 1 if c == 'HKD' else hkd(c)
        if k and base:
            return round(v * k / base, 6), True
    return None, False


def bonus(text):
    """每股送、转股数；派送认股权证或其他公司股份不计"""
    return round(sum(float(b) / float(a or 1) for a, b in re.findall(r'每(\d*)股(?:普通股)?(?:派送|转增?|送)(\d*\.?\d+)股(?:额外普通股)?(?=$|[,，;；(（])', text or '')), 8) or None


def split(text):
    """拆合股对股价的倍数：每 1 股拆 5 股为 0.2，每 10 股合 1 股为 10"""
    f = 1
    for a, b in re.findall(r'每(\d*\.?\d+)股(?:拆分成|拆分为|合并为|合并成)(\d*\.?\d+)股', text or ''):
        f *= float(a) / float(b)
    return f


def rights(text):
    m = re.search(r'(\d*\.?\d+)股供(\d*\.?\d+)股\D*?每股(\d*\.?\d+)', text or '')
    return {'ratio': float(m[2]) / float(m[1]), 'price': float(m[3])} if m else None


# ---------------- 清单 ----------------
def plan(out):
    cut = day(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=10))
    # 交易日以大盘股有成交的日期为准，剔除数据源里台风停市等无成交的假日期
    with ThreadPoolExecutor(4) as ex:
        cal = sorted({day(r[0]) for rows in ex.map(lambda c: tencent('hk' + c, cut), ['00001', '00005', '00016', '00700']) for r in rows if num(r[5])})
    info = center('RPT_HKF10_INFO_SECURITYINFO', 'SECURITY_CODE,SECURITY_NAME_ABBR,LISTING_DATE,BOARD,SECURITY_TYPE,TRADE_UNIT', 'SECURITY_CODE')
    div, table = {}, center('RPT_HKF10_MAIN_DIVBASIC', 'SECURITY_CODE,NOTICE_DATE,EX_DIVIDEND_DATE,DIVIDEND_DATE,YEAR,REPORT_TYPE,PLAN_EXPLAIN', 'SECURITY_CODE,NOTICE_DATE,EX_DIVIDEND_DATE,PLAN_EXPLAIN')
    rates = rate_table([((clean(x['NOTICE_DATE']) or 0) // 10000, x['PLAN_EXPLAIN']) for x in table])
    log('汇率', {k: dict(sorted(v.items())[::6]) for k, v in rates.items()})
    for x in table:
        text, at = x['PLAN_EXPLAIN'], lambda k: clean(x[k])
        if not text or not x['EX_DIVIDEND_DATE'] and '未派发' in text:
            continue
        cash, est = amount(text, currency(x['SECURITY_CODE']), (at('EX_DIVIDEND_DATE') or at('NOTICE_DATE')) // 10000, rates)
        div.setdefault(x['SECURITY_CODE'], []).append({'notice': at('NOTICE_DATE'), 'ex': at('EX_DIVIDEND_DATE'), 'pay': at('DIVIDEND_DATE'), 'year': x['YEAR'],
                                                       'type': x['REPORT_TYPE'], 'cash': cash, **({'est': 1} if est else {}), 'bonus': bonus(text), 'plan': text})
    stocks = [{'c': x['SECURITY_CODE'], 'n': x['SECURITY_NAME_ABBR'], 'ipo': day(x['LISTING_DATE']), 'board': x['BOARD'], 'kind': x['SECURITY_TYPE'], 'lot': x['TRADE_UNIT']}
              for x in info if x['LISTING_DATE'] and day(x['LISTING_DATE']) <= cal[-1]]
    dump(os.path.join(out, 'plan.json.gz'), {'end': cal[-1], 'calendar': cal, 'rates': rates, 'stocks': stocks, 'dividends': {s['c']: div.get(s['c'], []) for s in stocks}})
    log('清单', len(stocks), '交易日', len(cal), cal[0], '至', cal[-1])


# ---------------- 日线与复权 ----------------
def events_of(raw, div, cur, rates):
    """合并两处的公司行为，返回 (派息, 拆合股, 供股, 无法解析)"""
    splits, offers, unknown, div = [], [], [], list(div)
    known = [x['ex'] for x in div if x['ex']]
    for r in raw:
        t = r[6] if len(r) > 6 and isinstance(r[6], dict) else {}
        if not t:
            continue
        ex = day(t.get('cqr')) or day(r[0])
        if t.get('hgcgContent'):
            f = split(t['hgcgContent'])
            splits.append({'ex': ex, 'factor': round(f, 8), 'plan': t['hgcgContent']}) if f != 1 else unknown.append([ex, t['hgcgContent']])
        if t.get('ggContent'):
            o = rights(t['ggContent'])
            offers.append({'ex': ex, 'ratio': round(o['ratio'], 8), 'price': o['price'], 'plan': t['ggContent']}) if o else unknown.append([ex, t['ggContent']])
        text = t.get('FHcontent')
        if text and not any(near(ex, d) for d in known):
            cash, est = amount(text, cur, ex // 10000, rates)
            e = {'notice': None, 'ex': ex, 'pay': day(t.get('paixiri')), 'year': None, 'type': None, 'cash': cash, **({'est': 1} if est else {}), 'bonus': bonus(text), 'plan': text.strip(' ;'), 'source': 'tencent'}
            div.append(e)
    unknown += [[x['ex'], x['plan']] for x in div if x['ex'] and not x['cash'] and not x['bonus']]
    div.sort(key=lambda x: x['ex'] or x['notice'] or 0)
    return div, splits, offers, unknown


def in_specie(code, rows, capital, unknown):
    """分派其他公司股份：比较除权日前后本地复权价与 Yahoo 调整价之比，得到因子 [{ex, factor, plan}]"""
    todo = [(ex, text) for ex, text in unknown if ex > 20000301 and '认股权证' not in text and re.search(r'分派|派送|实物', text)]
    if not todo:
        return []
    try:
        r = getj(f'https://query1.finance.yahoo.com/v8/finance/chart/{int(code):04d}.HK?period1=0&period2=4000000000&interval=1d', 'https://finance.yahoo.com/', 2)['chart']['result'][0]
    except Exception:
        return []
    other = {day(datetime.datetime.fromtimestamp(t + 8 * 3600, datetime.timezone.utc)): v for t, v in zip(r['timestamp'], r['indicators']['quote'][0]['close']) if v}
    f, k, ratio = 1, len(capital) - 1, []
    for x in reversed(rows):
        if x[0] in other:
            ratio.append((x[0], x[4] * f / other[x[0]]))
        while k >= 0 and capital[k][0] >= x[0]:
            f *= capital[k][1]
            k -= 1
    ratio.reverse()
    out = []
    for ex, text in dict(todo).items():
        a, b = [v for d, v in ratio if d < ex][-5:], [v for d, v in ratio if d >= ex][:5]
        # 前后各自稳定才可信
        if len(a) < 3 or len(b) < 3 or max(a) / min(a) > 1.02 or max(b) / min(b) > 1.02:
            continue
        factor = statistics.median(b) / statistics.median(a)
        if .1 < factor < .995:
            out.append({'ex': ex, 'factor': round(factor, 6), 'plan': text, 'source': 'yahoo'})
    return out


def adjust(rows, div, splits, offers, spun=()):
    """返回 (全部因子, 仅拆合股送股供股的因子, 与价格不符而未采用的拆合股)；因子含义同 history.py"""
    seen, by = set(), {}
    for kind, items in (('s', splits), ('o', offers), ('f', spun), ('d', div)):
        for x in items:
            key = (x['ex'], kind, x.get('cash'), x.get('bonus'), x.get('factor'), x.get('ratio'))
            if x['ex'] and key not in seen:  # 更正公告会重复同一次派息
                seen.add(key)
                by.setdefault(x['ex'], []).append((kind, x))
    days, full, capital, skipped = sorted(by), [], [], []
    for a, b in zip(rows, rows[1:]):
        due = [e for d in days[bisect.bisect_right(days, a[0]):bisect.bisect_right(days, b[0])] for e in by[d]]
        if not due:
            continue
        k = 1
        for kind, x in due:
            if kind == 's':
                k *= x['factor']
        if k != 1 and abs(math.log(k)) > .3 and abs(math.log(b[1] / (a[4] * k))) > abs(math.log(b[1] / a[4])):
            skipped.append(b[0])  # 价格没有相应断层，来源可能已调整过
            k = 1
        price = a[4] * k
        for kind, x in due:
            if kind == 'o':
                price = (price + x['ratio'] * x['price']) / (1 + x['ratio']) if x['price'] < price else price  # 供股价高于市价时没有除权价值
            elif kind == 'f':
                price *= x['factor']
            elif kind == 'd' and x['bonus']:
                price /= 1 + x['bonus']
        if abs(price / a[4] - 1) > 1e-6:
            capital.append([b[0], round(price / a[4], 8)])
        cash = sum(x['cash'] or 0 for kind, x in due if kind == 'd')
        if cash and cash < price * .9:
            price -= cash
        if abs(price / a[4] - 1) > 1e-6:
            full.append([b[0], round(price / a[4], 8)])
    return full, capital, skipped


def job(a):
    s, div, rates, cal, end, out = a
    try:
        raw = [r for r in tencent('hk' + s['c'], end) if day(r[0]) in cal and num(r[2])]
        old = sum(day(r[0]) < s['ipo'] for r in raw)  # 代码曾被其他公司使用
        raw = [r for r in raw if day(r[0]) >= s['ipo']]
        if not raw:
            return s['c'], '无数据'
        rows = []
        for r in raw:
            o, c, h, l, v = (num(x) for x in r[1:6])
            o = o or c  # 无成交日只有收盘价
            rows.append([day(r[0]), o, max(h or 0, o, c), min(l or o, o, c), c, v or 0, num(r[8]) and round(num(r[8]) * 1e4), num(r[7]) or None])
        div, splits, offers, unknown = events_of(raw, div, currency(s['c']), rates)
        full, capital, skipped = adjust(rows, div, splits, offers)
        spun = in_specie(s['c'], rows, capital, unknown)
        if spun:
            full, capital, skipped = adjust(rows, div, splits, offers, spun)
            unknown = [x for x in unknown if x[0] not in {e['ex'] for e in spun}]
        col = lambda i: [int(v) if isinstance(v, float) and v.is_integer() else v for v in (r[i] for r in rows)]
        extra = {'dividends': div, 'splits': splits, 'rights': offers, 'distributions': spun, 'adjSkipped': skipped, 'adjUnknown': unknown, 'reused': old}
        dump(os.path.join(out, 'stock', s['c'] + '.json.gz'), {
            'code': s['c'], 'market': 'hk', 'name': s['n'], 'listed': s['ipo'], 'board': s['board'], 'kind': s['kind'], 'lot': s['lot'], 'currency': currency(s['c']), 'adjFrom': ACTIONS_FROM,
            **{k: col(i) for i, k in enumerate(['d', 'o', 'h', 'l', 'c', 'v', 'amt', 'tr'])}, 'adj': full, 'adjCapital': capital, **{k: v for k, v in extra.items() if v}})
        return s['c'], None
    except Exception as e:
        return s['c'], repr(e)


def bars(plan_file, out, i, n):
    p = load(plan_file)
    cal, todo, bad = set(p['calendar']), p['stocks'][i::n][:LIMIT or None], []
    log('分片', i, '/', n, len(todo))
    with ThreadPoolExecutor(WORKERS) as ex:
        for k, (code, why) in enumerate(ex.map(job, [(s, p['dividends'][s['c']], p['rates'], cal, p['end'], out) for s in todo]), 1):
            if why:
                bad.append(code)
                log('失败', code, why)
            if k % 100 == 0:
                log(k, '/', len(todo))
    log('完成', len(todo) - len(bad), '失败', bad)


# ---------------- 核对 ----------------
def inspect(a):
    s, out = a
    path = os.path.join(out, 'stock', s['c'] + '.json.gz')
    if not os.path.exists(path):
        return s, None
    x = load(path)
    adj, c = dict(x['adj']), x['c']
    # 复权后单日变动仍超过 4 倍：可能漏了拆合股（低价股本身也会剧烈波动）
    jumps = [x['d'][i] for i in range(1, len(c)) if x['d'][i] >= ACTIONS_FROM and not .25 < c[i] / (c[i - 1] * adj.get(x['d'][i], 1)) < 4]
    broken = sum(not 0 < l <= min(o, k) <= max(o, k) <= h for o, h, l, k in zip(x['o'], x['h'], x['l'], c))
    return s, {'n': len(c), 'from': x['d'][0], 'to': x['d'][-1], 'broken': broken, 'jumps': jumps, 'adj': len(adj), 'div': len(x.get('dividends', [])),
               'splits': len(x.get('splits', [])), 'rights': len(x.get('rights', [])), 'spun': len(x.get('distributions', [])), 'skipped': x.get('adjSkipped', []), 'unknown': x.get('adjUnknown', []), 'reused': x.get('reused', 0)}


def check(plan_file, out):
    p = load(plan_file)
    cal, stocks, absent, late = p['calendar'], {}, [], []
    found, sums = {k: [] for k in ('broken', 'jumps', 'skipped', 'unknown', 'reused')}, dict.fromkeys(('n', 'adj', 'div', 'splits', 'rights', 'spun'), 0)
    with ProcessPoolExecutor() as ex:
        for s, r in ex.map(inspect, [(s, out) for s in p['stocks']], chunksize=50):
            if not r:
                absent.append(s['c'])
                continue
            stocks[s['c']] = [s['n'], s['ipo'], r['from'], r['to'], r['n'], r['div']]
            if bisect.bisect_left(cal, r['from']) - bisect.bisect_left(cal, max(s['ipo'], FIRST)) > 5:
                late.append([s['c'], s['ipo'], r['from']])
            for k in found:
                if r[k]:
                    found[k].append([s['c'], r[k]])
            for k in sums:
                sums[k] += r[k]
    size = sum(e.stat().st_size for e in os.scandir(os.path.join(out, 'stock')))
    with open(os.path.join(out, 'index.json'), 'w', encoding='utf-8') as fh:
        json.dump({'end': p['end'], 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'bars': sums['n'], 'fields': ['name', 'listed', 'from', 'to', 'bars', 'dividends'],
                   'stocks': stocks, 'check': {'absent': absent, 'late': late, **found}}, fh, ensure_ascii=False, separators=(',', ':'))
    show = lambda k, n=8: f'{len(found[k])}：{found[k][:n]}'
    lines = [f'股票 {len(stocks)} / {len(p["stocks"])}，K 线 {sums["n"]:,} 根，截至 {p["end"]}，共 {size / 1e6:.0f} MB',
             f'未取到 {len(absent)}：{absent[:20]}', f'未到上市首日 {len(late)}：{late[:10]}', f'派息 {sums["div"]} 条，拆合股 {sums["splits"]} 次，供股 {sums["rights"]} 次，分派股份 {sums["spun"]} 次，复权 {sums["adj"]} 次',
             f'高低价异常 {show("broken")}', f'复权后仍剧烈变动 {show("jumps")}', f'与价格不符、未采用的拆合股 {show("skipped")}', f'未能解析 {show("unknown", 12)}', f'剔除代码复用 {show("reused")}']
    print('\n'.join(lines))
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as fh:
            fh.write('\n\n'.join(lines) + '\n')
    if len(stocks) < len(p['stocks']) * MIN_COVER:
        sys.exit('覆盖率不足，不发布')


if __name__ == '__main__':
    cmd, *args = sys.argv[1:]
    if cmd == 'plan':
        plan(*args)
    elif cmd == 'bars':
        bars(args[0], args[1], int(args[2]), int(args[3]))
    elif cmd == 'check':
        check(*args)
    else:
        sys.exit(__doc__)
