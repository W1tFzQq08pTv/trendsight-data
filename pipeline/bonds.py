"""Build daily sovereign curves and independently dated debt stocks. pip install openpyxl."""

import csv
import io
import json
import math
import os
import re
import subprocess
import sys
import zipfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import openpyxl

out = Path(sys.argv[1])
out.mkdir(exist_ok=True, parents=True)
today = date.today()
year = today.year
terms = ["3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y"]
markets = ["CN", "US", "JP", "DE", "GB", "CA", "FR", "IT", "ES", "AU", "KR", "IN"]
monthly = ["FR", "IT", "KR", "IN"]
curves = {cc: {} for cc in markets}
start = "2016-01-01"
archive = out / "history.json"
saved = json.loads(archive.read_text()) if archive.exists() else {}
previous = saved.get("history", {})
# Refresh large historical workbooks and slow-moving stocks once a week.
full = not previous or os.getenv("BOND_FAST") != "1"


def get(key, url, timeout=150):
    # Local reprocessing can reuse downloaded source files.
    if os.getenv("BOND_INPUT"):
        path = Path(os.environ["BOND_INPUT"]) / key
        if path.exists():
            return path.read_bytes()
    return subprocess.check_output(
        ["curl", "-fsSL", "--retry", "2", "--max-time", str(timeout), "-A", "Mozilla/5.0", url]
    )


def put(cc, day, values):
    if not start <= day <= today.isoformat():
        return
    for k, v in values.items():
        if k in terms and v not in (None, "", "-", ".", "#N/A", "NA"):
            val = float(v)
            if math.isfinite(val) and -10 < val < 100:
                curves[cc].setdefault(day, [None] * len(terms))[terms.index(k)] = round(val, 5)


def treasury_us():
    for y in range(year, 2015 if full else year - 1, -1):
        raw = get(
            "us" if y == year else f"us{y}",
            f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv",
        )
        for r in csv.DictReader(raw.decode("utf-8-sig").splitlines()):
            put(
                "US",
                datetime.strptime(r["Date"], "%m/%d/%Y").date().isoformat(),
                {k.replace(" Mo", "M").replace(" Yr", "Y"): v for k, v in r.items()},
            )


