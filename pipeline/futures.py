"""中金所月报 + 当月日统计 + 标的指数。首次回填三年，后续仅补缺、校准近月。"""
import csv
import io
import json
import re
import sys
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

today = datetime.now(timezone(timedelta(hours=8))).date()
out = Path(sys.argv[1] if len(sys.argv) > 1 else "public/futures")
out.mkdir(parents=True, exist_ok=True)
products = {"IC": "000905", "IM": "000852", "IF": "000300", "IH": "000016"}
contract = re.compile(r"(?:IC|IM|IF|IH|TS|TF|T|TL)\d{4}")
base = "http://www.cffex.com.cn/"


def read(name):
    file = out / (name + ".json")
    return json.loads(file.read_text()) if file.exists() else {}


def write(name, data):
    temp = out / (name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=True, allow_nan=False))
    temp.replace(out / (name + ".json"))


def get(path):
    url = path if path.startswith("https:") else base + path
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": base if url.startswith(base) else "https://finance.sina.com.cn/"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return r.read()


def attempt(fn, arg):
    try:
        fn(arg)
    except Exception as exc:
        print(fn.__name__, arg, str(exc)[:100], flush=True)


def month(n):
    i = today.year * 12 + today.month - 1 + n
    return f"{i//12:04}{i%12+1:02}"


def iso(s):
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


history = read("history")
days = history.get("days", {})
expiry = history.get("expiry", {})
completed = set(history.get("months", []))


def calendar(ym):
    for doc in ET.fromstring(get(f"sj/jyrl/{ym}/index_6782.xml")).findall("doc"):
        title = doc.findtext("title", "").strip()
        code = title.removesuffix("最后交易日")
        if title.endswith("最后交易日") and contract.fullmatch(code):
            expiry[code] = doc.findtext("pubdate")


def accept(date, rows):
    # 每个合约 [收盘、结算、成交手数、持仓手数]，保留已配对的现货。
    if len(rows) != 28 or any(not (0 < r[0] < 1e6 and r[1] > 0) for r in rows.values()):
        raise ValueError("日行情不完整 " + date)
    days[date] = {**{k: v for k, v in days.get(date, {}).items() if k in products}, **rows}


def monthly(ym):
    archive = zipfile.ZipFile(io.BytesIO(get(f"sj/historysj/{ym}/zip/{ym}.zip")))
    count = 0
    for file in archive.namelist():
        match = re.search(r"(\d{8})_1.csv$", file)
        if not match:
            continue
        lines = archive.read(file).decode("gb18030").splitlines()
        rows = {r[0].strip(): [float(r[8]), float(r[9]), int(float(r[4])), int(float(r[6]))]
                for r in csv.reader(lines) if r and contract.fullmatch(r[0].strip())}
        accept(iso(match[1]), rows)
        count += 1
    if count >= 10:
        completed.add(ym)
    print(ym, count, flush=True)


def daily(date):
    path = date.strftime("sj/hqsj/rtj/%Y%m/%d/index.xml")
    xml = get(path)
    if b"<dailydata>" not in xml:
        return  # 休市或交易所尚未发布
    rows = {}
    for r in ET.fromstring(xml).findall("dailydata"):
        code = r.findtext("instrumentid", "").strip()
        if contract.fullmatch(code) and r.findtext("tradingday") == date.strftime("%Y%m%d"):
            rows[code] = [float(r.findtext("closeprice")), float(r.findtext("settlementprice")),
                          int(float(r.findtext("volume"))), int(float(r.findtext("openinterest")))]
    accept(date.isoformat(), rows)


def spots(p):
    url = "https://quotes.sina.cn/cn/api/jsonp_v2.php/=/CN_MarketDataService.getKLineData"
    raw = get(f"{url}?symbol=sh{products[p]}&scale=240&ma=no&datalen=850").decode()
    for row in json.loads(raw[raw.index('['):raw.rindex(']')+1]):
        if row["day"] in days and float(row["close"]) > 0:
            days[row["day"]][p] = float(row["close"])


def basket(_):
    lines = get("sj/jgsj/jgqsj/index_6882.csv").decode("utf-8-sig").splitlines()
    bonds = {}
    for row in csv.reader(lines):
        if len(row) < 9 or not contract.fullmatch(row[7]):
            continue
        name, ib, sh, sz, maturity, coupon, cf, code, _ = row[:9]
        if not ib.isdigit() or not 0 < float(cf) < 3:
            raise ValueError("无效转换因子")
        bonds.setdefault(code, []).append([ib, name, sh, sz, iso(maturity), float(coupon), float(cf)])
    if len(bonds) != 12:
        raise ValueError("可交割清单缺失")
    write("basket", {"asOf": today.isoformat(), "bonds": bonds})


attempt(basket, None)
for n in range(-36, 0):
    ym = month(n)
    if ym not in completed:
        attempt(monthly, ym)
for n in range(1, today.day + 1):
    date = today.replace(day=n)
    if date.weekday() < 5 and (date.isoformat() not in days or date == today):
        attempt(daily, date)
for p in products:
    attempt(spots, p)
for n in range(-1, 10, 2):
    attempt(calendar, month(n))
# 已退市品种按官方逐合约最后挂牌日还原，包括法定节假日顺延。
last = {}
for date in sorted(days):
    for code in days[date]:
        if contract.fullmatch(code):
            last[code] = date
for code, d in last.items():
    if d < max(days) and d.replace('-', '')[2:6] == code[-4:]:
        expiry.setdefault(code, d)
if not days or not any(all(p in r for p in products) for r in days.values()):
    raise RuntimeError("未取得可用历史")
days = {d: r for d, r in days.items() if d >= iso(month(-36) + '01')}
write("history", {"days": days, "expiry": expiry, "months": sorted(completed)})
write("contracts", {"expiry": {k: v for k, v in expiry.items() if v >= (today - timedelta(days=32)).isoformat()}})
print(len(days), max(days), len(expiry), "missing", sum(not all(p in r for p in products) for r in days.values()))
