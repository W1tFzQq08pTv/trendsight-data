import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from pipeline import qa

NOW = datetime(2026, 1, 2, 10, 0, tzinfo=qa.BJ).timestamp()
at = lambda *a: int(datetime(*a, tzinfo=qa.BJ).timestamp())


def item(i, code="600771", q="问<br>题&amp;", t="5分钟前"):
    return f'''<div class="m_feed_item" id="item-{i}"><div class="m_feed_txt" id="m_feed_txt-{i}">
      <a href='user.do?uid=771' >:广誉远({code})</a>{q}</div><div class="m_feed_from"> <span>2025年12月21日 09:18</span></div>
      <div class="m_feed_txt" id="m_feed_txt-{i}"> 您好！ </div><div class="m_feed_from" style="x"><span>{t}</span></div></div>'''


class QaTests(unittest.TestCase):
    def test_times(self):
        for text, want in {"刚刚": int(NOW), "5分钟前": int(NOW) - 300, "3小时前": int(NOW) - 10800, "昨天 17:20": at(2026, 1, 1, 17, 20),
                           "前天 08:01": at(2025, 12, 31, 8, 1), "2025年12月18日 18:13": at(2025, 12, 18, 18, 13), "12月30日 09:00": at(2025, 12, 30, 9, 0)}.items():
            self.assertEqual(qa.when(text, NOW), want, text)
        with self.assertRaises(ValueError):
            qa.when("不久前", NOW)

    def test_sh(self):
        count, rows = qa.parse_sh(item(7), NOW)
        self.assertEqual((count, rows), (1, [("600771", {"id": "h7", "q": "问\n题&", "a": "您好！", "qt": at(2025, 12, 21, 9, 18), "at": int(NOW) - 300})]))

    def test_sz_drops_author(self):
        raw = json.dumps({"results": [dict(stockCode="002594", indexId="9", mainContent="问", attachedContent="答", pubDate="1000", updateDate="3000", attachedPubDate="2000", authorName="某人"),
                                      dict(stockCode="002594", indexId="8", mainContent="未答复", attachedContent=None, pubDate="1000", updateDate="3000")]})
        self.assertEqual(qa.parse_sz(raw), [("002594", {"id": "z9", "q": "问", "a": "答", "qt": 1, "at": 2})])

    def test_collect_stops_after_known_page(self):
        row = lambda i, a="答": ("1", {"id": i, "a": a})
        pages = iter([[row("c"), row("b")], [row("b"), row("a")], [row("z")]])
        self.assertEqual(len(qa.collect(pages, {"a": "答", "b": "答"})), 4)
        self.assertEqual(next(pages), [row("z")])

    def test_merge(self):
        x = lambda i, a, t: {"id": i, "q": "问", "a": a, "qt": 1, "at": int(NOW) + t}
        store = {}
        self.assertEqual(qa.merge(store, [("1", x("a", "答", -100)), ("1", x("b", "答", -50))], NOW), {"1"})
        self.assertEqual(list(store["1"]), ["b", "a"])
        self.assertEqual(qa.merge(store, [("1", x("a", "答", 0))], NOW), set())
        qa.merge(store, [("1", x("a", "改", 0))], NOW)
        self.assertEqual((store["1"]["a"]["a"], store["1"]["a"]["at"]), ("改", int(NOW) - 100))

    def test_one_market_fails(self):
        good = [("600771", {"id": "h1", "q": "问", "a": "答", "qt": 1, "at": int(qa.time.time())})]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(qa, "sz_all", side_effect=RuntimeError("x")), mock.patch.object(qa, "sh_pages", return_value=iter([good])), mock.patch("builtins.print"):
            self.assertEqual(qa.main(d), ["深市"])
            self.assertEqual(json.loads(Path(d, "stock/600771.json").read_text())["items"][0]["a"], "答")


if __name__ == "__main__":
    unittest.main()
