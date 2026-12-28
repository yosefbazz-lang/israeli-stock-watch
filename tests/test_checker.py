import sys, pathlib, unittest
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "checker"))
import checker

class TestRules(unittest.TestCase):
    def test_buy_options_gap_and_dedup(self):
        stock = {"name": "דוגמה", "id": 1, "min_qty": 10, "active": True}
        book = {"last": 100, "asks": [(102, 5), (103, 20), (104, 30)], "bids": [(99, 10)]}
        r = checker.buy_options(stock, book, 2.9)
        self.assertEqual(r["gap_pct"], 2.0)
        qtys = [o["qty"] for o in r["options"]]
        self.assertEqual(len(qtys), len(set(qtys)))
    def test_lot_net_two_commissions(self):
        lot = {"name": "דוגמה", "stock_id": 1, "qty": 10, "buy_price": 100,
               "buy_commission": 2.9, "total_holding": 40}
        book = {"last": 110, "asks": [(111, 5)], "bids": [(110, 20), (109, 20)]}
        r = checker.lot_net(lot, book, 2.9, 0.25)
        self.assertGreater(r["net_actual_pct"], 3)
        self.assertGreater(r["net_relative"], r["net_actual"])
    def test_walk_cost_insufficient(self):
        self.assertIsNone(checker.walk_cost([(10, 2)], 5))
if __name__ == "__main__":
    unittest.main()

class TestGlobesParse(unittest.TestCase):
    def test_parse_globes_truncated(self):
        text = ('[{"Table":{"Security":[{"LastDealRate":"4235",'
                '"SellLimit1":"4250","SellVolume1":"248","SellLimit2":"4270","SellVolume2":"170",'
                '"BuyLimit1":"4107","BuyVolume1":"248","BuyLimit2":"3700","BuyVolume2":"253",'
                '"BuyLimit3":"3667"')
        book = checker.parse_globes(text)
        self.assertEqual(book["last"], 42.35)
        self.assertEqual(book["asks"][0], (42.50, 248))
        self.assertEqual(book["bids"][0], (41.07, 248))
