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


def history(symbol):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol)
    data = json.loads(read(url + "?range=10y&interval=1d"))["chart"]["result"][0]
    tz = timezone(timedelta(seconds=data["meta"]["gmtoffset"]))
    q = data["indicators"]["quote"][0]
    rows = {}
    for i, ts in enumerate(data["timestamp"]):
        prices = [q[k][i] for k in ("open", "high", "low", "close")]
        if not all(x and x > 0 for x in prices):
            continue
        prices[1], prices[2] = max(prices), min(prices)  # 部分期货的开盘价会落在最高最低价之外
        date = datetime.fromtimestamp(ts, tz).date().isoformat()
        rows[date] = [date, *[round(x, 3) for x in prices], q["volume"][i] or 0]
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
