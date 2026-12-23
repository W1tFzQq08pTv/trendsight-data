import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'pipeline'))
import history_index as X


class HistoryIndexTest(unittest.TestCase):
    def test_table(self):
        raw = [['1990-12-19', '96.05', '99.98', '99.99', '95.79', '1260.00', {}, '0.00', '49.40'], ['1990-12-20', '0', '1', '1', '1', '1', {}, '0', '0'],
               ['2026-12-22', '2', '3', '2.9', '2.5', '0', {}, '0.84', '0.00']]
        self.assertEqual(X.table(raw), [[19901219, 96.05, 99.99, 95.79, 99.98, 1260, 494000, None], [20261222, 2, 3, 2, 3, 0, None, 0.84]])


if __name__ == '__main__':
    unittest.main()
