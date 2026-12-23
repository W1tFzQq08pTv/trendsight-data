"""China treasury book, money market, policy rates, extra sovereign yields and broker views.

Standard library only. python3 pipeline/cn_bonds.py public/bonds
- 国债逐券表：中国货币网，增量补齐新发行，到期按日期自动滚出。CN_FULL=1 重新扫描全部列表。
- 货币市场：中国货币网静态行情（DR、存款类机构拆借、Shibor、回购定盘），按日累积历史。
- 政策利率、DR007 一年历史、海外更多国家国债：问财 OpenAPI（需 IWENCAI_API_KEY）。
- 机构观点：智堡研报 MCP（需 WISBURG_KEY）。
任一来源失败时保留上次发布的数据。
"""

import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(exist_ok=True, parents=True)
target = out / "cn.json"
saved = json.loads(target.read_text()) if target.exists() else {}
now = datetime.now(timezone.utc) + timedelta(hours=8)
today = now.date()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
CM = "https://www.chinamoney.com.cn"
GAP = float(os.getenv("CM_GAP", "2.5"))
# amount 为首发量；reopen 为续发记录 [[续发上市日, 实际续发量], ...]，None 表示尚未取到续发信息。
FIELDS = ["code", "name", "kind", "issue", "maturity", "coupon", "freq", "tenor", "amount", "reopen"]
# 续发集中在首发后几个月内，超长期特别国债可延续一年：工作日只刷新近 120 天发行的券，周六（非 BOND_FAST）刷新近 400 天。
REFRESH_DAYS = 120 if os.getenv("BOND_FAST") == "1" else 400


def warn(msg):
    print(f"::warning::{msg}", flush=True)


