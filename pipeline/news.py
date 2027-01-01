"""Build a rolling news snapshot using only the Python standard library."""
import concurrent.futures
import html
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

SOURCES = {
    "股市": ("新浪财经", "https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2516&num=60&page=1", 12),
    "全球": ("新浪财经", "https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2518&num=60&page=1", 24),
    "时政": ("中新网", "https://www.chinanews.com.cn/rss/china.xml", 8),
    "财经": ("中新网", "https://www.chinanews.com.cn/rss/finance.xml", 6),
    "国际": ("中新网", "https://www.chinanews.com.cn/rss/world.xml", 12),
}

SINA = ("股市", "全球")
# 全天快照：保留 30 小时、带摘要，条数上限比滚动快照宽得多
DAY_HOURS = 30
DAY_LIMITS = {"股市": 320, "全球": 240, "时政": 60, "财经": 60, "国际": 80}


def text(value, limit=0):
    line = " ".join(re.sub("<[^>]*>", "", html.unescape(value or "")).split())
    return line[:limit].strip() if limit else line


def parse(category, raw):
    if category in SINA:
        for row in json.loads(raw)["result"]["data"]:
            yield row.get("title"), row.get("url"), row.get("ctime"), row.get("intro")
    else:
        for item in ET.fromstring(raw).findall("./channel/item"):
            try:
                dt = parsedate_to_datetime(item.findtext("pubDate"))
                if dt.tzinfo:
                    yield item.findtext("title"), item.findtext("link"), dt.timestamp(), item.findtext("description")
            except (ValueError, TypeError, OverflowError):
                continue


def fetch(job):
    category, page = job
    source, url, _ = SOURCES[category]
    url = re.sub(r"page=1$", f"page={page}", url)
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={"User-Agent": "NewsFeedCollector/1.0"}), timeout=12) as response:
                rows = list(parse(category, response.read(4000000)))
            if rows:
                return [dict(category=category, source=source, title=t, url=u, ts=ts, summary=s) for t, u, ts, s in rows]
        except Exception as error:
            print(category, error, file=sys.stderr)
        if attempt < 2:
            time.sleep(2 ** attempt)
    return []


def select(rows, now, limits=None, hours=48, summary=False):
    limits = limits or {k: v[2] for k, v in SOURCES.items()}
    clean = []
    for row in rows:
        try:
            ts = int(row["ts"])
            category = row["category"]
            source = SOURCES[category][0]
            link = urlsplit(row["url"])
            allowed = "finance.sina.com.cn" if category in SINA else "www.chinanews.com.cn"
            if link.netloc != allowed or link.scheme not in ("http", "https") or not link.path:
                continue
            title = text(row["title"])
            if not title or not now - hours * 3600 <= ts <= now + 60:
                continue
            clean.append(dict(category=category, source=source, title=title,
                              url=link._replace(scheme="https").geturl(), ts=ts,
                              **({"summary": text(row.get("summary"), 120)} if summary else {})))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    seen, counts, result = set(), dict.fromkeys(SOURCES, 0), []
    for row in sorted(clean, key=lambda x: -x["ts"]):
        category = row["category"]
        if counts[category] >= limits[category] or seen.intersection((row["title"], row["url"])):
            continue
        counts[category] += 1
        seen.update((row["title"], row["url"]))
        result.append(row)
    return result


def load(path):
    return json.loads(path.read_text(encoding="utf8"))["items"] if path and path.exists() else []


def save(path, items, now):
    path.write_text(json.dumps({"generatedAt": now, "items": items}, ensure_ascii=False), encoding="utf8")


def main(path, day=None):
    old, whole = load(path), load(day)
    # 全天快照还没有内容时多取几页，补上之前的新闻
    pages = range(1, 2 if whole or not day else 6)
    jobs = [(c, p) for c in SOURCES for p in (pages if c in SINA else [1])]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        rows = [row for group in pool.map(fetch, jobs) for row in group]
    now = int(time.time())
    if not select(rows, now):
        raise SystemExit("No fresh headlines, keeping previous snapshot")
    items = select(rows + old, now)
    print({k: sum(x["category"] == k for x in items) for k in SOURCES})
    if items != old:
        save(path, items, now)
    if day:
        full = select(whole + rows, now, DAY_LIMITS, DAY_HOURS, True)
        print("day", {k: sum(x["category"] == k for x in full) for k in SOURCES})
        if full != whole:
            save(day, full, now)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:3]))
