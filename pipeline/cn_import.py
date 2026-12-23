"""把 iFinD「债券专题统计 → 债券市场规模(按债券类型) → 国债」导出的「债券明细」转成逐券余额表。

python3 pipeline/cn_import.py 导出文件.xlsx|.csv [截至日期 YYYY-MM-DD]
输出 pipeline/cn_ifind.json：{asOf, fields, bonds}，bonds 每行为 FIELDS 加剩余余额(亿元)。
代码统一为银行间代码（去掉 .IB），与中国货币网一致；无银行间代码的（凭证式等）用原代码。
记账式国债的余额由 cn_bonds.py 用货币网「首发 + 续发」自动累计；本快照只补货币网没有的券
（储蓄、凭证式、交易所老券）并用于核对，可不定期更新。截至日期缺省取导出文件的修改日期。
"""

import csv
import io
import json
import re
import sys
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
FIELDS = ["code", "name", "kind", "issue", "maturity", "coupon", "freq", "tenor", "amount", "balance"]


def sheet_rows(z, name, shared):
    for row in ElementTree.fromstring(z.read(name)).iter("{%s}row" % NS["m"]):
        cells = {}
        for c in row.findall("m:c", NS):
            col = re.match(r"[A-Z]+", c.get("r"))[0]
            idx = 0
            for ch in col:
                idx = idx * 26 + ord(ch) - 64
            v = c.find("m:v", NS)
            text = "".join(t.text or "" for t in c.iter("{%s}t" % NS["m"]))
            value = text if c.get("t") == "inlineStr" else (v.text if v is not None else "")
            if c.get("t") == "s" and value != "":
                value = shared[int(value)]
            cells[idx - 1] = value
        yield [cells.get(i, "") for i in range(max(cells, default=-1) + 1)]


def tables(path):
    """逐张表返回行。xlsx 可能含汇总表和明细表，由调用方按表头挑选。"""
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        z = zipfile.ZipFile(path)
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
        names = sorted((n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                       key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1])[0]))
        return [list(sheet_rows(z, n, shared)) for n in names]
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return [list(csv.reader(io.StringIO(raw.decode(enc))))]
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别 CSV 编码")


def day(v):
    v = str(v).strip()
    if re.fullmatch(r"\d+(\.\d+)?", v) and 20000 < float(v) < 80000:  # Excel 序列日期
        return (date(1899, 12, 30) + timedelta(days=int(float(v)))).isoformat()
    m = re.match(r"(\d{4})[-/.年]?(\d{1,2})[-/.月]?(\d{1,2})", v)
    return f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}" if m else None


def num(v):
    try:
        return float(str(v).replace(",", "").rstrip("%"))
    except ValueError:
        return None


def kind(name, kind_text, rate_type, tenor):
    if "贴现" in rate_type or "贴现" in name:
        return "bill"
    if "储蓄" in kind_text or "凭证" in kind_text or "储蓄" in name or "凭证" in name:
        return "savings"
    # 2024 年起的超长期特别国债简称为「24特别国债0x」，按 20 年及以上期限归入超长期。
    if "超长" in name or ("特别" in name and (tenor or 0) >= 20):
        return "ultra"
    if "特别" in name:
        return "special"
    return "coupon"


def interbank(codes, code, name):
    """债券代码列表形如「【交易代码】：070006.IB  名称：07国债06  市场：…」，取银行间代码和名称。"""
    ib = re.search(r"(\w+)\.IB\s+名称：(\S+)", codes or "")
    return (ib[1], ib[2]) if ib else (code.split(".")[0], name)


def parse(path):
    for rows in tables(path):
        at = next((i for i, r in enumerate(rows) if "债券代码" in r and any("余额" in str(c) for c in r)), None)
        if at is not None:
            break
    else:
        raise SystemExit("没有找到含「债券代码」与「余额」表头的明细表")
    head = [str(c).strip() for c in rows[at]]

    def col(*keys, need=True):
        i = next((i for i, h in enumerate(head) if any(k in h for k in keys)), None)
        if i is None and need:
            raise SystemExit(f"导出表缺少列：{keys[0]}")
        return i

    c = dict(code=head.index("债券代码"), name=col("债券简称", "名称"), bal=col("剩余余额", "债券余额"),
             issue=col("发行日期", "起息日期"), mat=col("到期日期"), tenor=col("发行期限"),
             first=col("发行总额", need=False), coupon=col("票面利率(", "当期票面", need=False),
             freq=col("付息频率", need=False), kind=col("债券类型", need=False), rate=col("利率类型", need=False),
             codes=col("债券代码列表", need=False))
    get = lambda r, k: str(r[c[k]]).strip() if c[k] is not None and c[k] < len(r) else ""  # noqa: E731
    seen, out = set(), []
    for r in rows[at + 1:]:
        code, bal, mat = get(r, "code"), num(get(r, "bal")), day(get(r, "mat"))
        if not code or bal is None or not mat:
            continue
        # 同一只券在银行间、沪深、柜台各有一行，按代码列表或到期日+发行日去重。
        key = get(r, "codes") or (mat, get(r, "issue"), get(r, "first"))
        if key in seen:
            continue
        seen.add(key)
        code, name = interbank(get(r, "codes"), code, get(r, "name"))
        k = kind(name, get(r, "kind"), get(r, "rate"), num(get(r, "tenor")))
        months = num(get(r, "freq"))
        freq = round(12 / months) if months else 0
        coupon = None if k == "bill" else num(get(r, "coupon"))
        out.append([code, name, k, day(get(r, "issue")), mat, coupon, freq,
                    num(get(r, "tenor")), num(get(r, "first")) or bal, round(bal, 4)])
    return out


def main():
    src = Path(sys.argv[1])
    as_of = sys.argv[2] if len(sys.argv) > 2 else datetime.fromtimestamp(src.stat().st_mtime).date().isoformat()
    bonds = sorted(parse(src), key=lambda r: (r[4], r[0]))
    target = Path(__file__).with_name("cn_ifind.json")
    snap = {"asOf": as_of, "source": "iFinD 债券专题统计", "fields": FIELDS, "bonds": bonds}
    target.write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")) + "\n")
    by = {}
    for b in bonds:
        n, s = by.get(b[2], (0, 0))
        by[b[2]] = (n + 1, s + b[9])
    print(f"{as_of} 导出 {len(bonds)} 只，余额合计 {sum(b[9] for b in bonds):,.2f} 亿元 → {target}")
    for k, (n, s) in sorted(by.items(), key=lambda x: -x[1][1]):
        print(f"  {k:8} {n:4} 只 {s:12,.2f} 亿元")
    book = Path("public/bonds/cn.json")
    if book.exists():
        known = {r[0] for r in json.loads(book.read_text()).get("book", [])}
        extra = [b for b in bonds if b[0] not in known]
        print(f"货币网清单已有 {len(bonds) - len(extra)} 只，iFinD 补充 {len(extra)} 只（凭证式、早年发行等）")


if __name__ == "__main__":
    main()
