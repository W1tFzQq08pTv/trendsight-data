"""每日数据管道（在 GitHub Actions 上运行）

产出（写入 OUT 目录，随后推送到 data 分支）：
  store/<kind>-<NN>.json.gz  前复权日线存储（个股 / 板块 / 指数），供下次增量更新与下游回查
  spot.json                  当日全市场行情快照（异动榜、涨跌家数的来源）
  etf.json                   上交所宽基 ETF 每日份额（2015 年至今）
  meta.json                  交易日、数据源使用情况、计数

多源策略：
  全市场快照  东方财富 clist → 新浪 Market_Center
  单只 K 线   东方财富 → 腾讯 → baostock（仅个股/指数）
  ETF 份额    上交所官方
增量逻辑：每天只用快照追加一根 K 线；昨收与存储收盘价不一致视为除权，按比例前复权历史；
缺失交易日、新上市或无存储的标的自动整段回补。
"""
import gzip, json, math, os, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')
OUT = sys.argv[1] if len(sys.argv) > 1 else 'out'
STORE = os.path.join(OUT, 'store')
os.makedirs(STORE, exist_ok=True)
KEEP = 320           # 每个标的保留的 K 线数量
LIMIT = int(os.environ.get('LIMIT', 0))  # 冒烟测试：只处理前 N 个个股/板块
CHUNKS = 50          # 个股存储分片数
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'
EM_UT = 'fa5fd1943c7b386f172d6893dbfba10b'
used = {}            # 记录各环节实际使用的数据源
t0 = time.time()
BUDGET = int(os.environ.get('BUDGET', 1500))  # 回补阶段的时间预算（秒，自脚本启动起算），超时则留到下次
fails = {}           # 熔断：各数据源连续失败次数
TRIP = 15


def tripped(src):
    return fails.get(src, 0) >= TRIP


def mark(src, ok):
    fails[src] = 0 if ok else fails.get(src, 0) + 1
    if fails[src] == TRIP:
        log('熔断', src, f'连续失败 {TRIP} 次，本次运行不再使用')


def over_budget():
    return time.time() - t0 > BUDGET

INDICES = ['1.000001', '0.399001', '0.399006', '1.000300', '1.000905', '1.000852', '1.000688', '0.899050', '1.000016', '0.399005']


def log(*a):
    print(f'[{time.time() - t0:6.1f}s]', *a, flush=True)


def get(url, headers=None, timeout=15, retries=3, raw=False):
    last = None
    for k in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
            body = urllib.request.urlopen(req, timeout=timeout).read()
            return body if raw else body.decode('utf-8', 'replace')
        except Exception as e:
            last = e
            time.sleep(1.5 * (k + 1))
    raise last


def getj(url, headers=None, **kw):
    # 限流时会返回 200 和非 JSON 内容，稍后重试
    for k in range(3):
        try:
            return json.loads(get(url, headers, **kw))
        except json.JSONDecodeError:
            if k == 2:
                raise
            time.sleep(3 * (k + 1))


def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


# ---------------- 交易日历 ----------------
def calendar_baostock():
    import baostock as bs
    bs.login()
    try:
        rs = bs.query_trade_dates(start_date=time.strftime('%Y-%m-%d', time.gmtime(time.time() - 900 * 86400)))
        out = []
        while rs.next():
            d, is_trade = rs.get_row_data()
            if is_trade == '1' and d <= time.strftime('%Y-%m-%d', time.gmtime(time.time() + 8 * 3600)):
                out.append(d)
        return out
    finally:
        bs.logout()


def calendar():
    for name, fn in [
        ('eastmoney', lambda: [l.split(',')[0] for l in getj(f'https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.000001&ut={EM_UT}&fields1=f1&fields2=f51&klt=101&fqt=0&end=20500101&lmt=600')['data']['klines']]),
        ('tencent', lambda: [r[0] for r in getj('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh000001,day,,,600,qfq')['data']['sh000001']['day']]),
        ('sina', lambda: [r['day'] for r in getj('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no&datalen=600')]),
        ('baostock', calendar_baostock),
    ]:
        try:
            d = fn()
            if d:
                used['calendar'] = name
                return d
        except Exception as e:
            log('calendar', name, 'failed', e)
    raise RuntimeError('无法获取交易日历')


