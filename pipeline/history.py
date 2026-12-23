"""A 股上市以来的日线与公司行为（在 GitHub Actions 上手动运行，见 history.yml）

用法：
  history.py plan  <目录>                  生成股票清单、交易日历与公司行为 → plan.json.gz
  history.py bars  <plan> <目录> <i> <n>   抓取第 i / n 片的日线，每只股票一个文件
  history.py check <plan> <目录>           汇总、核对并写 index.json；覆盖率不足时以非零状态退出

产出（history 分支）：
  stock/<代码>.json.gz  不复权日线（按列存放）、复权因子与公司行为，字段说明见 README
  index.json            每只股票的起止日期、根数、来源，以及核对结果

数据源：日线来自腾讯（含已退市股票）；公司行为来自东方财富数据中心，缺失的分红用腾讯日线自带的除权标记补充。
不使用 baostock：它会封禁并发访问的 IP，而每日管道还要靠它做备用。
"""
import bisect, datetime, gzip, json, math, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'
WORKERS = int(os.environ.get('WORKERS', 4))
LIMIT = int(os.environ.get('LIMIT', 0))      # 冒烟测试：每片只处理前 N 只
MIN_COVER = 0.99                             # 低于该覆盖率不发布
t0 = time.time()


def log(*a):
    print(f'[{time.time() - t0:6.1f}s]', *a, flush=True)


def getj(url, referer, retries=4):
    for k in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': referer})
            return json.loads(urllib.request.urlopen(req, timeout=20).read().decode('utf-8', 'replace'))
        except Exception:
            if k == retries - 1:
                raise
            time.sleep(1.5 * (k + 1))


def dump(path, data):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    raw = json.dumps(data, separators=(',', ':'), ensure_ascii=False).encode()
    with open(path, 'wb') as fh:
        fh.write(gzip.compress(raw, 9, mtime=0))  # 固定时间戳，内容不变时文件也不变


def load(path):
    with open(path, 'rb') as fh:
        return json.loads(gzip.decompress(fh.read()))


day = lambda s: int(str(s)[:10].replace('-', '')) if s else None
iso = lambda n: f'{n // 10000}-{n // 100 % 100:02d}-{n % 100:02d}'