def http(url, data=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read().decode("utf-8")


# ---------- 中国货币网 ----------
last_call = 0.0


def cm_post(path, form, referer):
    """货币网对连续请求返回 403 或空响应：固定间隔，失败后退避重试。"""
    global last_call
    for attempt in range(4):
        wait = last_call + GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        last_call = time.time()
        try:
            text = http(CM + path, urllib.parse.urlencode(form).encode(), {"Referer": CM + referer})
            if text.strip():
                return json.loads(text)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            if attempt == 3:
                raise
            print(f"chinamoney {path} retry after {exc}", flush=True)
        time.sleep(30 * (attempt + 1))
    raise RuntimeError(f"chinamoney {path} empty")


def listing(page):
    form = dict(pageNo=page, pageSize=20, bondName="", bondCode="", issueEnty="", bondType="100001",
                couponType="", issueYear="", rtngShrt="", bondSpclPrjctVrty="")
    return cm_post("/ags/ms/cm-u-bond-md/BondMarketInfoList2", form, "/chinese/scsjzqxx/")["data"]


def kind(name):
    if "贴现" in name:
        return "bill"
    if "超长" in name:
        return "ultra"
    if "特别" in name:
        return "special"
    if "储蓄" in name:
        return "savings"
    return "coupon"


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def detail(item):
    b = cm_post("/ags/ms/cm-u-bond-md/BondDetailInfo", {"bondDefinedCode": item["bondDefinedCode"]},
                "/chinese/zqjc/?bondDefinedCode=" + item["bondDefinedCode"])["data"]["bondBaseInfo"]
    period = b.get("bondPeriod") or ""
    m = re.fullmatch(r"([\d.]+)(年|月|天|日)", period)
    tenor = None
    if m:
        tenor = float(m[1]) / {"年": 1, "月": 12, "天": 365, "日": 365}[m[2]]
    maturity = b.get("mrtyDate")
    issue = b.get("issueDate") or item["issueStartDate"]
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", maturity or ""):
        return None
    if tenor is None:
        tenor = (date.fromisoformat(maturity) - date.fromisoformat(issue)).days / 365.25
    amount = num(b.get("issueAmnt")) or num(b.get("plndIssueAmnt"))
    freq = {"年": 1, "半年": 2, "季": 4, "月": 12}.get(b.get("couponFrqncy"), 0)
    reopen = []
    for r in b.get("bondRisInfoList") or []:
        # 续发在缴款后计入余额：取续发上市日，尚未公布时按招标日后 5 天（通常第 3 个工作日上市）。
        qty = num(r.get("actlScndryQnty")) or num(r.get("plndRisnc"))
        listed, tender = r.get("adtnlBondLstngDt") or "", r.get("risStartDt") or ""
        if re.fullmatch(r"\d{4}-\d\d-\d\d", listed):
            day_ = listed
        elif re.fullmatch(r"\d{4}-\d\d-\d\d", tender):
            day_ = (date.fromisoformat(tender) + timedelta(days=5)).isoformat()
        else:
            continue
        if qty:
            reopen.append([day_, qty])
    return [item["bondCode"], item["bondName"], kind(item["bondName"]), issue, maturity,
            num(b.get("parCouponRate")), freq, round(tenor, 4), amount, sorted(reopen)]


def treasury_book():
    """增量：从最新一页向后翻，补新券并刷新近期发行券的续发；连续两页既无新券也无需刷新即停止。
    CN_FULL=1 时翻完全部页并刷新所有存续附息券。"""
    extra = set(saved.get("extra", []))
    # 贴现国债不续发，缺续发字段的旧记录补空列表。
    known = {r[0]: [*r[:2], kind(r[1]), *r[3:9], r[9] if len(r) > 9 and r[9] is not None else ([] if kind(r[1]) == "bill" else None)]
             for r in saved.get("book", []) if r[0] not in extra}
    full = os.getenv("CN_FULL") == "1" or not known
    gone = set() if full else set(saved.get("gone", []))
    floor = date(today.year - 1, 1, 1).isoformat()
    since = "1900-01-01" if full else (today - timedelta(days=REFRESH_DAYS)).isoformat()
    quiet, page, fetched, refreshed = 0, 1, 0, 0
    while True:
        data = listing(page)
        # 存续附息券（非贴现）在刷新窗口内的重新取详情，拿到最新续发。
        # 今年内已到期的也刷新，上年末余额才能完整回算。
        stale = [r for r in data["resultList"] if r["bondCode"] in known and kind(r["bondName"]) != "bill"
                 and r["issueStartDate"] >= since and known[r["bondCode"]][4] >= f"{today.year}-01-01"]
        for item in stale:
            row = detail(item)
            fetched += 1
            if row:
                if row[9] != known[row[0]][9]:
                    print("reopen", row[0], row[1], row[9], flush=True)
                known[row[0]] = row
                refreshed += 1
        fresh = [r for r in data["resultList"] if r["bondCode"] not in known and r["bondCode"] not in gone]
        for item in fresh:
            # 贴现国债最长一年。上年初之前发行的到上年末已到期，无需查询详情。
            if kind(item["bondName"]) == "bill" and item["issueStartDate"] < floor:
                gone.add(item["bondCode"])
                continue
            row = detail(item)
            fetched += 1
            if not row:
                continue
            if row[4] < floor:
                gone.add(row[0])
            else:
                known[row[0]] = row
                print("new", row, flush=True)
        quiet = 0 if fresh or stale else quiet + 1
        page += 1
        if page > int(data.get("pageTotal") or 0) or (not full and quiet >= 2):
            break
    for code, row in list(known.items()):
        if row[4] < floor:
            gone.add(code)
            del known[code]
    print(f"treasury book {len(known)} bonds, {fetched} details, {refreshed} refreshed", flush=True)
    return sorted(known.values(), key=lambda r: (r[4], r[0])), sorted(gone)


def cm_static(name):
    return json.loads(http(f"{CM}/r/cms/www/chinamoney/data/{name}", headers={"Referer": CM + "/"}))


def money_market():
    """收盘后的加权利率按日期归档，盘中值随下一次采集覆盖。bp 为源头公布的较前一交易日变动。"""
    snap, bp = {}, {}
    for file, kind_ in [("currency/prr-md.json", "DR"), ("currency/iblr-md.json", "DIBO")]:
        for r in cm_static(file)["records"]:
            day = "20" + r["date"] if re.fullmatch(r"\d\d-\d\d-\d\d", r.get("date", "")) else None
            v = num(r.get("weightedRate")) or num(r.get("latestRate"))
            if day and v is not None:
                snap[r["productCode"]] = [day, v]
                if num(r.get("bp")) is not None:
                    bp[r["productCode"]] = num(r["bp"]) * (1 if r.get("bpPositive", True) else -1)
    sh = cm_static("shibor/shibor.json")
    day = sh["data"]["showDateCN"][:10]
    for r in sh["records"]:
        if num(r.get("shibor")) is not None:
            snap["SHIBOR_" + r["termCode"].replace("/", "")] = [day, num(r["shibor"])]
            if num(r.get("shibIdUpDownNum")) is not None:
                bp["SHIBOR_" + r["termCode"].replace("/", "")] = num(r["shibIdUpDownNum"])
    for r in cm_static("currency/frr.json")["records"]:
        if num(r.get("value")) is not None:
            snap[r["productCode"]] = [r["produceDate"], num(r["value"])]
            if num(r.get("intBp")) is not None:
                bp[r["productCode"]] = num(r["intBp"])
    history = saved.get("mm", {}).get("history", {})
    for key, (day, v) in snap.items():
        rows = [x for x in history.get(key, []) if x[0] != day]
        rows.append([day, v])
        history[key] = sorted(rows)[-800:]
    return {"updated": now.strftime("%Y-%m-%d %H:%M"), "history": history, "bp": bp}


# ---------- 问财 OpenAPI ----------
def wencai(query, limit=10):
    headers = {
        "Authorization": "Bearer " + os.environ["IWENCAI_API_KEY"],
        "Content-Type": "application/json",
        "X-Claw-Call-Type": "normal",
        "X-Claw-Skill-Id": "hithink-macro-query",
        "X-Claw-Skill-Version": "1.0.0",
        "X-Claw-Plugin-Id": "none",
        "X-Claw-Plugin-Version": "none",
        "X-Claw-Trace-Id": secrets.token_hex(32),
    }
    body = json.dumps({"query": query, "page": "1", "limit": str(limit), "is_cache": "1", "expand_index": "true"}).encode()
    base = os.getenv("IWENCAI_BASE_URL", "https://openapi.iwencai.com")
    rows = json.loads(http(base + "/v1/query2data", body, headers, timeout=40)).get("datas") or []
    return [r for r in rows if r.get("macro_name") and num(r.get("指标值")) is not None]


def stamp(s):
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", str(s)) else None


# 问句解析不稳定，按 macro_name 精确校验，宁缺毋滥。
POLICY = {
    "omo7": (["7天逆回购利率", "逆回购:7日:回购利率"], "逆回购:7日:回购利率"),
    "lpr1": (["1年期LPR"], "贷款市场报价利率(LPR):1年"),
    "lpr5": (["5年期LPR", "贷款市场报价利率(LPR):5年"], "贷款市场报价利率(LPR):5年"),
    "mlf": (["中期借贷便利MLF利率"], "中期借贷便利(MLF):操作利率:1年"),
    "rrr": (["存款准备金率"], "加权平均存款准备金率"),
    "dep1": (["1年期存款利率"], "1年期存款利率"),
    "local": (["地方政府债券余额"], "全国:地方政府债务余额"),
}
EXTRA = {
    "BR": "巴西", "TR": "土耳其", "VN": "越南", "IN": "印度", "MX": "墨西哥", "ID": "印度尼西亚",
    "ZA": "南非", "SG": "新加坡", "GR": "希腊", "RU": "俄罗斯", "KR": "韩国", "FR": "法国", "IT": "意大利",
}
ALIAS = {"ID": "印尼"}
TENORS = {"1年": "1Y", "2年": "2Y", "5年": "5Y", "10年": "10Y"}


def policy_rates():
    result = dict(saved.get("policy", {}))
    for key, (queries, name) in POLICY.items():
        for query in queries:
            try:
                hit = next((r for r in wencai(query, 3) if r["macro_name"] == name), None)
            except Exception as exc:  # noqa: BLE001
                warn(f"iwencai {query}: {exc}")
                hit = None
            if hit and stamp(hit["时间"]):
                result[key] = [stamp(hit["时间"]), num(hit["指标值"]), hit.get("单位") or "%"]
                break
        else:
            warn(f"iwencai policy {key} unavailable")
    return result


def dr007_history():
    rows = [[stamp(r["时间"]), num(r["指标值"])] for r in wencai("DR007", 300) if r["macro_name"] == "DR007"]
    merged = {d: v for d, v in saved.get("dr007", [])}
    merged.update({d: v for d, v in rows if d})
    return sorted([d, v] for d, v in merged.items())[-1500:]


def extra_yields():
    """各国 1/2/5/10 年。问句带「近10个交易日」取回短历史，前值为每个期限上一个交易日的值。"""
    previous = saved.get("world", {})
    result = {}
    for cc, name in EXTRA.items():
        series = {}
        # 组合问句常只解析出部分期限，缺失的再逐个期限查询。
        queries = [f"{name}国债收益率 1年 2年 5年 10年 近10个交易日"] + [f"{name}{t}期国债收益率 近10个交易日" for t in ("10年", "1年", "2年", "5年")]
        for query in queries:
            wanted = re.search(r"(\d+年)期", query)
            if wanted and TENORS[wanted[1]] in series:
                continue
            try:
                rows = wencai(query, 60)
            except Exception as exc:  # noqa: BLE001
                warn(f"iwencai {name}: {exc}")
                rows = []
            for r in rows:
                m = re.fullmatch(rf"(?:{name}|{ALIAS.get(cc, name)}):国债收益率:(\d+年)期?", r["macro_name"])
                v = num(r["指标值"])
                if m and m[1] in TENORS and stamp(r["时间"]) and v is not None:
                    series.setdefault(TENORS[m[1]], {})[stamp(r["时间"])] = v
            if "10Y" not in series and wanted and wanted[1] == "10年":
                break  # 10 年期也查不到，多半不在库中
        old = previous.get(cc)
        if "10Y" not in series:
            if old:
                result[cc] = old
            continue
        values, prev, prev_day = {}, {}, None
        for t, pts in series.items():
            days = sorted(pts)
            values[t] = pts[days[-1]]
            if len(days) > 1:
                prev[t] = pts[days[-2]]
                prev_day = max(prev_day or "", days[-2])
        item = {"date": max(max(p) for p in series.values()), "values": values}
        if prev:
            item["prev"] = {"date": prev_day, "values": prev}
        elif old and old["date"] != item["date"]:
            item["prev"] = {"date": old["date"], "values": old["values"]}
        result[cc] = item
    return result


# ---------- 智堡研报 ----------
def wisburg(tool, args):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}).encode()
    raw = http("https://mcp.wisburg.com/mcp", body, {
        "Authorization": "Bearer " + os.environ["WISBURG_KEY"],
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }, timeout=60)
    for line in raw.splitlines():
        if line.startswith("data:"):
            msg = json.loads(line[5:])
            if "error" in msg:
                raise RuntimeError(msg["error"])
            return "\n".join(c.get("text", "") for c in msg["result"].get("content", []))
    raise RuntimeError("wisburg empty response")