# ---------------- 全市场快照 ----------------
A_FS = 'm:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048'
SPOT_FIELDS = 'f2,f3,f5,f6,f8,f9,f10,f12,f13,f14,f15,f16,f17,f18,f20,f21,f23'  # f9 动态市盈率 f20/f21 总/流通市值 f23 市净率


def em_clist(fs, fields=SPOT_FIELDS):
    rows, pn = [], 1
    while True:
        j = getj(f'https://push2.eastmoney.com/api/qt/clist/get?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&ut={EM_UT}&fid=f12&fs={urllib.parse.quote(fs)}&fields={fields}',
                 {'Referer': 'https://quote.eastmoney.com/'})
        diff = (j.get('data') or {}).get('diff') or []
        rows += diff
        total = (j.get('data') or {}).get('total') or 0
        if not diff or len(rows) >= total:
            break
        pn += 1
        time.sleep(0.15)
    return rows


def em_spot(fs, kind):
    out = []
    for x in em_clist(fs):
        c = num(x.get('f2'))
        if not c:
            continue  # 停牌
        out.append({'id': f"{x['f13']}.{x['f12']}", 'code': x['f12'], 'name': x['f14'], 'kind': kind,
                    'c': c, 'o': num(x['f17']), 'h': num(x['f15']), 'l': num(x['f16']), 'pre': num(x['f18']),
                    'pct': num(x['f3']), 'v': num(x['f5']), 'amt': num(x['f6']), 'tr': num(x['f8']), 'vr': num(x['f10']),
                    'pe': num(x.get('f9')), 'mcap': num(x.get('f20')), 'fcap': num(x.get('f21')), 'pb': num(x.get('f23'))})
    return out