def china():
    for n in range(1, 2 + (year - 2016) * 260 // 500 + 1 if full else 2):
        raw = get(
            "cnfull" if n == 1 else f"cn{n}",
            f"https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_WEB_TREASURYYIELD&columns=ALL&pageSize=500&sortColumns=SOLAR_DATE&sortTypes=-1&source=WEB&client=WEB&pageNumber={n}",
        )
        for r in json.loads(raw)["result"]["data"]:
            put(
                "CN",
                r["SOLAR_DATE"][:10],
                dict(
                    zip(
                        ["2Y", "5Y", "10Y", "30Y"],
                        [r["EMM" + k] for k in ["00588704", "00166462", "00166466", "00166469"]],
                    )
                ),
            )


def japan():
    for suffix in ["historical/jgbcme_all", "jgbcme"]:
        raw = get(
            "jph" if "all" in suffix else "jp",
            f"https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/{suffix}.csv",
        )
        for r in csv.DictReader(raw.decode("cp932", errors="replace").splitlines()[1:]):
            if re.match(r"^\d{4}/", r["Date"]):
                put("JP", datetime.strptime(r["Date"], "%Y/%m/%d").date().isoformat(), r)


def germany():
    for k in terms[2:]:
        t = k[:-1].zfill(2)
        raw = get(
            "de" if t == "10" else "de" + t,
            f"https://api.statistiken.bundesbank.de/rest/download/BBSIS/D.I.ZAR.ZI.EUR.S1311.B.A604.R{t}XX.R.A.A._Z._Z.A?format=csv&lang=en&startPeriod={start}",
        )
        for r in csv.reader(raw.decode().splitlines()):
            if r and re.fullmatch(r"\d{4}-\d\d-\d\d", r[0]):
                put("DE", r[0], {k: r[1]})


def britain():
    for file in ["glcnominalddata", "latest-yield-curve-data"]:
        if not full and file.startswith("glc") and previous["GB"][-1][0][:7] == today.isoformat()[:7]:
            continue
        z = zipfile.ZipFile(
            io.BytesIO(
                get(
                    "ukh" if file.startswith("glc") else "uk",
                    f"https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/{file}.zip",
                )
            )
        )
        for name in z.namelist():
            if "GLC Nominal" not in name or not re.search("current|_20[2-9]|_2016", name):
                continue
            book = openpyxl.load_workbook(io.BytesIO(z.read(name)), read_only=True, data_only=True)
            for r in book["4. spot curve"].values:
                if isinstance(r[0], datetime):
                    put(
                        "GB",
                        r[0].date().isoformat(),
                        {k: r[int(k[:-1]) * 2] for k in terms[2:] if int(k[:-1]) * 2 < len(r)} | {"6M": r[1]},
                    )


def canada():
    ids = ",".join(f"BD.CDN.{t}YR.DQ.YLD" for t in [2, 3, 5, 7, 10])
    for r in json.loads(
        get("ca", f"https://www.bankofcanada.ca/valet/observations/{ids}/json?start_date={start}")
    )["observations"]:
        put("CA", r["d"], {k.split(".")[2][:-1]: v["v"] for k, v in r.items() if k != "d"})


def australia():
    raw = get("au", "https://www.rba.gov.au/statistics/tables/csv/f2-data.csv")
    rows = csv.reader(raw.decode("utf-8-sig").splitlines())
    ids = next(r for r in rows if r and r[0] == "Series ID")
    columns = {f"{t}Y": ids.index(f"FCMYGBAG{t}D") for t in (2, 3, 5, 10)}
    for r in rows:
        if r and re.fullmatch(r"\d{1,2}-[A-Za-z]{3}-\d{4}", r[0]):
            day = datetime.strptime(r[0], "%d-%b-%Y").date().isoformat()
            put("AU", day, {term: r[i] for term, i in columns.items() if i < len(r)})


def spain():
    # Banco de España TI 1.3. Exclude maturity buckets (e.g. 1–2 years) and private debt.
    raw = get("ti_1_3", "https://www.bde.es/webbe/es/estadisticas/compartido/datos/csv/ti_1_3.csv")
    rows = csv.reader(raw.decode("latin1").splitlines())
    ids = next(rows)
    keys = {"6M": "D_DTES00S7", "1Y": "D_DTES00U7", "3Y": "D_G0B1F0ZN",
            "5Y": "D_G0B1F0ZO", "10Y": "D_G0B1F0ZP"}
    columns = {term: ids.index(key) for term, key in keys.items()}
    months = "ENE FEB MAR ABR MAY JUN JUL AGO SEP OCT NOV DIC".split()
    for r in rows:
        if r and re.fullmatch(r"\d{1,2} [A-Z]{3} \d{4}", r[0]):
            day, month, yr = r[0].split()
            stamp = date(int(yr), months.index(month) + 1, int(day)).isoformat()
            put("ES", stamp, {term: r[i] for term, i in columns.items() if r[i] != "_"})


def ecb():
    raw = get(
        "eu",
        "https://data-api.ecb.europa.eu/service/data/IRS/M.IT+FR.L.L40.CI.0000.EUR.N.Z?format=csvdata&startPeriod=2016-01",
        timeout=15,
    )
    for r in csv.DictReader(raw.decode().splitlines()):
        put(r["REF_AREA"], r["TIME_PERIOD"] + "-01", {"10Y": r["OBS_VALUE"]})


def euro():
    # Both publish the EMU convergence series. Eurostat rounds to two decimals.
    try:
        ecb()
        if all(curves[c] for c in ("FR", "IT")):
            return
    except (subprocess.CalledProcessError, UnicodeError, KeyError, ValueError):
        print("::warning::ECB unavailable, checking Eurostat convergence rates")
    eurostat()


def eurostat():
    data = json.loads(get(
        "estat",
        "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/irt_lt_mcby_m?lang=en&geo=FR&geo=IT&sinceTimePeriod=2016-01",
    ))
    if data["id"] != ["freq", "int_rt", "geo", "time"] or data["size"][:3] != [1, 1, 2]:
        raise ValueError("unexpected Eurostat dimensions")
    for cc, offset in data["dimension"]["geo"]["category"]["index"].items():
        for month, i in data["dimension"]["time"]["category"]["index"].items():
            day = month + "-01"
            if day in curves[cc] or (previous.get(cc) and day <= previous[cc][-1][0]):
                continue
            value = data["value"].get(str(offset * data["size"][-1] + i))
            put(cc, day, {"10Y": value})


def oecd():
    raw = get(
        "oecd",
        "https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_FINMARK,4.0/KOR+IND.M.IRLT.PA.....?startPeriod=2016-01&format=csvfile",
    )
    for r in csv.DictReader(raw.decode().splitlines()):
        put(
            {"KOR": "KR", "IND": "IN"}[r["REF_AREA"]],
            r["TIME_PERIOD"] + "-01",
            {"10Y": r["OBS_VALUE"]},
        )


def stocks():
    gdp = {
        (r["country"]["id"], r["date"]): r["value"]
        for r in json.loads(
            get(
                "gdp",
                f"https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.CD?format=json&date={year - 3}:{year - 1}&per_page=1000",
            )
        )[1]
        if r["value"]
    }
    z = zipfile.ZipFile(io.BytesIO(get("bisd", "https://data.bis.org/static/bulk/WS_NA_SEC_DSS_csv_col.zip")))
    rows = csv.DictReader(io.TextIOWrapper(z.open(z.namelist()[0])))
    dates = [d for d in rows.fieldnames if re.fullmatch(r"\d{4}-Q[1-4]", d)][-12:]
    pool = defaultdict(lambda: defaultdict(dict))
    criteria = {
        "FREQ": "Q",
        "REF_SECTOR": "S1311",
        "STO": "LE",
        "ACCOUNTING_ENTRY": "L",
        "COUNTERPART_AREA": "XW",
        "CURRENCY_DENOM": "_T",
        "INSTR_ASSET": "F3",
        "CUST_BREAKDOWN": "_T",
        "UNIT_MULT": "9",
    }
    for r in rows:
        cc = r["REF_AREA"]
        if (
            cc in markets
            and r["VALUATION"] == {"AU": "M", "IN": "F"}.get(cc, "N")
            and all(r[k] == v for k, v in criteria.items())
        ):
            for d in dates:
                if r[d]:
                    pool[cc][d].setdefault(r["UNIT_MEASURE"], {})[r["MATURITY"]] = float(r[d])
    result = {}
    for cc, series in pool.items():
        for d in reversed(dates):
            usd = series[d].get("USD", {})
            if not usd.get("T"):
                continue
            unit = next((u for u, v in series[d].items() if u != "USD" and v.get("T")), "USD")
            local = series[d][unit]["T"]
            prev = series[str(int(d[:4]) - 1) + d[4:]].get(unit, {}).get("T")
            x = {
                "date": d,
                "usd": usd["T"],
                "unit": unit,
                "local": local,
                "yoy": round((local / prev - 1) * 100, 2) if prev else None,
            }
            for y in range(int(d[:4]), int(d[:4]) - 3, -1):
                total = series[f"{y}-Q4"].get("USD", {}).get("T")
                if total and (cc, str(y)) in gdp:
                    x.update(gdpYear=y, ratio=round(total * 1e11 / gdp[cc, str(y)], 2))
                    break
            for keys in [["S", "Y12", "Y25", "Y5A", "YA_"], ["S", "L"]]:
                if (
                    all(k in usd for k in keys)
                    and abs(sum(usd[k] for k in keys) - usd["T"]) < usd["T"] * 0.001
                ):
                    x["original"] = [usd[k] for k in keys]
                    break
            if cc in ("AU", "IN"):
                x["valuation"] = "market" if cc == "AU" else "face"
            result[cc] = x
            break
    return result


def maturities():
    rows = json.loads(
        get(
            "debtfull",
            "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/debt/mspd/mspd_table_3_market?sort=-record_date&page%5Bsize%5D=5000",
        )
    )["data"]
    us = rows[0]["record_date"]
    cash = defaultdict(float)
    for r in rows:
        if (
            r["record_date"] == us
            and r["maturity_date"] > us
            and r["maturity_date"] != "null"
            and r["outstanding_amt"] not in ("null", "*")
        ):
            cash[r["maturity_date"]] += float(r["outstanding_amt"]) / 1000
    if len(cash) < 100 or rows[-1]["record_date"] == us:
        raise ValueError("incomplete US maturity data")
    sheet = openpyxl.load_workbook(
        io.BytesIO(get("jpm", "https://www.mof.go.jp/jgbs/reference/appendix/maturity.xlsx")),
        read_only=True,
        data_only=True,
    ).active
    jp = str(int(re.search(r"FY(\d{4})", sheet["A1"].value)[1]) + 1) + "-03-31"
    bonds = defaultdict(float)
    for r in sheet.values:
        if isinstance(r[0], datetime) and isinstance(r[3], (int, float)):
            bonds[r[0].date().isoformat()] += r[3] / 10
    if len(bonds) < 50:
        raise ValueError("incomplete JGB data")
    return {
        cc: {"date": d, "flows": [[t, round(v, 5)] for t, v in sorted(m.items())]}
        for cc, d, m in [("US", us, cash), ("JP", jp, bonds)]
    }


def save(name, data):
    (out / name).write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n")


def refresh(fn, fallback):
    try:
        return fn()
    except Exception as exc:
        if not previous:
            raise
        print(f"::warning::{fn.__name__} failed, retaining previously published data: {exc}")
        return fallback


for provider in [treasury_us, china, germany, japan, britain, canada, australia, spain, euro, oecd]:
    refresh(provider, None)
# Only fill supplementary tenors for actual Chinese trading dates.
for d in sorted(curves["CN"])[-8:]:
    try:
        raw = get(
            "cb" + d,
            f"https://yield.chinabond.com.cn/cbweb-cbrc-web/cbrc/queryGjqxInfo?workTime={d}&locale=zh_CN",
        ).decode()
    except (subprocess.CalledProcessError, UnicodeError):
        continue
    if d + "(%)" in raw:
        put(
            "CN",
            d,
            dict(
                zip(
                    ["3M", "6M", "1Y", "3Y", "5Y", "7Y", "10Y", "30Y"],
                    re.findall(r"<td>(-?[\d.]+)</td>", raw)[:8],
                )
            ),
        )
history = {}
for cc, series in curves.items():
    # Never merge archived monthly averages into daily observations during migration.
    if cc in previous and (cc in saved["monthly"]) != (cc in monthly):
        if sum(row[7] is not None for row in series.values()) < 2000:
            raise ValueError(f"{cc} daily backfill incomplete")
    elif cc in previous:
        if not series or max(series) < previous[cc][-1][0]:
            print(f"::warning::{cc} last available date {previous[cc][-1][0]}")
        for d, *row in previous[cc]:
            if d not in series:
                series[d] = row
            else:
                series[d] = [v if v is not None else row[i] for i, v in enumerate(series[d])]
    data = [[d, *v] for d, v in sorted(series.items()) if v[7] is not None]
    if len(data) < 60:
        raise ValueError(f"{cc} incomplete series")
    if (today - date.fromisoformat(data[-1][0])).days > (125 if cc in monthly else 15):
        print(f"::warning::{cc} stale yield curve")
    print(cc, len(data), data[-1])
    history[cc] = data

debt = saved.get("debt", {}).copy()
if full:
    for cc, item in refresh(stocks, {}).items():
        if item["date"] >= debt.get(cc, {}).get("date", ""):
            debt[cc] = item
if not set(markets[1:]).issubset(debt):
    raise ValueError("incomplete BIS coverage")
# Domestic Treasury bonds only. MOF FY2025 final accounts and 31 December ECB reference cross rate.
# https://yss.mof.gov.cn/2025zyjs/202607/t20260715_3993586.htm
# https://api.frankfurter.dev/v1/2025-12-31?base=USD&symbols=CNY
debt["CN"] = {
    "date": "2025-Q4",
    "unit": "CNY",
    "local": 40775.303,
    "usd": 40775.303 / 7.001,
    "domestic": True,
}
board = {
    "terms": terms,
    "monthly": monthly,
    "quotes": {k: v[-2:] for k, v in history.items()},
    "debt": debt,
}
flows = saved.get("flows", {})
if full:
    flows = refresh(maturities, flows)
if not all(cc in flows for cc in ["US", "JP"]):
    raise ValueError("incomplete maturities")
save("history.json", dict(**board, history=history, flows=flows))
save("board.json", board)
