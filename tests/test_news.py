import unittest
from pipeline.news import select, parse


class NewsTests(unittest.TestCase):
    def test_rss_time(self):
        rss = b"<rss><channel><item><pubDate>Thu, 01 Jan 1970 08:00:01 +0800</pubDate><title>Title</title><link>https://www.chinanews.com.cn/1</link></item></channel></rss>"
        self.assertEqual(next(parse("时政", rss))[2], 1)

    def test_merge(self):
        now = 200000
        stock = dict(category="股市", ts=now, title="A", url="https://finance.sina.com.cn/a")
        old = dict(category="时政", ts=now-900, title="B", url="https://www.chinanews.com.cn/b")
        rows = select([old, stock, stock, dict(stock, title="C", url="https://invalid.example/"),
                       dict(old, title="D", ts=0, url="https://www.chinanews.com.cn/d")], now)
        self.assertEqual([r["title"] for r in rows], ["A", "B"])

    def test_global(self):
        now = 200000
        row = dict(category="全球", ts=now, title="G", url="http://finance.sina.com.cn/stock/usstock/g")
        rows = select([row, dict(row, title="X", url="https://www.chinanews.com.cn/x")], now)
        self.assertEqual([(r["title"], r["url"]) for r in rows], [("G", "https://finance.sina.com.cn/stock/usstock/g")])


if __name__ == "__main__":
    unittest.main()