def sina_spot():
    """新浪全市场快照（东财不可用时的备用），成交量为股，统一转为手"""
    h = {'Referer': 'https://finance.sina.com.cn/'}
    total = int(json.loads(get('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeStockCount?node=hs_a', h)))
    out = []
    for page in range(1, total // 80 + 2):
        rows = getj(f'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page={page}&num=80&sort=symbol&asc=1&node=hs_a', h)
        for x in rows:
            c = num(x.get('trade'))
            if not c or not num(x.get('volume')):
                continue
            sym = x['symbol']
            mk = '1' if sym.startswith('sh') else '0'
            out.append({'id': f"{mk}.{x['code']}", 'code': x['code'], 'name': x['name'], 'kind': 'stock',
                        'c': c, 'o': num(x['open']), 'h': num(x['high']), 'l': num(x['low']), 'pre': num(x['settlement']),
                        'pct': num(x['changepercent']), 'v': (num(x['volume']) or 0) / 100, 'amt': num(x['amount']),
                        'tr': num(x.get('turnoverratio')), 'vr': None,
                        'pe': num(x.get('per')), 'pb': num(x.get('pb')),
                        'mcap': (num(x.get('mktcap')) or 0) * 1e4 or None, 'fcap': (num(x.get('nmc')) or 0) * 1e4 or None})  # 新浪市值单位为万元
        time.sleep(0.2)
    return out


def stock_spot():
    try:
        s = em_spot(A_FS, 'stock')
        if len(s) > 3000:
            used['spot'] = 'eastmoney'
            return s
    except Exception as e:
        log('eastmoney spot failed', e)
    s = sina_spot()
    used['spot'] = 'sina'
    return s


def index_spot_sina():
    """新浪指数快照（东财不可用时）；成交量：沪市为手，深市/北证为股，统一为手"""
    codes = [tx_code(i).replace('sz899', 'bj899') for i in INDICES]
    txt = get('https://hq.sinajs.cn/list=' + ','.join(codes), {'Referer': 'https://finance.sina.com.cn/'}, raw=True).decode('gbk', 'replace')
    out = []
    for sid, code, line in zip(INDICES, codes, txt.strip().split('\n')):
        f = line.split('"')[1].split(',') if '"' in line else []
        if len(f) < 10 or not num(f[3]):
            continue
        v = num(f[8]) or 0
        out.append({'id': sid, 'code': sid.split('.')[1], 'name': f[0], 'kind': 'index', 'c': num(f[3]), 'o': num(f[1]), 'h': num(f[4]),
                    'l': num(f[5]), 'pre': num(f[2]), 'pct': round((num(f[3]) / num(f[2]) - 1) * 100, 2) if num(f[2]) else None,
                    'v': v if code.startswith('sh') else v / 100, 'amt': num(f[9])})
    return out


def index_spot():
    try:
        out = index_spot_em()
        if out:
            used['index'] = 'eastmoney'
            return out
    except Exception as e:
        log('eastmoney index failed', e)
    used['index'] = 'sina'
    return index_spot_sina()


def index_spot_em():
    j = getj(f'https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&invt=2&ut={EM_UT}&secids={",".join(INDICES)}&fields={SPOT_FIELDS},f104,f105,f106')
    out = []
    for x in j['data']['diff']:
        c = num(x.get('f2'))
        if c:
            out.append({'id': f"{x['f13']}.{x['f12']}", 'code': x['f12'], 'name': x['f14'], 'kind': 'index', 'c': c, 'o': num(x['f17']), 'h': num(x['f15']),
                        'l': num(x['f16']), 'pre': num(x['f18']), 'pct': num(x['f3']), 'v': num(x['f5']), 'amt': num(x['f6']),
                        'up': x.get('f104'), 'down': x.get('f105'), 'flat': x.get('f106')})
    return out


# ---------------- 单只 K 线（回补用） ----------------
def kline_em(secid):
    j = getj(f'https://push2his.eastmoney.com/api/qt/stock/kline/get?secid={secid}&ut={EM_UT}&fields1=f1,f2&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1&end=20500101&lmt={KEEP}',
             {'Referer': 'https://quote.eastmoney.com/'}, retries=1, timeout=8)
    rows = (j.get('data') or {}).get('klines') or []
    return [[l.split(',')[0], *map(float, l.split(',')[1:6])] for l in rows]  # d,o,c,h,l,v


def tx_code(secid):
    mk, code = secid.split('.')
    if mk == '1':
        return 'sh' + code
    return ('bj' if code.startswith(('4', '8', '92')) else 'sz') + code


def kline_tx(secid):
    tx = tx_code(secid)
    j = getj(f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={tx},day,,,{KEEP},qfq', {'Referer': 'https://gu.qq.com/'}, retries=1, timeout=8)
    node = j['data'][tx]
    rows = node.get('qfqday') or node.get('day') or []
    # 腾讯科创板成交量为股，归档统一为手。
    units = 100 if tx.startswith(('sh688', 'sh689')) else 1
    return [[r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]) / units] for r in rows]


def kline(secid):
    srcs = [('eastmoney', kline_em)] + ([] if secid.startswith('90.') else [('tencent', kline_tx)])
    for name, fn in srcs:
        if tripped(name) or over_budget():
            continue
        try:
            rows = fn(secid)
            if len(rows) >= 2:
                mark(name, True)
                used.setdefault('kline', {}).setdefault(name, 0)
                used['kline'][name] += 1
                # 统一为 [yyyymmdd, o, h, l, c, v]
                return [[int(r[0].replace('-', '')), r[1], r[3], r[4], r[2], r[5]] for r in rows][-KEEP:]
            mark(name, False)
        except Exception:
            mark(name, False)
    return None


# ---------------- 存储 ----------------
def chunk_of(item_id, kind):
    if kind != 'stock':
        return f'{kind}-00'
    return f'stock-{int(item_id.split(".")[1][-4:]) % CHUNKS:02d}' if item_id.split('.')[1][-4:].isdigit() else 'stock-00'