def num(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


# ---------------- 东方财富数据中心 ----------------
PAGES = ThreadPoolExecutor(12)  # 各表共用，限制总并发


def center(report, columns, sort, flt=''):
    """按唯一排序键翻完整张表；条数与接口给出的总数不符时报错，不静默丢数据"""
    def page(n):
        q = urllib.parse.urlencode({'reportName': report, 'columns': columns, 'filter': flt, 'pageNumber': n, 'pageSize': 500,
                                    'sortColumns': sort, 'sortTypes': ','.join('1' for _ in sort.split(',')), 'source': 'WEB', 'client': 'WEB'})
        r = getj('https://datacenter-web.eastmoney.com/api/data/v1/get?' + q, 'https://data.eastmoney.com/')
        if not r.get('result'):
            raise RuntimeError(f'{report} 第 {n} 页：{r.get("message")}')
        return r['result']
    first = page(1)
    rows = first['data'] + [x for r in PAGES.map(page, range(2, first['pages'] + 1)) for x in r['data']]
    log(report, len(rows), '/', first['count'])
    if abs(len(rows) - first['count']) > 5:
        raise RuntimeError(f'{report} 只取到 {len(rows)} / {first["count"]}')
    return rows


TABLES = {  # 表名: (字段, 唯一排序键)
    'RPT_SHAREBONUS_DET': ('SECURITY_CODE,REPORT_DATE,NOTICE_DATE,PLAN_NOTICE_DATE,EQUITY_RECORD_DATE,EX_DIVIDEND_DATE,ASSIGN_PROGRESS,IMPL_PLAN_PROFILE,PRETAX_BONUS_RMB,BONUS_RATIO,IT_RATIO,BONUS_IT_RATIO', 'SECURITY_CODE,REPORT_DATE,PLAN_NOTICE_DATE'),
    'RPT_IPO_ALLOTMENT': ('SECURITY_CODE,PLACING_RATIO,ISSUE_PRICE,ISSUE_NUM,EQUITY_RECORD_DATE,EX_DIVIDEND_DATE,LISTING_DATE,NET_RAISE_FUNDS', 'SECURITY_CODE,EQUITY_RECORD_DATE'),
    'RPT_SEO_DETAIL': ('SECURITY_CODE,ISSUE_DATE,ISSUE_LISTING_DATE,ISSUE_PRICE,ISSUE_NUM,ISSUE_WAY,NET_RAISE_FUNDS', 'SECURITY_CODE,ISSUE_DATE,ISSUE_NUM'),
    'RPT_F10_EH_EQUITY': ('SECURITY_CODE,END_DATE,CHANGE_REASON,TOTAL_SHARES,LISTED_A_SHARES', 'SECURITY_CODE,END_DATE'),
    'RPTA_APP_IPOAPPLY': ('SECURITY_CODE,LISTING_DATE,ISSUE_PRICE,ISSUE_NUM,AFTER_ISSUE_PE', 'SECURITY_CODE'),
    'RPT_F10_BASIC_ORGINFO': ('SECURITY_CODE,SECUCODE,SECURITY_NAME_ABBR,SECURITY_TYPE,TRADE_MARKET,FORMERNAME,LISTING_DATE', 'SECUCODE'),
}


def corporate():
    """公司行为，按代码归集"""
    with ThreadPoolExecutor(len(TABLES)) as ex:
        table = dict(zip(TABLES, ex.map(lambda t: center(t, *TABLES[t]), TABLES)))
    out = {}
    at = lambda x: out.setdefault(x['SECURITY_CODE'], {})
    for x in table['RPT_SHAREBONUS_DET']:
        cash, bonus, conv = num(x['PRETAX_BONUS_RMB']), num(x['BONUS_RATIO']), num(x['IT_RATIO'])
        both = num(x['BONUS_IT_RATIO'])
        if not (cash or bonus or conv or both):
            continue  # 不分配不转增
        at(x).setdefault('dividends', []).append({
            'report': day(x['REPORT_DATE']), 'notice': day(x['NOTICE_DATE'] or x['PLAN_NOTICE_DATE']), 'record': day(x['EQUITY_RECORD_DATE']),
            'ex': day(x['EX_DIVIDEND_DATE']), 'cash10': cash, 'bonus10': bonus, 'convert10': conv, 'shares10': both,
            'plan': x['IMPL_PLAN_PROFILE'], 'progress': x['ASSIGN_PROGRESS']})
    for x in table['RPT_IPO_ALLOTMENT']:
        at(x).setdefault('rights', []).append({'record': day(x['EQUITY_RECORD_DATE']), 'ex': day(x['EX_DIVIDEND_DATE']), 'ratio10': num(x['PLACING_RATIO']),
                                               'price': num(x['ISSUE_PRICE']), 'shares': num(x['ISSUE_NUM']), 'listed': day(x['LISTING_DATE']), 'raised': num(x['NET_RAISE_FUNDS'])})
    for x in table['RPT_SEO_DETAIL']:
        at(x).setdefault('placements', []).append({'date': day(x['ISSUE_DATE']), 'listed': day(x['ISSUE_LISTING_DATE']), 'price': num(x['ISSUE_PRICE']),
                                                   'shares': num(x['ISSUE_NUM']), 'way': x['ISSUE_WAY'], 'raised': num(x['NET_RAISE_FUNDS'])})
    for x in table['RPT_F10_EH_EQUITY']:
        at(x).setdefault('capital', []).append([day(x['END_DATE']), num(x['TOTAL_SHARES']), num(x['LISTED_A_SHARES']), x['CHANGE_REASON']])
    for x in table['RPTA_APP_IPOAPPLY']:
        at(x)['ipo'] = {'listed': day(x['LISTING_DATE']), 'price': num(x['ISSUE_PRICE']), 'sharesWan': num(x['ISSUE_NUM']), 'pe': num(x['AFTER_ISSUE_PE'])}
    orgs = table['RPT_F10_BASIC_ORGINFO']
    for x in orgs:
        if x['FORMERNAME'] and x['SECUCODE'][-2:] in ('SH', 'SZ', 'BJ'):
            at(x)['names'] = x['FORMERNAME'].split('→')
    return out, orgs


# ---------------- 清单 ----------------
def tencent(tx, end):
    """腾讯不复权日线，每次最多 2000 根，按截止日期往前翻页到首日"""
    rows, to = {}, end
    while True:
        node = getj(f'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param={tx},day,1990-12-19,{iso(to)},2000,', 'https://gu.qq.com/')['data'][tx]
        got = {day(r[0]): r for r in node.get('day') or [] if day(r[0]) <= to}
        if not got:
            return [rows[d] for d in sorted(rows)]
        rows.update(got)
        to = day(datetime.date.fromisoformat(iso(min(got))) - datetime.timedelta(1))


def plan(out):
    cut = day(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=10))  # 北京时间 18 点后才计入当天
    cal = [day(r[0]) for r in tencent('sh000001', cut)]
    corp, orgs = corporate()
    stocks = []
    for x in orgs:
        c, m = x['SECUCODE'].split('.')
        if x['LISTING_DATE'] and (m in ('SH', 'SZ') and c[0] in '036' or m == 'BJ' and c.startswith('92')) and day(x['LISTING_DATE']) <= cal[-1]:
            stocks.append({'c': c, 'm': m.lower(), 'n': x['SECURITY_NAME_ABBR'], 'ipo': day(x['LISTING_DATE'])})
    stocks.sort(key=lambda s: s['c'])
    dump(os.path.join(out, 'plan.json.gz'), {'end': cal[-1], 'calendar': cal, 'stocks': stocks, 'corporate': {s['c']: corp.get(s['c'], {}) for s in stocks}})
    log('清单', len(stocks), '北交所', sum(s['m'] == 'bj' for s in stocks), '交易日', len(cal), '截至', cal[-1])


