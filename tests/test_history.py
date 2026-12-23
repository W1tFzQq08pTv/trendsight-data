import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'pipeline'))
import history as H

row = lambda d, o, c: [d, o, max(o, c), min(o, c), c, 1, 1, 1]
div = lambda ex, cash=None, shares=None: {'ex': ex, 'notice': None, 'cash10': cash, 'bonus10': None, 'convert10': None, 'shares10': shares}


class HistoryTest(unittest.TestCase):
    def test_tag(self):
        e = H.tag_event({'cqr': '2024-04-30', 'FHcontent': '增加特别派息10派30.17元, 10派20.11元'})
        self.assertEqual((e['cash10'], e['shares10']), (50.28, None))
        e = H.tag_event({'cqr': '2003-08-14', 'FHcontent': '10转5股, 10送3股, 10派0.8元'})
        self.assertEqual((e['cash10'], e['bonus10'], e['convert10'], e['shares10']), (0.8, 3, 5, 8))
        self.assertIsNone(H.tag_event({'cqr': '2000-11-06', 'FHcontent': ''}))

    def test_merge(self):
        raw = [['2024-04-29'], ['2024-04-30', 0, 0, 0, 0, 0, {'cqr': '2024-04-30', 'FHcontent': '增加特别派息10派30.17元, 10派20.11元'}]]
        corp = {'dividends': [div(20240430, 20.11)]}
        self.assertEqual(H.merge_tags(raw, corp), [])
        self.assertEqual([x['cash10'] for x in corp['dividends']], [20.11, 30.17])
        self.assertEqual(H.merge_tags(raw, corp), [])  # 重复合并不再增加
        self.assertEqual(len(corp['dividends']), 2)
        raw[1][6] = {'cqr': '2024-04-30', 'FHcontent': ''}
        self.assertEqual(H.merge_tags(raw, {}), [20240430])  # 缺配股条款

    def test_adjust(self):
        rights = {'ex': 19920604, 'ratio10': 10, 'price': 6}
        self.assertEqual(H.adjust([row(19920603, 240, 235), row(19920604, 152.5, 154)], {'rights': [rights]}), ([[19920604, 0.51276596]], []))
        # 早年记录有除权但价格连续：不采用
        self.assertEqual(H.adjust([row(19910430, 43.7, 43.68), row(19910502, 43.46, 43.46)], {'dividends': [div(19910502, 3, 4)]}), ([], [19910502]))
        # 停牌期间除权，复牌日生效
        self.assertEqual(H.adjust([row(20150520, 10, 10), row(20151015, 5, 5)], {'dividends': [div(20150529, None, 10)]}), ([[20151015, 0.5]], []))


if __name__ == '__main__':
    unittest.main()