def load_store():
    store = {}
    for f in os.listdir(STORE):
        if f.endswith('.json.gz'):
            store.update(json.loads(gzip.decompress(open(os.path.join(STORE, f), 'rb').read())))
    return store


def save_store(store):
    chunks = {}
    for k, v in store.items():
        chunks.setdefault(chunk_of(k, v['k']), {})[k] = v
    for f in os.listdir(STORE):
        os.remove(os.path.join(STORE, f))
    for name, data in chunks.items():
        with open(os.path.join(STORE, name + '.json.gz'), 'wb') as fh:
            fh.write(gzip.compress(json.dumps(data, separators=(',', ':'), ensure_ascii=False).encode(), 6))
    return len(chunks)


def r3(x):
    return None if x is None else round(x, 3)


def apply_spot(store, spots, today, prev_day):
    """用快照追加当日 K 线；返回需要回补的标的列表"""
    need = []
    for s in spots:
        item = store.get(s['id'])
        bar = [today, r3(s['o']), r3(s['h']), r3(s['l']), r3(s['c']), s['v'] or 0]
        if None in bar[1:5]:
            continue
        if not item or not item['b']:
            need.append(s)
            continue
        item['n'] = s['name']
        if item['b'][-1][0] == today:
            item['b'].pop()  # 同日重跑：去掉旧的当日 K 线，按正常路径重新追加（含复权校验）
            if not item['b']:
                need.append(s)
                continue
        last = item['b'][-1]
        if last[0] < prev_day:
            need.append(s)  # 缺失交易日（或复牌），整段回补
            continue
        if s['pre'] and last[4] and abs(s['pre'] / last[4] - 1) > 0.0005:
            f = s['pre'] / last[4]  # 除权除息：前复权历史
            for b in item['b']:
                b[1], b[2], b[3], b[4] = r3(b[1] * f), r3(b[2] * f), r3(b[3] * f), r3(b[4] * f)
            used['adjusted'] = used.get('adjusted', 0) + 1
        item['b'].append(bar)
        item['b'] = item['b'][-KEEP:]
    return need


def baostock_pass(items):
    """第三备用源：baostock（单连接，只能串行；不含北交所与板块）"""
    try:
        import baostock as bs
    except ImportError:
        return {}
    out = {}
    start = time.strftime('%Y-%m-%d', time.gmtime(time.time() - 500 * 86400))
    bs.login()
    try:
        for s in items:
            if over_budget():
                break
            mk, code = s['id'].split('.')
            if mk not in ('0', '1') or code.startswith(('4', '8', '92')):
                continue
            is_index = s['kind'] == 'index'
            rs = bs.query_history_k_data_plus(('sh.' if mk == '1' else 'sz.') + code, 'date,open,high,low,close,volume',
                                              start_date=start, frequency='d', adjustflag='3' if is_index else '2')
            rows = []
            while rs.next():
                d, o, h, l, c, v = rs.get_row_data()
                if c and v and float(v) > 0:
                    rows.append([int(d.replace('-', '')), float(o), float(h), float(l), float(c), float(v) / 100])
            if len(rows) >= 2:
                out[s['id']] = rows[-KEEP:]
    finally:
        bs.logout()
    used.setdefault('kline', {})['baostock'] = len(out)
    return out


def backfill(store, items):
    log('回补 K 线', len(items))
    def job(s):
        return s, kline(s['id'])
    ok, failed = 0, []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for s, rows in ex.map(job, items):
            if rows:
                store[s['id']] = {'n': s['name'], 'k': s['kind'], 'b': rows}
                ok += 1
            else:
                failed.append(s)
    if failed:
        log('东财/腾讯失败', len(failed), '，改用 baostock')
        got = baostock_pass(failed)
        for s in failed:
            if s['id'] in got:
                store[s['id']] = {'n': s['name'], 'k': s['kind'], 'b': got[s['id']]}
                ok += 1
    log('回补完成', ok, '/', len(items))


# ---------------- 批量冷启动：chenditc/investment_data ----------------
BULK_REPO = 'chenditc/investment_data'


