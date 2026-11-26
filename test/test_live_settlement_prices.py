import unittest

class SettlementPricesTests(unittest.TestCase):
    def test_split_adjustment_is_consistent_across_separate_reads(self):
        from src.research.tushare_data import TusharePriceSeriesPort
        class Client:
            def query(self, api, params, fields):
                day=params['start_date']
                if api=='adj_factor': return [{'trade_date':day,'adj_factor':1 if day=='20261117' else 2}]
                price=20 if day=='20261117' else 11
                return [{'trade_date':day,'open':price,'high':price,'low':price,'close':price,'vol':1}]
        port=TusharePriceSeriesPort(Client())
        before=port.get_bar('000977.SZ','2026-11-17')
        after=port.get_bar('000977.SZ','2026-11-24')
        self.assertAlmostEqual(after.close/before.close-1, .10)