# ---------------- 日线 ----------------
LIMITS_FROM = 19961216  # 涨跌幅限制实行日；此前的公司行为日期不可靠，需用价格断层印证


def shares10(x):
    return x['shares10'] or (x['bonus10'] or 0) + (x['convert10'] or 0)


def tag_event(tag):
    """腾讯除权标记 → 分红记录，如「10转8股, 增加特别派息10派30.17元, 10派20.11元」；配股只有空标记，返回 None"""
    text = tag.get('FHcontent') or ''
    total = lambda word: round(sum(float(v) / float(b) * 10 for b, v in re.findall(rf'([\d.]+){word}([\d.]+)', text)), 6) or None
    cash, bonus, conv = total('派'), total('送'), total('转')
    if not (cash or bonus or conv):
        return None
    return {'report': None, 'notice': None, 'record': day(tag.get('djr')), 'ex': day(tag['cqr']), 'cash10': cash, 'bonus10': bonus, 'convert10': conv,
            'shares10': round((bonus or 0) + (conv or 0), 6) or None, 'plan': text.strip(' ,'), 'progress': '实施分配', 'source': 'tencent'}


def merge_tags(rows, corp):
    """东方财富没有退市股票的分红，个别特别派息也有遗漏，用腾讯标记补上；返回无法补全的除权日（缺配股条款）"""
    unknown, first = [], day(rows[0][0])
    div = corp.setdefault('dividends', [])
    known = list(div)
    for r in rows[1:]:
        tag = r[6] if len(r) > 6 and isinstance(r[6], dict) and r[6].get('cqr') else None
        if not tag or day(tag['cqr']) <= first:
            continue
        ex, e = day(tag['cqr']), tag_event(tag)
        near = lambda d: d and abs((datetime.date.fromisoformat(iso(d)) - datetime.date.fromisoformat(iso(ex))).days) <= 10
        if not e:
            if not any(near(x['ex']) for x in corp.get('rights', []) + known):
                unknown.append(ex)
            continue
        same = [x for x in known if near(x['ex'])]
        cash = round((e['cash10'] or 0) - sum(x['cash10'] or 0 for x in same), 4)
        more = round((e['shares10'] or 0) - sum(shares10(x) for x in same), 4)
        if not same:
            div.append(e)
        elif cash > 0.011 and more > -0.011:  # 同日少记的部分单列一条
            div.append({**e, 'cash10': cash, 'bonus10': None, 'convert10': None, 'shares10': more if more > 0.011 else None})
    div.sort(key=lambda x: (x['ex'] or x['notice'] or 0))
    if not div:
        del corp['dividends']
    return unknown


def ex_price(close, events):
    """除权参考价：(收盘 − 每股现金 + 配股价 × 配股比例) ÷ (1 + 送转 + 配股)"""
    cash = more = paid = 0
    for x in events:
        if 'ratio10' in x:
            more += x['ratio10'] / 10
            paid += x['ratio10'] / 10 * x['price']
        else:
            cash += (x['cash10'] or 0) / 10
            more += shares10(x) / 10
    return (close - cash + paid) / (1 + more)


def adjust(rows, corp):
    """返回 [[除权日, 因子]] 与因价格没有断层而未采用的除权日"""
    events = {}
    for x in corp.get('dividends', []) + [x for x in corp.get('rights', []) if x['ratio10'] and x['price']]:
        if x['ex'] and ('ratio10' in x or x['cash10'] or shares10(x)):
            events.setdefault(x['ex'], []).append(x)
    days, out, skipped = sorted(events), [], []
    for a, b in zip(rows, rows[1:]):
        due = [e for d in days[bisect.bisect_right(days, a[0]):bisect.bisect_right(days, b[0])] for e in events[d]]  # 停牌期间除权，复牌日生效
        if not due:
            continue
        want = ex_price(a[4], due)
        if want <= 0:
            skipped.append(b[0])
        elif b[0] < LIMITS_FROM and want / a[4] < 0.9 and abs(math.log(b[1] / want)) > abs(math.log(b[1] / a[4])):
            skipped.append(b[0])
        else:
            out.append([b[0], round(want / a[4], 8)])
    return out, skipped


