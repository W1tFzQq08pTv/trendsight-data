"""Persist foreign index and futures OHLC for use when live chart requests fail."""
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SYMBOLS = [
    "^DJI", "^IXIC", "^GSPC", "^HSI", "^HSCE", "^N225", "^KS11", "^KQ11",
    # 以下标的的实时来源只有 Yahoo，或备用来源不全
    "^SOX", "^VIX", "^RUT", "^NDX", "^NYA", "^TNX", "^BKX", "^XAU", "DX-Y.NYB",
    "FTSEMIB.MI", "XU100.IS", "^TA125.TA", "^J200.JO",
    "NG=F", "RB=F", "KC=F", "SB=F", "CC=F", "LE=F", "HE=F", "OJ=F", "RTY=F", "NKD=F", "ZN=F",
]
JST = timezone(timedelta(hours=9))


def read(url):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=12) as response:
                return response.read().decode()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def chart(symbol, query):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol)
    return json.loads(read(url + query))["chart"]["result"][0]


def fill_days(rows, gaps, meta, minutes):
    """行情源偶尔把已收盘的交易日留空，用分钟线合成，避免下一日的涨跌跨两天计算。休市日没有分钟线，不受影响。"""
    tz = ZoneInfo(meta["exchangeTimezoneName"])
    latest = datetime.fromtimestamp(meta["regularMarketTime"], tz).date().isoformat()
    q = minutes["indicators"]["quote"][0]
    days = {}
    for i, ts in enumerate(minutes.get("timestamp") or []):
        d = datetime.fromtimestamp(ts, tz).date().isoformat()
        o, h, low, c = [q[k][i] for k in ("open", "high", "low", "close")]
        if d not in gaps or not all(x and x > 0 for x in (o, h, low, c)):
            continue
        day = days.setdefault(d, [d, o, h, low, c, 0])
        day[2], day[3], day[4] = max(day[2], h), min(day[3], low), c
        day[5] += q["volume"][i] or 0
    known = [d for d in [*rows, *days] if d < latest]
    for d, day in days.items():
        # 官方收盘价比最后一根分钟线准确
        if d == latest:
            close = meta.get("regularMarketPrice")
        elif d == max(known) and meta.get("fulldayPrice") and meta.get("fulldayChange") is not None:
            close = meta["fulldayPrice"] - meta["fulldayChange"]
        else:
            close = None
        close = close or day[4]
        prices = [day[1], max(day[2], close), min(day[3], close), close]
        rows[d] = [d, *[round(x, 3) for x in prices], day[5]]
    return dict(sorted(rows.items()))


def history(symbol):
    data = chart(symbol, "?range=10y&interval=1d")
    tz = ZoneInfo(data["meta"]["exchangeTimezoneName"])
    q = data["indicators"]["quote"][0]
    rows, empty = {}, set()
    for i, ts in enumerate(data["timestamp"]):
        prices = [q[k][i] for k in ("open", "high", "low", "close")]
        if not all(x and x > 0 for x in prices):
            empty.add(datetime.fromtimestamp(ts, tz).date().isoformat())
            continue
        prices[1], prices[2] = max(prices), min(prices)  # 部分期货的开盘价会落在最高最低价之外
        date = datetime.fromtimestamp(ts, tz).date().isoformat()
        rows[date] = [date, *[round(x, 3) for x in prices], q["volume"][i] or 0]
    gaps = {d for d in empty if d not in rows and d > sorted(rows)[-6]}
    if gaps:
        try:
            rows = fill_days(rows, gaps, data["meta"], chart(symbol, "?range=5d&interval=1m"))
        except Exception as error:
            print(symbol, "minutes", error, file=sys.stderr)
    result = {"day": list(rows.values())[-640:]}
    for period, fmt in [("week", "%G-%V"), ("month", "%Y-%m")]:
        merged = {}
        for d, o, h, low, close, v in rows.values():
            key = datetime.fromisoformat(d).strftime(fmt)
            prev = merged.get(key, [d, o, h, low, close, 0])
            merged[key] = [d, prev[1], max(h, prev[2]), min(low, prev[3]), close, prev[5] + v]
        result[period] = list(merged.values())[-640:]
    return result


def topix(previous):
    today = datetime.now(JST).strftime("%Y%m%d")
    result = {}
    for period, frame, pages in [("day", "d", 16), ("week", "w", 8), ("month", "m", 6)]:
        rows = {x[0]: x for x in previous.get(period, [])}
        latest = max(rows, default="")
        for page in range(1, pages + 1):
            url = f"https://finance.yahoo.co.jp/quote/998405.T/history?timeFrame={frame}&page={page}&from=20100101&to={today}"
            dates = []
            for tr in re.findall(r"<tr.*?</tr>", read(url), re.S):
                fields = re.sub("<[^>]*>", " ", tr).replace(",", "").split()
                if len(fields) != 5 or not fields[0].startswith("20"):
                    continue
                d = datetime.strptime(fields[0], "%Y/%m" if frame == "m" else "%Y/%m/%d").date().isoformat()
                prices = [float(x) for x in fields[1:]]
                rows[d] = [d, *prices, 0]
                dates.append(d)
            if not dates:
                raise ValueError("TOPIX missing " + period)
            if len(rows) >= pages * 20 and min(dates) <= latest:
                break
            time.sleep(0.2)
        result[period] = [rows[d] for d in sorted(rows)[-pages * 20:]]
    return result


def main(path):
    data = json.loads(path.read_text()) if path.exists() else {}
    with ThreadPoolExecutor(4) as pool:
        jobs = {s: pool.submit(history, s) for s in SYMBOLS}
        jobs["^TOPX"] = pool.submit(topix, data.get("^TOPX", {}))
        for symbol, job in jobs.items():
            try:
                result = job.result()
                if min(map(len, result.values())) < 70:
                    raise ValueError("insufficient history")
                data[symbol] = result
                print(symbol, result["day"][-1][:5], flush=True)
            except Exception as error:
                print(symbol, error, file=sys.stderr)
    if not data:
        raise SystemExit(1)
    path.write_text(json.dumps(data, separators=(",", ":")))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