def bulk_bootstrap(store, items):
    """从 chenditc/investment_data 每日发布的 qlib 二进制包一次性取得全部个股/指数的历史日线，
    避免逐只请求（Actions 上逐只回补 5000+ 标的会超时/被限流）。
    qlib 的 open/high/low/close 为复权价（= 原始价 × factor），volume 为复权量（= 原始量 / factor），
    这里换算为以最后一天为基准的前复权价；volume×factor 即原始成交量（手，已用 成交额/价格 核对）。"""
    import struct, tarfile
    want = {}
    for s in items:
        mk, code = s['id'].split('.')
        if mk in ('0', '1'):
            want[tx_code(s['id'])] = s
    if not want:
        return 0
    src = os.environ.get('BULK_FILE')
    if src:
        fh = open(src, 'rb')
    else:
        hdr = {'Accept': 'application/vnd.github+json'}
        if os.environ.get('GITHUB_TOKEN'):
            hdr['Authorization'] = 'Bearer ' + os.environ['GITHUB_TOKEN']
        rel = getj(f'https://api.github.com/repos/{BULK_REPO}/releases/latest', hdr)
        url = next(a['browser_download_url'] for a in rel['assets'] if a['name'] == 'qlib_bin.tar.gz')
        log('批量包', rel['tag_name'], url)
        fh = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=60)
    cal, cur, feats, got = None, None, {}, 0
    fields = {'open', 'high', 'low', 'close', 'volume', 'factor'}

    def finish(code, f):
        nonlocal got
        s = want.get(code)
        if not s or not fields <= f.keys() or cal is None:
            return
        keys = ('open', 'high', 'low', 'close', 'volume', 'factor')
        starts = {k: int(f[k][0]) for k in keys}
        end = min(starts[k] + len(f[k]) - 1 for k in keys)  # 各字段共同覆盖的最后一个日历下标（不含）
        bars = []
        for t in range(max(starts.values()), min(end, len(cal))):
            if t < end - KEEP - 40:
                continue
            o, h, l, c, v, fac = (f[k][t - starts[k] + 1] for k in keys)
            if not all(map(math.isfinite, (o, h, l, c, v, fac))) or c <= 0 or fac <= 0 or v <= 0:
                continue  # 停牌日 qlib 记为 NaN
            bars.append([cal[t], o, h, l, c, v * fac * (100 if s['kind'] == 'index' else 1), fac])  # 量×factor = 原始成交量（手；指数在 qlib 中以百手计）
        if len(bars) < 2:
            return
        base = bars[-1][6]
        store[s['id']] = {'n': s['name'], 'k': s['kind'],
                          'b': [[d, r3(o / base), r3(h / base), r3(l / base), r3(c / base), round(v)] for d, o, h, l, c, v, _ in bars][-KEEP:]}
        got += 1

    with tarfile.open(fileobj=fh, mode='r|gz') as tar:
        for m in tar:
            parts = m.name.split('/')
            if parts[-1] == 'day.txt' and 'calendars' in parts:
                cal = [int(x.strip().replace('-', '')) for x in tar.extractfile(m).read().decode().split() if x.strip()]
                continue
            if len(parts) < 3 or parts[-3] != 'features' or not m.isfile():
                continue
            code, fname = parts[-2], parts[-1].split('.')[0]
            if code != cur:
                if cur:
                    finish(cur, feats)
                cur, feats = code, {}
            if code in want and fname in fields:
                raw = tar.extractfile(m).read()
                feats[fname] = struct.unpack(f'<{len(raw) // 4}f', raw)
        if cur:
            finish(cur, feats)
    fh.close()
    used['bulk'] = got
    return got


