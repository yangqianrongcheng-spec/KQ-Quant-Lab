"""Verify shared logic and the preview's treatment of unknown model scores."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import ledger
from gate_diagnostics import display_status, explain
import market
from strategy_inspector import preview, rule_spec


class Strategies(unittest.TestCase):
    def test_open_aligned_score_uses_only_future_calendar_and_predicted_opens(self):
        class Predictor:
            def predict_batch(self,windows,stamps,future,pred_len,**kw):
                self.seen=(len(windows[0]),stamps[0].iloc[-1],tuple(future[0]),pred_len)
                return [pd.DataFrame({"open":[10.,11.],"close":[30.,24.]})]
        cfg=market.settings(dict(score_mode="open_open",window=20))
        frame=market.make_demo().iloc[:20].copy()
        model=Predictor()
        next_days=(pd.Timestamp("2023-11-29"),pd.Timestamp("2023-11-30"))
        score=market.infer(model,frame,[19],next_days,cfg,8,42)
        self.assertEqual(model.seen,(20,frame.date.iloc[-1],next_days,2))
        self.assertAlmostEqual(score[0],10.)
        with self.assertRaisesRegex(ValueError,"仅用于"):
            market.settings(dict(mode="freeze",score_mode="open_open"))

    def test_historical_high_excludes_current_day(self):
        frame=market.make_demo().iloc[:65].copy()
        features=market.features(frame)
        i=50
        expected=100*(features.loc[i,"adj"]/features.loc[i-20:i-1,"adj_high"].max()-1)
        self.assertAlmostEqual(features.loc[i,"high_20"],expected)
        self.assertTrue(pd.isna(features.loc[25,"ma60"]))
        self.assertTrue(0<=features.loc[i,"rsi14"]<=100)

    def test_gate_diagnostics_distinguish_size_from_ranking(self):
        self.assertEqual(display_status(dict(days=8,status="证据不足")),"样本不足")
        self.assertEqual(display_status(dict(days=231,full_quarters=2,status="证据不足",bounds={"10": []})),"排序未达标")
        short=explain(dict(days=8,status="证据不足"))
        self.assertIn("8 / 120",short[0])
        long=explain(dict(days=231,status="证据不足",full_quarters=2,ordering=-.4,
                          quarters={"2026Q1":[0,0],"2026Q2":[-.1,.2],"2026Q3":[-.2,-.2],"2026Q4":[0,0]},
                          bounds={"10":[[-.034,.003],[-.003,.002]]}))
        self.assertFalse(any(" / 120" in x for x in long))
        self.assertTrue(any("0 / 2" in x for x in long))
        self.assertTrue(any("RankIC" in x and "下界" in x for x in long))
        self.assertTrue(any("最高组减最低组" in x for x in long))

    def test_any_excludes_only_if_no_rule_passes(self):
        frame=pd.DataFrame(dict(date=pd.Timestamp("2026-12-18"),code=["A1","A2","A3"],
                                score=[3.,2.,1.],momentum=[1.,1.,1.],close=[10.,20.,30.],
                                amount=[1.,4.,1.]))
        cfg=market.settings(dict(count=3,rule_match="any",rules=[
            dict(field="close",op="<",value=15),dict(field="amount",op=">=",value=3)]))
        targets,reasons=ledger.selections(frame,cfg)
        self.assertEqual(next(iter(targets.values()))["B"],["A1","A2"])
        self.assertEqual(set(reasons.code),{"A3"})
        self.assertFalse(rule_spec(cfg["rules"][0])["boundary"][1]["passed"])
        self.assertTrue(rule_spec(cfg["rules"][1])["boundary"][1]["passed"])

    def test_missing_score_stays_pending_in_preview(self):
        cfg=dict(source="synthetic",rules=[dict(field="score",op=">",value=0)])
        result=preview(cfg)
        self.assertEqual(result["passed"],0)
        self.assertEqual(result["unknown"],result["pool"])
        self.assertEqual(result["missing"],["score"])

    def test_rule_control_shares_filter_and_switch_but_uses_liquidity(self):
        day=pd.Timestamp("2026-12-18")
        signals=pd.DataFrame(dict(date=day,code=["A1","A2","A3","A4"],score=[4.,3.,2.,1.],
                                  liquidity=[500.,100.,200.,200.],momentum=0.,close=[8.,20.,20.,20.],down=3.))
        cfg=market.settings(dict(count=1,rules=[dict(field="close",op=">=",value=10)]))
        targets,_=ledger.selections(signals,cfg,rule_control=True)
        self.assertEqual(targets[day]["A"],["A1"])
        self.assertEqual(targets[day]["B"],["A2"])
        self.assertEqual(targets[day]["rule_only"],["A3"])
        for signal,target in ((signals,[]),(signals.drop(columns="down"),None)):
            targets,_=ledger.selections(signal,dict(cfg,switch="down",threshold=3),rule_control=True)
            self.assertEqual(targets[day]["B"],target)
            self.assertEqual(targets[day]["rule_only"],target)

    def test_sentiment_comparison_controls_only_b_targets(self):
        day=pd.Timestamp("2026-12-18")
        signals=pd.DataFrame(dict(date=[day],code=["A1"],score=[3.],momentum=[1.],down=[40.]))
        for op,closed in ((">=",True),("<=",True),(">",False),("<",False)):
            cfg=market.settings(dict(switch="down",switch_op=op,threshold=40))
            targets,_=ledger.selections(signals,cfg)
            self.assertEqual(targets[day]["A"],["A1"])
            self.assertEqual(targets[day]["B"],[] if closed else ["A1"])
        legacy=market.settings(dict(switch="down",threshold=40))
        self.assertEqual(market.sentiment_state(signals,legacy),("关闭",40.))
        targets,_=ledger.selections(signals.drop(columns="down"),legacy)
        self.assertIsNone(targets[day]["B"])
        self.assertEqual(market.sentiment_state(signals,market.settings({})),("开启",None))

    def test_sentiment_uses_eligible_universe_and_prior_amount(self):
        bars=market.make_demo().iloc[:3*248].copy()
        day=bars.date.unique()[21]
        bars.loc[bars.date.eq(day)&bars.code.eq("DEMO002"),"suspended"]=1
        before=market.features(bars[bars.date.le(day)])
        full=market.features(bars)
        current=before[before.date.eq(day)]
        active=current[current.suspended.eq(0)]
        prior=(before[before.date.lt(day)].groupby("date").amount.sum().tail(5).mean())
        expected=dict(decline_pct=100*active.change.lt(0).mean(),advance_pct=100*active.change.gt(0).mean(),
                      market_return=active.change.mean(),above_ma20_pct=100*active.ma20.gt(0).mean(),
                      market_amount_ratio=active.amount.sum()/prior)
        for name,value in expected.items():
            self.assertAlmostEqual(current[name].iloc[0],value)
            self.assertEqual(current[name].nunique(),1)
            self.assertAlmostEqual(full.loc[full.date.eq(day),name].iloc[0],value)
        cfg=dict(source="synthetic",switch="market_return",switch_op="<=",threshold=-1)
        with patch.object(market,"read_data",return_value=bars):
            result=preview(cfg,str(pd.Timestamp(day).date()))
        self.assertAlmostEqual(result["switch_value"],expected["market_return"])
        self.assertEqual(result["switch_state"],"关闭" if expected["market_return"]<=-1 else "开放")

    def test_preview_protects_reserved_dates(self):
        bars=market.make_demo()
        bars["date"]=bars.date+pd.Timedelta(days=365)
        with patch.object(market,"read_data",return_value=bars):
            with self.assertRaisesRegex(ValueError,"有效研究交易日"):
                preview({"source":"user","experience":"2025-06"},"2025-03-03")


if __name__=="__main__":
    unittest.main()