def job(a):
    s, corp, end, out = a
    try:
        raw = [r for r in tencent(s['m'] + s['c'], end) if num(r[5]) and num(r[1])]
        if not raw:
            return s['c'], '无数据'
        lots = 100 if s['c'].startswith(('688', '689')) else 1  # 腾讯科创板成交量为股，统一为手
        rows = [[day(r[0]), num(r[1]), num(r[3]), num(r[4]), num(r[2]), round(num(r[5]) / lots, 2), num(r[8]) and round(num(r[8]) * 1e4), num(r[7])] for r in raw]
        unknown = merge_tags(raw, corp)
        adj, skipped = adjust(rows, corp)
        col = lambda i: [int(v) if isinstance(v, float) and v.is_integer() else v for v in (r[i] for r in rows)]
        dump(os.path.join(out, 'stock', s['c'] + '.json.gz'), {
            'code': s['c'], 'market': s['m'], 'name': s['n'], 'listed': s['ipo'], **{k: col(i) for i, k in enumerate(['d', 'o', 'h', 'l', 'c', 'v', 'amt', 'tr'])},
            'adj': adj, **({'adjSkipped': skipped} if skipped else {}), **({'adjUnknown': unknown} if unknown else {}), **corp})
        return s['c'], None
    except Exception as e:
        return s['c'], repr(e)


def bars(plan_file, out, i, n):
    p = load(plan_file)
    todo = p['stocks'][i::n][:LIMIT or None]
    log('分片', i, '/', n, len(todo))
    bad = []
    with ThreadPoolExecutor(WORKERS) as ex:
        for k, (code, why) in enumerate(ex.map(job, [(s, p['corporate'][s['c']], p['end'], out) for s in todo]), 1):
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
    adj, jumps = dict(x['adj']), []
    # 复权后单日仍跌三分之一以上：可能漏了除权（上市初期、恢复上市与退市整理首日不设涨跌幅，也会出现）
    for i in range(5, len(x['d'])):
        if x['d'][i] >= LIMITS_FROM and x['o'][i] / (x['c'][i - 1] * adj.get(x['d'][i], 1)) < 0.66:
            jumps.append(x['d'][i])
    broken = sum(not (0 < l <= min(o, c) + 1e-6 and h >= max(o, c) - 1e-6) for o, h, l, c in zip(x['o'], x['h'], x['l'], x['c']))
    div = x.get('dividends', [])
    return s, {'n': len(x['d']), 'from': x['d'][0], 'to': x['d'][-1], 'broken': broken, 'jumps': jumps, 'adj': len(adj), 'div': len(div),
               'filled': sum(e.get('source') == 'tencent' for e in div), 'skipped': x.get('adjSkipped', []), 'unknown': x.get('adjUnknown', [])}


def check(plan_file, out):
    p = load(plan_file)
    cal, stocks, absent, late = p['calendar'], {}, [], []
    found = {k: [] for k in ('broken', 'jumps', 'skipped', 'unknown')}
    adj = filled = 0
    with ProcessPoolExecutor() as ex:
        for s, r in ex.map(inspect, [(s, out) for s in p['stocks']], chunksize=50):
            c = s['c']
            if not r:
                absent.append(c)
                continue
            stocks[c] = [s['n'], s['ipo'], r['from'], r['to'], r['n'], r['div']]
            if bisect.bisect_left(cal, r['from']) - bisect.bisect_left(cal, s['ipo']) > 5:  # 首根 K 线晚于上市 5 个交易日以上
                late.append([c, s['ipo'], r['from']])
            for k in found:
                if r[k]:
                    found[k].append([c, r[k]])
            adj += r['adj']
            filled += r['filled']
    total = sum(v[4] for v in stocks.values())
    size = sum(e.stat().st_size for e in os.scandir(os.path.join(out, 'stock')))
    with open(os.path.join(out, 'index.json'), 'w', encoding='utf-8') as fh:
        json.dump({'end': p['end'], 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'bars': total,
                   'fields': ['name', 'listed', 'from', 'to', 'bars', 'dividends'], 'stocks': stocks,
                   'check': {'absent': absent, 'late': late, **found}}, fh, ensure_ascii=False, separators=(',', ':'))
    lines = [f'股票 {len(stocks)} / {len(p["stocks"])}，K 线 {total:,} 根，截至 {p["end"]}，共 {size / 1e6:.0f} MB',
             f'未取到 {len(absent)}：{absent[:20]}', f'未到上市首日 {len(late)}：{late[:10]}', f'高低价异常 {len(found["broken"])}：{found["broken"][:10]}',
             f'除权 {adj} 次，其中由腾讯标记补充的分红 {filled} 条',
             f'复权后仍大幅低开 {len(found["jumps"])}：{found["jumps"][:10]}', f'早年记录与价格不符、未采用 {len(found["skipped"])}：{found["skipped"][:10]}',
             f'缺配股条款 {len(found["unknown"])}：{found["unknown"][:10]}']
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