# ---------------- 板块备用：新浪行业等权合成 ----------------
def sina_industry_boards(store, today):
    """东财板块接口不可用时：取新浪行业成分股，用存储中的个股日线合成等权行业指数（基点 1000）"""
    h = {'Referer': 'https://finance.sina.com.cn/'}
    txt = get('https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php', h, raw=True).decode('gbk', 'replace')
    nodes = json.loads(txt[txt.index('{'):txt.rindex('}') + 1])
    out = []
    for node, v in nodes.items():
        name = v.split(',')[1]
        members = []
        for page in range(1, 20):
            rows = getj(f'https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page={page}&num=80&sort=symbol&asc=1&node={node}', h)
            members += [('1.' if x['symbol'].startswith('sh') else '0.') + x['code'] for x in rows]
            if len(rows) < 80:
                break
            time.sleep(0.15)
        series = [{b[0]: b for b in store[m]['b']} for m in members if m in store and store[m]['k'] == 'stock']
        if len(series) < 3:
            continue
        dates = sorted({d for sr in series for d in sr})[-KEEP:]
        level, bars, prev = 1000.0, [], {}
        for d in dates:
            rs = []
            for i, sr in enumerate(series):
                b = sr.get(d)
                if b and i in prev:
                    pc = prev[i]
                    rs.append((b[1] / pc, b[2] / pc, b[3] / pc, b[4] / pc, b[5]))
                if b:
                    prev[i] = b[4]
            if not rs:
                continue
            k = len(rs)
            o, hi, lo, c = (sum(r[j] for r in rs) / k for j in range(4))
            bars.append([d, r3(level * o), r3(level * max(hi, o, c)), r3(level * min(lo, o, c)), r3(level * c), round(sum(r[4] for r in rs))])
            level *= c
        if len(bars) < 2:
            continue
        sid = '90.SN' + node[4:].upper()
        store[sid] = {'n': name, 'k': 'industry', 'b': bars}
        last, pc = bars[-1], bars[-2][4]
        out.append({'id': sid, 'code': 'SN' + node[4:].upper(), 'name': name, 'kind': 'industry', 'c': last[4], 'o': last[1], 'h': last[2],
                    'l': last[3], 'pre': pc, 'pct': round((last[4] / pc - 1) * 100, 2), 'v': last[5], 'amt': None, 'tr': None, 'vr': None,
                    'synthetic': True})
        time.sleep(0.1)
    used['boards'] = f'sina-synthetic {len(out)}'
    return out


# ---------------- ETF 份额 ----------------
ETF_SSE = ['510050', '510300', '510310', '510330', '510500', '512100', '588000', '588080']


def update_etf(cal):
    path = os.path.join(OUT, 'etf.json')
    hist = json.load(open(path, encoding='utf-8')) if os.path.exists(path) else {}
    missing = [d for d in cal if d not in hist][-450:]  # 日历约 600 个交易日；每次最多补 450 天

    def job(d):
        try:
            j = getj('https://query.sse.com.cn/commonQuery.do?isPagination=true&pageHelp.pageSize=3000&pageHelp.pageNo=1'
                     f'&sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L&STAT_DATE={d}', {'Referer': 'https://www.sse.com.cn/'}, retries=2)
            return d, {r['SEC_CODE']: float(r['TOT_VOL']) for r in j['pageHelp']['data'] if r['SEC_CODE'] in ETF_SSE and r['TOT_VOL']}
        except Exception:
            return d, None
    got = 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        for d, s in ex.map(job, missing):
            if s:
                hist[d] = s
                got += 1
    used['etf'] = f'sse +{got}/{len(missing)}'
    json.dump(dict(sorted(hist.items())), open(path, 'w', encoding='utf-8'), separators=(',', ':'))
    log('ETF 份额', used['etf'], '总天数', len(hist))


# ---------------- 搜索索引（拼音首字母） ----------------
PREFIX = ('*ST', 'ST', 'XD', 'XR', 'DR', 'N', 'C', 'U', 'W')


