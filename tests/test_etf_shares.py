import io, tempfile, unittest, urllib.error, zipfile
from pathlib import Path
from pipeline import etf_shares as E

HEAD = ['日期', '基金代码', '基金简称', '基金规模(份)']


def book(rows, head=HEAD):
    cell = lambda v: f'<c t="inlineStr"><is><t>{v}</t></is></c>'
    xml = f'<worksheet xmlns="{E.NS[1:-1]}"><sheetData>' + ''.join('<row>' + ''.join(map(cell, r)) + '</row>' for r in [head, *rows]) + '</sheetData></worksheet>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr('xl/worksheets/sheet1.xml', xml)
    return out.getvalue()


def day(d, n=10):
    return book([[d, str(159001 + i), '某ETF', '20925835.00'] for i in range(n)])


class EtfSharesTests(unittest.TestCase):
    def test_parse(self):
        d = '2026-12-24'
        body = book([[d, '159919', '沪深300ETF', '21285216600.00'], [d, '160105', '某LOF', '100.00'], [d, '180101', '某REIT', '100.00'], [d, '150001', '分级A', '100.00'], ['2026-12-23', '159915', '旧', '1.00']])
        self.assertEqual(E.parse(body, d), {'159919': 2128521.66})
        self.assertEqual(E.parse(book([['没有找到符合条件的数据！']]), d), {})
        with self.assertRaises(ValueError):
            E.parse(book([], ['日期', '其他']), d)
        with self.assertRaises(zipfile.BadZipFile):
            E.parse(b'<html>', d)

    def test_update_resumes_and_skips_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, asked = Path(tmp) / 'etf-szse', []
            pages = {'2025-12-31': day('2025-12-31'), '2026-01-05': day('2026-01-05'), '2026-01-06': day('2026-01-06', 5), '2026-01-07': book([])}
            fetch = lambda d: asked.append(d) or pages[d]
            E.update(folder, ['2025-12-31', '2026-01-05'], fetch, gap=0)
            self.assertEqual(sorted(f.name for f in folder.iterdir()), ['2025.json.gz', '2026.json.gz'])
            asked.clear()
            hist, got, left, skipped = E.update(folder, ['2016-01-04', *pages], fetch, gap=0)
            self.assertEqual((asked, got, left), (['2026-01-07', '2026-01-06'], 0, 2))
            self.assertEqual((skipped, sorted(E.load(folder))), (asked, ['2025-12-31', '2026-01-05']))

    def test_stops_when_limited_but_keeps_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            asked = []

            def fetch(d):
                asked.append(d)
                if d < '2026-01-07':
                    raise urllib.error.HTTPError('', 403, '', {}, None)
                return day(d)
            E.update(Path(tmp), ['2026-01-05', '2026-01-06', '2026-01-07'], fetch, gap=0)
            self.assertEqual((asked, list(E.load(Path(tmp)))), (['2026-01-07', '2026-01-06'], ['2026-01-07']))


if __name__ == '__main__':
    unittest.main()
