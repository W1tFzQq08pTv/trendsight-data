"""沪深投资者互动平台的问答，按股票保存。只用标准库；不保存提问者信息。

用法：python3 pipeline/qa.py <目录>。目录里有上次的结果时只取新答复，没有时回补近 90 天。
"""
import html
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BJ = timezone(timedelta(hours=8))
SZ = "https://irm.cninfo.com.cn/newircs/index/search"
SH = "https://sns.sseinfo.com/ajax/feeds.do"
UA = "Mozilla/5.0 (X11; Linux x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
BACKFILL_DAYS = 90   # 首次回补
KEEP_DAYS = 365      # 每只股票的保留期限
KEEP_ITEMS = 60      # 每只股票的最多条数
SH_SIZE, SZ_SIZE = 200, 500


def fetch(url, data=None):
    for attempt in range(4):
        try:
            body = urlencode(data).encode() if data else None
            with urlopen(Request(url, data=body, headers={"User-Agent": UA, "Referer": url.rsplit("/", 1)[0] + "/"}), timeout=40) as r:
                return r.read().decode("utf-8")
        except Exception as error:
            if attempt == 3:
                raise
            print("retry", url.split("/")[2], error, file=sys.stderr)
            time.sleep(3 * 2 ** attempt)


def tidy(s):
    s = re.sub(r"<br\s*/?>|</p>", "\n", s or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]*>", "", s)).replace("\u3000", " ").replace("\xa0", " ")
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t\r]+", " ", s)).strip()


def when(text, now):
    """页面上的时间（含「5分钟前」「昨天 17:20」）换算为秒；认不出时报错，避免写入错误时间。"""
    s = text.strip()
    if s == "刚刚":
        return int(now)
    if m := re.fullmatch(r"(\d+)\s*(秒|分钟|小时|天)前", s):
        return int(now - int(m[1]) * {"秒": 1, "分钟": 60, "小时": 3600, "天": 86400}[m[2]])
    today = datetime.fromtimestamp(now, BJ)
    if m := re.fullmatch(r"(今天|昨天|前天)\s*(\d+):(\d+)", s):
        day = today - timedelta(days={"今天": 0, "昨天": 1, "前天": 2}[m[1]])
        return int(day.replace(hour=int(m[2]), minute=int(m[3]), second=0, microsecond=0).timestamp())
    if m := re.fullmatch(r"(?:(\d{4})年)?(\d+)月(\d+)日\s*(\d+):(\d+)", s):
        t = datetime(int(m[1] or today.year), *map(int, m.groups()[1:]), tzinfo=BJ)
        if not m[1] and t.timestamp() > now + 86400:
            t = t.replace(year=t.year - 1)
        return int(t.timestamp())
    raise ValueError(f"无法识别的时间：{text!r}")


