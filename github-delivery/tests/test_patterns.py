"""Regression coverage for close-time patterns and blocked B exits."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import engine
import ledger
import market
from patterns import DEFAULT_PATTERN, flags


class Patterns(unittest.TestCase):
    def test_entry_needs_20_bars_and_five_hits_and_resets(self):
        dates = pd.bdate_range("2025-06-03",periods=31)
        frame = pd.DataFrame(dict(date=dates, code="TEST", suspended=0, adj=10.,
                                  open=10., close=10., high=10.1, low=9.9, volume=100.))
        frame.loc[24,["volume","high","low"]] = [150,11,9.9]
        frame.loc[25,"suspended"] = 1
        entry, exit_signal = flags(frame, DEFAULT_PATTERN)
        self.assertEqual(entry[entry].index.tolist(), [23,24])
        self.assertEqual(exit_signal[exit_signal].index.tolist(), [24])

    def test_sell_shape_does_not_filter_entry_candidates(self):
        date = pd.Timestamp("2025-06-03")
        signals = pd.DataFrame(dict(date=[date,date],code=["TEST1","TEST2"],score=[3.,2.],
                                    momentum=[0.,0.],pattern_entry=[True,True],pattern_exit=[True,False]))
        cfg = market.settings({"count":1,"pattern":{"entry":True,"exit":True}})
        targets,reasons = ledger.selections(signals,cfg)
        self.assertEqual(targets[date]["B"], ["TEST1"])
        self.assertTrue(reasons.empty)

    def test_pattern_freeze_uses_untouched_holdout_and_requires_availability(self):
        frame=market.make_demo()
        dates=pd.bdate_range("2024-04-01",periods=frame.date.nunique())
        frame["date"]=frame.date.map(dict(zip(sorted(frame.date.unique()),dates)))
        cfg=market.settings(dict(source="user",mode="freeze",start="2024-06-03",end="2025-05-30",
            experience="2025-06",pool=100,confirmed=True,pattern={"entry":True,"exit":True}))
        with tempfile.TemporaryDirectory(dir=market.LOCAL) as temp:
            dest=Path(temp)
            with (patch.object(engine,"LOCK",dest), patch.object(market,"read_data",return_value=frame),
                  patch.object(engine,"stamp",return_value={"safe":"fixture"}),
                  patch.object(engine,"verify_benchmark",return_value={"run":"fixture"}),
                  patch.object(engine,"prediction") as infer):
                with self.assertRaisesRegex(ValueError,"available_at"):
                    engine.run(cfg,dest,lambda _:None)
                self.assertFalse((dest/"plan.json").exists())
                frame["available_at"]=frame.date+pd.Timedelta(hours=16)
                engine.run(cfg,dest,lambda _:None)
                self.assertTrue(engine.load(dest/"plan.json")["config"]["pattern"]["exit"])
                infer.assert_not_called()

    def test_five_day_exit_retries_after_limit_without_rebuying(self):
        dates = pd.bdate_range("2025-06-03",periods=6)
        frame = market.features(pd.DataFrame(dict(date=dates,code="TEST",open=10.,close=10.,
            high=10.,low=10.,volume=10000,amount=100000,factor=1.,member=1,suspended=0,
            upper=11.,lower=[9,9,10,9,9,9],lot=100)))
        quotes = {row.date:{"TEST":row} for row in frame.itertuples()}
        targets = {d:dict(A=["TEST"],B=["TEST"],state="开启") for d in dates[:-1]}
        targets[dates[0]]["exit"] = {"TEST"}  # No position yet.
        targets[dates[1]]["exit"] = {"TEST"}
        cfg = market.settings({"count":1,"pattern":{"exit":True}})
        with tempfile.TemporaryDirectory(dir=market.LOCAL) as temp:
            exchange = ledger.provider(frame,Path(temp))
            daily, orders, _ = ledger.simulate(exchange,quotes,targets,dates,cfg,"B",5)
            self.assertEqual(orders.iloc[0].side,"买")
            self.assertGreater(orders.iloc[0].filled,0)
            first = orders[orders.side.eq("卖")]
            self.assertEqual(first.date.tolist(), [dates[2],dates[3]])
            self.assertEqual(first.signal_date.tolist(), [dates[1],dates[1]])
            self.assertEqual(first.trigger.tolist(), ["形态卖出","形态卖出"])
            self.assertTrue(np.isclose(first.iloc[0].filled,0))
            self.assertGreater(first.iloc[1].filled,0)
            self.assertEqual(daily.loc[dates[4],"target"],"{}")
            _, a_orders, _ = ledger.simulate(exchange,quotes,targets,dates,cfg,"A",5)
            self.assertFalse(a_orders.side.eq("卖").any())


if __name__ == "__main__":
    unittest.main()
