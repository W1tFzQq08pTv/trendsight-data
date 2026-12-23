import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'pipeline'))
import history_hk as H

row = lambda d, o, c: [d, o, max(o, c), min(o, c), c, 1, 1, 1]
div = lambda ex, cash=None, bonus=None: {'ex': ex, 'cash': cash, 'bonus': bonus}


class HongKongTest(unittest.TestCase):
    def test_amount(self):
        for text, want in [('每股派港币0.7元', .7), ('每股派人民币0.052元(相当于港币0.0487元)', .0487), ('每股派美元0.15元', 1.17), ('每股派港币0.2元', .2), ('中期息0.53港币', .53), ('末期息$1.58', 1.58),
                           ('每股派人民币0.11元(汇率人民币1.00元:港币1.230591元)(相当于港币0.1353元)', .1353), ('每股派人民币0.041元(相当于港币0.04885元,汇率0.83928)', .04885),
                           ('每份合订单位派港币0.188元', .188), ('末期息0.5港元;末期特别息0.2港元;', .7), ('末期息0.1美元;相当于0.78港元;', .78), ('中期息港币0.51元', .51),
                           ('每股派港币0.5元,每5股派送1股', .5), ('每10股派港币3元', .3), ('每股派加拿大元0.12元', None), ('每12股派送1股红利认股权证', None)]:
            self.assertEqual(H.amount(text, 'HKD', 2010, {'USD': {'2009': 7.8}})[0], want, text)
        self.assertEqual(H.amount('每股派港币1.05元（相当于人民币1.1177元）', 'CNY', 2010, {}), (1.1177, False))
        rates = H.rate_table([(2010, '每股派加元0.1元(相当于港币0.76元)')] * 2)
        self.assertEqual(H.amount('每股派加拿大元0.12元', 'HKD', 2012, rates), (.912, True))

    def test_shares(self):
        self.assertEqual([H.bonus(x) for x in ('每5股派送1股', '每10股转3股', '每股派送1股', '每股派港币0.5元,每5股派送1股', '每12股派送1股红利认股权证', '每1股普通股送1股额外普通股', '每3900股分派1股腾讯音乐股份')], [.2, .3, 1, .2, None, 1, None])
        self.assertEqual((H.split('每1股拆分成5股'), H.split('每10股合并为1股')), (.2, 10))
        self.assertEqual(H.rights('供股 2股供1股,每股1.580元'), {'ratio': .5, 'price': 1.58})

    def test_adjust(self):
        full, capital, _ = H.adjust([row(20140514, 510, 514), row(20140515, 110, 108)], [div(20140515, 1.8)], [{'ex': 20140515, 'factor': .2}], [])
        self.assertEqual((full, capital), ([[20140515, .19649805]], [[20140515, .2]]))
        # 价格没有断层的拆股不采用；同一派息的更正公告只算一次
        self.assertEqual(H.adjust([row(1, 10, 10), row(2, 10, 10)], [div(2, 1), div(2, 1)], [{'ex': 2, 'factor': .2}], []), ([[2, .9]], [], [2]))
        # 供股价高于市价
        self.assertEqual(H.adjust([row(1, 1, 1), row(2, 1, 1)], [], [], [{'ex': 2, 'ratio': .5, 'price': 1.5}]), ([], [], []))


if __name__ == '__main__':
    unittest.main()