def abbrs(name):
    """名称的拼音首字母缩写（含多音字备选，最多 4 种），去掉 ST/XD 等前缀后另算一份"""
    try:
        from pypinyin import lazy_pinyin, pinyin, Style
    except ImportError:
        return []
    out = []
    bases = [name]
    for p in PREFIX:
        if name.startswith(p) and len(name) > len(p) + 1:
            bases.append(name[len(p):])
            break
    for b in bases:
        b = b.replace(' ', '')
        out.append(''.join(lazy_pinyin(b, style=Style.FIRST_LETTER)).lower())  # 按词组判断多音字，如 银行→yh、重庆→cq
        combos = ['']
        for opts in pinyin(b, style=Style.FIRST_LETTER, heteronym=True):
            combos = [c + o.lower() for c in combos for o in opts[:2]][:4]
        out += combos
    seen, res = set(), []
    for a in out:
        a = ''.join(ch for ch in a if ch.isalnum())
        if a and a not in seen:
            seen.add(a); res.append(a)
    return res[:4]


def write_names(stocks, boards, indices):
    rows = [[s['id'], s['name'], s['kind'], '|'.join(abbrs(s['name']))] for s in indices + stocks + boards]
    json.dump({'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'cols': ['secid', 'name', 'kind', 'py'], 'rows': rows},
              open(os.path.join(OUT, 'names.json'), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    log('搜索索引', len(rows), '条')


# ---------------- 主流程 ----------------
def main():
    cal = calendar()
    today_s = cal[-1]
    today, prev_day = int(today_s.replace('-', '')), int(cal[-2].replace('-', ''))
    log('最近交易日', today_s)

    store = load_store()
    log('载入存储', len(store))

    stocks = stock_spot()
    if LIMIT:
        stocks = [s for s in stocks if not s['code'].startswith(('4', '8', '92'))][::max(1, len(stocks) // LIMIT)][:LIMIT]
    log('个股快照', len(stocks), used['spot'])
    boards = []
    for kind, fs in [('industry', 'm:90+t:2+f:!50'), ('concept', 'm:90+t:3+f:!50')]:
        try:
            boards += em_spot(fs, kind)
        except Exception as e:
            log(kind, 'failed', e)
    if LIMIT:
        boards = boards[:LIMIT]
    log('板块快照', len(boards))
    try:
        indices = index_spot()
    except Exception as e:
        log('指数快照失败', e)
        indices = []

    spots = stocks + boards + indices
    need = apply_spot(store, spots, today, prev_day)
    if len([s for s in need if s['kind'] in ('stock', 'index')]) > 200 and os.environ.get('BULK', '1') != '0':
        try:
            n = bulk_bootstrap(store, [s for s in need if s['kind'] in ('stock', 'index')])
            log('批量包载入', n)
            need = apply_spot(store, need, today, prev_day)  # 批量包可能比今天早一天，再走一次增量
        except Exception as e:
            log('批量包失败', e)
    backfill(store, [s for s in need if not over_budget()] if not over_budget() else [])
    # 回补拿到的 K 线若不含今天（数据源尚未更新），再用快照补上
    apply_spot(store, [s for s in need if s['id'] in store], today, prev_day)

    if not [b for b in boards if b['kind'] == 'industry']:
        try:
            boards += sina_industry_boards(store, today)
            log('新浪合成行业', len(boards))
        except Exception as e:
            log('新浪行业失败', e)

    # 清理长期不在快照中的标的（退市等）：最后一根早于 60 个交易日前
    cutoff = int(cal[-60].replace('-', ''))
    for k in [k for k, v in store.items() if v['b'][-1][0] < cutoff]:
        del store[k]

    n = save_store(store)
    log('保存存储', len(store), '个标的，', n, '个分片')

    json.dump({'date': today_s, 'stocks': stocks, 'boards': boards, 'indices': indices},
              open(os.path.join(OUT, 'spot.json'), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    try:
        write_names(stocks, boards, indices)
    except Exception as e:
        log('搜索索引失败', e)

    try:
        update_etf(cal)
    except Exception as e:
        log('ETF 更新失败', e)

    meta = {'date': today_s, 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'sources': used,
            'counts': {'stocks': len(stocks), 'boards': len(boards), 'indices': len(indices), 'store': len(store)},
            'calendar': cal[-30:]}
    json.dump(meta, open(os.path.join(OUT, 'meta.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    log('完成', json.dumps(used, ensure_ascii=False))


if __name__ == '__main__':
    main()