def parse_sz(raw):
    out = []
    for x in json.loads(raw)["results"]:
        q, a = tidy(x.get("mainContent")), tidy(x.get("attachedContent"))
        if q and a and re.fullmatch(r"\d{6}", x.get("stockCode") or ""):
            out.append((x["stockCode"], {"id": "z" + str(x["indexId"]), "q": q, "a": a, "qt": int(x["pubDate"]) // 1000,
                                         "at": int(x.get("attachedPubDate") or x["updateDate"]) // 1000}))
    return out


def parse_sh(raw, now):
    """返回 (页面条数, 有效问答)。"""
    blocks = re.split(r'<div class="m_feed_item" id="item-', raw)[1:]
    out = []
    for b in blocks:
        texts = re.findall(r'<div class="m_feed_txt"[^>]*>(.*?)</div>', b, re.S)
        times = re.findall(r'<div class="m_feed_from"[^>]*>\s*<span>(.*?)</span>', b, re.S)
        if len(texts) < 2 or len(times) < 2:
            continue
        head = re.match(r"\s*<a[^>]*>\s*:?[^<]*\((\d{6})\)\s*</a>(.*)", texts[0], re.S)
        if not head:
            continue
        q, a = tidy(head[2]), tidy(texts[1])
        if q and a:
            out.append((head[1], {"id": "h" + re.match(r"\d+", b)[0], "q": q, "a": a, "qt": when(times[0], now), "at": when(times[1], now)}))
    return len(blocks), out


def collect(pages, known):
    """逐页取，直到整页都已保存。某一页失败会抛错，本次不保存该市场，避免中间缺一段。"""
    got = []
    for rows in pages:
        got += rows
        if rows and all(known.get(x["id"]) == x["a"] for _, x in rows):
            break
    return got


def sz_window(begin, end):
    f = lambda t: datetime.fromtimestamp(t, BJ).strftime("%Y-%m-%d %H:%M:%S")
    page = 1
    while True:
        raw = fetch(SZ, {"pageNo": page, "pageSize": SZ_SIZE, "searchTypes": 11, "beginDate": f(begin), "endDate": f(end)})
        total = json.loads(raw)["totalRecord"]
        if total > 10000:
            raise RuntimeError(f"深市单个窗口 {total} 条，超过平台可翻页的 10000 条")
        yield parse_sz(raw)
        if page * SZ_SIZE >= total:
            return
        page += 1


def sz_all(known, now):
    if any(k[0] == "z" for k in known):
        return collect(sz_window(now - 10 * 86400, now + 3600), known)
    spans = [(now - (i + 5) * 86400, now - i * 86400 + 3600) for i in range(0, BACKFILL_DAYS, 5)]
    with ThreadPoolExecutor(3) as pool:
        return [x for part in pool.map(lambda s: [r for page in sz_window(*s) for r in page], spans) for x in part]


def sh_pages(now):
    page = 1
    while True:
        count, rows = parse_sh(fetch(f"{SH}?type=11&pageSize={SH_SIZE}&lastid=-1&show=1&page={page}"), time.time())
        if not count:
            if page == 1:
                raise RuntimeError("沪市首页没有内容，页面结构可能已改变")
            return
        if not rows:
            raise RuntimeError(f"沪市第 {page} 页一条也没有解析出来")
        yield rows
        if max(x["at"] for _, x in rows) < now - BACKFILL_DAYS * 86400:
            return
        page += 1


def merge(store, rows, now):
    """并入新问答，返回有变化的股票代码。沪市的相对时间越早看到越准，已有的答复时间不改。"""
    changed = set()
    for code, x in rows:
        items = store.setdefault(code, {})
        old = items.get(x["id"])
        if old and old["a"] == x["a"] and old["q"] == x["q"]:
            continue
        items[x["id"]] = {**x, "at": old["at"]} if old else x
        changed.add(code)
    for code in changed:
        keep = sorted((x for x in store[code].values() if x["at"] > now - KEEP_DAYS * 86400), key=lambda x: (-x["at"], x["id"]))
        store[code] = {x["id"]: x for x in keep[:KEEP_ITEMS]}
    return changed


def main(root):
    root, now = Path(root), time.time()
    folder = root / "stock"
    folder.mkdir(parents=True, exist_ok=True)
    store = {p.stem: {x["id"]: x for x in json.loads(p.read_text())["items"]} for p in folder.glob("*.json")}
    known = {i: x["a"] for items in store.values() for i, x in items.items()}
    failed, changed = [], set()
    with ThreadPoolExecutor(2) as pool:
        jobs = {"深市": pool.submit(sz_all, known, now), "沪市": pool.submit(lambda: collect(sh_pages(now), known))}
        for name, job in jobs.items():
            try:
                rows = job.result()
                part = merge(store, rows, now)
                changed |= part
                print(f"{name}：读取 {len(rows)} 条，{len(part)} 只股票有更新")
            except Exception as error:
                failed.append(name)
                print(f"::error::{name}采集失败：{error}")
    for code in changed:
        if store[code]:
            (folder / f"{code}.json").write_text(json.dumps({"items": list(store[code].values())}, ensure_ascii=False, separators=(",", ":")))
    print(f"共 {len(store)} 只股票，{sum(map(len, store.values()))} 条")
    return failed


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1]) else 0)
