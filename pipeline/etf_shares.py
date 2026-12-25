"""深交所全部 ETF 的每日份额，长期留存

用法：python pipeline/etf_shares.py <OUT 目录>
产出：etf-szse/<年份>.json.gz，格式与 etf.json 相同：{日期: {代码: 份额（万份）}}
每次从最新的交易日往前补缺，超出时间预算的留到下次运行。已存的日期不再请求。
"""
import gzip, io, json, os, sys, time, urllib.error, urllib.request, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'
URL = 'https://www.szse.cn/api/report/ShowReport?SHOWTYPE=xlsx&CATALOGID=fund_jjgm&TABKEY=tab1&txtDm=&txtStart={0}&txtEnd={0}'
CALENDAR = 'https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no&datalen=3000'
START = '2016-12-26'  # 交易所可查的最早日期
BUDGET = int(os.environ.get('ETF_BUDGET', 300))  # 秒
GAP = .5
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def get(url, referer, retries=3):
    for k in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': referer})
            return urllib.request.urlopen(req, timeout=30).read()
        except Exception as e:
            # 限流时立即停止，不再重试
            if k == retries - 1 or isinstance(e, urllib.error.HTTPError) and e.code in (403, 429):
                raise
            time.sleep(2 * (k + 1))


def parse(body, day):
    """返回当日 {代码: 万份}；尚未公布时为空。表格不是预期格式则报错，避免把错误页当成没有数据"""
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        root = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
    rows = [[''.join(t.text or '' for t in c.iter(NS + 't')) for c in r.iter(NS + 'c')] for r in root.iter(NS + 'row')]
    if not rows or rows[0] != ['日期', '基金代码', '基金简称', '基金规模(份)']:
        raise ValueError('表头有变化')
    out = {}
    for r in rows[1:]:
        # 158、159 为 ETF，其余是 LOF、分级基金和 REITs
        if len(r) == 4 and r[0] == day and r[1][:3] in ('158', '159'):
            v = float(r[3].replace(',', '')) / 1e4
            if v > 0:
                out[r[1]] = round(v, 2)
    return out


def complete(rows, day, hist):
    """与最接近的已存日期相比，数量少一成以上视为披露不完整"""
    if not rows:
        return False
    if not hist:
        return True
    near = min(hist, key=lambda d: abs(time.mktime(time.strptime(d, '%Y-%m-%d')) - time.mktime(time.strptime(day, '%Y-%m-%d'))))
    return len(rows) >= len(hist[near]) * .9


def load(folder):
    hist = {}
    for f in sorted(folder.glob('*.json.gz')):
        hist.update(json.loads(gzip.decompress(f.read_bytes())))
    return hist


def save(folder, hist, years):
    folder.mkdir(parents=True, exist_ok=True)
    for y in years:
        body = json.dumps({d: hist[d] for d in sorted(hist) if d[:4] == y}, separators=(',', ':')).encode()
        tmp = folder / f'{y}.tmp'
        tmp.write_bytes(gzip.compress(body, mtime=0))
        tmp.replace(folder / f'{y}.json.gz')


def update(folder, days, fetch, budget=BUDGET, gap=GAP):
    hist, years, began, fails = load(folder), set(), time.time(), 0
    missing = [d for d in sorted(days, reverse=True) if d >= START and d not in hist]
    skipped = []
    for d in missing:
        if time.time() - began > budget:
            break
        try:
            rows = parse(fetch(d), d)
            fails = 0
        except Exception as e:
            print('ETF 份额', d, e, flush=True)
            fails += 1
            if fails >= 3 or isinstance(e, urllib.error.HTTPError) and e.code in (403, 429):
                break
            continue
        if complete(rows, d, hist):
            hist[d] = rows
            years.add(d[:4])
        else:
            skipped.append(d)
        time.sleep(gap)
    save(folder, hist, years)
    return hist, len([d for d in missing if d in hist]), len([d for d in missing if d not in hist]), skipped


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else 'out')
    days = [r['day'] for r in json.loads(get(CALENDAR, 'https://finance.sina.com.cn/'))]
    hist, got, left, skipped = update(out / 'etf-szse', days, lambda d: get(URL.format(d), 'https://www.szse.cn/'))
    print(f'深市 ETF 份额：新增 {got} 天，待补 {left} 天，共 {len(hist)} 天，最新 {max(hist, default=None)}；未公布或不完整 {skipped[:10]}')
    if not hist:
        raise SystemExit('没有取到任何份额')
    # 最近三个交易日都缺，说明来源可能已停发或改版
    if not set(sorted(days)[-3:]) & set(hist):
        raise SystemExit('近三个交易日均无份额，请检查来源')


if __name__ == '__main__':
    main()