ENTRY = re.compile(r"^\[(\d+)\] (.+)\n  date: (\S+)\n((?:  .*\n?)*)", re.M)


def region(title, fallback):
    """按标题判断市场，检索词只作兜底。"""
    for zone, words in [("JP", ("日本", "JGB", "日银", "日元")), ("CN", ("中国", "人民币", "人民银行", "国开")),
                        ("US", ("美国", "美债", "美联储")), ("EU", ("欧洲", "欧元", "德国", "英国", "法国", "意大利"))]:
        if any(w in title for w in words):
            return zone
    return fallback


def views():
    since = (now - timedelta(days=14)).strftime("%Y-%m-%dT00:00:00+08:00")
    feed, seen = [], set()
    for query, zone in [("中国国债 收益率", "CN"), ("中国 债市 利率", "CN"), ("美国国债", "US"), ("日本国债", "JP"), ("欧洲 国债 收益率", "EU")]:
        text = wisburg("list-feed", {"query": query, "first": 8, "startTime": since})
        for m in ENTRY.finditer(text):
            if m[1] in seen:
                continue
            seen.add(m[1])
            body = " ".join(l.strip() for l in m[4].splitlines() if l.strip() and not l.strip().startswith(("kind:", "url:")))
            body = re.sub(r"\*\*|__", "", body)
            feed.append({"id": int(m[1]), "zone": region(m[2], zone), "title": m[2].strip(), "date": m[3][:10],
                         "text": body[:300] + ("…" if len(body) > 300 else "")})
    reports = []
    text = wisburg("list-institutional-reports", {"query": "中国 利率债 国债", "first": 12, "startTime": since})
    for m in ENTRY.finditer(text):
        parts = m[2].split("-")
        url = re.search(r"^\s*url:\s*(https://\S+)", m[4], re.M)
        reports.append({"id": int(m[1]), "org": parts[0], "title": parts[-1].strip(), "date": m[3][:10],
                        "tags": " · ".join(dict.fromkeys(t.strip() for t in parts[1:-1] if t.strip())),
                        "url": url[1] if url else None})
    feed.sort(key=lambda x: x["date"], reverse=True)
    reports.sort(key=lambda x: x["date"], reverse=True)
    return {"updated": now.strftime("%Y-%m-%d %H:%M"), "feed": feed[:16], "reports": reports[:10]}


