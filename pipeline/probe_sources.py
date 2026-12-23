"""在运行环境（如 GitHub Actions）上探测各公开数据源是否可访问"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
import json, time, urllib.request, ssl

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36'
PROBES = {
    'em_kline': ('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.600519&fields1=f1&fields2=f51,f53&klt=101&fqt=1&end=20500101&lmt=2', {'Referer': 'https://quote.eastmoney.com/'}),
    'em_quote': ('https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&secids=1.000001&fields=f2,f104', {}),
    'em_boards': ('https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=3&po=1&np=1&fltt=2&fid=f6&fs=m:90+t:2+f:!50&fields=f12,f14', {}),
    'em_board_kline': ('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=90.BK0477&fields1=f1&fields2=f51,f53&klt=101&fqt=1&end=20500101&lmt=2', {}),
    'em_search': ('https://searchapi.eastmoney.com/api/suggest/get?input=600519&type=14&token=D43BF722C8E33BDC906FB84D85E326E8&count=1', {}),
    'em_datacenter': ('https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_MUTUAL_DEAL_HISTORY&columns=ALL&pageSize=1&sortColumns=TRADE_DATE&sortTypes=-1', {}),
    'tencent_kline': ('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600519,day,,,2,qfq', {'Referer': 'https://gu.qq.com/'}),
    'tencent_quote': ('https://qt.gtimg.cn/q=s_sh000001', {}),
    'sina_quote': ('https://hq.sinajs.cn/list=sh600519', {'Referer': 'https://finance.sina.com.cn/'}),
    'sina_kline': ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh600519&scale=240&ma=no&datalen=2', {}),
    'sina_industry': ('https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php', {'Referer': 'https://finance.sina.com.cn/'}),
    'sina_node': ('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData?page=1&num=2&sort=symbol&asc=1&node=hs_a', {'Referer': 'https://finance.sina.com.cn/'}),
    'sina_count': ('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeStockCount?node=hs_a', {'Referer': 'https://finance.sina.com.cn/'}),
    'yahoo': ('https://query1.finance.yahoo.com/v8/finance/chart/600519.SS?range=5d&interval=1d', {}),
    'sse_etf': ('https://query.sse.com.cn/commonQuery.do?isPagination=true&pageHelp.pageSize=2&pageHelp.pageNo=1&sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L&STAT_DATE=2026-12-18', {'Referer': 'https://www.sse.com.cn/'}),
    'szse_fund': ('https://www.szse.cn/api/report/ShowReport/data?SHOWTYPE=JSON&CATALOGID=1105&TABKEY=tab1&txtkey1=159919', {'Referer': 'https://www.szse.cn/'}),
    'csindex': ('https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode=000300&startDate=20261201&endDate=20261218', {}),
    'chenditc_release': ('https://api.github.com/repos/chenditc/investment_data/releases/latest', {}),
}

res = {}
for name, (url, h) in PROBES.items():
    t = time.time()
    try:
        req = urllib.request.Request(url, headers={'User-Agent': UA, **h})
        body = urllib.request.urlopen(req, timeout=15).read()
        txt = body[:160].decode('utf-8', 'replace').replace('\n', ' ')
        waf = 'waf' in txt.lower() or '<html' in txt.lower()[:50]
        res[name] = ('WAF?' if waf else 'OK', round(time.time() - t, 2), len(body), txt[:100])
    except Exception as e:
        res[name] = ('FAIL', round(time.time() - t, 2), 0, str(e)[:100])

try:
    import baostock as bs
    t = time.time()
    lg = bs.login()
    rs = bs.query_history_k_data_plus('sh.600519', 'date,close', start_date='2026-12-01', end_date='2026-12-31', frequency='d', adjustflag='3')
    rows = []
    while rs.next(): rows.append(rs.get_row_data())
    bs.logout()
    res['baostock'] = ('OK' if rows else 'EMPTY', round(time.time() - t, 2), len(rows), str(rows[-1:]))
except Exception as e:
    res['baostock'] = ('FAIL', 0, 0, str(e)[:100])

for k, v in res.items():
    print(f'{k:18s} {v[0]:5s} {v[1]:6}s {v[2]:8}B  {v[3]}')
json.dump(res, open('probe.json', 'w'), ensure_ascii=False, indent=1)