def attempt(fn, fallback):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        warn(f"{fn.__name__} failed, retaining previous data: {exc}")
        return fallback


result = dict(saved)
book, gone = attempt(treasury_book, (saved.get("book"), saved.get("gone", [])))
if not book:
    raise SystemExit("no treasury book")
result.update(fields=FIELDS, book=book, gone=gone, bookDate=saved.get("bookDate") if book is saved.get("book") else today.isoformat())
# 余额 = 首发量 + 货币网续发记录（按日期累计）。iFinD 快照（pipeline/cn_import.py 生成，可选）
# 补齐货币网没有的券（储蓄、凭证式、交易所老券），并给尚未取到续发信息的券兜底；同时用于核对。
snapshot = Path(__file__).with_name("cn_ifind.json")
result.pop("yearStart", None)
if snapshot.exists():
    snap = json.loads(snapshot.read_text())
    rows = {r[0]: r for r in snap["bonds"]}
    have = {r[0] for r in book}
    floor = date(today.year - 1, 1, 1).isoformat()
    merged = [[*r[:2], rows[r[0]][2], *r[3:6], rows[r[0]][6] if r[0] in rows and rows[r[0]][6] == 0 else r[6], *r[7:]]
              if r[0] in rows else r for r in book]
    added = [[*r[:9], None] for r in snap["bonds"] if r[0] not in have and r[4] >= floor]
    result.update(book=sorted(merged + added, key=lambda r: (r[4], r[0])), extra=sorted(r[0] for r in added),
                  outstanding={k: r[9] for k, r in rows.items()}, outstandingDate=snap["asOf"])
    off = []
    for r in merged:
        if r[0] in rows and r[9] is not None:
            calc = r[8] + sum(q for d, q in r[9] if d <= snap["asOf"])
            if abs(calc - rows[r[0]][9]) > 0.5:
                off.append(f"{r[1]} {calc:g}/{rows[r[0]][9]:g}")
    print(f"iFinD {snap['asOf']}: {len(rows)} balances, {len(added)} bonds added, {len(off)} differ from reopen sum", flush=True)
    if off:
        print("  " + "; ".join(off[:20]), flush=True)
else:
    result.pop("outstanding", None)
    result.pop("extra", None)
result["mm"] = attempt(money_market, saved.get("mm", {}))
if os.getenv("IWENCAI_API_KEY"):
    result["policy"] = attempt(policy_rates, saved.get("policy", {}))
    result["dr007"] = attempt(dr007_history, saved.get("dr007", []))
    result["world"] = attempt(extra_yields, saved.get("world", {}))
else:
    warn("IWENCAI_API_KEY missing, policy rates and extra yields unchanged")
if os.getenv("WISBURG_KEY"):
    result["views"] = attempt(views, saved.get("views"))
else:
    warn("WISBURG_KEY missing, broker views unchanged")
target.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
print("cn.json", len(result["book"]), "bonds;", ", ".join(k for k in ("mm", "policy", "dr007", "world", "views") if result.get(k)))
